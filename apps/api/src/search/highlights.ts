import type { Highlight } from './types.js';

/** Markers ts_headline puts around matched words; chosen because invoices never contain them. */
export const START_SEL = '\u27e6';
export const STOP_SEL = '\u27e7';
export const SNIPPET_CHARS = 240;

/** Turns "a ⟦b⟧ c" into { snippet: "a b c", highlights: [{start: 2, end: 3}] }. */
export function parseHeadline(headline: string): { snippet: string; highlights: Highlight[] } {
  let snippet = '';
  const highlights: Highlight[] = [];
  let open: number | null = null;
  for (const char of headline) {
    if (char === START_SEL && open === null) {
      open = snippet.length;
    } else if (char === STOP_SEL && open !== null) {
      const last = highlights.at(-1);
      if (last && last.end === open) {
        last.end = snippet.length; // "GX" + "-7781" are one match to a reader
      } else if (snippet.length > open) {
        highlights.push({ start: open, end: snippet.length });
      }
      open = null;
    } else if (char !== START_SEL && char !== STOP_SEL) {
      snippet += char;
    }
  }
  return { snippet, highlights };
}

/** The opening of a passage, cut at a word boundary, for meaning-only matches. */
export function leadingSnippet(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim();
  if (flat.length <= SNIPPET_CHARS) return flat;
  const cut = flat.slice(0, SNIPPET_CHARS);
  const space = cut.lastIndexOf(' ');
  return `${space > SNIPPET_CHARS / 2 ? cut.slice(0, space) : cut}…`;
}
