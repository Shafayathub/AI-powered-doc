import type { DocumentKind, DocumentStatus } from '@repo/shared';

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

export interface Page<T> {
  total: number;
  items: T[];
}

export interface DocumentRepository {
  create(document: NewDocument): Promise<void>;
  delete(id: string): Promise<void>;
  findById(id: string): Promise<DocumentDetails | null>;
  listPages(id: string, offset: number, limit: number): Promise<Page<DocumentPageRecord>>;
}

export interface DocumentQueue {
  enqueue(documentId: string): Promise<void>;
}
