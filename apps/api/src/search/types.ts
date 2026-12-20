import type { DocumentStatus } from '@repo/shared';

export const SEARCH_MODES = ['hybrid', 'keyword', 'semantic'] as const;
export type SearchMode = (typeof SEARCH_MODES)[number];

/** Structured filters; every given filter must hold. Text filters are case-insensitive "contains". */
export interface SearchFilters {
  documentId?: string;
  status?: DocumentStatus;
  supplier?: string;
  customer?: string;
  invoiceNumber?: string;
  currency?: string;
  dateFrom?: string;
  dateTo?: string;
  minTotal?: string;
  maxTotal?: string;
  needsReview?: boolean;
}

export type ChunkKind = 'PAGE' | 'INVOICE';

/** One chunk the database matched, with the invoice it belongs to when that is unambiguous. */
export interface Candidate {
  chunkId: string;
  documentId: string;
  invoiceId: string | null;
  score: number;
}

/** What a result points at before its details are loaded. */
export interface HitRef {
  documentId: string;
  invoiceId: string | null;
  chunkId: string | null;
  score: number | null;
  matchedBy: ('keyword' | 'semantic')[];
}

export interface Highlight {
  start: number;
  end: number;
}

export interface SearchMatch {
  kind: ChunkKind;
  pageNumber: number | null;
  snippet: string;
  /** Character ranges of `snippet` that matched the keywords (none for meaning-only matches). */
  highlights: Highlight[];
}

export interface SearchInvoiceSummary {
  id: string;
  sequence: number;
  invoiceNumber: string | null;
  supplierName: string | null;
  customerName: string | null;
  invoiceDate: string | null;
  dueDate: string | null;
  totalAmount: string | null;
  currency: string | null;
  needsReview: boolean;
}

export interface SearchResult {
  documentId: string;
  originalName: string;
  documentStatus: DocumentStatus;
  invoice: SearchInvoiceSummary | null;
  score: number | null;
  matchedBy: ('keyword' | 'semantic')[];
  match: SearchMatch | null;
}

export interface SearchResponse {
  query: string | null;
  mode: SearchMode;
  /** Exact for filter-only listings; for a text query, the results among the ranked passages. */
  total: number;
  /** True when a method hit its passage limit, so more (weaker) matches exist than `total`. */
  capped: boolean;
  offset: number;
  limit: number;
  /** e.g. semantic search was unavailable and keyword results are shown instead. */
  warnings: string[];
  results: SearchResult[];
}

export interface SearchRepository {
  keywordCandidates(query: string, filters: SearchFilters, limit: number): Promise<Candidate[]>;
  semanticCandidates(
    vector: number[],
    filters: SearchFilters,
    limit: number,
    minSimilarity: number,
  ): Promise<Candidate[]>;
  /** Invoices matching the filters alone, newest invoice date first. */
  filterInvoices(
    filters: SearchFilters,
    offset: number,
    limit: number,
  ): Promise<{ total: number; refs: HitRef[] }>;
  /** Loads documents, invoices and snippets for a page of results, in the given order. */
  hydrate(refs: HitRef[], keywordQuery: string | null): Promise<SearchResult[]>;
}

export interface QueryEmbedder {
  /** A unit-length vector for the query; throws EmbeddingUnavailableError when it cannot. */
  embed(text: string): Promise<number[]>;
}

export class EmbeddingUnavailableError extends Error {
  constructor(message: string, options?: { cause?: unknown }) {
    super(message, options);
    this.name = 'EmbeddingUnavailableError';
  }
}
