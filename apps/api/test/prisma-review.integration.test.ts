/**
 * Runs the Prisma review repository against the development database (docker compose).
 * Skipped when no database is reachable, so unit runs stay self-contained.
 */
import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { createPrismaClient, type PrismaClient } from '@repo/db';
import { afterAll, describe, expect, it } from 'vitest';
import { REPO_ROOT } from '../src/config/paths.js';
import { planCorrection } from '../src/documents/corrections.js';
import { createPrismaDocumentRepository } from '../src/infra/prisma-document-repository.js';
import { createPrismaReviewRepository } from '../src/infra/prisma-review-repository.js';

const envFile = `${REPO_ROOT}.env`;
if (!process.env.DATABASE_URL && existsSync(envFile)) process.loadEnvFile(envFile);

let prisma: PrismaClient | null = null;
if (process.env.DATABASE_URL) {
  const client = createPrismaClient(process.env.DATABASE_URL);
  try {
    await client.$queryRaw`SELECT 1`;
    prisma = client;
  } catch {
    await client.$disconnect();
  }
}

describe.skipIf(prisma === null)('Prisma review repository', () => {
  const db = prisma as PrismaClient;
  const documents = createPrismaDocumentRepository(db);
  const review = createPrismaReviewRepository(db, documents);
  const created: string[] = [];

  async function documentWithInvoice(status: 'NEEDS_REVIEW' | 'FAILED' | 'PROCESSING') {
    const id = randomUUID();
    created.push(id);
    await db.document.create({
      data: {
        id,
        originalName: 'review-test.pdf',
        mimeType: 'application/pdf',
        kind: 'PDF',
        sizeBytes: 1,
        sha256: randomUUID(),
        storageKey: `documents/${id}.pdf`,
        status,
        issues: [
          { code: 'pages_skipped', severity: 'warning', field: null, message: 'x', details: {} },
        ],
      },
    });
    const invoice = await db.invoice.create({
      data: {
        documentId: id,
        sequence: 1,
        method: 'LLM',
        invoiceNumber: 'INV-1',
        invoiceDate: new Date('2024-03-15T00:00:00Z'),
        totalAmount: '1250',
        currency: 'EUR',
        fieldStatus: { totalAmount: { status: 'extracted', source: 'llm' } },
        needsReview: true,
      },
    });
    return { documentId: id, invoiceId: invoice.id };
  }

  afterAll(async () => {
    await db.document.deleteMany({ where: { id: { in: created } } });
    await db.$disconnect();
  });

  it('corrects an invoice, records history and keeps it flagged until re-validated', async () => {
    const { documentId, invoiceId } = await documentWithInvoice('NEEDS_REVIEW');
    const outcome = await review.correctInvoice(
      invoiceId,
      (current) =>
        planCorrection(current, { values: { totalAmount: '1200.5', invoiceDate: '2024-03-16' } }),
      'from the scan',
    );
    expect(outcome.kind).toBe('corrected');
    if (outcome.kind !== 'corrected') return;
    expect(outcome.changed).toEqual(['invoiceDate', 'totalAmount']);
    expect(outcome.invoice).toMatchObject({
      totalAmount: '1200.5',
      invoiceDate: '2024-03-16',
      needsReview: true,
      fieldStatus: {
        totalAmount: { status: 'corrected', source: 'manual' },
        invoiceDate: { status: 'corrected', source: 'manual' },
      },
    });
    const history = outcome.invoice.corrections.map((c) => [c.field, c.previousValue, c.newValue]);
    expect(history).toEqual(
      expect.arrayContaining([
        ['totalAmount', '1250', '1200.5'],
        ['invoiceDate', '2024-03-15', '2024-03-16'],
      ]),
    );
    const document = await documents.findById(documentId);
    expect(document?.status).toBe('NEEDS_REVIEW');
  });

  it('approving the only flagged invoice completes the document', async () => {
    const { documentId, invoiceId } = await documentWithInvoice('NEEDS_REVIEW');
    const outcome = await review.approveInvoice(invoiceId, 'duplicate on purpose');
    expect(outcome.kind).toBe('approved');
    expect((await documents.findById(documentId))?.status).toBe('COMPLETED');
  });

  it('refuses changes while a document is processing', async () => {
    const { invoiceId } = await documentWithInvoice('PROCESSING');
    const outcome = await review.correctInvoice(
      invoiceId,
      (current) => planCorrection(current, { values: { totalAmount: '1' } }),
      undefined,
    );
    expect(outcome).toEqual({ kind: 'busy', status: 'PROCESSING' });
  });

  it('reprocessing needs consent to discard corrections, and can be rolled back', async () => {
    const { documentId, invoiceId } = await documentWithInvoice('NEEDS_REVIEW');
    await review.correctInvoice(
      invoiceId,
      (current) => planCorrection(current, { values: { poNumber: 'PO-1' } }),
      undefined,
    );
    expect(await review.requestReprocess(documentId, false)).toEqual({
      kind: 'has_review_work',
      corrections: 1,
      approvals: 0,
    });
    const queued = await review.requestReprocess(documentId, true);
    expect(queued).toMatchObject({ kind: 'queued', previous: { status: 'NEEDS_REVIEW' } });
    expect((await documents.findById(documentId))?.status).toBe('QUEUED');
    const trace = (await documents.findById(documentId))?.events.at(-1);
    expect(trace).toMatchObject({ stage: 'reprocess_requested' });
    expect(trace?.message).toContain('#1 poNumber: null -> "PO-1"');
    expect(await review.requestReprocess(documentId, true)).toEqual({
      kind: 'busy',
      status: 'QUEUED',
    });

    if (queued.kind === 'queued') await review.cancelReprocess(documentId, queued.previous);
    expect((await documents.findById(documentId))?.status).toBe('NEEDS_REVIEW');
  });

  it('lists documents by status with review counts', async () => {
    const { documentId } = await documentWithInvoice('NEEDS_REVIEW');
    const page = await documents.list({ status: 'NEEDS_REVIEW' }, 0, 100);
    expect(page.items.find((d) => d.id === documentId)).toMatchObject({
      invoiceCount: 1,
      reviewCount: 1,
    });
  });
});
