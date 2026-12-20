import type { DocumentKind, DocumentStatus, InvoiceField, ValidationIssue } from '@repo/shared';

export type { DocumentKind, DocumentStatus, InvoiceField, ValidationIssue };

export interface Paged<T> {
  total: number;
  items: T[];
  offset: number;
  limit: number;
}

export interface DocumentSummary {
  id: string;
  originalName: string;
  kind: DocumentKind;
  sizeBytes: number;
  status: DocumentStatus;
  pageCount: number | null;
  processedPages: number;
  errorCode: string | null;
  createdAt: string;
  processingCompletedAt: string | null;
  invoiceCount: number;
  reviewCount: number;
}

export interface DocumentEvent {
  stage: string;
  status: 'STARTED' | 'SUCCEEDED' | 'FAILED';
  message: string | null;
  durationMs: number | null;
  createdAt: string;
}

export interface DocumentDetails extends DocumentSummary {
  mimeType: string;
  errorMessage: string | null;
  processingStartedAt: string | null;
  extractionWarnings: string[];
  issues: ValidationIssue[];
  approvedAt: string | null;
  approvalNote: string | null;
  events: DocumentEvent[];
}

export interface DocumentPage {
  pageNumber: number;
  sheetName: string | null;
  method: 'TEXT_LAYER' | 'OCR' | 'SPREADSHEET';
  text: string;
  ocrConfidence: number | null;
  warnings: string[];
}

export interface FieldState {
  status: 'extracted' | 'missing' | 'rejected' | 'ambiguous' | 'corrected';
  source?: string;
  rejectedValue?: string;
  candidates?: string[];
}

export interface LineItem {
  description: string | null;
  quantity: string | null;
  unitPrice: string | null;
  amount: string | null;
}

export type InvoiceValues = Record<InvoiceField, string | null>;

export interface Invoice extends InvoiceValues {
  id: string;
  sequence: number;
  pageStart: number | null;
  pageEnd: number | null;
  sheetName: string | null;
  method: string;
  model: string | null;
  lineItems: LineItem[];
  fieldStatus: Partial<Record<InvoiceField, FieldState>>;
  warnings: string[];
  issues: ValidationIssue[];
  needsReview: boolean;
  approvedAt: string | null;
  approvalNote: string | null;
}

export interface InvoiceCorrection {
  field: string;
  previousValue: unknown;
  newValue: unknown;
  note: string | null;
  createdAt: string;
}

export interface InvoiceDetails extends Invoice {
  documentId: string;
  documentStatus: DocumentStatus;
  corrections: InvoiceCorrection[];
}

export interface UploadResult {
  accepted: { id: string; originalName: string; kind: DocumentKind; status: 'QUEUED' }[];
  rejected: { originalName: string; code: string; message: string }[];
}

export type SearchMode = 'hybrid' | 'keyword' | 'semantic';

export interface SearchResult {
  documentId: string;
  originalName: string;
  documentStatus: DocumentStatus;
  invoice: {
    id: string;
    sequence: number;
    invoiceNumber: string | null;
    supplierName: string | null;
    customerName: string | null;
    invoiceDate: string | null;
    dueDate: string | null;
    totalAmount: string | null;
    currency: string | null;
    needsReview: boolean;
  } | null;
  score: number | null;
  matchedBy: ('keyword' | 'semantic')[];
  match: {
    kind: 'PAGE' | 'INVOICE';
    pageNumber: number | null;
    snippet: string;
    highlights: { start: number; end: number }[];
  } | null;
}

export interface SearchResponse {
  query: string | null;
  mode: SearchMode;
  total: number;
  capped: boolean;
  offset: number;
  limit: number;
  warnings: string[];
  results: SearchResult[];
}
