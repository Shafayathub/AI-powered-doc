import { readdir } from 'node:fs/promises';
import path from 'node:path';
import request from 'supertest';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { createTestContext, TEST_API_KEY, type TestContext } from './helpers.js';
import {
  CSV_BYTES,
  EXE_BYTES,
  JPEG_BYTES,
  OLE_BYTES,
  PDF_BYTES,
  PNG_BYTES,
  TIFF_BYTES,
} from './fixtures.js';

let ctx: TestContext;

beforeEach(async () => {
  ctx = await createTestContext({ maxUploadBytes: 1024, maxFiles: 3 });
});

afterEach(async () => {
  await ctx.cleanup();
});

const upload = () => request(ctx.app).post('/api/v1/documents').set('x-api-key', TEST_API_KEY);

describe('POST /api/v1/documents', () => {
  it.each([
    ['invoice.pdf', PDF_BYTES, 'PDF', 'application/pdf'],
    ['scan.png', PNG_BYTES, 'IMAGE', 'image/png'],
    ['photo.jpg', JPEG_BYTES, 'IMAGE', 'image/jpeg'],
    ['fax.tiff', TIFF_BYTES, 'IMAGE', 'image/tiff'],
    ['legacy.xls', OLE_BYTES, 'SPREADSHEET', 'application/vnd.ms-excel'],
    ['ledger.csv', CSV_BYTES, 'CSV', 'text/csv'],
  ])('accepts %s and queues it for processing', async (name, bytes, kind, mimeType) => {
    const res = await upload().attach('files', bytes, name);

    expect(res.status).toBe(202);
    expect(res.body.rejected).toEqual([]);
    expect(res.body.accepted).toEqual([
      { id: expect.any(String), originalName: name, kind, status: 'QUEUED' },
    ]);
    const [created] = ctx.documents.created;
    expect(created).toMatchObject({ kind, mimeType, sizeBytes: bytes.length });
    expect(created?.sha256).toMatch(/^[a-f0-9]{64}$/);
    expect(ctx.documents.enqueued).toEqual([created?.id]);
  });

  it('stores the file under a server-generated key, not the client filename', async () => {
    const res = await upload().attach('files', PDF_BYTES, '../../etc/passwd.pdf');

    expect(res.status).toBe(202);
    const [created] = ctx.documents.created;
    expect(created?.originalName).toBe('passwd.pdf');
    expect(created?.storageKey).toBe(`documents/${created?.id}.pdf`);
    expect(await readdir(path.join(ctx.storageDir, 'documents'))).toEqual([`${created?.id}.pdf`]);
  });

  it('judges files by content, not by extension', async () => {
    const res = await upload().attach('files', EXE_BYTES, 'invoice.pdf');

    expect(res.status).toBe(422);
    expect(res.body.rejected).toEqual([
      { originalName: 'invoice.pdf', code: 'UNSUPPORTED_TYPE', message: expect.any(String) },
    ]);
    expect(ctx.documents.created).toEqual([]);
  });

  it('rejects a CSV that contains binary data', async () => {
    const res = await upload().attach('files', EXE_BYTES, 'data.csv');
    expect(res.status).toBe(422);
    expect(res.body.rejected[0].code).toBe('UNSUPPORTED_TYPE');
  });

  it('rejects an OLE file that is not named .xls', async () => {
    const res = await upload().attach('files', OLE_BYTES, 'letter.doc');
    expect(res.status).toBe(422);
  });

  it('rejects empty files', async () => {
    const res = await upload().attach('files', Buffer.alloc(0), 'empty.pdf');
    expect(res.status).toBe(422);
    expect(res.body.rejected[0].code).toBe('EMPTY_DOCUMENT');
  });

  it('accepts the valid files of a mixed batch and reports the rest', async () => {
    const res = await upload()
      .attach('files', PDF_BYTES, 'good.pdf')
      .attach('files', EXE_BYTES, 'bad.png');

    expect(res.status).toBe(202);
    expect(res.body.accepted.map((d: { originalName: string }) => d.originalName)).toEqual([
      'good.pdf',
    ]);
    expect(res.body.rejected.map((d: { originalName: string }) => d.originalName)).toEqual([
      'bad.png',
    ]);
  });

  it('rejects files over the size limit with 413', async () => {
    const res = await upload().attach('files', Buffer.alloc(2048, 'a'), 'big.csv');
    expect(res.status).toBe(413);
  });

  it('rejects more files than allowed', async () => {
    let req = upload();
    for (let i = 0; i < 4; i++) req = req.attach('files', CSV_BYTES, `f${i}.csv`);
    const res = await req;
    expect(res.status).toBe(400);
  });

  it('requires at least one file', async () => {
    const res = await upload().field('note', 'x');
    expect(res.status).toBe(400);
  });

  it('leaves no temp files behind', async () => {
    await upload().attach('files', PDF_BYTES, 'a.pdf').attach('files', EXE_BYTES, 'b.pdf');
    expect(await readdir(ctx.storage.tempDir)).toEqual([]);
  });

  it('rolls back a file that cannot be queued and still accepts the others', async () => {
    ctx.documents.failEnqueue = true;

    const res = await upload().attach('files', PDF_BYTES, 'invoice.pdf');

    expect(res.status).toBe(422);
    expect(res.body.rejected).toEqual([
      { originalName: 'invoice.pdf', code: 'INTERNAL_ERROR', message: expect.any(String) },
    ]);
    expect(ctx.documents.created).toEqual([]);
    expect(await readdir(path.join(ctx.storageDir, 'documents'))).toEqual([]);
  });

  it('keeps UTF-8 filenames intact', async () => {
    const res = await upload().attach('files', PDF_BYTES, 'Rechnung-Müller-€.pdf');
    expect(res.body.accepted[0].originalName).toBe('Rechnung-Müller-€.pdf');
  });

  it('requires the API key', async () => {
    const res = await request(ctx.app)
      .post('/api/v1/documents')
      .attach('files', PDF_BYTES, 'a.pdf');
    expect(res.status).toBe(401);
    expect(ctx.documents.created).toEqual([]);
  });
});

