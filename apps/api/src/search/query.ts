import { DOCUMENT_STATUSES } from '@repo/shared';
import { z } from 'zod';
import { booleanQuery } from '../routes/parse.js';
import { SEARCH_MODES, type SearchFilters, type SearchMode } from './types.js';

/** Passages ranked per method for a text query; ranked results page within these. */
export const CANDIDATE_LIMIT = 200;
/** Filter-only listings page through every match; this only bounds absurd offsets. */
export const MAX_OFFSET = 100_000;
export const MAX_QUERY_CHARS = 300;

const text = z.string().trim().min(1).max(200);
const isoDate = z
  .string()
  .regex(/^\d{4}-\d{2}-\d{2}$/, 'Use YYYY-MM-DD')
  .refine((value) => {
    const date = new Date(`${value}T00:00:00Z`);
    return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value);
  }, 'Not a calendar date');
const amount = z.string().regex(/^-?\d{1,14}(\.\d{1,4})?$/, 'Use a plain number such as 1200.50');

export const searchQuerySchema = z
  .object({
    q: z.string().trim().max(MAX_QUERY_CHARS).optional(),
    mode: z.enum(SEARCH_MODES).default('hybrid'),
    documentId: z.uuid().optional(),
    status: z.enum(DOCUMENT_STATUSES).optional(),
    supplier: text.optional(),
    customer: text.optional(),
    invoiceNumber: text.optional(),
    currency: z
      .string()
      .regex(/^[A-Za-z]{3}$/, 'Use a 3-letter code such as EUR')
      .transform((code) => code.toUpperCase())
      .optional(),
    dateFrom: isoDate.optional(),
    dateTo: isoDate.optional(),
    minTotal: amount.optional(),
    maxTotal: amount.optional(),
    needsReview: booleanQuery.optional(),
    offset: z.coerce.number().int().min(0).max(MAX_OFFSET).default(0),
    limit: z.coerce.number().int().min(1).max(50).default(20),
  })
  .refine((query) => !query.q || query.offset < CANDIDATE_LIMIT, {
    message: `With q, results are ranked from the best ${CANDIDATE_LIMIT} matches: use an offset below ${CANDIDATE_LIMIT}, or narrow the search with filters`,
    path: ['offset'],
  })
  .refine((query) => !query.dateFrom || !query.dateTo || query.dateFrom <= query.dateTo, {
    message: 'dateFrom must not be after dateTo',
    path: ['dateFrom'],
  })
  .refine(
    (query) =>
      query.minTotal === undefined ||
      query.maxTotal === undefined ||
      Number(query.minTotal) <= Number(query.maxTotal),
    { message: 'minTotal must not exceed maxTotal', path: ['minTotal'] },
  );

export interface SearchRequest {
  q: string | null;
  mode: SearchMode;
  filters: SearchFilters;
  offset: number;
  limit: number;
}

export function toSearchRequest(query: z.infer<typeof searchQuerySchema>): SearchRequest {
  const { q, mode, offset, limit, ...filters } = query;
  const defined = Object.fromEntries(
    Object.entries(filters).filter(([, value]) => value !== undefined),
  ) as SearchFilters;
  return { q: q ? q : null, mode, filters: defined, offset, limit };
}
