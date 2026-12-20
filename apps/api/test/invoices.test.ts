import { describe, expect, it } from 'vitest';
import {
  formatAmount,
  formatDate,
  toInvoiceRecord,
  type InvoiceRow,
} from '../src/documents/invoices.js';

const decimal = (text: string) => ({ toString: () => text });

describe('invoice formatting', () => {
  it('prints amounts exactly, without the column padding', () => {
    expect(formatAmount(decimal('1200.5000'))).toBe('1200.5');
    expect(formatAmount(decimal('1200.0000'))).toBe('1200');
    expect(formatAmount(decimal('0.0100'))).toBe('0.01');
    expect(formatAmount(decimal('-85.5000'))).toBe('-85.5');
    expect(formatAmount(decimal('1200'))).toBe('1200');
    expect(formatAmount(null)).toBeNull();
  });

  it('prints dates as calendar dates', () => {
    expect(formatDate(new Date('2024-03-15T00:00:00.000Z'))).toBe('2024-03-15');
    expect(formatDate(null)).toBeNull();
  });

  it('tolerates unexpected JSON in line items, field status and issues', () => {
    const row = {
      lineItems: 'not an array',
      fieldStatus: null,
      issues: { not: 'a list' },
      needsReview: false,
      invoiceDate: null,
      dueDate: null,
      subtotal: null,
      taxAmount: null,
      totalAmount: decimal('10.0000'),
    } as unknown as InvoiceRow;
    const record = toInvoiceRecord(row);
    expect(record.lineItems).toEqual([]);
    expect(record.fieldStatus).toEqual({});
    expect(record.issues).toEqual([]);
    expect(record.totalAmount).toBe('10');
  });
});
