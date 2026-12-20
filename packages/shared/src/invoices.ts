/**
 * Invoice extraction contract shared by the API, web app and Python worker.
 * The worker mirrors these values in apps/worker/src/worker/invoices/schema.py
 * (enforced by apps/worker/tests/test_contract.py).
 */

export const EXTRACTION_METHODS = ['LLM', 'RULES', 'TABLE'] as const;
export type ExtractionMethod = (typeof EXTRACTION_METHODS)[number];

/** Scalar invoice fields, in display order. Keys match the API's camelCase JSON. */
export const INVOICE_FIELDS = [
  'invoiceNumber',
  'invoiceDate',
  'dueDate',
  'supplierName',
  'supplierAddress',
  'supplierTaxId',
  'customerName',
  'customerAddress',
  'poNumber',
  'currency',
  'subtotal',
  'taxAmount',
  'totalAmount',
] as const;
export type InvoiceField = (typeof INVOICE_FIELDS)[number];

/**
 * extracted: found and confirmed in the source text.
 * missing: not present in the document.
 * rejected: a value was proposed but could not be found in the source, so it was discarded.
 * ambiguous: present but open to more than one reading (e.g. 03/04/2024); needs a person.
 */
/** corrected: set by a reviewer (source manual); it replaces whatever was extracted. */
export const FIELD_STATUSES = [
  'extracted',
  'missing',
  'rejected',
  'ambiguous',
  'corrected',
] as const;
export type FieldStatus = (typeof FIELD_STATUSES)[number];

export const FIELD_SOURCES = ['llm', 'rules', 'table', 'manual'] as const;
export type FieldSource = (typeof FIELD_SOURCES)[number];