describe('GET /api/v1/documents/:id', () => {
  it('returns document status and metadata without the storage path', async () => {
    const created = await upload().attach('files', PDF_BYTES, 'invoice.pdf');
    const id = created.body.accepted[0].id;

    const res = await request(ctx.app)
      .get(`/api/v1/documents/${id}`)
      .set('x-api-key', TEST_API_KEY);

    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ id, originalName: 'invoice.pdf', status: 'QUEUED' });
    expect(res.body).not.toHaveProperty('storageKey');
  });

  it('returns 404 for an unknown document', async () => {
    const res = await request(ctx.app)
      .get('/api/v1/documents/7f2c1a4e-9b3d-4c8a-a1f0-2d6e5b8c9a10')
      .set('x-api-key', TEST_API_KEY);
    expect(res.status).toBe(404);
  });

  it('returns 400 for a malformed id', async () => {
    const res = await request(ctx.app)
      .get('/api/v1/documents/not-a-uuid')
      .set('x-api-key', TEST_API_KEY);
    expect(res.status).toBe(400);
  });
});

describe('GET /api/v1/documents/:id/pages', () => {
  it('paginates extracted pages', async () => {
    const created = await upload().attach('files', PDF_BYTES, 'invoice.pdf');
    const id: string = created.body.accepted[0].id;
    ctx.documents.pages.set(
      id,
      [1, 2, 3].map((n) => ({
        pageNumber: n,
        sheetName: null,
        method: 'TEXT_LAYER' as const,
        text: `page ${n}`,
        tableData: null,
        ocrConfidence: null,
        warnings: [],
      })),
    );

    const res = await request(ctx.app)
      .get(`/api/v1/documents/${id}/pages?offset=1&limit=1`)
      .set('x-api-key', TEST_API_KEY);

    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ total: 3, offset: 1, limit: 1 });
    expect(res.body.items.map((p: { text: string }) => p.text)).toEqual(['page 2']);
  });

  it('rejects a page size above 100', async () => {
    const created = await upload().attach('files', PDF_BYTES, 'invoice.pdf');
    const res = await request(ctx.app)
      .get(`/api/v1/documents/${created.body.accepted[0].id}/pages?limit=500`)
      .set('x-api-key', TEST_API_KEY);
    expect(res.status).toBe(400);
  });
});

