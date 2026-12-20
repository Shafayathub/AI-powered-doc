import cors from 'cors';
import express, { type Express } from 'express';
import helmet from 'helmet';
import { pinoHttp } from 'pino-http';
import type { Logger } from 'pino';
import { requireApiKey } from './middleware/api-key.js';
import { errorHandler, notFoundHandler } from './middleware/errors.js';
import { createDocumentsRouter, type DocumentsRouterOptions } from './routes/documents.js';
import { createHealthRouter, type HealthCheck } from './routes/health.js';
import { createInvoicesRouter } from './routes/invoices.js';
import { createSearchRouter } from './routes/search.js';
import type { SearchService } from './search/service.js';

export interface AppOptions {
  apiKey: string;
  corsOrigin: string;
  healthChecks: readonly HealthCheck[];
  documents: DocumentsRouterOptions;
  search: SearchService;
  logger: Logger;
}

export function createApp({
  apiKey,
  corsOrigin,
  healthChecks,
  documents,
  search,
  logger,
}: AppOptions): Express {
  const app = express();

  app.disable('x-powered-by');
  app.use(helmet());
  app.use(cors({ origin: corsOrigin }));
  app.use(express.json({ limit: '1mb' }));
  app.use(pinoHttp({ logger }));

  app.use(createHealthRouter(healthChecks));

  const v1 = express.Router();
  v1.use(requireApiKey(apiKey));
  v1.use(createDocumentsRouter(documents));
  v1.use(createInvoicesRouter({ review: documents.review, queue: documents.queue }));
  v1.use(createSearchRouter(search));
  app.use('/api/v1', v1);

  app.use(notFoundHandler);
  app.use(errorHandler);

  return app;
}
