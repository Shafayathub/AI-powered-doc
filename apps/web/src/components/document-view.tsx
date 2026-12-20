'use client';

import {
  ArrowLeft,
  CheckCircle2,
  Clock3,
  FileText,
  ListChecks,
  RotateCcw,
  ScrollText,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import Link from 'next/link';
import { useState } from 'react';
import { ApiError, api, useApi } from '@/lib/client';
import {
  ACTIVE_STATUSES,
  REVIEWABLE_STATUSES,
  STAGE_LABELS,
  formatBytes,
  formatDateTime,
  formatDuration,
  humanize,
} from '@/lib/format';
import type { DocumentDetails, DocumentPage, Invoice, Paged } from '@/lib/types';
import { InvoiceCard } from './invoice-card';
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  IssueList,
  ProgressBar,
  Spinner,
  StatusBadge,
  cx,
} from './ui';

const POLL_MS = 2000;
const PAGE_BATCH = 20;
type Tab = 'invoices' | 'text' | 'history';

function Timeline({ document }: { document: DocumentDetails }) {
  if (document.events.length === 0)
    return <p className="text-sm text-zinc-500">No processing events yet.</p>;
  return (
    <ol className="relative ml-2 border-l border-zinc-200 dark:border-zinc-800">
      {document.events.map((event, index) => {
        const Icon =
          event.status === 'SUCCEEDED'
            ? CheckCircle2
            : event.status === 'FAILED'
              ? XCircle
              : Clock3;
        const color =
          event.status === 'SUCCEEDED'
            ? 'text-emerald-500'
            : event.status === 'FAILED'
              ? 'text-red-500'
              : 'text-sky-500';
        return (
          <li key={index} className="mb-4 ml-5">
            <span className="absolute -left-2.5 grid size-5 place-items-center rounded-full bg-white dark:bg-zinc-900">
              <Icon className={cx('size-4', color)} aria-hidden />
            </span>
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="text-sm font-medium">
                {STAGE_LABELS[event.stage] ?? humanize(event.stage)}
              </span>
              <span className="text-xs text-zinc-500">{event.status.toLowerCase()}</span>
              {event.durationMs !== null && (
                <Badge className="!py-0 text-[10px]">{formatDuration(event.durationMs)}</Badge>
              )}
            </div>
            <p className="text-xs text-zinc-500">{formatDateTime(event.createdAt)}</p>
            {event.message && (
              <p className="mt-0.5 text-sm break-words text-zinc-600 dark:text-zinc-400">
                {event.message}
              </p>
            )}
          </li>
        );
      })}
    </ol>
  );
}

function PagesText({ documentId, total }: { documentId: string; total: number | null }) {
  const [limit, setLimit] = useState(PAGE_BATCH);
  const pages: DocumentPage[] = [];
  // Pages are fetched in batches of up to 100 (the API maximum) and concatenated.
  const batches = Math.ceil(limit / 100);
  const results = [
    useApi<Paged<DocumentPage>>(
      `/documents/${documentId}/pages?limit=${Math.min(limit, 100)}&offset=0`,
    ),
    useApi<Paged<DocumentPage>>(
      batches > 1 ? `/documents/${documentId}/pages?limit=100&offset=100` : null,
    ),
  ];
  for (const result of results) pages.push(...(result.data?.items ?? []));
  const available = results[0].data?.total ?? total ?? 0;

  if (results[0].loading) return <Spinner label="Loading text…" />;
  if (results[0].error) return <Alert>{results[0].error}</Alert>;
  if (pages.length === 0) return <EmptyState icon={FileText} title="No text extracted" />;

  return (
    <div className="flex flex-col gap-4">
      {pages.map((page) => (
        <Card key={`${page.pageNumber}-${page.sheetName}`} className="overflow-hidden">
          <div className="flex flex-wrap items-center gap-2 border-b border-zinc-100 px-4 py-2.5 dark:border-zinc-800">
            <span className="text-sm font-semibold">
              {page.sheetName ? `Sheet “${page.sheetName}”` : `Page ${page.pageNumber}`}
            </span>
            <Badge
              tone={
                page.method === 'OCR' ? 'amber' : page.method === 'TEXT_LAYER' ? 'blue' : 'green'
              }
            >
              {page.method === 'TEXT_LAYER'
                ? 'Text layer'
                : page.method === 'OCR'
                  ? 'OCR'
                  : 'Spreadsheet'}
            </Badge>
            {page.ocrConfidence !== null && (
              <Badge>{Math.round(page.ocrConfidence * 100)}% OCR confidence</Badge>
            )}
            {page.warnings.map((warning) => (
              <Badge key={warning} tone="amber">
                {humanize(warning)}
              </Badge>
            ))}
          </div>
          <pre className="max-h-96 overflow-auto p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap text-zinc-700 dark:text-zinc-300">
            {page.text || '(empty page)'}
          </pre>
        </Card>
      ))}
      {pages.length < available && limit < 200 && (
        <Button
          className="self-center"
          onClick={() => setLimit((value) => Math.min(value + PAGE_BATCH * 5, 200))}
        >
          Show more pages ({pages.length} of {available})
        </Button>
      )}
      {pages.length < available && limit >= 200 && (
        <p className="text-center text-sm text-zinc-500">
          Showing the first {pages.length} of {available} pages. Use the API to read the rest.
        </p>
      )}
    </div>
  );
}