describe('GET /api/v1/documents/:id/invoices', () => {
  const invoice = (sequence: number) => ({
    id: `00000000-0000-4000-8000-00000000000${sequence}`,
    sequence,
    pageStart: sequence,
    pageEnd: sequence,
    sheetName: null,
    sourceRows: [],
    method: 'LLM' as const,
    model: 'gemini/gemini-3.5-flash-lite',
    invoiceNumber: `INV-${sequence}`,
    invoiceDate: '2024-03-15',
    dueDate: null,
    supplierName: 'ACME Supplies Ltd',
    supplierAddress: null,
    supplierTaxId: null,
    customerName: null,
    customerAddress: null,
    poNumber: null,
    currency: 'USD',
    subtotal: null,
    taxAmount: null,
    totalAmount: '1200.5',
    lineItems: [],
    fieldStatus: { dueDate: { status: 'missing' as const } },
    warnings: [],
    issues:
      sequence === 2
        ? [
            {
              code: 'total_mismatch' as const,
              severity: 'error' as const,
              field: 'totalAmount',
              message: 'Subtotal 100.00 + tax 20.00 = 120.00, but the total is 125.00.',
              details: { expected: '120.00', actual: '125.00' },
            },
          ]
        : [],
    needsReview: sequence === 2,
    approvedAt: null,
    approvalNote: null,
  });

  it('lists the invoices found in a document, in order', async () => {
    const created = await upload().attach('files', PDF_BYTES, 'invoice.pdf');
    const id: string = created.body.accepted[0].id;
    ctx.documents.invoices.set(id, [invoice(1), invoice(2), invoice(3)]);

    const res = await request(ctx.app)
      .get(`/api/v1/documents/${id}/invoices?offset=1&limit=1`)
      .set('x-api-key', TEST_API_KEY);

    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ total: 3, offset: 1, limit: 1 });
    expect(res.body.items).toEqual([invoice(2)]);
  });

  it('reports the invoice and review counts with the document', async () => {
    const created = await upload().attach('files', PDF_BYTES, 'invoice.pdf');
    const id: string = created.body.accepted[0].id;
    ctx.documents.invoices.set(id, [invoice(1), invoice(2)]);
    const res = await request(ctx.app)
      .get(`/api/v1/documents/${id}`)
      .set('x-api-key', TEST_API_KEY);
    expect(res.body).toMatchObject({ invoiceCount: 2, reviewCount: 1, issues: [] });
  });

  it('filters to the invoices that need review', async () => {
    const created = await upload().attach('files', PDF_BYTES, 'invoice.pdf');
    const id: string = created.body.accepted[0].id;
    ctx.documents.invoices.set(id, [invoice(1), invoice(2), invoice(3)]);
    const flagged = await request(ctx.app)
      .get(`/api/v1/documents/${id}/invoices?needsReview=true`)
      .set('x-api-key', TEST_API_KEY);
    expect(flagged.body).toMatchObject({ total: 1, items: [invoice(2)] });
    const clean = await request(ctx.app)
      .get(`/api/v1/documents/${id}/invoices?needsReview=false`)
      .set('x-api-key', TEST_API_KEY);
    expect(clean.body.total).toBe(2);
    const bad = await request(ctx.app)
      .get(`/api/v1/documents/${id}/invoices?needsReview=yes`)
      .set('x-api-key', TEST_API_KEY);
    expect(bad.status).toBe(400);
  });

  it('returns 404 for an unknown document', async () => {
    const res = await request(ctx.app)
      .get('/api/v1/documents/00000000-0000-4000-8000-000000000000/invoices')
      .set('x-api-key', TEST_API_KEY);
    expect(res.status).toBe(404);
  });
});
