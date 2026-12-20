/**
 * Validation issue contract shared by the API, web app and Python worker.
 * The worker mirrors these values in apps/worker/src/worker/validation/issues.py
 * (enforced by apps/worker/tests/test_contract.py).
 */

/** error: a person must review before the data is trusted. warning: worth a look. */
export const ISSUE_SEVERITIES = ['error', 'warning'] as const;
export type IssueSeverity = (typeof ISSUE_SEVERITIES)[number];

export const ISSUE_CODES = [
  // Fields
  'missing_field',
  'ambiguous_field',
  'unverified_value',
  // Arithmetic
  'total_mismatch',
  'line_items_mismatch',
  'line_amount_mismatch',
  'tax_exceeds_subtotal',
  'unusual_tax_rate',
  'negative_total',
  'sign_mismatch',
  // Dates
  'due_before_invoice_date',
  'future_invoice_date',
  'old_invoice_date',
  // Duplicates
  'duplicate_invoice',
  'duplicate_in_document',
  'possible_duplicate',
  'duplicate_file',
  // Extraction quality
  'extracted_without_model',
  'text_truncated',
  'sheet_truncated',
  'no_invoice_found',
  'pages_skipped',
  'model_unavailable',
] as const;
export type IssueCode = (typeof ISSUE_CODES)[number];

export interface ValidationIssue {
  code: IssueCode;
  severity: IssueSeverity;
  /** camelCase invoice field the issue is about, when there is one. */
  field: string | null;
  /** A sentence a reviewer can act on. */
  message: string;
  /** Machine-readable specifics, e.g. expected and actual totals or the duplicate's ids. */
  details: Record<string, unknown>;
}
