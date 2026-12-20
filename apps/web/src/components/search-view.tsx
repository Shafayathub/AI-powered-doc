'use client';

import {
  Brain,
  FileText,
  Filter,
  Layers,
  Search as SearchIcon,
  SearchX,
  Type,
  X,
} from 'lucide-react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useState, type FormEvent, type ReactNode } from 'react';
import { useApi } from '@/lib/client';
import { formatDate, formatMoney } from '@/lib/format';
import type { SearchMode, SearchResponse, SearchResult } from '@/lib/types';
import { Alert, Badge, Button, Card, EmptyState, Spinner, StatusBadge, cx } from './ui';

const PAGE_SIZE = 20;
const FILTER_KEYS = [
  'supplier',
  'customer',
  'invoiceNumber',
  'currency',
  'dateFrom',
  'dateTo',
  'minTotal',
  'maxTotal',
] as const;
type FilterKey = (typeof FILTER_KEYS)[number];

const MODES: { value: SearchMode; label: string; icon: typeof Brain; hint: string }[] = [
  { value: 'hybrid', label: 'Hybrid', icon: Layers, hint: 'Keywords and meaning combined' },
  { value: 'keyword', label: 'Keyword', icon: Type, hint: 'Exact words, numbers and names' },
  { value: 'semantic', label: 'Semantic', icon: Brain, hint: 'Meaning, across languages' },
];

const FILTER_FIELDS: { key: FilterKey; label: string; type: string; placeholder?: string }[] = [
  { key: 'supplier', label: 'Supplier', type: 'text', placeholder: 'Contains…' },
  { key: 'customer', label: 'Customer', type: 'text', placeholder: 'Contains…' },
  { key: 'invoiceNumber', label: 'Invoice number', type: 'text', placeholder: 'Contains…' },
  { key: 'currency', label: 'Currency', type: 'text', placeholder: 'EUR' },
  { key: 'dateFrom', label: 'Invoice date from', type: 'date' },
  { key: 'dateTo', label: 'Invoice date to', type: 'date' },
  { key: 'minTotal', label: 'Total at least', type: 'text', placeholder: '0.00' },
  { key: 'maxTotal', label: 'Total at most', type: 'text', placeholder: '0.00' },
];

const EXAMPLES = ['office supplies', 'consulting services', 'Büromaterial', 'cloud hosting'];

const inputClass =
  'w-full rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 text-sm outline-none transition focus:border-indigo-400 focus:ring-2 focus:ring-indigo-200 dark:border-zinc-700 dark:bg-zinc-950 dark:focus:ring-indigo-900';

/** Renders the snippet with the API's highlight ranges (UTF-16 offsets) wrapped in <mark>. */
function Snippet({
  text,
  highlights,
}: {
  text: string;
  highlights: { start: number; end: number }[];
}) {
  if (highlights.length === 0) return <>{text}</>;
  const parts: ReactNode[] = [];
  let cursor = 0;
  [...highlights]
    .sort((a, b) => a.start - b.start)
    .forEach((range, index) => {
      if (range.start < cursor) return;
      parts.push(text.slice(cursor, range.start));
      parts.push(<mark key={index}>{text.slice(range.start, range.end)}</mark>);
      cursor = range.end;
    });
  parts.push(text.slice(cursor));
  return <>{parts}</>;
}

function ResultCard({ result }: { result: SearchResult }) {
  const invoice = result.invoice;
  return (
    <Link href={`/documents/${result.documentId}`} className="group block">
      <Card className="p-4 transition group-hover:-translate-y-0.5 group-hover:border-indigo-300 group-hover:shadow-md dark:group-hover:border-indigo-800">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate font-semibold group-hover:text-indigo-700 dark:group-hover:text-indigo-300">
                {invoice
                  ? (invoice.invoiceNumber ?? 'Invoice without number')
                  : result.originalName}
              </h3>
              {invoice?.needsReview && <Badge tone="amber">Needs review</Badge>}
              {result.matchedBy.map((method) => (
                <Badge
                  key={method}
                  tone={method === 'semantic' ? 'indigo' : 'blue'}
                  icon={method === 'semantic' ? Brain : Type}
                >
                  {method}
                </Badge>
              ))}
            </div>
            {invoice ? (
              <p className="mt-1 truncate text-sm text-zinc-600 dark:text-zinc-400">
                {invoice.supplierName ?? 'Unknown supplier'} →{' '}
                {invoice.customerName ?? 'Unknown customer'} · {formatDate(invoice.invoiceDate)}
              </p>
            ) : null}
            <p className="mt-1 flex items-center gap-1.5 truncate text-xs text-zinc-500">
              <FileText className="size-3.5 shrink-0" aria-hidden />
              {result.originalName}
              {result.match?.pageNumber ? ` · page ${result.match.pageNumber}` : ''}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-3 sm:flex-col sm:items-end sm:gap-1.5">
            {invoice && (
              <p className="text-lg font-bold tabular-nums">
                {formatMoney(invoice.totalAmount, invoice.currency)}
              </p>
            )}
            <StatusBadge status={result.documentStatus} />
          </div>
        </div>
        {result.match && (
          <p className="mt-3 line-clamp-3 rounded-xl bg-zinc-50 p-3 text-sm leading-relaxed text-zinc-700 dark:bg-zinc-800/60 dark:text-zinc-300">
            <Snippet text={result.match.snippet} highlights={result.match.highlights} />
          </p>
        )}
        {result.score !== null && (
          <div className="mt-2 flex items-center gap-2 text-xs text-zinc-500">
            <span>Relevance</span>
            <div className="h-1 w-24 overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800">
              <div
                className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-violet-500"
                style={{ width: `${Math.round(Math.min(1, result.score) * 100)}%` }}
              />
            </div>
          </div>
        )}
      </Card>
    </Link>
  );
}

