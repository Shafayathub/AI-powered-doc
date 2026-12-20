import { Router, type RequestHandler } from 'express';
import multer from 'multer';
import { z } from 'zod';
import { ingestUploads, type UploadedFile } from '../documents/ingest.js';
import type { FileStorage } from '../documents/storage.js';
import type { DocumentQueue, DocumentRepository } from '../documents/types.js';
import { HttpError } from '../http-error.js';

export interface DocumentsRouterOptions {
  repository: DocumentRepository;
  queue: DocumentQueue;
  storage: FileStorage;
  maxUploadBytes: number;
  maxFilesPerUpload: number;
}

const idParamsSchema = z.object({ id: z.uuid() });
// Query strings are text: only the literal words true/false are accepted.
const booleanQuery = z.enum(['true', 'false']).transform((value) => value === 'true');
const pageQuerySchema = z.object({
  offset: z.coerce.number().int().min(0).default(0),
  limit: z.coerce.number().int().min(1).max(100).default(20),
});
const invoiceQuerySchema = pageQuerySchema.extend({ needsReview: booleanQuery.optional() });

function parseOrThrow<T>(schema: z.ZodType<T>, value: unknown, what: string): T {
  const result = schema.safeParse(value);
  if (!result.success) throw new HttpError(400, `Invalid ${what}`);
  return result.data;
}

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
  const { repository, queue, storage } = options;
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
