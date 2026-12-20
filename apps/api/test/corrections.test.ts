import { describe, expect, it } from 'vitest';
import {
  canonicalAmount,
  correctionRequestSchema,
  planCorrection,
  type CorrectionRequest,
} from '../src/documents/corrections.js';
import { invoiceRecord } from './fixtures.js';

const parse = (body: unknown) => correctionRequestSchema.safeParse(body);
const valid = (body: unknown) => {
  const result = parse(body);
  if (!result.success) throw new Error(result.error.issues[0]?.message);
  return result.data as CorrectionRequest;
};

describe('correction requests', () => {
  it('normalises amounts, currencies and text', () => {
    const body = valid({
      values: { totalAmount: '1200.50', subtotal: 1000, currency: ' eur ', supplierName: ' Acme ' },
    });
    expect(body.values).toEqual({
      totalAmount: '1200.5',
      subtotal: '1000',
      currency: 'EUR',
      supplierName: 'Acme',
    });
  });

  it.each([
    [{ values: { totalAmount: '1,200.50' } }, 'decimal'],
    [{ values: { totalAmount: '1.23456' } }, 'decimal'],
    [{ values: { totalAmount: 1e21 } }, 'decimal'],
    [{ values: { invoiceDate: '2024-02-30' } }, 'calendar'],
    [{ values: { invoiceDate: '15/03/2024' } }, 'YYYY-MM-DD'],
    [{ values: { invoiceDate: '0000-01-01' } }, 'between 1900 and 2199'],
    [{ values: { currency: 'EURO' } }, 'ISO 4217'],
    [{ values: { supplierName: '' } }, 'null to clear'],
    [{ values: { unknownField: 'x' } }, ''],
    [{ note: 'nothing to change' }, 'values'],
  ])('rejects %j', (body, message) => {
    const result = parse(body);
    expect(result.success).toBe(false);
    expect(result.error?.issues.map((i) => i.message).join(' ')).toContain(message);
  });

  it('accepts null to clear a field', () => {
    expect(valid({ values: { dueDate: null } }).values).toEqual({ dueDate: null });
  });
});

describe('planCorrection', () => {
  const current = invoiceRecord(1);

  it('records only the fields that really change', () => {
    const plan = planCorrection(
      current,
      valid({ values: { totalAmount: '1200.50', subtotal: '999', currency: 'USD' } }),
    );
    expect(plan.changes).toEqual([{ field: 'subtotal', previous: '1000', next: '999' }]);
    expect(plan.values).toEqual({ subtotal: '999' });
  });

  it('replaces the line items as a whole', () => {
    const items = [{ description: 'Widget', quantity: '2', unitPrice: '600.25', amount: '1200.5' }];
    const plan = planCorrection(current, valid({ lineItems: items }));
    expect(plan.lineItems).toEqual(items);
    expect(plan.changes).toEqual([{ field: 'lineItems', previous: [], next: items }]);
    expect(
      planCorrection({ ...current, lineItems: items }, valid({ lineItems: items })).changes,
    ).toEqual([]);
  });
});

describe('canonical amounts', () => {
  it.each([
    ['1200.50', '1200.5'],
    ['007.50', '7.5'],
    ['007', '7'],
    ['0.0', '0'],
    ['-0.00', '0'],
    ['-12.300', '-12.3'],
  ])('%s -> %s', (input, expected) => {
    expect(canonicalAmount(input)).toBe(expected);
  });

  it('leading zeros are not a change', () => {
    const plan = planCorrection(invoiceRecord(1), valid({ values: { subtotal: '01000.00' } }));
    expect(plan.changes).toEqual([]);
  });

  it('line items stored with another key order or spelling are not a change', () => {
    const stored = [
      { amount: '1200.50', quantity: '2', unitPrice: '600.25', description: 'Widget' },
    ] as unknown as ReturnType<typeof invoiceRecord>['lineItems'];
    const sent = [{ description: 'Widget', quantity: '2', unitPrice: '600.25', amount: '1200.5' }];
    expect(
      planCorrection(invoiceRecord(1, { lineItems: stored }), valid({ lineItems: sent })).changes,
    ).toEqual([]);
  });
});
