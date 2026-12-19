import { randomUUID } from 'node:crypto';
import { DOCUMENT_ERROR_CODES, type DocumentErrorCode, type DocumentKind } from '@repo/shared';
import { detectFile } from './file-detection.js';
import { sanitizeOriginalName } from './filenames.js';
import { documentStorageKey, sha256OfFile, type FileStorage } from './storage.js';
import type { DocumentQueue, DocumentRepository } from './types.js';

export interface UploadedFile {
  path: string;
  originalname: string;
  size: number;
}

export interface AcceptedDocument {
  id: string;
  originalName: string;
  kind: DocumentKind;
  status: 'QUEUED';
}

export interface RejectedFile {
  originalName: string;
  code: DocumentErrorCode;
  message: string;
}

export interface IngestResult {
  accepted: AcceptedDocument[];
  rejected: RejectedFile[];
}

export interface IngestDeps {
  storage: FileStorage;
  repository: DocumentRepository;
  queue: DocumentQueue;
  newId?: () => string;
  onError?: (error: unknown, originalName: string) => void;
}

const SUPPORTED_FORMATS = 'PDF, JPG, PNG, TIFF, XLSX, XLS or CSV';

export async function ingestUploads(
  files: readonly UploadedFile[],
  { storage, repository, queue, newId = randomUUID, onError }: IngestDeps,
): Promise<IngestResult> {
  const result: IngestResult = { accepted: [], rejected: [] };

  for (const file of files) {
    const originalName = sanitizeOriginalName(file.originalname);

    if (file.size === 0) {
      await storage.discard(file.path);
      result.rejected.push({
        originalName,
        code: DOCUMENT_ERROR_CODES.emptyDocument,
        message: 'The file is empty.',
      });
      continue;
    }

    const detected = await detectFile(file.path, originalName);
    if (!detected) {
      await storage.discard(file.path);
      result.rejected.push({
        originalName,
        code: DOCUMENT_ERROR_CODES.unsupportedType,
        message: `Unsupported or unrecognised file content. Upload ${SUPPORTED_FORMATS}.`,
      });
      continue;
    }

    const id = newId();
    const storageKey = documentStorageKey(id, detected.extension);
    let stored = false;
    let created = false;
    try {
      const sha256 = await sha256OfFile(file.path);
      await storage.save(file.path, storageKey);
      stored = true;
      await repository.create({
        id,
        originalName,
        mimeType: detected.mimeType,
        kind: detected.kind,
        sizeBytes: file.size,
        sha256,
        storageKey,
      });
      created = true;
      await queue.enqueue(id);
      result.accepted.push({ id, originalName, kind: detected.kind, status: 'QUEUED' });
    } catch (error) {
      // Roll back so no document is left QUEUED without a job, or a file without a record.
      onError?.(error, originalName);
      if (created) await repository.delete(id).catch(() => undefined);
      if (stored) await storage.remove(storageKey).catch(() => undefined);
      result.rejected.push({
        originalName,
        code: DOCUMENT_ERROR_CODES.internalError,
        message: 'The file could not be queued for processing. Please try again.',
      });
    }
  }

  return result;
}
