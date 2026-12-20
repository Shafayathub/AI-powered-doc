import { DOCUMENT_STATUSES } from '@repo/shared';
import { Router, type RequestHandler } from 'express';
import multer from 'multer';
import { z } from 'zod';
import { ingestUploads, type UploadedFile } from '../documents/ingest.js';
import type { FileStorage } from '../documents/storage.js';
import {
  REVIEWABLE_STATUSES,
  type DocumentQueue,
  type DocumentRepository,
  type ReviewRepository,
} from '../documents/types.js';
import { HttpError } from '../http-error.js';
import {
  booleanQuery,
  idParamsSchema,
  noteBodySchema,
  pageQuerySchema,
  parseOrThrow,
} from './parse.js';

export interface DocumentsRouterOptions {
  repository: DocumentRepository;
  review: ReviewRepository;
  queue: DocumentQueue;
  storage: FileStorage;
  maxUploadBytes: number;
  maxFilesPerUpload: number;
}

const invoiceQuerySchema = pageQuerySchema.extend({ needsReview: booleanQuery.optional() });
const documentQuerySchema = pageQuerySchema.extend({
  status: z.enum(DOCUMENT_STATUSES).optional(),
});
const reprocessBodySchema = z.object({ discardReviewWork: z.boolean().default(false) }).strict();

function uploadMiddleware(options: DocumentsRouterOptions): RequestHandler {
  const maxMb = Math.round(options.maxUploadBytes / (1024 * 1024));
  const upload = multer({
    dest: options.storage.tempDir,
    // Browsers send UTF-8 filenames; busboy would otherwise decode them as latin1.
    defParamCharset: 'utf8',
    limits: { fileSize: options.maxUploadBytes, files: options.maxFilesPerUpload, fields: 0 },
  }).array('files', options.maxFilesPerUpload);

  return (req, res, next) => {
    upload(req, res, (err: unknown) => {
      if (!err) return next();
      if (err instanceof multer.MulterError) {
        if (err.code === 'LIMIT_FILE_SIZE') {
          return next(new HttpError(413, `Each file must be at most ${maxMb} MB`));
        }
        if (err.code === 'LIMIT_FILE_COUNT' || err.code === 'LIMIT_UNEXPECTED_FILE') {
          return next(
            new HttpError(
              400,
              `Upload up to ${options.maxFilesPerUpload} files in the "files" form field`,
            ),
          );
        }
        return next(new HttpError(400, err.message));
      }
      next(err);
    });
  };
}

export function createDocumentsRouter(options: DocumentsRouterOptions): Router {
  const { repository, review, queue, storage } = options;
  const router = Router();

  router.post('/documents', uploadMiddleware(options), async (req, res) => {
    const files = (req.files ?? []) as UploadedFile[];
    if (files.length === 0) {
      throw new HttpError(400, 'Attach at least one file in the "files" form field');
    }
    try {
      const result = await ingestUploads(files, {
        storage,
        repository,
        queue,
        onError: (err, originalName) => req.log.error({ err, originalName }, 'Ingest failed'),
      });
      res.status(result.accepted.length > 0 ? 202 : 422).json(result);
    } finally {
      await Promise.all(files.map((file) => storage.discard(file.path)));
    }
  });

  router.get('/documents', async (req, res) => {
    const { offset, limit, status } = parseOrThrow(documentQuerySchema, req.query, 'document list');
    const page = await repository.list({ status }, offset, limit);
    res.json({ ...page, offset, limit });
  });

  router.post('/documents/:id/reprocess', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'document id');
    const { discardReviewWork } = parseOrThrow(reprocessBodySchema, req.body ?? {}, 'request');
    const outcome = await review.requestReprocess(id, discardReviewWork);
    switch (outcome.kind) {
      case 'not_found':
        throw new HttpError(404, 'Document not found');
      case 'busy':
        throw new HttpError(409, `The document is already ${outcome.status.toLowerCase()}`);
      case 'has_review_work':
        throw new HttpError(
          409,
          `Reprocessing replaces the extracted invoices and discards ${outcome.corrections} ` +
            `manual correction(s) and ${outcome.approvals} approval(s). ` +
            'Send {"discardReviewWork": true} to go ahead.',
        );
      case 'queued':
        try {
          await queue.enqueue(id, 'reprocess');
        } catch (err) {
          req.log.error({ err, documentId: id }, 'Could not queue reprocessing');
          await review.cancelReprocess(id, outcome.previous);
          throw new HttpError(503, 'The processing queue is unavailable; try again shortly');
        }
        res.status(202).json({ id, status: 'QUEUED' });
    }
  });

  /** Validates again without re-extracting, e.g. when queueing failed after a correction. */
  router.post('/documents/:id/revalidate', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'document id');
    const document = await repository.findById(id);
    if (!document) throw new HttpError(404, 'Document not found');
    if (!REVIEWABLE_STATUSES.includes(document.status)) {
      throw new HttpError(409, `A ${document.status.toLowerCase()} document cannot be validated`);
    }
    try {
      await queue.enqueue(id, 'validate');
    } catch (err) {
      req.log.error({ err, documentId: id }, 'Could not queue validation');
      throw new HttpError(503, 'The processing queue is unavailable; try again shortly');
    }
    res.status(202).json({ id, validationQueued: true });
  });

  router.post('/documents/:id/approve', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'document id');
    const { note } = parseOrThrow(noteBodySchema, req.body ?? {}, 'request');
    const outcome = await review.approveDocument(id, note);
    if (outcome.kind === 'not_found') throw new HttpError(404, 'Document not found');
    if (outcome.kind === 'busy') {
      throw new HttpError(409, `A ${outcome.status.toLowerCase()} document cannot be approved`);
    }
    res.json(outcome.result);
  });

  router.get('/documents/:id', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'document id');
    const document = await repository.findById(id);
    if (!document) throw new HttpError(404, 'Document not found');
    res.json(document);
  });

  router.get('/documents/:id/pages', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'document id');
    const { offset, limit } = parseOrThrow(pageQuerySchema, req.query, 'pagination parameters');
    if (!(await repository.findById(id))) throw new HttpError(404, 'Document not found');
    const page = await repository.listPages(id, offset, limit);
    res.json({ ...page, offset, limit });
  });

  router.get('/documents/:id/invoices', async (req, res) => {
    const { id } = parseOrThrow(idParamsSchema, req.params, 'document id');
    const { offset, limit, needsReview } = parseOrThrow(
      invoiceQuerySchema,
      req.query,
      'invoice list parameters',
    );
    if (!(await repository.findById(id))) throw new HttpError(404, 'Document not found');
    const page = await repository.listInvoices(id, offset, limit, { needsReview });
    res.json({ ...page, offset, limit });
  });

  return router;
}
