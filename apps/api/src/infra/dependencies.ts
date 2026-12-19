import { createPrismaClient } from '@repo/db';
import { QUEUE_NAMES, type DocumentJob } from '@repo/shared';
import { Queue } from 'bullmq';
import { Redis } from 'ioredis';
import type { Env } from '../config/env.js';
import { resolveFromRepoRoot } from '../config/paths.js';
import { createLocalStorage, type FileStorage } from '../documents/storage.js';
import type { DocumentQueue, DocumentRepository } from '../documents/types.js';
import type { HealthCheck } from '../routes/health.js';
import { createBullmqDocumentQueue } from './bullmq-document-queue.js';
import { createPrismaDocumentRepository } from './prisma-document-repository.js';

export interface Dependencies {
  healthChecks: HealthCheck[];
  repository: DocumentRepository;
  queue: DocumentQueue;
  storage: FileStorage;
  close: () => Promise<void>;
}

export async function createDependencies(env: Env): Promise<Dependencies> {
  const prisma = createPrismaClient(env.DATABASE_URL);
  // Producers should fail fast when Redis is unavailable instead of queueing commands forever.
  const redis = new Redis(env.REDIS_URL, { maxRetriesPerRequest: 1, enableOfflineQueue: false });
  const documentQueue = new Queue<DocumentJob>(QUEUE_NAMES.documents, { connection: redis });
  const storage = await createLocalStorage(resolveFromRepoRoot(env.STORAGE_DIR));

  return {
    healthChecks: [
      { name: 'database', check: () => prisma.$queryRaw`SELECT 1` },
      { name: 'redis', check: () => redis.ping() },
    ],
    repository: createPrismaDocumentRepository(prisma),
    queue: createBullmqDocumentQueue(documentQueue),
    storage,
    close: async () => {
      await documentQueue.close();
      await Promise.allSettled([redis.quit(), prisma.$disconnect()]);
    },
  };
}
