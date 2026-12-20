import request from 'supertest';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { PDF_BYTES, invoiceRecord } from './fixtures.js';
import { createTestContext, TEST_API_KEY, type TestContext } from './helpers.js';

let ctx: TestContext;
let documentId: string;

const api = () => ({
  get: (url: string) => request(ctx.app).get(`/api/v1${url}`).set('x-api-key', TEST_API_KEY),
  post: (url: string) => request(ctx.app).post(`/api/v1${url}`).set('x-api-key', TEST_API_KEY),
  patch: (url: string) => request(ctx.app).patch(`/api/v1${url}`).set('x-api-key', TEST_API_KEY),
});

beforeEach(async () => {
  ctx = await createTestContext();
  const created = await api().post('/documents').attach('files', PDF_BYTES, 'batch.pdf');
  documentId = created.body.accepted[0].id;
  ctx.documents.jobs.length = 0;
  ctx.documents.statuses.set(documentId, 'NEEDS_REVIEW');
  ctx.documents.invoices.set(documentId, [
    invoiceRecord(1),
    invoiceRecord(2, { needsReview: true, totalAmount: '1250' }),
  ]);
});

afterEach(async () => {
  await ctx.cleanup();
});

const INVOICE_2 = '00000000-0000-4000-8000-000000000002';

describe('GET /api/v1/documents', () => {
  it('lists documents newest first, filtered by status', async () => {
    await api().post('/documents').attach('files', PDF_BYTES, 'second.pdf');
    const all = await api().get('/documents');
    expect(all.status).toBe(200);
    expect(all.body.items.map((d: { originalName: string }) => d.originalName)).toEqual([
      'second.pdf',
      'batch.pdf',
    ]);
    const flagged = await api().get('/documents?status=NEEDS_REVIEW');
    expect(flagged.body).toMatchObject({ total: 1, items: [{ id: documentId, reviewCount: 1 }] });
    expect((await api().get('/documents?status=DONE')).status).toBe(400);
  });
});

describe('GET /api/v1/invoices/:id', () => {
  it('returns the invoice with its document and history', async () => {
    const res = await api().get(`/invoices/${INVOICE_2}`);
    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ documentId, documentStatus: 'NEEDS_REVIEW', corrections: [] });
    expect((await api().get('/invoices/00000000-0000-4000-8000-000000000099')).status).toBe(404);
  });
});

describe('PATCH /api/v1/invoices/:id', () => {
  it('saves the correction, keeps history and queues validation', async () => {
    const res = await api()
      .patch(`/invoices/${INVOICE_2}`)
      .send({ values: { totalAmount: '1200.50', currency: 'eur' }, note: 'Checked the scan' });

    expect(res.status).toBe(202);
    expect(res.body.changed).toEqual(['currency', 'totalAmount']);
    expect(res.body.validationQueued).toBe(true);
    expect(res.body.invoice).toMatchObject({
      totalAmount: '1200.5',
      currency: 'EUR',
      needsReview: true,
      fieldStatus: { totalAmount: { status: 'corrected', source: 'manual' } },
    });
    expect(ctx.documents.jobs).toEqual([{ documentId, kind: 'validate' }]);

    const details = await api().get(`/invoices/${INVOICE_2}`);
    expect(details.body.corrections).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          field: 'totalAmount',
          previousValue: '1250',
          newValue: '1200.5',
          note: 'Checked the scan',
        }),
      ]),
    );
  });

  it('does nothing when the values are unchanged', async () => {
    const res = await api()
      .patch(`/invoices/${INVOICE_2}`)
      .send({ values: { totalAmount: '1250.00' } });
    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ changed: [], validationQueued: false });
    expect(ctx.documents.jobs).toEqual([]);
  });

  it('explains what is wrong with a bad value', async () => {
    const res = await api()
      .patch(`/invoices/${INVOICE_2}`)
      .send({ values: { invoiceDate: '31/12/2024' } });
    expect(res.status).toBe(400);
    expect(res.body.error.message).toBe('Invalid correction: values.invoiceDate: Use YYYY-MM-DD');
  });

  it('refuses while the document is being processed', async () => {
    ctx.documents.statuses.set(documentId, 'PROCESSING');
    const res = await api()
      .patch(`/invoices/${INVOICE_2}`)
      .send({ values: { totalAmount: '1' } });
    expect(res.status).toBe(409);
  });

  it('keeps the correction when validation cannot be queued', async () => {
    ctx.documents.failEnqueue = true;
    const res = await api()
      .patch(`/invoices/${INVOICE_2}`)
      .send({ values: { totalAmount: '1200.5' } });
    expect(res.status).toBe(202);
    expect(res.body).toMatchObject({ validationQueued: false, invoice: { totalAmount: '1200.5' } });
  });
});

