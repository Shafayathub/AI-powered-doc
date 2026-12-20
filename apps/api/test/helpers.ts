import { mkdtemp, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { pino } from 'pino';
import { createApp } from '../src/app.js';
import { createLocalStorage, type FileStorage } from '../src/documents/storage.js';
import type { DocumentStatus } from '@repo/shared';
import type {
  ApprovalOutcome,
  CorrectionOutcome,
  DocumentDetails,
  DocumentFilter,
  DocumentJobKind,
  DocumentPageRecord,
  DocumentQueue,
  DocumentRepository,
  DocumentSummary,
  InvoiceCorrectionRecord,
  InvoiceDetails,
  InvoiceFilter,
  InvoiceRecord,
  NewDocument,
  ReprocessOutcome,
  ReprocessRollback,
  ReviewRepository,
} from '../src/documents/types.js';
import { REVIEWABLE_STATUSES } from '../src/documents/types.js';
import type { CorrectionPlan } from '../src/documents/corrections.js';
import type { HealthCheck } from '../src/routes/health.js';
import { createSearchService } from '../src/search/service.js';
import { FakeQueryEmbedder, FakeSearchRepository } from './search-fakes.js';

export const TEST_API_KEY = 'test-api-key-0123456789';

/** Documents, invoices, review actions and the queue, all in memory. */
export class InMemoryDocuments implements DocumentRepository, ReviewRepository, DocumentQueue {
  readonly created: NewDocument[] = [];
  readonly enqueued: string[] = [];
  readonly jobs: { documentId: string; kind: DocumentJobKind }[] = [];
  readonly pages = new Map<string, DocumentPageRecord[]>();
  readonly invoices = new Map<string, InvoiceRecord[]>();
  readonly statuses = new Map<string, DocumentStatus>();
  readonly corrections = new Map<string, InvoiceCorrectionRecord[]>();
  readonly approvedDocuments = new Set<string>();
  failEnqueue = false;

  async create(document: NewDocument): Promise<void> {
    this.created.push(document);
  }

  async delete(id: string): Promise<void> {
    const index = this.created.findIndex((d) => d.id === id);
    if (index >= 0) this.created.splice(index, 1);
  }

  status(id: string): DocumentStatus {
    return this.statuses.get(id) ?? 'QUEUED';
  }

  async findById(id: string): Promise<DocumentDetails | null> {
    const doc = this.created.find((d) => d.id === id);
    if (!doc) return null;
    const { storageKey: _key, ...rest } = doc;
    return {
      ...rest,
      status: this.status(id),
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
      approvedAt: this.approvedDocuments.has(id) ? new Date(0) : null,
      approvalNote: null,
      events: [],
    };
  }

  async list(filter: DocumentFilter, offset: number, limit: number) {
    const all: DocumentSummary[] = [...this.created]
      .reverse()
      .filter((d) => filter.status === undefined || this.status(d.id) === filter.status)
      .map((d) => ({
        id: d.id,
        originalName: d.originalName,
        kind: d.kind,
        sizeBytes: d.sizeBytes,
        status: this.status(d.id),
        pageCount: null,
        processedPages: 0,
        errorCode: null,
        createdAt: new Date(0),
        processingCompletedAt: null,
        invoiceCount: this.invoices.get(d.id)?.length ?? 0,
        reviewCount: this.invoices.get(d.id)?.filter((i) => i.needsReview).length ?? 0,
      }));
    return { total: all.length, items: all.slice(offset, offset + limit) };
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

  async enqueue(documentId: string, kind: DocumentJobKind = 'process'): Promise<void> {
    if (this.failEnqueue) throw new Error('Redis unavailable');
    this.enqueued.push(documentId);
    this.jobs.push({ documentId, kind });
  }

  private locate(invoiceId: string): { documentId: string; index: number } | null {
    for (const [documentId, list] of this.invoices) {
      const index = list.findIndex((i) => i.id === invoiceId);
      if (index >= 0) return { documentId, index };
    }
    return null;
  }

  private details(invoiceId: string): InvoiceDetails | null {
    const found = this.locate(invoiceId);
    if (!found) return null;
    const invoice = this.invoices.get(found.documentId)![found.index]!;
    return {
      ...invoice,
      documentId: found.documentId,
      documentStatus: this.status(found.documentId),
      corrections: [...(this.corrections.get(invoiceId) ?? [])].reverse(),
    };
  }

  private refresh(documentId: string): void {
    if (!REVIEWABLE_STATUSES.includes(this.status(documentId))) return;
    const pending = (this.invoices.get(documentId) ?? []).some((i) => i.needsReview);
    this.statuses.set(documentId, pending ? 'NEEDS_REVIEW' : 'COMPLETED');
  }

  async findInvoice(id: string) {
    return this.details(id);
  }

  async correctInvoice(
    id: string,
    makePlan: (current: InvoiceRecord) => CorrectionPlan,
    note: string | undefined,
  ): Promise<CorrectionOutcome> {
    const found = this.locate(id);
    if (!found) return { kind: 'not_found' };
    const status = this.status(found.documentId);
    if (!REVIEWABLE_STATUSES.includes(status)) return { kind: 'busy', status };
    const list = this.invoices.get(found.documentId)!;
    const current = list[found.index]!;
    const plan = makePlan(current);
    if (plan.changes.length === 0) return { kind: 'unchanged', invoice: this.details(id)! };
    const fieldStatus = { ...current.fieldStatus };
    for (const field of Object.keys(plan.values) as (keyof typeof plan.values)[]) {
      fieldStatus[field] = { status: 'corrected', source: 'manual' };
    }
    list[found.index] = {
      ...current,
      ...plan.values,
      lineItems: plan.lineItems ?? current.lineItems,
      fieldStatus,
      needsReview: true,
      approvedAt: null,
      approvalNote: null,
    };
    const history = this.corrections.get(id) ?? [];
    for (const change of plan.changes) {
      history.push({
        field: change.field,
        previousValue: change.previous ?? null,
        newValue: change.next ?? null,
        note: note ?? null,
        createdAt: new Date(),
      });
    }
    this.corrections.set(id, history);
    this.refresh(found.documentId);
    return {
      kind: 'corrected',
      invoice: this.details(id)!,
      changed: plan.changes.map((c) => c.field),
    };
  }

  async approveInvoice(
    id: string,
    note: string | undefined,
  ): Promise<ApprovalOutcome<InvoiceDetails>> {
    const found = this.locate(id);
    if (!found) return { kind: 'not_found' };
    const status = this.status(found.documentId);
    if (!REVIEWABLE_STATUSES.includes(status)) return { kind: 'busy', status };
    const list = this.invoices.get(found.documentId)!;
    list[found.index] = {
      ...list[found.index]!,
      needsReview: false,
      approvedAt: new Date(),
      approvalNote: note ?? null,
    };
    this.refresh(found.documentId);
    return { kind: 'approved', result: this.details(id)! };
  }

  async approveDocument(
    id: string,
    _note: string | undefined,
  ): Promise<ApprovalOutcome<DocumentDetails>> {
    if (!this.created.some((d) => d.id === id)) return { kind: 'not_found' };
    const status = this.status(id);
    if (!REVIEWABLE_STATUSES.includes(status)) return { kind: 'busy', status };
    this.approvedDocuments.add(id);
    this.refresh(id);
    return { kind: 'approved', result: (await this.findById(id))! };
  }

  async requestReprocess(id: string, discardReviewWork: boolean): Promise<ReprocessOutcome> {
    if (!this.created.some((d) => d.id === id)) return { kind: 'not_found' };
    const status = this.status(id);
    if (status === 'QUEUED' || status === 'PROCESSING') return { kind: 'busy', status };
    const count = (this.invoices.get(id) ?? []).reduce(
      (sum, invoice) => sum + (this.corrections.get(invoice.id)?.length ?? 0),
      0,
    );
    const approvals = (this.invoices.get(id) ?? []).filter((i) => i.approvedAt !== null).length;
    if ((count > 0 || approvals > 0) && !discardReviewWork) {
      return { kind: 'has_review_work', corrections: count, approvals };
    }
    this.statuses.set(id, 'QUEUED');
    return { kind: 'queued', previous: { status, errorCode: null, errorMessage: null } };
  }

  async cancelReprocess(id: string, previous: ReprocessRollback): Promise<void> {
    if (this.status(id) === 'QUEUED') this.statuses.set(id, previous.status);
  }
}

export interface TestContext {
  app: ReturnType<typeof createApp>;
  documents: InMemoryDocuments;
  storage: FileStorage;
  storageDir: string;
  searchRepository: FakeSearchRepository;
  embedder: FakeQueryEmbedder;
  /** Errors the search service reported about the embedding service. */
  embeddingErrors: unknown[];
  cleanup: () => Promise<void>;
}

export async function createTestContext(
  options: { healthChecks?: HealthCheck[]; maxUploadBytes?: number; maxFiles?: number } = {},
): Promise<TestContext> {
  const storageDir = await mkdtemp(path.join(os.tmpdir(), 'doc-intel-test-'));
  const storage = await createLocalStorage(storageDir);
  const documents = new InMemoryDocuments();
  const searchRepository = new FakeSearchRepository();
  const embedder = new FakeQueryEmbedder();
  const embeddingErrors: unknown[] = [];
  const app = createApp({
    apiKey: TEST_API_KEY,
    corsOrigin: 'http://localhost:3000',
    healthChecks: options.healthChecks ?? [],
    documents: {
      repository: documents,
      review: documents,
      queue: documents,
      storage,
      maxUploadBytes: options.maxUploadBytes ?? 5 * 1024 * 1024,
      maxFilesPerUpload: options.maxFiles ?? 5,
    },
    search: createSearchService(searchRepository, embedder, (error) => embeddingErrors.push(error)),
    logger: pino({ level: 'silent' }),
  });
  return {
    app,
    documents,
    storage,
    storageDir,
    searchRepository,
    embedder,
    embeddingErrors,
    cleanup: () => rm(storageDir, { recursive: true, force: true }),
  };
}
