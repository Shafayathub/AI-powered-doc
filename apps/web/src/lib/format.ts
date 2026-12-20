import type { DocumentStatus, InvoiceField } from './types';

export const ACTIVE_STATUSES: readonly DocumentStatus[] = ['QUEUED', 'PROCESSING'];
export const REVIEWABLE_STATUSES: readonly DocumentStatus[] = ['COMPLETED', 'NEEDS_REVIEW'];

export const STATUS_LABELS: Record<DocumentStatus, string> = {
  QUEUED: 'Queued',
  PROCESSING: 'Processing',
  COMPLETED: 'Completed',
  NEEDS_REVIEW: 'Needs review',
  FAILED: 'Failed',
};

export const FIELD_LABELS: Record<InvoiceField, string> = {
  invoiceNumber: 'Invoice number',
  invoiceDate: 'Invoice date',
  dueDate: 'Due date',
  supplierName: 'Supplier',
  supplierAddress: 'Supplier address',
  supplierTaxId: 'Supplier tax ID',
  customerName: 'Customer',
  customerAddress: 'Customer address',
  poNumber: 'PO number',
  currency: 'Currency',
  subtotal: 'Subtotal',
  taxAmount: 'Tax',
  totalAmount: 'Total',
};

export const AMOUNT_FIELDS: readonly InvoiceField[] = ['subtotal', 'taxAmount', 'totalAmount'];
export const DATE_FIELDS: readonly InvoiceField[] = ['invoiceDate', 'dueDate'];

export const STAGE_LABELS: Record<string, string> = {
  text_extraction: 'Text extraction',
  invoice_extraction: 'Invoice extraction',
  validation: 'Validation',
  search_indexing: 'Search indexing',
  reprocess_requested: 'Reprocess requested',
};

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

const dateFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});
const dateTimeFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
});

/** "2024-04-03" -> "3 Apr 2024". */
export function formatDate(value: string | null): string {
  if (!value) return '—';
  const date = new Date(`${value.slice(0, 10)}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? value : dateFormat.format(date);
}

export function formatDateTime(value: string | null): string {
  return value ? dateTimeFormat.format(new Date(value)) : '—';
}

export function timeAgo(value: string, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - new Date(value).getTime()) / 1000));
  if (seconds < 45) return 'just now';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return `${Math.round(hours / 24)} d ago`;
}

export function formatDuration(ms: number | null): string {
  if (ms === null) return '';
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
}

/** Exact decimal strings from the API, grouped for reading; the currency code is appended. */
export function formatMoney(amount: string | null, currency?: string | null): string {
  if (amount === null || amount === undefined) return '—';
  const [whole = '0', fraction] = amount.replace(/^-/, '').split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const decimals = (fraction ?? '').padEnd(2, '0');
  const text = `${amount.startsWith('-') ? '−' : ''}${grouped}.${decimals}`;
  return currency ? `${text} ${currency}` : text;
}

export function humanize(code: string): string {
  const text = code.replace(/[_:]+/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