describe('approvals', () => {
  it('approving the last flagged invoice completes the document', async () => {
    const res = await api()
      .post(`/invoices/${INVOICE_2}/approve`)
      .send({ note: 'Known duplicate' });
    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ needsReview: false, approvalNote: 'Known duplicate' });
    expect(res.body.approvedAt).toEqual(expect.any(String));
    expect((await api().get(`/documents/${documentId}`)).body.status).toBe('COMPLETED');
  });

  it('a correction withdraws an approval', async () => {
    await api().post(`/invoices/${INVOICE_2}/approve`).send({});
    const res = await api()
      .patch(`/invoices/${INVOICE_2}`)
      .send({ values: { poNumber: 'PO-7' } });
    expect(res.body.invoice).toMatchObject({ approvedAt: null, needsReview: true });
  });

  it('approves a document as a whole', async () => {
    const res = await api().post(`/documents/${documentId}/approve`).send({ note: 'ok' });
    expect(res.status).toBe(200);
    expect(res.body.approvedAt).toEqual(expect.any(String));
  });

  it('rejects unexpected body fields', async () => {
    const res = await api().post(`/invoices/${INVOICE_2}/approve`).send({ approved: true });
    expect(res.status).toBe(400);
  });
});

describe('POST /api/v1/documents/:id/reprocess', () => {
  it('queues the document again', async () => {
    ctx.documents.statuses.set(documentId, 'FAILED');
    const res = await api().post(`/documents/${documentId}/reprocess`).send({});
    expect(res.status).toBe(202);
    expect(res.body).toEqual({ id: documentId, status: 'QUEUED' });
    expect(ctx.documents.jobs).toEqual([{ documentId, kind: 'reprocess' }]);
  });

  it('refuses while the document is queued or processing', async () => {
    ctx.documents.statuses.set(documentId, 'PROCESSING');
    expect((await api().post(`/documents/${documentId}/reprocess`)).status).toBe(409);
  });

  it('will not silently discard corrections', async () => {
    await api()
      .patch(`/invoices/${INVOICE_2}`)
      .send({ values: { totalAmount: '1200.5' } });
    ctx.documents.statuses.set(documentId, 'NEEDS_REVIEW');

    const refused = await api().post(`/documents/${documentId}/reprocess`).send({});
    expect(refused.status).toBe(409);
    expect(refused.body.error.message).toContain('1 manual correction(s) and 0 approval(s)');

    const forced = await api()
      .post(`/documents/${documentId}/reprocess`)
      .send({ discardReviewWork: true });
    expect(forced.status).toBe(202);
  });

  it('will not silently discard approvals either', async () => {
    await api().post(`/invoices/${INVOICE_2}/approve`).send({});
    const refused = await api().post(`/documents/${documentId}/reprocess`).send({});
    expect(refused.status).toBe(409);
    expect(refused.body.error.message).toContain('1 approval(s)');
  });

  it('restores the document when the queue is down', async () => {
    ctx.documents.statuses.set(documentId, 'FAILED');
    ctx.documents.failEnqueue = true;
    const res = await api().post(`/documents/${documentId}/reprocess`).send({});
    expect(res.status).toBe(503);
    expect(res.body.error.message).toMatch(/queue is unavailable/);
    expect(ctx.documents.status(documentId)).toBe('FAILED');
  });

  it('returns 404 for an unknown document', async () => {
    const res = await api().post('/documents/00000000-0000-4000-8000-000000000099/reprocess');
    expect(res.status).toBe(404);
  });
});

describe('POST /api/v1/documents/:id/revalidate', () => {
  it('queues validation for a reviewable document', async () => {
    const res = await api().post(`/documents/${documentId}/revalidate`);
    expect(res.status).toBe(202);
    expect(ctx.documents.jobs).toEqual([{ documentId, kind: 'validate' }]);
  });

  it('refuses for a document that is still processing', async () => {
    ctx.documents.statuses.set(documentId, 'PROCESSING');
    expect((await api().post(`/documents/${documentId}/revalidate`)).status).toBe(409);
  });
});
