import { Router } from 'express';
import {
  correctionRequestSchema,
  planCorrection,
  type CorrectionRequest,
} from '../documents/corrections.js';
import type { DocumentQueue, ReviewRepository } from '../documents/types.js';
import { HttpError } from '../http-error.js';
import { idParamsSchema, noteBodySchema, parseOrThrow } from './parse.js';

export interface InvoicesRouterOptions {
  review: ReviewRepository;
  queue: DocumentQueue;
}

function busy(status: string): HttpError {
  return new HttpError(
    409,
    `The document is ${status.toLowerCase()}; invoices can be changed once it has finished`,
  );
}

export function createInvoicesRouter({ review, queue }: InvoicesRouterOptions): Router {
  const router = Router();

  router.get('/invoices/:id', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'invoice id');
    const invoice = await review.findInvoice(id);
    if (!invoice) throw new HttpError(404, 'Invoice not found');
    res.json(invoice);
  });

  /**
   * Corrects field values and/or the line items. Every changed field is recorded with its
   * previous value, and the document is validated again in the background.
   */
  router.patch('/invoices/:id', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'invoice id');
    const request = parseOrThrow(
      correctionRequestSchema,
      req.body,
      'correction',
    ) as CorrectionRequest;
    const outcome = await review.correctInvoice(
      id,
      (current) => planCorrection(current, request),
      request.note,
    );
    if (outcome.kind === 'not_found') throw new HttpError(404, 'Invoice not found');
    if (outcome.kind === 'busy') throw busy(outcome.status);
    if (outcome.kind === 'unchanged') {
      res.json({ invoice: outcome.invoice, changed: [], validationQueued: false });
      return;
    }
    let validationQueued = true;
    try {
      await queue.enqueue(outcome.invoice.documentId, 'validate');
    } catch (err) {
      // The correction is saved and the invoice stays flagged until validation runs:
      // POST /documents/:id/revalidate queues it again.
      validationQueued = false;
      req.log.error({ err, invoiceId: id }, 'Could not queue validation after a correction');
    }
    res.status(202).json({ invoice: outcome.invoice, changed: outcome.changed, validationQueued });
  });

  /** Accepts the invoice as it is, including any remaining issues (e.g. a known duplicate). */
  router.post('/invoices/:id/approve', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'invoice id');
    const { note } = parseOrThrow(noteBodySchema, req.body ?? {}, 'request');
    const outcome = await review.approveInvoice(id, note);
    if (outcome.kind === 'not_found') throw new HttpError(404, 'Invoice not found');
    if (outcome.kind === 'busy') throw busy(outcome.status);
    res.json(outcome.result);
  });

  return router;
}
