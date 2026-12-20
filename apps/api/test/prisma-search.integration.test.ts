/**
 * Runs the search SQL against the development database (docker compose). Skipped when no
 * database is reachable. Every query is scoped to this test's document, or to words only
 * it contains, so other local data cannot interfere.
 */
import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { createPrismaClient, type PrismaClient } from '@repo/db';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { REPO_ROOT } from '../src/config/paths.js';
import { createPrismaSearchRepository } from '../src/infra/prisma-search-repository.js';
import type { HitRef } from '../src/search/types.js';

const envFile = `${REPO_ROOT}.env`;
if (!process.env.DATABASE_URL && existsSync(envFile)) process.loadEnvFile(envFile);

let prisma: PrismaClient | null = null;
if (process.env.DATABASE_URL) {
  const client = createPrismaClient(process.env.DATABASE_URL);
  try {
    await client.$queryRaw`SELECT 1 FROM document_chunks LIMIT 1`;
    prisma = client;
  } catch {
    await client.$disconnect();
  }
}

function unit(dimension: number): number[] {
  return Array.from({ length: 384 }, (_, i) => (i === dimension ? 1 : 0));
}

describe.skipIf(prisma === null)('Prisma search repository', () => {
  const db = prisma as PrismaClient;
  const search = createPrismaSearchRepository(db);
  const documentId = randomUUID();
  // A made-up word, so keyword queries only ever match this test's rows.
  const marker = `zq${randomUUID().slice(0, 8)}`;
  const ids = { first: '', second: '', third: '' };

  async function chunk(
    kind: 'PAGE' | 'INVOICE',
    index: number,
    text: string,
    vector: number[] | null,
    page: number | null,
    invoiceId: string | null = null,
  ): Promise<string> {
    const id = randomUUID();
    const embedding = vector ? `[${vector.join(',')}]` : null;
    await db.$executeRaw`
      INSERT INTO document_chunks
        (id, document_id, invoice_id, kind, page_number, chunk_index, text, search, embedding)
      VALUES (${id}::uuid, ${documentId}::uuid, ${invoiceId}::uuid, ${kind}::"ChunkKind", ${page},
              ${index}, ${text}, to_tsvector('english', ${text}) || to_tsvector('simple', ${text}),
              ${embedding}::vector)`;
    return id;
  }

  beforeAll(async () => {
    await db.document.create({
      data: {
        id: documentId,
        originalName: 'search-test.pdf',
        mimeType: 'application/pdf',
        kind: 'PDF',
        sizeBytes: 1,
        sha256: randomUUID(),
        storageKey: `documents/${documentId}.pdf`,
        status: 'NEEDS_REVIEW',
      },
    });
    const invoice = (sequence: number, pages: [number, number], extra: object) =>
      db.invoice.create({
        data: {
          documentId,
          sequence,
          method: 'LLM',
          pageStart: pages[0],
          pageEnd: pages[1],
          fieldStatus: {},
          ...extra,
        },
      });
    ids.first = (
      await invoice(1, [1, 1], {
        invoiceNumber: 'INV-100%',
        supplierName: 'Müller Bürobedarf GmbH',
        invoiceDate: new Date('2024-03-15T00:00:00Z'),
        totalAmount: '201.1100',
        currency: 'EUR',
        needsReview: true,
      })
    ).id;
    ids.second = (
      await invoice(2, [2, 3], {
        invoiceNumber: 'GX-7',
        supplierName: 'Globex Consulting',
        invoiceDate: new Date('2024-05-01T00:00:00Z'),
        totalAmount: '5000',
        currency: 'USD',
        needsReview: false,
      })
    ).id;
    ids.third = (await invoice(3, [3, 3], { invoiceNumber: 'GX-8', needsReview: false })).id;

    await chunk('PAGE', 0, `${marker} Kopierpapier and toner for the office`, unit(0), 1);
    await chunk('PAGE', 1, `${marker} consulting hours; invoices are due in 30 days`, unit(1), 2);
    await chunk('PAGE', 2, `${marker} terms and conditions`, unit(2), 3);
    await chunk('PAGE', 3, `${marker} unembedded passage`, null, 1);
    await chunk(
      'INVOICE',
      0,
      `Invoice INV-100% from Müller Bürobedarf GmbH`,
      unit(0),
      null,
      ids.first,
    );
  });

  afterAll(async () => {
    await db.document.deleteMany({ where: { id: documentId } });
    await db.$disconnect();
  });

  it('finds passages by keyword and attributes each to its invoice when unambiguous', async () => {
    const found = await search.keywordCandidates(marker, {}, 50);

    const byInvoice = found.map((c) => c.invoiceId).sort();
    // Page 3 is shared by two invoices, so it stands for the document alone.
    expect(byInvoice).toEqual([ids.first, ids.first, ids.second, null].sort());
    expect(found.every((c) => c.documentId === documentId && c.score > 0)).toBe(true);
  });

  it('stems English words and keeps exact non-English ones', async () => {
    const stemmed = await search.keywordCandidates('invoice', { documentId }, 50);
    expect(stemmed.map((c) => c.invoiceId)).toContain(ids.second); // "invoices" on page 2

    const german = await search.keywordCandidates('Kopierpapier', { documentId }, 50);
    expect(german).toHaveLength(1);
    expect(german[0]?.invoiceId).toBe(ids.first);
  });

  it('supports websearch syntax: phrases and exclusions', async () => {
    const phrase = await search.keywordCandidates(`"${marker} terms"`, {}, 50);
    expect(phrase).toHaveLength(1);
    const excluded = await search.keywordCandidates(`${marker} -consulting`, {}, 50);
    expect(excluded).toHaveLength(3);
  });

  it('applies invoice and document filters', async () => {
    const run = async (filters: Parameters<typeof search.keywordCandidates>[1]) => [
      ...new Set((await search.keywordCandidates(marker, filters, 50)).map((c) => c.invoiceId)),
    ];

    expect(await run({ supplier: 'müller' })).toEqual([ids.first]);
    expect(await run({ invoiceNumber: '100%' })).toEqual([ids.first]);
    // % and _ are literal characters, not wildcards.
    expect(await run({ invoiceNumber: '%' })).toEqual([ids.first]);
    expect(await run({ invoiceNumber: 'GX_7' })).toEqual([]);
    expect(await run({ currency: 'USD' })).toEqual([ids.second]);
    expect(await run({ dateFrom: '2024-04-01', dateTo: '2024-12-31' })).toEqual([ids.second]);
    expect(await run({ minTotal: '201.11', maxTotal: '201.11' })).toEqual([ids.first]);
    expect(await run({ needsReview: false })).toEqual([ids.second]);
    expect(await run({ status: 'COMPLETED' })).toEqual([]);
  });

  it('finds passages by meaning, above the similarity floor only', async () => {
    const found = await search.semanticCandidates(unit(0), { documentId }, 50, 0.3);

    expect(found.map((c) => c.invoiceId)).toEqual([ids.first, ids.first]);
    expect(found.every((c) => Math.abs(c.score - 1) < 1e-6)).toBe(true);
    const filtered = await search.semanticCandidates(
      unit(0),
      { documentId, currency: 'USD' },
      50,
      0.3,
    );
    expect(filtered).toEqual([]);
  });

  it('lists invoices by filters alone, newest invoice date first', async () => {
    const page = await search.filterInvoices({ documentId }, 0, 2);
    expect(page.total).toBe(3);
    expect(page.refs.map((r) => r.invoiceId)).toEqual([ids.second, ids.first]);
    const next = await search.filterInvoices({ documentId }, 2, 2);
    expect(next.refs.map((r) => r.invoiceId)).toEqual([ids.third]); // no date: last
  });

  it('loads results in order with highlighted snippets', async () => {
    const [german] = await search.keywordCandidates('Kopierpapier', { documentId }, 1);
    const [meaning] = await search.semanticCandidates(unit(2), { documentId }, 1, 0.3);
    const refs: HitRef[] = [
      { ...german!, matchedBy: ['keyword'] },
      { ...meaning!, matchedBy: ['semantic'] },
      { documentId, invoiceId: randomUUID(), chunkId: null, score: null, matchedBy: [] },
    ];

    const [first, second, ...rest] = await search.hydrate(refs, 'Kopierpapier');

    expect(rest).toEqual([]); // an invoice that no longer exists is left out
    expect(first?.invoice).toMatchObject({
      id: ids.first,
      supplierName: 'Müller Bürobedarf GmbH',
      invoiceDate: '2024-03-15',
      totalAmount: '201.11',
      needsReview: true,
    });
    expect(first?.documentStatus).toBe('NEEDS_REVIEW');
    const match = first?.match;
    expect(match?.kind).toBe('PAGE');
    expect(match?.pageNumber).toBe(1);
    const [highlight] = match?.highlights ?? [];
    expect(match?.snippet.slice(highlight!.start, highlight!.end)).toBe('Kopierpapier');
    expect(second?.invoice).toBeNull();
    expect(second?.match).toMatchObject({ pageNumber: 3, highlights: [] });
    expect(second?.match?.snippet).toBe(`${marker} terms and conditions`);
  });
});
