import { describe, expect, it } from 'vitest';
import {
  formatBytes,
  formatDate,
  formatDuration,
  formatMoney,
  humanize,
  timeAgo,
} from '../src/lib/format';

describe('formatMoney', () => {
  it('groups thousands and pads to two decimals without float rounding', () => {
    expect(formatMoney('1200', 'EUR')).toBe('1,200.00 EUR');
    expect(formatMoney('1234567.5')).toBe('1,234,567.50');
    expect(formatMoney('0.1234', 'USD')).toBe('0.1234 USD');
  });

  it('shows negative amounts and missing values', () => {
    expect(formatMoney('-50.5', 'GBP')).toBe('−50.50 GBP');
    expect(formatMoney(null, 'EUR')).toBe('—');
  });
});

describe('formatDate', () => {
  it('formats ISO dates in UTC so the day never shifts', () => {
    expect(formatDate('2024-04-03')).toBe('3 Apr 2024');
    expect(formatDate('2024-12-31T23:30:00.000Z')).toBe('31 Dec 2024');
    expect(formatDate(null)).toBe('—');
  });
});

describe('small formatters', () => {
  it('formats sizes, durations and codes', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
    expect(formatDuration(88)).toBe('88 ms');
    expect(formatDuration(2500)).toBe('2.5 s');
    expect(formatDuration(null)).toBe('');
    expect(humanize('TOTAL_MISMATCH')).toBe('TOTAL MISMATCH');
    expect(humanize('no_invoice_found')).toBe('No invoice found');
  });

  it('describes how long ago something happened', () => {
    const now = Date.parse('2026-12-21T12:00:00Z');
    expect(timeAgo('2026-12-21T11:59:50Z', now)).toBe('just now');
    expect(timeAgo('2026-12-21T11:55:00Z', now)).toBe('5 min ago');
    expect(timeAgo('2026-12-21T09:00:00Z', now)).toBe('3 h ago');
    expect(timeAgo('2026-12-19T12:00:00Z', now)).toBe('2 d ago');
  });
});
