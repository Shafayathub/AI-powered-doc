import { EmbeddingUnavailableError, type QueryEmbedder } from '../search/types.js';

const EMBEDDING_DIMENSIONS = 384;

/**
 * Embeds search queries with the worker's model (POST {url}/embed), so queries and indexed
 * text share one vector space. A slow or absent worker must not hang searches.
 */
export function createHttpQueryEmbedder(
  baseUrl: string,
  apiKey: string,
  timeoutMs = 5_000,
  fetchImpl: typeof fetch = fetch,
): QueryEmbedder {
  const url = new URL('/embed', baseUrl);
  return {
    async embed(text) {
      let response: Response;
      try {
        response = await fetchImpl(url, {
          method: 'POST',
          headers: { 'content-type': 'application/json', 'x-api-key': apiKey },
          body: JSON.stringify({ texts: [text] }),
          signal: AbortSignal.timeout(timeoutMs),
        });
      } catch (error) {
        throw new EmbeddingUnavailableError('The embedding service did not answer', {
          cause: error,
        });
      }
      if (!response.ok) {
        throw new EmbeddingUnavailableError(`The embedding service answered ${response.status}`);
      }
      const body = (await response.json().catch(() => null)) as { vectors?: unknown } | null;
      const [vector] = Array.isArray(body?.vectors) ? (body.vectors as unknown[]) : [];
      if (
        !Array.isArray(vector) ||
        vector.length !== EMBEDDING_DIMENSIONS ||
        !vector.every((x) => typeof x === 'number' && Number.isFinite(x))
      ) {
        throw new EmbeddingUnavailableError('The embedding service returned no usable vector');
      }
      return vector as number[];
    },
  };
}
