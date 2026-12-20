import { CANDIDATE_LIMIT, type SearchRequest } from './query.js';
import { fuse, single } from './fusion.js';
import {
  EmbeddingUnavailableError,
  type HitRef,
  type QueryEmbedder,
  type SearchRepository,
  type SearchResponse,
} from './types.js';

/**
 * Cosine similarity below which a passage is treated as unrelated noise. Measured on this
 * model with sample invoices and queries: unrelated pairs average about 0.15 and related
 * ones 0.4-0.55, but the ranges overlap (related as low as 0.16, unrelated up to 0.4), so no
 * threshold separates them cleanly. The floor only drops the clear noise; ranking (and, in
 * hybrid mode, agreement with keyword matches) does the rest.
 */
export const MIN_SIMILARITY = 0.2;

export class SemanticSearchUnavailableError extends Error {
  constructor() {
    super('Semantic search is unavailable right now; try mode=keyword');
    this.name = 'SemanticSearchUnavailableError';
  }
}

export interface SearchService {
  search(request: SearchRequest): Promise<SearchResponse>;
}

export function createSearchService(
  repository: SearchRepository,
  embedder: QueryEmbedder,
  onEmbeddingError: (error: unknown) => void = () => {},
): SearchService {
  async function semantic(q: string, request: SearchRequest) {
    const vector = await embedder.embed(q);
    return repository.semanticCandidates(vector, request.filters, CANDIDATE_LIMIT, MIN_SIMILARITY);
  }

  interface Ranking {
    refs: HitRef[];
    warnings: string[];
    capped: boolean;
  }
  const full = (...lists: unknown[][]) => lists.some((list) => list.length >= CANDIDATE_LIMIT);

  async function rank(q: string, request: SearchRequest): Promise<Ranking> {
    if (request.mode === 'keyword') {
      const keyword = await repository.keywordCandidates(q, request.filters, CANDIDATE_LIMIT);
      return { refs: single(keyword, 'keyword'), warnings: [], capped: full(keyword) };
    }
    if (request.mode === 'semantic') {
      try {
        const meaning = await semantic(q, request);
        return { refs: single(meaning, 'semantic'), warnings: [], capped: full(meaning) };
      } catch (error) {
        if (!(error instanceof EmbeddingUnavailableError)) throw error;
        onEmbeddingError(error);
        throw new SemanticSearchUnavailableError();
      }
    }
    const [keyword, meaning] = await Promise.allSettled([
      repository.keywordCandidates(q, request.filters, CANDIDATE_LIMIT),
      semantic(q, request),
    ]);
    if (keyword.status === 'rejected') throw keyword.reason;
    if (meaning.status === 'rejected') {
      if (!(meaning.reason instanceof EmbeddingUnavailableError)) throw meaning.reason;
      onEmbeddingError(meaning.reason);
      return {
        refs: single(keyword.value, 'keyword'),
        warnings: ['Semantic search is unavailable right now; showing keyword matches only.'],
        capped: full(keyword.value),
      };
    }
    return {
      refs: fuse(keyword.value, meaning.value),
      warnings: [],
      capped: full(keyword.value, meaning.value),
    };
  }

  return {
    async search(request) {
      const { q, mode, offset, limit } = request;
      if (q === null) {
        const { total, refs } = await repository.filterInvoices(request.filters, offset, limit);
        const results = await repository.hydrate(refs, null);
        return { query: null, mode, total, capped: false, offset, limit, warnings: [], results };
      }
      const { refs, warnings, capped } = await rank(q, request);
      const page = refs.slice(offset, offset + limit);
      const keywordQuery = page.some((ref) => ref.matchedBy.includes('keyword')) ? q : null;
      const results = await repository.hydrate(page, keywordQuery);
      return { query: q, mode, total: refs.length, capped, offset, limit, warnings, results };
    },
  };
}
