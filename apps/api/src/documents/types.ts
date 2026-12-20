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
  events: DocumentEvent[];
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
  /** True when any issue is an error: a person must check this invoice. */
  needsReview: boolean;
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
  listPages(id: string, offset: number, limit: number): Promise<Page<DocumentPageRecord>>;
  listInvoices(
    id: string,
    offset: number,
    limit: number,
    filter?: InvoiceFilter,
  ): Promise<Page<InvoiceRecord>>;
}

export interface DocumentQueue {
  enqueue(documentId: string): Promise<void>;
}
