import request from 'supertest';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { createHttpQueryEmbedder } from '../src/infra/http-query-embedder.js';
import { fuse, RRF_K, single } from '../src/search/fusion.js';
import { leadingSnippet, parseHeadline, SNIPPET_CHARS } from '../src/search/highlights.js';
import { CANDIDATE_LIMIT } from '../src/search/query.js';
import { MIN_SIMILARITY } from '../src/search/service.js';
import { EmbeddingUnavailableError } from '../src/search/types.js';
import { createTestContext, TEST_API_KEY, type TestContext } from './helpers.js';
import { candidate } from './search-fakes.js';

describe('GET /api/v1/search', () => {
  let ctx: TestContext;
  beforeEach(async () => {
    ctx = await createTestContext();
  });
  afterEach(() => ctx.cleanup());

  const get = (query: Record<string, string>) =>
    request(ctx.app).get('/api/v1/search').query(query).set('x-api-key', TEST_API_KEY);

  it('requires the API key', async () => {
    await request(ctx.app).get('/api/v1/search').expect(401);
  });

  it('without a query lists invoices matching the filters', async () => {
    ctx.searchRepository.filtered = {
      total: 7,
      refs: [{ documentId: 'd', invoiceId: 'i', chunkId: null, score: null, matchedBy: [] }],
    };

    const response = await get({ supplier: 'Acme', currency: 'eur', offset: '5', limit: '1' });

    expect(response.status).toBe(200);
    expect(response.body).toMatchObject({
      query: null,
      total: 7,
      offset: 5,
      limit: 1,
      warnings: [],
    });
    expect(response.body.results).toHaveLength(1);
    expect(ctx.searchRepository.calls[0]).toEqual({
      method: 'filter',
      args: [{ supplier: 'Acme', currency: 'EUR' }, 5, 1],
    });
    expect(ctx.embedder.queries).toEqual([]);
  });

  it('filter-only listings page beyond the ranking limit', async () => {
    await get({ supplier: 'Acme', offset: '5000' }).expect(200);
    expect(ctx.searchRepository.calls[0]?.args[1]).toBe(5000);
  });

  it('says when more matches exist than were ranked', async () => {
    ctx.searchRepository.keyword = Array.from({ length: CANDIDATE_LIMIT }, (_, i) =>
      candidate(`c${i}`, 1, `d${i}`),
    );
    const capped = await get({ q: 'toner', mode: 'keyword' });
    expect(capped.body).toMatchObject({ total: CANDIDATE_LIMIT, capped: true });

    ctx.searchRepository.keyword = [candidate('c1', 1)];
    expect((await get({ q: 'toner', mode: 'keyword' })).body.capped).toBe(false);
    expect((await get({ supplier: 'x' })).body.capped).toBe(false);
  });

  it('a blank query is the same as no query', async () => {
    await get({ q: '   ' }).expect(200);
    expect(ctx.searchRepository.calls[0]?.method).toBe('filter');
  });

  it('keyword mode ranks by text match and never calls the model', async () => {
    ctx.searchRepository.keyword = [candidate('c1', 0.9, 'd1'), candidate('c2', 0.5, 'd2')];

    const response = await get({ q: 'toner', mode: 'keyword', needsReview: 'true' });

    expect(response.status).toBe(200);
    expect(response.body.results.map((r: { score: number }) => r.score)).toEqual([0.9, 0.5]);
    expect(response.body.results[0].matchedBy).toEqual(['keyword']);
    expect(ctx.searchRepository.calls[0]).toEqual({
      method: 'keyword',
      args: ['toner', { needsReview: true }, CANDIDATE_LIMIT],
    });
    expect(ctx.embedder.queries).toEqual([]);
  });

  it('semantic mode embeds the query and asks for related passages only', async () => {
    ctx.searchRepository.semantic = [candidate('c1', 0.62)];

    const response = await get({ q: 'office supplies', mode: 'semantic' });

    expect(response.status).toBe(200);
    expect(response.body.results[0]).toMatchObject({ score: 0.62, matchedBy: ['semantic'] });
    expect(ctx.embedder.queries).toEqual(['office supplies']);
    expect(ctx.searchRepository.calls[0]).toEqual({
      method: 'semantic',
      args: [[1, 0, 0], {}, CANDIDATE_LIMIT, MIN_SIMILARITY],
    });
    // Nothing matched by keyword, so no keyword highlighting is asked for.
    expect(ctx.searchRepository.calls.at(-1)?.args[1]).toBeNull();
  });

  it('semantic mode answers 503 when the model is unavailable', async () => {
    ctx.embedder.goOffline();
    const response = await get({ q: 'office supplies', mode: 'semantic' });
    expect(response.status).toBe(503);
    expect(response.body.error.message).toMatch(/mode=keyword/);
    expect(ctx.embeddingErrors).toHaveLength(1);
  });

  it('hybrid (the default) fuses both rankings', async () => {
    ctx.searchRepository.keyword = [candidate('k1', 0.9, 'd1'), candidate('k2', 0.4, 'd2')];
    ctx.searchRepository.semantic = [candidate('s2', 0.8, 'd2'), candidate('s3', 0.7, 'd3')];

    const response = await get({ q: 'toner' });

    expect(response.status).toBe(200);
    expect(response.body.mode).toBe('hybrid');
    expect(response.body.results.map((r: { documentId: string }) => r.documentId)).toEqual([
      'd2', // found by both
      'd1',
      'd3',
    ]);
    expect(response.body.results[0].matchedBy).toEqual(['keyword', 'semantic']);
    expect(response.body.results[0].match.snippet).toBe('k2|toner'); // the highlightable chunk
  });

  it('hybrid falls back to keyword results with a warning when the model is down', async () => {
    ctx.searchRepository.keyword = [candidate('k1', 0.9)];
    ctx.embedder.goOffline();

    const response = await get({ q: 'toner' });

    expect(response.status).toBe(200);
    expect(response.body.results).toHaveLength(1);
    expect(response.body.warnings).toEqual([
      'Semantic search is unavailable right now; showing keyword matches only.',
    ]);
  });

  it('unexpected model errors are not hidden as "unavailable"', async () => {
    ctx.embedder.failure = new TypeError('bug');
    await get({ q: 'toner' }).expect(500);
  });

  it('pages through ranked results', async () => {
    ctx.searchRepository.keyword = Array.from({ length: 5 }, (_, i) =>
      candidate(`c${i}`, 1 - i / 10, `d${i}`),
    );

    const response = await get({ q: 'toner', mode: 'keyword', offset: '3', limit: '10' });

    expect(response.body.total).toBe(5);
    expect(response.body.results.map((r: { documentId: string }) => r.documentId)).toEqual([
      'd3',
      'd4',
    ]);
  });

  it.each([
    [{ mode: 'fuzzy' }, /mode/],
    [{ q: 'x'.repeat(301) }, /q:/],
    [{ dateFrom: '2024-02-30' }, /dateFrom: Not a calendar date/],
    [{ dateFrom: '2024-05-01', dateTo: '2024-04-01' }, /dateFrom must not be after dateTo/],
    [{ minTotal: '1e5' }, /minTotal/],
    [{ minTotal: '10', maxTotal: '9.99' }, /minTotal must not exceed maxTotal/],
    [{ currency: 'EURO' }, /currency/],
    [{ needsReview: 'yes' }, /needsReview/],
    [{ documentId: 'not-a-uuid' }, /documentId/],
    [{ status: 'DONE' }, /status/],
    [{ limit: '51' }, /limit/],
    [{ q: 'toner', offset: String(CANDIDATE_LIMIT) }, /offset: With q/],
    [{ offset: '100001' }, /offset/],
  ])('rejects %o', async (query, message) => {
    const response = await get(query as Record<string, string>);
    expect(response.status).toBe(400);
    expect(response.body.error.message).toMatch(message);
  });
});

