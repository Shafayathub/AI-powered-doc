import { INVOICE_FIELDS, type InvoiceField } from '@repo/shared';
import { z } from 'zod';
import { formatAmount } from './invoices.js';
import type { InvoiceLineItem, InvoiceRecord } from './types.js';

const AMOUNT_FIELDS: readonly InvoiceField[] = ['subtotal', 'taxAmount', 'totalAmount'];
const DATE_FIELDS: readonly InvoiceField[] = ['invoiceDate', 'dueDate'];

// NUMERIC(18,4): up to 14 digits before the point and 4 after.
const AMOUNT_PATTERN = /^-?\d{1,14}(\.\d{1,4})?$/;

/**
 * The one spelling of a decimal used for comparisons: no padding, no leading zeros, no "-0".
 * "1200.50" -> "1200.5", "007.0" -> "7", "-0.00" -> "0". Non-decimal text is returned as is.
 */
export function canonicalAmount(value: string): string {
  if (!AMOUNT_PATTERN.test(value)) return value;
  const negative = value.startsWith('-');
  const [whole = '0', fraction] = (negative ? value.slice(1) : value).split('.');
  const unpadded = formatAmount({ toString: () => `${whole}.${fraction ?? '0'}` }) ?? whole;
  const exact = unpadded.replace(/^0+(?=\d)/, '');
  return negative && exact !== '0' ? `-${exact}` : exact;
}

/**
 * An exact decimal. Strings are preferred; plain JSON numbers are accepted when they print
 * exactly (no exponent, at most 4 decimals). Returned in canonical form (see above).
 */
const amountSchema = z
  .union([z.string().trim(), z.number().finite()])
  .transform((value) => (typeof value === 'number' ? String(value) : value))
  .refine((value) => AMOUNT_PATTERN.test(value), {
    message: 'Use a decimal number with at most 4 decimals, e.g. "1200.50"',
  })
  .transform(canonicalAmount);

const dateSchema = z
  .string()
  .regex(/^\d{4}-\d{2}-\d{2}$/, 'Use YYYY-MM-DD')
  .refine((value) => {
    const date = new Date(`${value}T00:00:00Z`);
    return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value);
  }, 'Not a calendar date')
  .refine((value) => value >= '1900-01-01' && value <= '2199-12-31', {
    message: 'Use a year between 1900 and 2199',
  });

const textSchema = z.string().trim().min(1, 'Use null to clear a field').max(500);
const currencySchema = z
  .string()
  .trim()
  .regex(/^[A-Za-z]{3}$/, 'Use a 3-letter ISO 4217 code, e.g. EUR')
  .transform((value) => value.toUpperCase());

function schemaFor(field: InvoiceField): z.ZodType<string, unknown> {
  if (AMOUNT_FIELDS.includes(field)) return amountSchema;
  if (DATE_FIELDS.includes(field)) return dateSchema;
  if (field === 'currency') return currencySchema;
  return textSchema;
}

const valuesSchema = z
  .object(
    Object.fromEntries(
      INVOICE_FIELDS.map((field) => [field, schemaFor(field).nullable().optional()]),
    ),
  )
  .strict();

const lineItemSchema = z
  .object({
    description: textSchema.nullable(),
    quantity: amountSchema.nullable(),
    unitPrice: amountSchema.nullable(),
    amount: amountSchema.nullable(),
  })
  .strict();

export const correctionRequestSchema = z
  .object({
    values: valuesSchema.optional(),
    lineItems: z.array(lineItemSchema).max(500).optional(),
    note: z.string().trim().min(1).max(1000).optional(),
  })
  .strict()
  .refine((body) => body.values !== undefined || body.lineItems !== undefined, {
    message: 'Send "values" and/or "lineItems" to correct',
  });

export interface CorrectionRequest {
  values?: Partial<Record<InvoiceField, string | null>>;
  lineItems?: InvoiceLineItem[];
  note?: string;
}

export interface FieldChange {
  /** camelCase invoice field, or "lineItems". */
  field: InvoiceField | 'lineItems';
  previous: unknown;
  next: unknown;
}

export interface CorrectionPlan {
  changes: FieldChange[];
  values: Partial<Record<InvoiceField, string | null>>;
  lineItems?: InvoiceLineItem[];
}

/** Only fields whose value really changes are corrected; "1200.50" equals a stored "1200.5". */
export function planCorrection(current: InvoiceRecord, request: CorrectionRequest): CorrectionPlan {
  const plan: CorrectionPlan = { changes: [], values: {} };
  for (const field of INVOICE_FIELDS) {
    const next = request.values?.[field];
    if (next === undefined) continue;
    const stored = current[field];
    const same =
      isAmountField(field) && stored !== null && next !== null
        ? canonicalAmount(stored) === next
        : stored === next;
    if (same) continue;
    plan.values[field] = next;
    plan.changes.push({ field, previous: current[field], next });
  }
  if (request.lineItems !== undefined) {
    const next = request.lineItems.map(canonicalLineItem);
    // Stored JSON may differ in key order (JSONB) or decimal spelling; compare canonically.
    if (JSON.stringify(current.lineItems.map(canonicalLineItem)) !== JSON.stringify(next)) {
      plan.lineItems = next;
      plan.changes.push({ field: 'lineItems', previous: current.lineItems, next });
    }
  }
  return plan;
}

function canonicalLineItem(item: InvoiceLineItem): InvoiceLineItem {
  const amount = (value: string | null) => (value === null ? null : canonicalAmount(value));
  return {
    description: item.description,
    quantity: amount(item.quantity),
    unitPrice: amount(item.unitPrice),
    amount: amount(item.amount),
  };
}

export function isAmountField(field: InvoiceField): boolean {
  return AMOUNT_FIELDS.includes(field);
}

export function isDateField(field: InvoiceField): boolean {
  return DATE_FIELDS.includes(field);
}
