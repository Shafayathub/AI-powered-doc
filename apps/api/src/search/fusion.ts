import type { Candidate, HitRef } from './types.js';

/** Reciprocal-rank-fusion constant from Cormack et al.; dampens the weight of the top ranks. */
export const RRF_K = 60;

/** A result is an invoice, or (for text not tied to one invoice) its document. */
export function hitKey(candidate: Pick<Candidate, 'documentId' | 'invoiceId'>): string {
  return candidate.invoiceId ?? `document:${candidate.documentId}`;
}

/** Best-scoring chunk per result, in rank order (candidates arrive best first). */
function collapse(candidates: Candidate[]): Map<string, Candidate> {
  const best = new Map<string, Candidate>();
  for (const candidate of candidates) {
    const key = hitKey(candidate);
    if (!best.has(key)) best.set(key, candidate);
  }
  return best;
}

function ref(candidate: Candidate, matchedBy: HitRef['matchedBy'], score: number): HitRef {
  return {
    documentId: candidate.documentId,
    invoiceId: candidate.invoiceId,
    chunkId: candidate.chunkId,
    score,
    matchedBy,
  };
}

/** One method's results: its own score (text rank or cosine similarity), best first. */
export function single(candidates: Candidate[], method: 'keyword' | 'semantic'): HitRef[] {
  return [...collapse(candidates).values()].map((c) =>
    ref(c, [method], Number(c.score.toFixed(4))),
  );
}

/**
 * Hybrid ranking by reciprocal rank fusion: each method contributes 1 / (k + rank). Scores of
 * the two methods are not comparable (text rank vs cosine similarity); ranks are.
 * The keyword chunk is shown when both matched, because it can be highlighted.
 */
export function fuse(keyword: Candidate[], semantic: Candidate[]): HitRef[] {
  const byKeyword = collapse(keyword);
  const bySemantic = collapse(semantic);
  const scores = new Map<string, number>();
  for (const ranked of [byKeyword, bySemantic]) {
    [...ranked.keys()].forEach((key, index) => {
      scores.set(key, (scores.get(key) ?? 0) + 1 / (RRF_K + index + 1));
    });
  }
  return [...scores.entries()]
    .sort(([a, x], [b, y]) => y - x || a.localeCompare(b))
    .map(([key, score]) => {
      const fromKeyword = byKeyword.get(key);
      const fromSemantic = bySemantic.get(key);
      const matchedBy: HitRef['matchedBy'] = [];
      if (fromKeyword) matchedBy.push('keyword');
      if (fromSemantic) matchedBy.push('semantic');
      const shown = fromKeyword ?? fromSemantic;
      if (!shown) throw new Error(`No candidate for ${key}`);
      return ref(shown, matchedBy, Number(score.toFixed(6)));
    });
}
