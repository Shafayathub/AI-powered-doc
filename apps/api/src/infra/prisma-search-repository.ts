import { Prisma, type PrismaClient } from '@repo/db';
import { formatAmount, formatDate } from '../documents/invoices.js';
import { leadingSnippet, parseHeadline, START_SEL, STOP_SEL } from '../search/highlights.js';
import type {
  Candidate,
  ChunkKind,
  SearchFilters,
  SearchMatch,
  SearchRepository,
  SearchResult,
} from '../search/types.js';

const HEADLINE_OPTIONS =
  `StartSel=${START_SEL}, StopSel=${STOP_SEL}, MaxWords=35, MinWords=12, ` +
  'MaxFragments=2, FragmentDelimiter=" … "';

/** websearch syntax: quoted phrases, OR, -exclusions; stemmed English or exact words. */
function tsQuery(q: string): Prisma.Sql {
  return Prisma.sql`(websearch_to_tsquery('english', ${q}) || websearch_to_tsquery('simple', ${q}))`;
}

function escapeLike(value: string): string {
  return value.replace(/[\\%_]/g, (char) => `\\${char}`);
}

function contains(column: Prisma.Sql, value: string): Prisma.Sql {
  return Prisma.sql`${column} ILIKE ${`%${escapeLike(value)}%`}`;
}

/** Conditions on `d` (documents) and `i` (the matched invoice, NULL if none). */
export function filterSql(filters: SearchFilters): Prisma.Sql {
  const conditions: Prisma.Sql[] = [];
  if (filters.documentId) conditions.push(Prisma.sql`d.id = ${filters.documentId}::uuid`);
  if (filters.status) conditions.push(Prisma.sql`d.status = ${filters.status}::"DocumentStatus"`);
  if (filters.supplier) conditions.push(contains(Prisma.sql`i.supplier_name`, filters.supplier));
  if (filters.customer) conditions.push(contains(Prisma.sql`i.customer_name`, filters.customer));
  if (filters.invoiceNumber) {
    conditions.push(contains(Prisma.sql`i.invoice_number`, filters.invoiceNumber));
  }
  if (filters.currency) conditions.push(Prisma.sql`i.currency = ${filters.currency}`);
  if (filters.dateFrom) conditions.push(Prisma.sql`i.invoice_date >= ${filters.dateFrom}::date`);
  if (filters.dateTo) conditions.push(Prisma.sql`i.invoice_date <= ${filters.dateTo}::date`);
  if (filters.minTotal !== undefined) {
    conditions.push(Prisma.sql`i.total_amount >= ${filters.minTotal}::numeric`);
  }
  if (filters.maxTotal !== undefined) {
    conditions.push(Prisma.sql`i.total_amount <= ${filters.maxTotal}::numeric`);
  }
  if (filters.needsReview !== undefined) {
    conditions.push(Prisma.sql`i.needs_review = ${filters.needsReview}`);
  }
  return conditions.length > 0 ? Prisma.join(conditions, ' AND ') : Prisma.sql`TRUE`;
}

/**
 * Chunks with their document and invoice. A page passage belongs to an invoice when exactly
 * one invoice of the document spans that page; otherwise (several invoices on one sheet, or
 * none) it stands for the document alone.
 */
const CHUNKS = Prisma.sql`
  document_chunks c
  JOIN documents d ON d.id = c.document_id
  LEFT JOIN LATERAL (
    SELECT CASE WHEN count(*) = 1 THEN (array_agg(p.id))[1] END AS id
    FROM invoices p
    WHERE c.kind = 'PAGE' AND p.document_id = c.document_id
      AND c.page_number BETWEEN p.page_start AND p.page_end
  ) page_invoice ON true
  LEFT JOIN invoices i ON i.id = COALESCE(c.invoice_id, page_invoice.id)`;

const CANDIDATE_COLUMNS = Prisma.sql`
  c.id::text AS "chunkId", c.document_id::text AS "documentId", i.id::text AS "invoiceId"`;

function vectorLiteral(vector: number[]): string {
  return `[${vector.join(',')}]`;
}

