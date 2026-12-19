export const DOCUMENT_KINDS = ['PDF', 'IMAGE', 'SPREADSHEET', 'CSV'] as const;
export type DocumentKind = (typeof DOCUMENT_KINDS)[number];

export const DOCUMENT_STATUSES = [
  'QUEUED',
  'PROCESSING',
  'COMPLETED',
  'NEEDS_REVIEW',
  'FAILED',
] as const;
export type DocumentStatus = (typeof DOCUMENT_STATUSES)[number];

/** Reasons a document cannot be processed. Mirrored in apps/worker/src/worker/errors.py. */
export const DOCUMENT_ERROR_CODES = {
  unsupportedType: 'UNSUPPORTED_TYPE',
  corruptedFile: 'CORRUPTED_FILE',
  encryptedFile: 'ENCRYPTED_FILE',
  emptyDocument: 'EMPTY_DOCUMENT',
  fileMissing: 'FILE_MISSING',
  fileTooLarge: 'FILE_TOO_LARGE',
  internalError: 'INTERNAL_ERROR',
} as const;
export type DocumentErrorCode = (typeof DOCUMENT_ERROR_CODES)[keyof typeof DOCUMENT_ERROR_CODES];
