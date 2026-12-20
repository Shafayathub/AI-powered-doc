import type { ExtractionMethod, InvoiceField, ValidationIssue } from '@repo/shared';
import type { FieldState, InvoiceLineItem, InvoiceRecord } from './types.js';

/** Prisma's Decimal, or anything else that prints itself exactly. */
interface DecimalLike {
  toString(): string;
}

/** An invoices row as Prisma returns it. */
export interface InvoiceRow {
  id: string;
  sequence: number;
  pageStart: number | null;
  pageEnd: number | null;
  sheetName: string | null;
  sourceRows: number[];
  method: ExtractionMethod;
  model: string | null;
  invoiceNumber: string | null;
  invoiceDate: Date | null;
  dueDate: Date | null;
  supplierName: string | null;
  supplierAddress: string | null;
  supplierTaxId: string | null;
  customerName: string | null;
  customerAddress: string | null;
  poNumber: string | null;
  currency: string | null;
  subtotal: DecimalLike | null;
  taxAmount: DecimalLike | null;
  totalAmount: DecimalLike | null;
  lineItems: unknown;
  fieldStatus: unknown;
  warnings: string[];
  issues: unknown;
  needsReview: boolean;
  approvedAt: Date | null;
  approvalNote: string | null;
}

/** Trailing zeros come from the NUMERIC(18,4) column, not the document: 1200.5000 -> 1200.5. */
export function formatAmount(value: DecimalLike | null): string | null {
  if (value === null) return null;
  const text = value.toString();
  return text.includes('.') ? text.replace(/\.?0+$/, '') : text;
}

/** DATE columns arrive as midnight UTC; the calendar date is what matters. */
export function formatDate(value: Date | null): string | null {
  return value === null ? null : value.toISOString().slice(0, 10);
}

export function toInvoiceRecord(row: InvoiceRow): InvoiceRecord {
  return {
    id: row.id,
    sequence: row.sequence,
    pageStart: row.pageStart,
    pageEnd: row.pageEnd,
    sheetName: row.sheetName,
    sourceRows: row.sourceRows,
    method: row.method,
    model: row.model,
    invoiceNumber: row.invoiceNumber,
    invoiceDate: formatDate(row.invoiceDate),
    dueDate: formatDate(row.dueDate),
    supplierName: row.supplierName,
    supplierAddress: row.supplierAddress,
    supplierTaxId: row.supplierTaxId,
    customerName: row.customerName,
    customerAddress: row.customerAddress,
    poNumber: row.poNumber,
    currency: row.currency,
    subtotal: formatAmount(row.subtotal),
    taxAmount: formatAmount(row.taxAmount),
    totalAmount: formatAmount(row.totalAmount),
    lineItems: Array.isArray(row.lineItems) ? (row.lineItems as InvoiceLineItem[]) : [],
    fieldStatus: (row.fieldStatus ?? {}) as Partial<Record<InvoiceField, FieldState>>,
    warnings: row.warnings,
    issues: toIssues(row.issues),
    needsReview: row.needsReview,
    approvedAt: row.approvedAt,
    approvalNote: row.approvalNote,
  };
}

/** JSON columns are typed `unknown`; anything that is not a list of issues reads as none. */
export function toIssues(value: unknown): ValidationIssue[] {
  return Array.isArray(value) ? (value as ValidationIssue[]) : [];
}
