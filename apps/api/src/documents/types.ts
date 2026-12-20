import type { CorrectionPlan } from './corrections.js';
import type {
  DocumentKind,
  DocumentStatus,
  ExtractionMethod,
  FieldSource,
  FieldStatus,
  InvoiceField,
  ValidationIssue,
} from '@repo/shared';

export interface NewDocument {
  id: string;
  originalName: string;
  mimeType: string;
  kind: DocumentKind;
  sizeBytes: number;
  sha256: string;
  storageKey: string;
}

export interface DocumentEvent {
  stage: string;
  status: 'STARTED' | 'SUCCEEDED' | 'FAILED';
  message: string | null;
  durationMs: number | null;
  createdAt: Date;
}

export interface DocumentDetails {
  id: string;
  originalName: string;
  mimeType: string;
  kind: DocumentKind;
  sizeBytes: number;
  sha256: string;
  status: DocumentStatus;
  pageCount: number | null;
  processedPages: number;
  errorCode: string | null;
  errorMessage: string | null;
  createdAt: Date;
  processingStartedAt: Date | null;
  processingCompletedAt: Date | null;
  invoiceCount: number;
  /** Invoices with at least one validation error. */
  reviewCount: number;
  /** Notes from invoice extraction, e.g. no_invoice_found or llm_unavailable. */
  extractionWarnings: string[];
  /** Document-level validation issues (no invoice found, same file uploaded before...). */
  issues: ValidationIssue[];
  /** Set when a reviewer accepted the document-level issues. */
  approvedAt: Date | null;
  approvalNote: string | null;
  events: DocumentEvent[];
}

/** A row of the document list. */
export interface DocumentSummary {
  id: string;
  originalName: string;
  kind: DocumentKind;
  sizeBytes: number;
  status: DocumentStatus;
  pageCount: number | null;
  processedPages: number;
  errorCode: string | null;
  createdAt: Date;
  processingCompletedAt: Date | null;
  invoiceCount: number;
  reviewCount: number;
}

export interface DocumentFilter {
  status?: DocumentStatus | undefined;
}

export interface DocumentPageRecord {
  pageNumber: number;
  sheetName: string | null;
  method: 'TEXT_LAYER' | 'OCR' | 'SPREADSHEET';
  text: string;
  tableData: unknown;
  ocrConfidence: number | null;
  warnings: string[];
}

export interface FieldState {
  status: FieldStatus;
  source?: FieldSource;
  /** A value the extractor proposed but could not find in the document. */
  rejectedValue?: string;
  /** Possible readings of an ambiguous value, e.g. both dates for 03/04/2024. */
  candidates?: string[];
}

export interface InvoiceLineItem {
  description: string | null;
  quantity: string | null;
  unitPrice: string | null;
  amount: string | null;
}

/** Amounts are decimal strings (exact); dates are YYYY-MM-DD. */
export type InvoiceValues = Record<InvoiceField, string | null>;

export interface InvoiceRecord extends InvoiceValues {
  id: string;
  sequence: number;
  pageStart: number | null;
  pageEnd: number | null;
  sheetName: string | null;
  sourceRows: number[];
  method: ExtractionMethod;
  model: string | null;
  lineItems: InvoiceLineItem[];
  fieldStatus: Partial<Record<InvoiceField, FieldState>>;
  warnings: string[];
  issues: ValidationIssue[];
  /** True when any issue is an error and no reviewer has accepted the invoice. */
  needsReview: boolean;
  /** Set when a reviewer accepted the invoice despite its issues; a correction clears it. */
  approvedAt: Date | null;
  approvalNote: string | null;
}

export interface InvoiceCorrectionRecord {
  field: string;
  previousValue: unknown;
  newValue: unknown;
  note: string | null;
  createdAt: Date;
}

export interface InvoiceDetails extends InvoiceRecord {
  documentId: string;
  documentStatus: DocumentStatus;
  /** Newest first. */
  corrections: InvoiceCorrectionRecord[];
}

export interface Page<T> {
  total: number;
  items: T[];
}

export interface InvoiceFilter {
  /** Only invoices that do (true) or do not (false) need review. */
  needsReview?: boolean | undefined;
}

export interface DocumentRepository {
  create(document: NewDocument): Promise<void>;
  delete(id: string): Promise<void>;
  findById(id: string): Promise<DocumentDetails | null>;
  list(filter: DocumentFilter, offset: number, limit: number): Promise<Page<DocumentSummary>>;
  listPages(id: string, offset: number, limit: number): Promise<Page<DocumentPageRecord>>;
  listInvoices(
    id: string,
    offset: number,
    limit: number,
    filter?: InvoiceFilter,
  ): Promise<Page<InvoiceRecord>>;
}

/** process: first run after upload; reprocess: run again; validate: validation only. */
export type DocumentJobKind = 'process' | 'reprocess' | 'validate';

export interface DocumentQueue {
  enqueue(documentId: string, kind?: DocumentJobKind): Promise<void>;
}

/** Documents in these states can be reviewed, corrected and approved. */
export const REVIEWABLE_STATUSES: readonly DocumentStatus[] = ['COMPLETED', 'NEEDS_REVIEW'];

export type CorrectionOutcome =
  | { kind: 'not_found' }
  | { kind: 'busy'; status: DocumentStatus }
  | { kind: 'unchanged'; invoice: InvoiceDetails }
  | { kind: 'corrected'; invoice: InvoiceDetails; changed: string[] };

export type ApprovalOutcome<T> =
  | { kind: 'not_found' }
  | { kind: 'busy'; status: DocumentStatus }
  | { kind: 'approved'; result: T };

export type ReprocessOutcome =
  | { kind: 'not_found' }
  | { kind: 'busy'; status: DocumentStatus }
  | { kind: 'has_review_work'; corrections: number; approvals: number }
  | { kind: 'queued'; previous: ReprocessRollback };

/** What to restore if the reprocessing job cannot be queued. */
export interface ReprocessRollback {
  status: DocumentStatus;
  errorCode: string | null;
  errorMessage: string | null;
}

/** Reviewer actions. Each runs in one transaction that locks the document row. */
export interface ReviewRepository {
  findInvoice(id: string): Promise<InvoiceDetails | null>;
  /** Applies the plan made from the current invoice; it is re-validated afterwards. */
  correctInvoice(
    id: string,
    plan: (current: InvoiceRecord) => CorrectionPlan,
    note: string | undefined,
  ): Promise<CorrectionOutcome>;
  approveInvoice(id: string, note: string | undefined): Promise<ApprovalOutcome<InvoiceDetails>>;
  approveDocument(id: string, note: string | undefined): Promise<ApprovalOutcome<DocumentDetails>>;
  /** Refused while reviewer work (corrections, approvals) would be lost, unless discarding. */
  requestReprocess(id: string, discardReviewWork: boolean): Promise<ReprocessOutcome>;
  /** Undoes requestReprocess when the job could not be queued. */
  cancelReprocess(id: string, previous: ReprocessRollback): Promise<void>;
}
