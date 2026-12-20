import { z } from 'zod';

const envSchema = z.object({
  NODE_ENV: z.enum(['development', 'test', 'production']).default('development'),
  LOG_LEVEL: z.enum(['fatal', 'error', 'warn', 'info', 'debug', 'trace', 'silent']).default('info'),
  API_PORT: z.coerce.number().int().positive().default(4000),
  API_KEY: z
    .string()
    .min(16, 'API_KEY must be at least 16 characters')
    .refine((key) => !key.startsWith('change-me'), 'API_KEY must not be the example placeholder'),
  CORS_ORIGIN: z
    .url()
    .default('http://localhost:3000')
    .transform((url) => new URL(url).origin),
  STORAGE_DIR: z.string().min(1).default('./storage'),
  MAX_UPLOAD_MB: z.coerce.number().int().positive().max(1024).default(200),
  MAX_FILES_PER_UPLOAD: z.coerce.number().int().positive().max(100).default(20),
  DATABASE_URL: z.url(),
  REDIS_URL: z.url(),
  /** The worker's query-embedding endpoint (semantic search); it shares API_KEY. */
  EMBEDDING_URL: z.url().default('http://127.0.0.1:4200'),
});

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
