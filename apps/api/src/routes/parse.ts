import { z } from 'zod';
import { HttpError } from '../http-error.js';

export const idParamsSchema = z.object({ id: z.uuid() });

// Query strings are text: only the literal words true/false are accepted.
export const booleanQuery = z.enum(['true', 'false']).transform((value) => value === 'true');

export const pageQuerySchema = z.object({
  offset: z.coerce.number().int().min(0).default(0),
  limit: z.coerce.number().int().min(1).max(100).default(20),
});

/** A short reviewer note sent with an approval. */
export const noteBodySchema = z
  .object({ note: z.string().trim().min(1).max(1000).optional() })
  .strict();

/** Parses or answers 400, naming the first problem: "Invalid correction: values.currency: ...". */
export function parseOrThrow<T>(schema: z.ZodType<T>, value: unknown, what: string): T {
  const result = schema.safeParse(value);
  if (result.success) return result.data;
  const [issue] = result.error.issues;
  const where = issue && issue.path.length > 0 ? `${issue.path.join('.')}: ` : '';
  throw new HttpError(400, issue ? `Invalid ${what}: ${where}${issue.message}` : `Invalid ${what}`);
}
