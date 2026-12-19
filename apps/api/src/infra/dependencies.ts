import { createPrismaClient } from '@repo/db';
import { QUEUE_NAMES, type DocumentJob } from '@repo/shared';
import { Queue } from 'bullmq';
import { Redis } from 'ioredis';
import type { Env } from '../config/env.js';
import type { HealthCheck } from '../routes/health.js';

export interface Dependencies {
  healthChecks: HealthCheck[];
  documentQueue: Queue<DocumentJob>;
  close: () => Promise<void>;
}

export function createDependencies(env: Env): Dependencies {
  const prisma = createPrismaClient(env.DATABASE_URL);
  // Producers should fail fast when Redis is unavailable instead of queueing commands forever.
  const redis = new Redis(env.REDIS_URL, { maxRetriesPerRequest: 1, enableOfflineQueue: false });
  const documentQueue = new Queue<DocumentJob>(QUEUE_NAMES.documents, { connection: redis });

  return {
    documentQueue,
    healthChecks: [
      { name: 'database', check: () => prisma.$queryRaw`SELECT 1` },
      { name: 'redis', check: () => redis.ping() },
    ],
    close: async () => {
      await documentQueue.close();
      await Promise.allSettled([redis.quit(), prisma.$disconnect()]);
    },
  };
}