export function createPrismaSearchRepository(prisma: PrismaClient): SearchRepository {
  return {
    keywordCandidates(q, filters, limit) {
      return prisma.$queryRaw<Candidate[]>`
        SELECT ${CANDIDATE_COLUMNS}, ts_rank_cd(c.search, q.query)::float8 AS score
        FROM (SELECT ${tsQuery(q)} AS query) q, ${CHUNKS}
        WHERE c.search @@ q.query AND ${filterSql(filters)}
        ORDER BY score DESC, c.id
        LIMIT ${limit}`;
    },

    // Exact (not approximate) nearest neighbours: every match is found, and filters never
    // hide results the way they can with an approximate index. Fast enough for this scale.
    semanticCandidates(vector, filters, limit, minSimilarity) {
      const target = Prisma.sql`${vectorLiteral(vector)}::vector`;
      return prisma.$queryRaw<Candidate[]>`
        SELECT ${CANDIDATE_COLUMNS}, (1 - (c.embedding <=> ${target}))::float8 AS score
        FROM ${CHUNKS}
        WHERE c.embedding IS NOT NULL
          AND (c.embedding <=> ${target}) <= ${1 - minSimilarity}
          AND ${filterSql(filters)}
        ORDER BY c.embedding <=> ${target}, c.id
        LIMIT ${limit}`;
    },

    async filterInvoices(filters, offset, limit) {
      const where = filterSql(filters);
      const [rows, counts] = await prisma.$transaction([
        prisma.$queryRaw<{ invoiceId: string; documentId: string }[]>`
          SELECT i.id::text AS "invoiceId", d.id::text AS "documentId"
          FROM invoices i JOIN documents d ON d.id = i.document_id
          WHERE ${where}
          ORDER BY i.invoice_date DESC NULLS LAST, d.created_at DESC, i.sequence, i.id
          OFFSET ${offset} LIMIT ${limit}`,
        prisma.$queryRaw<{ total: number }[]>`
          SELECT count(*)::int AS total
          FROM invoices i JOIN documents d ON d.id = i.document_id
          WHERE ${where}`,
      ]);
      return {
        total: counts[0]?.total ?? 0,
        refs: rows.map((row) => ({ ...row, chunkId: null, score: null, matchedBy: [] })),
      };
    },

    async hydrate(refs, keywordQuery) {
      if (refs.length === 0) return [];
      const documentIds = [...new Set(refs.map((ref) => ref.documentId))];
      const invoiceIds = refs.flatMap((ref) => (ref.invoiceId ? [ref.invoiceId] : []));
      const chunkIds = refs.flatMap((ref) => (ref.chunkId ? [ref.chunkId] : []));
      const headline =
        keywordQuery === null
          ? Prisma.sql`NULL::text`
          : Prisma.sql`ts_headline('english', c.text, ${tsQuery(keywordQuery)}, ${HEADLINE_OPTIONS})`;

      const [documents, invoices, chunks] = await Promise.all([
        prisma.document.findMany({
          where: { id: { in: documentIds } },
          select: { id: true, originalName: true, status: true },
        }),
        prisma.invoice.findMany({
          where: { id: { in: invoiceIds } },
          select: {
            id: true,
            sequence: true,
            invoiceNumber: true,
            supplierName: true,
            customerName: true,
            invoiceDate: true,
            dueDate: true,
            totalAmount: true,
            currency: true,
            needsReview: true,
          },
        }),
        chunkIds.length === 0
          ? Promise.resolve([])
          : prisma.$queryRaw<
              {
                id: string;
                kind: ChunkKind;
                pageNumber: number | null;
                text: string;
                headline: string | null;
              }[]
            >`
              SELECT c.id::text AS id, c.kind::text AS kind, c.page_number AS "pageNumber",
                     c.text, ${headline} AS headline
              FROM document_chunks c WHERE c.id = ANY(${chunkIds}::uuid[])`,
      ]);

      const documentById = new Map(documents.map((document) => [document.id, document]));
      const invoiceById = new Map(invoices.map((invoice) => [invoice.id, invoice]));
      const chunkById = new Map(chunks.map((chunk) => [chunk.id, chunk]));

      // Rows deleted since ranking (e.g. a document reprocessed meanwhile) are left out.
      return refs.flatMap((ref): SearchResult[] => {
        const document = documentById.get(ref.documentId);
        const invoice = ref.invoiceId ? invoiceById.get(ref.invoiceId) : undefined;
        if (!document || (ref.invoiceId && !invoice)) return [];
        const chunk = ref.chunkId ? chunkById.get(ref.chunkId) : undefined;
        let match: SearchMatch | null = null;
        if (chunk) {
          const highlighted = ref.matchedBy.includes('keyword') && chunk.headline !== null;
          match = {
            kind: chunk.kind,
            pageNumber: chunk.pageNumber,
            ...(highlighted
              ? parseHeadline(chunk.headline as string)
              : { snippet: leadingSnippet(chunk.text), highlights: [] }),
          };
        }
        return [
          {
            documentId: document.id,
            originalName: document.originalName,
            documentStatus: document.status,
            invoice: invoice
              ? {
                  id: invoice.id,
                  sequence: invoice.sequence,
                  invoiceNumber: invoice.invoiceNumber,
                  supplierName: invoice.supplierName,
                  customerName: invoice.customerName,
                  invoiceDate: formatDate(invoice.invoiceDate),
                  dueDate: formatDate(invoice.dueDate),
                  totalAmount: formatAmount(invoice.totalAmount),
                  currency: invoice.currency,
                  needsReview: invoice.needsReview,
                }
              : null,
            score: ref.score,
            matchedBy: ref.matchedBy,
            match,
          },
        ];
      });
    },
  };
}
