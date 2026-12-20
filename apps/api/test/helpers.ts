import { mkdtemp, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { pino } from 'pino';
import { createApp } from '../src/app.js';
import { createLocalStorage, type FileStorage } from '../src/documents/storage.js';
import type {
  DocumentDetails,
  DocumentPageRecord,
  InvoiceFilter,
  InvoiceRecord,
  DocumentQueue,
  DocumentRepository,
  NewDocument,
} from '../src/documents/types.js';
import type { HealthCheck } from '../src/routes/health.js';

export const TEST_API_KEY = 'test-api-key-0123456789';

export class InMemoryDocuments implements DocumentRepository, DocumentQueue {
  readonly created: NewDocument[] = [];
  readonly enqueued: string[] = [];
  readonly pages = new Map<string, DocumentPageRecord[]>();
  readonly invoices = new Map<string, InvoiceRecord[]>();
  failEnqueue = false;

  async create(document: NewDocument): Promise<void> {
    this.created.push(document);
  }

  async delete(id: string): Promise<void> {
    const index = this.created.findIndex((d) => d.id === id);
    if (index >= 0) this.created.splice(index, 1);
  }

  async findById(id: string): Promise<DocumentDetails | null> {
    const doc = this.created.find((d) => d.id === id);
    if (!doc) return null;
    const { storageKey: _key, ...rest } = doc;
    return {
      ...rest,
      status: 'QUEUED',
      pageCount: null,
      processedPages: 0,
      errorCode: null,
      errorMessage: null,
      createdAt: new Date(0),
      processingStartedAt: null,
      processingCompletedAt: null,
      invoiceCount: this.invoices.get(id)?.length ?? 0,
      reviewCount: this.invoices.get(id)?.filter((i) => i.needsReview).length ?? 0,
      extractionWarnings: [],
      issues: [],
      events: [],
    };
  }

  async listPages(id: string, offset: number, limit: number) {
    const all = this.pages.get(id) ?? [];
    return { total: all.length, items: all.slice(offset, offset + limit) };
  }

  async listInvoices(id: string, offset: number, limit: number, filter: InvoiceFilter = {}) {
    const all = (this.invoices.get(id) ?? []).filter(
      (i) => filter.needsReview === undefined || i.needsReview === filter.needsReview,
    );
    return { total: all.length, items: all.slice(offset, offset + limit) };
  }

  async enqueue(documentId: string): Promise<void> {
    if (this.failEnqueue) throw new Error('Redis unavailable');
    this.enqueued.push(documentId);
  }
}

export interface TestContext {
  app: ReturnType<typeof createApp>;
  documents: InMemoryDocuments;
  storage: FileStorage;
  storageDir: string;
  cleanup: () => Promise<void>;
}

export async function createTestContext(
  options: { healthChecks?: HealthCheck[]; maxUploadBytes?: number; maxFiles?: number } = {},
): Promise<TestContext> {
  const storageDir = await mkdtemp(path.join(os.tmpdir(), 'doc-intel-test-'));
  const storage = await createLocalStorage(storageDir);
  const documents = new InMemoryDocuments();
  const app = createApp({
    apiKey: TEST_API_KEY,
    corsOrigin: 'http://localhost:3000',
    healthChecks: options.healthChecks ?? [],
    documents: {
      repository: documents,
      queue: documents,
      storage,
      maxUploadBytes: options.maxUploadBytes ?? 5 * 1024 * 1024,
      maxFilesPerUpload: options.maxFiles ?? 5,
    },
    logger: pino({ level: 'silent' }),
  });
  return {
    app,
    documents,
    storage,
    storageDir,
    cleanup: () => rm(storageDir, { recursive: true, force: true }),
  };
}
