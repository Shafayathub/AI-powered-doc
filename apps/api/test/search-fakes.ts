import {
  EmbeddingUnavailableError,
  type Candidate,
  type HitRef,
  type QueryEmbedder,
  type SearchFilters,
  type SearchRepository,
  type SearchResult,
} from '../src/search/types.js';

/** Returns canned candidates and records what the service asked for. */
export class FakeSearchRepository implements SearchRepository {
  keyword: Candidate[] = [];
  semantic: Candidate[] = [];
  filtered: { total: number; refs: HitRef[] } = { total: 0, refs: [] };
  readonly calls: { method: string; args: unknown[] }[] = [];

  async keywordCandidates(query: string, filters: SearchFilters, limit: number) {
    this.calls.push({ method: 'keyword', args: [query, filters, limit] });
    return this.keyword;
  }

  async semanticCandidates(
    vector: number[],
    filters: SearchFilters,
    limit: number,
    minSimilarity: number,
  ) {
    this.calls.push({ method: 'semantic', args: [vector, filters, limit, minSimilarity] });
    return this.semantic;
  }

  async filterInvoices(filters: SearchFilters, offset: number, limit: number) {
    this.calls.push({ method: 'filter', args: [filters, offset, limit] });
    return this.filtered;
  }

  /** One result per ref; the snippet says which chunk and query it came from. */
  async hydrate(refs: HitRef[], keywordQuery: string | null): Promise<SearchResult[]> {
    this.calls.push({ method: 'hydrate', args: [refs, keywordQuery] });
    return refs.map((ref) => ({
      documentId: ref.documentId,
      originalName: `${ref.documentId}.pdf`,
      documentStatus: 'COMPLETED',
      invoice: null,
      score: ref.score,
      matchedBy: ref.matchedBy,
      match: ref.chunkId
        ? { kind: 'PAGE', pageNumber: 1, snippet: `${ref.chunkId}|${keywordQuery}`, highlights: [] }
        : null,
    }));
  }
}

export class FakeQueryEmbedder implements QueryEmbedder {
  failure: Error | null = null;
  readonly queries: string[] = [];

  async embed(text: string): Promise<number[]> {
    this.queries.push(text);
    if (this.failure) throw this.failure;
    return [1, 0, 0];
  }

  goOffline(): void {
    this.failure = new EmbeddingUnavailableError('worker is not running');
  }
}

export function candidate(
  chunkId: string,
  score: number,
  documentId = 'doc-1',
  invoiceId: string | null = null,
): Candidate {
  return { chunkId, documentId, invoiceId, score };
}
