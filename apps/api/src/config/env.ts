import { z } from 'zod';

const envSchema = z
  .object({
    NODE_ENV: z.enum(['development', 'test', 'production']).default('development'),
    LOG_LEVEL: z.enum(['fatal', 'error', 'warn', 'info', 'debug', 'trace', 'silent']).default('info'),
    PORT: z.coerce.number().int().positive().optional(),
    API_PORT: z.coerce.number().int().positive().optional(),
    API_KEY: z
      .string()
      .min(16, 'API_KEY must be at least 16 characters')
      .refine((key) => !key.startsWith('change-me'), 'API_KEY must not be the example placeholder'),
    CORS_ORIGIN: z
      .url()
      .default('http://localhost:3000')
      .transform((url) => new URL(url).origin),
    STORAGE_DIR: z.string().min(1).default('./storage'),
    S3_BUCKET: z.string().min(1).optional(),
    S3_REGION: z.string().min(1).default('auto'),
    S3_ENDPOINT: z.url().optional(),
    S3_ACCESS_KEY_ID: z.string().min(1).optional(),
    S3_SECRET_ACCESS_KEY: z.string().min(1).optional(),
    MAX_UPLOAD_MB: z.coerce.number().int().positive().max(1024).default(200),
    MAX_FILES_PER_UPLOAD: z.coerce.number().int().positive().max(100).default(20),
    DATABASE_URL: z.url(),
    REDIS_URL: z.url(),
    /** Optional HTTP webhook (e.g. Modal or QStash) to trigger document jobs instead of BullMQ. */
    WORKER_WEBHOOK_URL: z.url().optional(),
    /** Optional Upstash QStash token; when set, WORKER_WEBHOOK_URL is delivered via QStash. */
    QSTASH_TOKEN: z.string().min(1).optional(),
    /** The worker's query-embedding endpoint (semantic search); it shares API_KEY. */
    EMBEDDING_URL: z.url().default('http://127.0.0.1:4200'),
    EMBEDDING_TIMEOUT_MS: z.coerce.number().int().positive().default(5_000),
  })
  .transform(({ PORT, API_PORT, ...rest }) => ({
    ...rest,
    API_PORT: API_PORT ?? PORT ?? 4000,
  }));

export type Env = z.infer<typeof envSchema>;

export function loadEnv(source: NodeJS.ProcessEnv = process.env): Env {
  const result = envSchema.safeParse(source);
  if (!result.success) {
    const issues = result.error.issues
      .map((issue) => `  - ${issue.path.join('.')}: ${issue.message}`)
      .join('\n');
    throw new Error(`Invalid environment configuration:\n${issues}`);
  }
  return result.data;
}