describe('rank fusion', () => {
  it('keeps the best chunk per invoice, or per document when there is no invoice', () => {
    const refs = single(
      [
        candidate('a', 0.9, 'd1', 'i1'),
        candidate('b', 0.8, 'd1', 'i1'),
        candidate('c', 0.7, 'd1', null),
        candidate('d', 0.6, 'd1', null),
        candidate('e', 0.5, 'd1', 'i2'),
      ],
      'keyword',
    );
    expect(refs.map((r) => [r.chunkId, r.score])).toEqual([
      ['a', 0.9],
      ['c', 0.7],
      ['e', 0.5],
    ]);
  });

  it('scores 1/(k + rank) per method and rewards agreement', () => {
    const [both, keywordOnly] = fuse(
      [candidate('k1', 5, 'd1'), candidate('k2', 3, 'd2')],
      [candidate('s2', 0.9, 'd2')],
    );
    expect(both?.documentId).toBe('d2');
    expect(both?.score).toBeCloseTo(1 / (RRF_K + 2) + 1 / (RRF_K + 1), 6);
    expect(keywordOnly?.score).toBeCloseTo(1 / (RRF_K + 1), 6);
  });

  it('breaks ties deterministically', () => {
    const one = fuse([candidate('k', 1, 'b')], [candidate('s', 1, 'a')]);
    const two = fuse([candidate('k', 1, 'b')], [candidate('s', 1, 'a')]);
    expect(one.map((r) => r.documentId)).toEqual(two.map((r) => r.documentId));
  });
});