export function DocumentView({ id }: { id: string }) {
  const [tab, setTab] = useState<Tab>('invoices');
  const [busy, setBusy] = useState<'reprocess' | 'approve' | 'revalidate' | null>(null);
  const [notice, setNotice] = useState<{ tone: 'green' | 'red' | 'amber'; text: string } | null>(
    null,
  );
  const [confirmDiscard, setConfirmDiscard] = useState<string | null>(null);

  // Poll while processing; stop once it has finished or the document cannot be loaded.
  const document = useApi<DocumentDetails>(`/documents/${id}`, (data, error) =>
    data ? (ACTIVE_STATUSES.includes(data.status) ? POLL_MS : false) : error ? false : POLL_MS,
  );
  const status = document.data?.status;
  const active = status ? ACTIVE_STATUSES.includes(status) : true;
  const reviewable = status ? REVIEWABLE_STATUSES.includes(status) : false;
  const invoices = useApi<Paged<Invoice>>(
    // The run's completion time is part of the URL, so a reprocessed document never shows the
    // previous run's invoices.
    reviewable
      ? `/documents/${id}/invoices?limit=100&run=${encodeURIComponent(document.data?.processingCompletedAt ?? '')}`
      : null,
    // Corrections are re-validated in the background; poll briefly so the result appears.
    (data) => (data?.items.some((invoice) => invoice.needsReview) ? POLL_MS * 2 : false),
  );

  function refresh() {
    document.reload();
    invoices.reload();
  }

  async function run(action: 'reprocess' | 'approve' | 'revalidate', discardReviewWork = false) {
    setBusy(action);
    setNotice(null);
    try {
      const body = action === 'reprocess' ? { discardReviewWork } : {};
      await api(`/documents/${id}/${action}`, { method: 'POST', body: JSON.stringify(body) });
      setConfirmDiscard(null);
      setNotice({
        tone: 'green',
        text:
          action === 'reprocess'
            ? 'Queued for reprocessing.'
            : action === 'approve'
              ? 'Document approved.'
              : 'Validation queued.',
      });
      refresh();
    } catch (failure) {
      const message = failure instanceof Error ? failure.message : 'Request failed';
      if (
        action === 'reprocess' &&
        failure instanceof ApiError &&
        failure.status === 409 &&
        message.includes('discard')
      ) {
        setConfirmDiscard(message);
      } else {
        setNotice({ tone: 'red', text: message });
      }
    } finally {
      setBusy(null);
    }
  }

  if (document.loading) return <Spinner label="Loading document…" />;
  if (!document.data) {
    return (
      <Card className="p-6">
        <Alert title="Could not load the document">{document.error ?? 'Not found'}</Alert>
        <Link href="/" className="mt-4 inline-flex items-center gap-1 text-sm text-indigo-600">
          <ArrowLeft className="size-4" aria-hidden /> Back to documents
        </Link>
      </Card>
    );
  }

  const data = document.data;
  const documentErrors = data.issues.filter((issue) => issue.severity === 'error');
  const canApproveDocument = reviewable && documentErrors.length > 0 && !data.approvedAt;
  const items = invoices.data?.items ?? [];
  const reviewCount = items.filter((invoice) => invoice.needsReview).length;

  const tabs: { key: Tab; label: string; icon: typeof FileText; count?: number }[] = [
    { key: 'invoices', label: 'Invoices', icon: ListChecks, count: data.invoiceCount },
    { key: 'text', label: 'Extracted text', icon: ScrollText, count: data.pageCount ?? undefined },
    { key: 'history', label: 'Processing history', icon: Clock3, count: data.events.length },
  ];

  return (
    <div className="flex flex-col gap-6">
      <Link
        href="/"
        className="inline-flex w-fit items-center gap-1 text-sm text-zinc-500 transition hover:text-zinc-900 dark:hover:text-white"
      >
        <ArrowLeft className="size-4" aria-hidden /> All documents
      </Link>

      <Card className="overflow-hidden">
        <div className="flex flex-col gap-4 p-5 lg:flex-row lg:items-start lg:justify-between">
          <div className="flex min-w-0 gap-4">
            <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-gradient-to-br from-indigo-500 to-violet-500 text-white shadow-md shadow-indigo-500/30">
              <FileText className="size-6" aria-hidden />
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="truncate text-xl font-bold sm:text-2xl">{data.originalName}</h1>
                <StatusBadge status={data.status} />
              </div>
              <p className="mt-1 text-sm text-zinc-500">
                {[
                  data.kind,
                  formatBytes(data.sizeBytes),
                  data.pageCount !== null
                    ? `${data.pageCount} ${data.pageCount === 1 ? 'page' : 'pages'}`
                    : null,
                  `uploaded ${formatDateTime(data.createdAt)}`,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {canApproveDocument && (
              <Button
                variant="success"
                icon={ShieldCheck}
                busy={busy === 'approve'}
                onClick={() => run('approve')}
              >
                Approve document
              </Button>
            )}
            {reviewable && (
              <Button
                icon={ListChecks}
                busy={busy === 'revalidate'}
                onClick={() => run('revalidate')}
              >
                Re-validate
              </Button>
            )}
            <Button
              variant={status === 'FAILED' ? 'primary' : 'secondary'}
              icon={RotateCcw}
              busy={busy === 'reprocess'}
              disabled={active}
              onClick={() => run('reprocess')}
            >
              Reprocess
            </Button>
          </div>
        </div>

        {active && (
          <div className="border-t border-zinc-100 px-5 py-4 dark:border-zinc-800">
            <div className="mb-2 flex justify-between text-sm">
              <span className="font-medium">
                {status === 'QUEUED' ? 'Waiting for a worker…' : 'Processing…'}
              </span>
              {data.pageCount ? (
                <span className="text-zinc-500 tabular-nums">
                  {data.processedPages} / {data.pageCount} pages
                </span>
              ) : null}
            </div>
            <ProgressBar value={data.processedPages} max={data.pageCount} />
          </div>
        )}

        {reviewable && (
          <div className="grid grid-cols-3 divide-x divide-zinc-100 border-t border-zinc-100 dark:divide-zinc-800 dark:border-zinc-800">
            {[
              { label: 'Invoices', value: data.invoiceCount },
              { label: 'Need review', value: data.reviewCount },
              {
                label: 'Processing time',
                value:
                  data.processingStartedAt && data.processingCompletedAt
                    ? formatDuration(
                        new Date(data.processingCompletedAt).getTime() -
                          new Date(data.processingStartedAt).getTime(),
                      )
                    : '—',
              },
            ].map((stat) => (
              <div key={stat.label} className="px-4 py-3 text-center sm:px-5">
                <p className="text-lg font-semibold tabular-nums sm:text-xl">{stat.value}</p>
                <p className="text-xs text-zinc-500">{stat.label}</p>
              </div>
            ))}
          </div>
        )}
      </Card>

      {notice && <Alert tone={notice.tone}>{notice.text}</Alert>}
      {confirmDiscard && (
        <Alert tone="amber" title="Reprocessing will discard review work">
          <p>{confirmDiscard.replace(/ Send \{.*$/, '')}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button
              variant="danger"
              icon={RotateCcw}
              busy={busy === 'reprocess'}
              onClick={() => run('reprocess', true)}
            >
              Discard and reprocess
            </Button>
            <Button variant="ghost" onClick={() => setConfirmDiscard(null)}>
              Keep my changes
            </Button>
          </div>
        </Alert>
      )}

      {status === 'FAILED' && (
        <Alert title={`Processing failed${data.errorCode ? ` · ${data.errorCode}` : ''}`}>
          {data.errorMessage ?? 'The document could not be processed.'} You can fix the file and
          upload it again, or reprocess it.
        </Alert>
      )}

      {(data.issues.length > 0 || data.extractionWarnings.length > 0) && (
        <Card className="flex flex-col gap-3 p-4">
          <h2 className="text-sm font-semibold">Document checks</h2>
          {data.approvedAt && (
            <Alert tone="blue" title="Approved by a reviewer">
              {formatDateTime(data.approvedAt)}
              {data.approvalNote ? ` · “${data.approvalNote}”` : ''}
            </Alert>
          )}
          <IssueList issues={data.issues} />
          {data.extractionWarnings.length > 0 && (
            <p className="text-xs text-zinc-500">
              Extraction notes: {data.extractionWarnings.map(humanize).join(', ')}
            </p>
          )}
        </Card>
      )}

      <div
        className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-zinc-200 dark:border-zinc-800"
        role="tablist"
      >
        {tabs.map(({ key, label, icon: Icon, count }) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={cx(
              '-mb-px flex items-center gap-2 border-b-2 px-3 py-2.5 text-sm font-medium whitespace-nowrap transition',
              tab === key
                ? 'border-indigo-500 text-indigo-700 dark:text-indigo-300'
                : 'border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200',
            )}
          >
            <Icon className="size-4" aria-hidden />
            {label}
            {count !== undefined && <Badge className="!py-0">{count}</Badge>}
          </button>
        ))}
      </div>

      {tab === 'invoices' && (
        <div className="flex flex-col gap-4">
          {active && <Spinner label="Invoices appear when processing finishes…" />}
          {status === 'FAILED' && (
            <EmptyState icon={XCircle} title="No invoices: processing failed" />
          )}
          {reviewable && invoices.loading && <Spinner label="Loading invoices…" />}
          {invoices.error && <Alert>{invoices.error}</Alert>}
          {reviewable && invoices.data && items.length === 0 && (
            <EmptyState icon={FileText} title="No invoices found in this document">
              It may not be an invoice. See the extracted text tab.
            </EmptyState>
          )}
          {reviewCount > 0 && (
            <p className="text-sm text-amber-700 dark:text-amber-400">
              {reviewCount} of {items.length} invoices need review. Correct the values or approve
              them as they are.
            </p>
          )}
          {items.map((invoice) => (
            <InvoiceCard
              key={invoice.id}
              invoice={invoice}
              editable={reviewable}
              onChanged={refresh}
            />
          ))}
          {invoices.data && invoices.data.total > items.length && (
            <p className="text-center text-sm text-zinc-500">
              Showing {items.length} of {invoices.data.total} invoices. Use search to find a
              specific one.
            </p>
          )}
        </div>
      )}
      {tab === 'text' &&
        (active ? (
          <Spinner label="Text appears when processing finishes…" />
        ) : (
          <PagesText documentId={id} total={data.pageCount} />
        ))}
      {tab === 'history' && (
        <Card className="p-5">
          <Timeline document={data} />
        </Card>
      )}
    </div>
  );
}
