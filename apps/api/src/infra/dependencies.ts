import { createPrismaClient } from '@repo/db';
import { QUEUE_NAMES, type DocumentJob } from '@repo/shared';
import { Queue } from 'bullmq';
import { Redis } from 'ioredis';
import type { Logger } from 'pino';
import type { Env } from '../config/env.js';
import { resolveFromRepoRoot } from '../config/paths.js';
import { createLocalStorage, createS3Storage, type FileStorage } from '../documents/storage.js';
import type { DocumentQueue, DocumentRepository, ReviewRepository } from '../documents/types.js';
import type { HealthCheck } from '../routes/health.js';
import { createSearchService, type SearchService } from '../search/service.js';
import { createBullmqDocumentQueue } from './bullmq-document-queue.js';
import { createPrismaDocumentRepository } from './prisma-document-repository.js';
import { createHttpQueryEmbedder } from './http-query-embedder.js';
import { createPrismaReviewRepository } from './prisma-review-repository.js';
import { createPrismaSearchRepository } from './prisma-search-repository.js';
import { createWebhookDocumentQueue } from './webhook-document-queue.js';

export interface Dependencies {
  healthChecks: HealthCheck[];
  repository: DocumentRepository;
  review: ReviewRepository;
  queue: DocumentQueue;
  storage: FileStorage;
  search: SearchService;
  close: () => Promise<void>;
}

export async function createDependencies(env: Env, logger: Logger): Promise<Dependencies> {
  const prisma = createPrismaClient(env.DATABASE_URL);
  // Producers should fail fast when Redis is unavailable instead of queueing commands forever.
  const redis = new Redis(env.REDIS_URL, { maxRetriesPerRequest: 1, enableOfflineQueue: false });
  const documentQueue = new Queue<DocumentJob>(QUEUE_NAMES.documents, { connection: redis });
  const storageRoot = resolveFromRepoRoot(env.STORAGE_DIR);
  const storage = env.S3_BUCKET
    ? await createS3Storage({
        bucket: env.S3_BUCKET,
        region: env.S3_REGION,
        endpoint: env.S3_ENDPOINT,
        accessKeyId: env.S3_ACCESS_KEY_ID,
        secretAccessKey: env.S3_SECRET_ACCESS_KEY,
        tempRootDir: storageRoot,
      })
    : await createLocalStorage(storageRoot);
  const queue = env.WORKER_WEBHOOK_URL
    ? createWebhookDocumentQueue({
        webhookUrl: env.WORKER_WEBHOOK_URL,
        apiKey: env.API_KEY,
        qstashToken: env.QSTASH_TOKEN,
      })
    : createBullmqDocumentQueue(documentQueue);
  const repository = createPrismaDocumentRepository(prisma);

  return {
    healthChecks: [
      { name: 'database', check: () => prisma.$queryRaw`SELECT 1` },
      { name: 'redis', check: () => redis.ping() },
    ],
    repository,
    review: createPrismaReviewRepository(prisma, repository),
    queue,
    storage,
    search: createSearchService(
      createPrismaSearchRepository(prisma),
      createHttpQueryEmbedder(env.EMBEDDING_URL, env.API_KEY, env.EMBEDDING_TIMEOUT_MS),
      (err) => logger.warn({ err }, 'Query embedding failed; is the worker running?'),
    ),
    close: async () => {
      await documentQueue.close();
      await Promise.allSettled([redis.quit(), prisma.$disconnect()]);
    },
  };
}