describe('snippets', () => {
  it('turns headline markers into highlight ranges', () => {
    expect(parseHeadline('Kopierpapier ⟦A4⟧ und ⟦Toner⟧')).toEqual({
      snippet: 'Kopierpapier A4 und Toner',
      highlights: [
        { start: 13, end: 15 },
        { start: 20, end: 25 },
      ],
    });
  });

  it('joins adjacent matches into one highlight', () => {
    expect(parseHeadline('No ⟦GX⟧⟦-7781⟧ due').highlights).toEqual([{ start: 3, end: 10 }]);
  });

  it('tolerates stray markers', () => {
    expect(parseHeadline('a ⟧b ⟦c')).toEqual({ snippet: 'a b c', highlights: [] });
  });

  it('cuts long passages at a word boundary', () => {
    const text = 'word '.repeat(200);
    const snippet = leadingSnippet(text);
    expect(snippet.length).toBeLessThanOrEqual(SNIPPET_CHARS + 1);
    expect(snippet.endsWith('word…')).toBe(true);
    expect(leadingSnippet('  short\n text ')).toBe('short text');
  });
});

describe('HTTP query embedder', () => {
  const vector = Array.from({ length: 384 }, () => 0.05);
  const respond = (status: number, body: unknown) =>
    (async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch;

  it('sends the query with the API key and returns the vector', async () => {
    let sent: { url: string; init: RequestInit } | null = null;
    const fetchImpl = (async (url: URL, init: RequestInit) => {
      sent = { url: url.toString(), init };
      return new Response(JSON.stringify({ vectors: [vector] }), { status: 200 });
    }) as unknown as typeof fetch;

    const result = await createHttpQueryEmbedder(
      'http://127.0.0.1:4200',
      'k'.repeat(20),
      1000,
      fetchImpl,
    ).embed('toner');

    expect(result).toEqual(vector);
    expect(sent!.url).toBe('http://127.0.0.1:4200/embed');
    expect((sent!.init.headers as Record<string, string>)['x-api-key']).toBe('k'.repeat(20));
    expect(JSON.parse(sent!.init.body as string)).toEqual({ texts: ['toner'] });
  });

  it.each([
    ['an error status', respond(503, { error: 'x' })],
    ['a wrong-sized vector', respond(200, { vectors: [[1, 2]] })],
    ['non-numbers', respond(200, { vectors: [vector.map(() => 'x')] })],
    ['no vectors', respond(200, {})],
    [
      'a network failure',
      (async () => {
        throw new TypeError('fetch failed');
      }) as unknown as typeof fetch,
    ],
  ])('reports %s as unavailable', async (_name, fetchImpl) => {
    const embedder = createHttpQueryEmbedder(
      'http://127.0.0.1:4200',
      'k'.repeat(20),
      1000,
      fetchImpl,
    );
    await expect(embedder.embed('toner')).rejects.toBeInstanceOf(EmbeddingUnavailableError);
  });
});