/** Remounts the form when the URL's query or filters change (e.g. Back/Forward), so inputs match results. */
export function SearchView() {
  const params = useSearchParams();
  const formKey = ['q', ...FILTER_KEYS].map((key) => params.get(key) ?? '').join('\u0000');
  return <SearchPanel key={formKey} />;
}

function SearchPanel() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();

  const q = params.get('q') ?? '';
  const requestedMode = params.get('mode');
  const mode: SearchMode = MODES.some((item) => item.value === requestedMode)
    ? (requestedMode as SearchMode)
    : 'hybrid';
  const needsReview = params.get('needsReview') === 'true';
  const page = Math.max(0, Number(params.get('page') ?? 0) || 0);
  const activeFilters = FILTER_KEYS.filter((key) => params.get(key));

  const [draft, setDraft] = useState(q);
  const [filters, setFilters] = useState<Record<FilterKey, string>>(
    () =>
      Object.fromEntries(FILTER_KEYS.map((key) => [key, params.get(key) ?? ''])) as Record<
        FilterKey,
        string
      >,
  );
  const [showFilters, setShowFilters] = useState(activeFilters.length > 0 || needsReview);

  const hasQuery = Boolean(q) || activeFilters.length > 0 || needsReview;
  const apiQuery = new URLSearchParams();
  if (q) apiQuery.set('q', q);
  apiQuery.set('mode', mode);
  for (const key of activeFilters) apiQuery.set(key, params.get(key) as string);
  if (needsReview) apiQuery.set('needsReview', 'true');
  apiQuery.set('limit', String(PAGE_SIZE));
  apiQuery.set('offset', String(page * PAGE_SIZE));
  const { data, error, loading } = useApi<SearchResponse>(hasQuery ? `/search?${apiQuery}` : null);

  function navigate(changes: Record<string, string | null>) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    if (!('page' in changes)) next.delete('page');
    router.replace(`${pathname}?${next}`, { scroll: false });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    navigate({
      q: draft.trim() || null,
      ...Object.fromEntries(FILTER_KEYS.map((key) => [key, filters[key].trim() || null])),
    });
  }

  function clearAll() {
    setDraft('');
    setFilters(
      Object.fromEntries(FILTER_KEYS.map((key) => [key, ''])) as Record<FilterKey, string>,
    );
    router.replace(pathname);
  }

  const pages = data
    ? Math.max(1, Math.ceil(Math.min(data.total, q ? 200 : data.total) / PAGE_SIZE))
    : 1;

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-2">
        <h1 className="bg-gradient-to-r from-zinc-900 via-indigo-800 to-violet-700 bg-clip-text text-3xl font-bold tracking-tight text-transparent sm:text-4xl dark:from-white dark:via-indigo-200 dark:to-violet-300">
          Search documents
        </h1>
        <p className="text-zinc-600 dark:text-zinc-400">
          Find invoices by number, supplier or amount, or describe what you are looking for in any
          language.
        </p>
      </header>

      <Card className="p-4 sm:p-5">
        <form onSubmit={submit} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2 sm:flex-row">
            <div className="relative flex-1">
              <SearchIcon
                className="pointer-events-none absolute top-1/2 left-3.5 size-5 -translate-y-1/2 text-zinc-400"
                aria-hidden
              />
              <input
                type="search"
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                maxLength={300}
                placeholder="e.g. INV-1042, Acme GmbH, “office supplies and toner”"
                aria-label="Search query"
                className="w-full rounded-xl border border-zinc-200 bg-white py-3 pr-3 pl-11 text-base shadow-sm outline-none transition focus:border-indigo-400 focus:ring-4 focus:ring-indigo-100 dark:border-zinc-700 dark:bg-zinc-950 dark:focus:ring-indigo-950"
              />
            </div>
            <div className="flex gap-2">
              <Button
                variant="secondary"
                icon={Filter}
                onClick={() => setShowFilters((open) => !open)}
                aria-expanded={showFilters}
                className="flex-1 sm:flex-none"
              >
                Filters
                {activeFilters.length + (needsReview ? 1 : 0) > 0
                  ? ` (${activeFilters.length + (needsReview ? 1 : 0)})`
                  : ''}
              </Button>
              <Button
                type="submit"
                variant="primary"
                icon={SearchIcon}
                className="flex-1 px-5 sm:flex-none"
              >
                Search
              </Button>
            </div>
          </div>

          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div
              className="grid grid-cols-3 gap-1 rounded-xl bg-zinc-100 p-1 sm:inline-flex dark:bg-zinc-900"
              role="radiogroup"
              aria-label="Search mode"
            >
              {MODES.map(({ value, label, icon: Icon, hint }) => (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={mode === value}
                  title={hint}
                  onClick={() => navigate({ mode: value === 'hybrid' ? null : value })}
                  className={cx(
                    'flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition',
                    mode === value
                      ? 'bg-white text-indigo-700 shadow-sm dark:bg-zinc-800 dark:text-indigo-300'
                      : 'text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-white',
                  )}
                >
                  <Icon className="size-4" aria-hidden />
                  {label}
                </button>
              ))}
            </div>
            <p className="text-xs text-zinc-500">
              {MODES.find((item) => item.value === mode)?.hint}
            </p>
          </div>

          {showFilters && (
            <div className="grid gap-3 rounded-xl border border-zinc-100 bg-zinc-50/60 p-3 sm:grid-cols-2 lg:grid-cols-4 dark:border-zinc-800 dark:bg-zinc-900/40">
              {FILTER_FIELDS.map(({ key, label, type, placeholder }) => (
                <label
                  key={key}
                  className="flex flex-col gap-1 text-xs font-medium text-zinc-600 dark:text-zinc-400"
                >
                  {label}
                  <input
                    type={type}
                    className={inputClass}
                    placeholder={placeholder}
                    inputMode={key === 'minTotal' || key === 'maxTotal' ? 'decimal' : undefined}
                    value={filters[key]}
                    onChange={(event) =>
                      setFilters((current) => ({ ...current, [key]: event.target.value }))
                    }
                  />
                </label>
              ))}
              <label className="flex items-center gap-2 text-sm font-medium sm:col-span-2 lg:col-span-4">
                <input
                  type="checkbox"
                  className="size-4 rounded accent-indigo-600"
                  checked={needsReview}
                  onChange={(event) =>
                    navigate({ needsReview: event.target.checked ? 'true' : null })
                  }
                />
                Only invoices that need review
              </label>
              <div className="flex justify-end gap-2 sm:col-span-2 lg:col-span-4">
                <Button variant="ghost" icon={X} onClick={clearAll}>
                  Clear all
                </Button>
                <Button type="submit" variant="primary">
                  Apply filters
                </Button>
              </div>
            </div>
          )}
        </form>
      </Card>

      {!hasQuery && (
        <Card>
          <EmptyState icon={SearchIcon} title="Search across every processed document">
            <p>Try one of these:</p>
            <div className="mt-3 flex flex-wrap justify-center gap-2">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  type="button"
                  onClick={() => {
                    setDraft(example);
                    navigate({ q: example });
                  }}
                  className="rounded-full bg-indigo-50 px-3 py-1 text-sm font-medium text-indigo-700 transition hover:bg-indigo-100 dark:bg-indigo-950 dark:text-indigo-300"
                >
                  {example}
                </button>
              ))}
            </div>
          </EmptyState>
        </Card>
      )}

      {hasQuery && loading && <Spinner label="Searching…" />}
      {hasQuery && error && <Alert title="Search failed">{error}</Alert>}

      {data && hasQuery && (
        <div className="flex flex-col gap-3" aria-live="polite">
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-zinc-500">
            <span>
              <strong className="text-zinc-900 dark:text-white">{data.total}</strong>
              {data.capped ? '+' : ''} {data.total === 1 ? 'result' : 'results'}
              {q ? ` for “${q}”` : ''} · {data.mode}
            </span>
          </div>
          {data.warnings.map((warning) => (
            <Alert key={warning} tone="amber">
              {warning}
            </Alert>
          ))}
          {data.results.length === 0 ? (
            <Card>
              <EmptyState icon={SearchX} title="No matches">
                Try other words, switch to semantic mode, or remove a filter.
              </EmptyState>
            </Card>
          ) : (
            data.results.map((result) => (
              <ResultCard
                key={`${result.documentId}-${result.invoice?.id ?? 'document'}`}
                result={result}
              />
            ))
          )}
          {pages > 1 && (
            <div className="flex items-center justify-between pt-2 text-sm">
              <span className="text-zinc-500">
                Page {page + 1} of {pages}
              </span>
              <div className="flex gap-2">
                <Button
                  disabled={page === 0}
                  onClick={() => navigate({ page: page - 1 > 0 ? String(page - 1) : null })}
                >
                  Previous
                </Button>
                <Button
                  disabled={page + 1 >= pages}
                  onClick={() => navigate({ page: String(page + 1) })}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
