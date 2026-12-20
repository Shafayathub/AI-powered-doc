'use client';

import {
  ChevronLeft,
  ChevronRight,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  Inbox,
  RefreshCw,
} from 'lucide-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import type { DocumentKind, DocumentStatus, DocumentSummary } from '@/lib/types';
import { ACTIVE_STATUSES, STATUS_LABELS, formatBytes, timeAgo } from '@/lib/format';
import { Badge, Button, EmptyState, ProgressBar, Spinner, StatusBadge, cx } from './ui';

const KIND_ICONS: Record<DocumentKind, typeof FileText> = {
  PDF: FileText,
  IMAGE: ImageIcon,
  SPREADSHEET: FileSpreadsheet,
  CSV: FileSpreadsheet,
};

export const STATUS_FILTERS: (DocumentStatus | 'ALL')[] = [
  'ALL',
  'QUEUED',
  'PROCESSING',
  'NEEDS_REVIEW',
  'COMPLETED',
  'FAILED',
];

function Progress({ document }: { document: DocumentSummary }) {
  if (document.status === 'QUEUED') return <span className="text-xs text-zinc-500">Waiting…</span>;
  if (document.status === 'PROCESSING') {
    return (
      <div className="flex w-full max-w-40 flex-col gap-1">
        <ProgressBar value={document.processedPages} max={document.pageCount} />
        <span className="text-xs text-zinc-500">
          {document.pageCount
            ? `${document.processedPages} / ${document.pageCount} pages`
            : 'Reading…'}
        </span>
      </div>
    );
  }
  if (document.status === 'FAILED') {
    return (
      <span className="text-xs font-medium text-red-600 dark:text-red-400">
        {document.errorCode ?? 'Failed'}
      </span>
    );
  }
  return (
    <span className="text-xs text-zinc-600 dark:text-zinc-400">
      {document.invoiceCount} {document.invoiceCount === 1 ? 'invoice' : 'invoices'}
      {document.reviewCount > 0 && (
        <span className="text-amber-700 dark:text-amber-400">
          {' '}
          · {document.reviewCount} to review
        </span>
      )}
    </span>
  );
}

export function DocumentsTable({
  data,
  loading,
  error,
  status,
  onStatus,
  page,
  pageSize,
  onPage,
  onReload,
}: {
  data?: { total: number; items: DocumentSummary[] };
  loading: boolean;
  error?: string;
  status: DocumentStatus | 'ALL';
  onStatus: (status: DocumentStatus | 'ALL') => void;
  page: number;
  pageSize: number;
  onPage: (page: number) => void;
  onReload: () => void;
}) {
  const router = useRouter();
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const active = data?.items.some((document) => ACTIVE_STATUSES.includes(document.status)) ?? false;

  return (
    <div className="flex flex-col">
      <div className="flex flex-col gap-3 border-b border-zinc-200/80 p-4 sm:flex-row sm:items-center sm:justify-between dark:border-zinc-800">
        <div className="flex items-center gap-2">
          <h2 className="text-lg font-semibold">Documents</h2>
          <Badge>{total}</Badge>
          {active && (
            <span className="flex items-center gap-1.5 text-xs text-sky-600 dark:text-sky-400">
              <span className="relative flex size-2">
                <span className="absolute inline-flex size-full animate-ping rounded-full bg-sky-400 opacity-75" />
                <span className="relative inline-flex size-2 rounded-full bg-sky-500" />
              </span>
              Live
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <div
            className="-mx-1 flex gap-1 overflow-x-auto px-1 pb-1 sm:pb-0"
            role="tablist"
            aria-label="Filter by status"
          >
            {STATUS_FILTERS.map((value) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={status === value}
                onClick={() => onStatus(value)}
                className={cx(
                  'rounded-lg px-2.5 py-1 text-xs font-medium whitespace-nowrap transition',
                  status === value
                    ? 'bg-zinc-900 text-white dark:bg-white dark:text-zinc-900'
                    : 'text-zinc-600 hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-zinc-800',
                )}
              >
                {value === 'ALL' ? 'All' : STATUS_LABELS[value]}
              </button>
            ))}
          </div>
          <Button
            variant="ghost"
            icon={RefreshCw}
            onClick={onReload}
            aria-label="Refresh"
            className="px-2"
          />
        </div>
      </div>

      {error && !data && <p className="p-6 text-sm text-red-600">{error}</p>}
      {loading && <Spinner label="Loading documents…" />}
      {data && data.items.length === 0 && (
        <EmptyState
          icon={Inbox}
          title={
            status === 'ALL'
              ? 'No documents yet'
              : `No ${STATUS_LABELS[status].toLowerCase()} documents`
          }
        >
          {status === 'ALL'
            ? 'Upload invoices, receipts or spreadsheets above to get started.'
            : 'Try another filter.'}
        </EmptyState>
      )}

      {data && data.items.length > 0 && (
        <>
          {/* Cards on small screens */}
          <ul className="flex flex-col divide-y divide-zinc-100 md:hidden dark:divide-zinc-800">
            {data.items.map((document) => {
              const Icon = KIND_ICONS[document.kind];
              return (
                <li key={document.id}>
                  <Link
                    href={`/documents/${document.id}`}
                    className="flex gap-3 p-4 transition hover:bg-zinc-50 dark:hover:bg-zinc-800/50"
                  >
                    <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
                      <Icon className="size-5" aria-hidden />
                    </span>
                    <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                      <div className="flex items-start justify-between gap-2">
                        <span className="truncate font-medium">{document.originalName}</span>
                        <StatusBadge status={document.status} />
                      </div>
                      <Progress document={document} />
                      <span className="text-xs text-zinc-500">
                        {formatBytes(document.sizeBytes)} · {timeAgo(document.createdAt)}
                      </span>
                    </div>
                  </Link>
                </li>
              );
            })}
          </ul>

          {/* Table on larger screens */}
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full text-left text-sm">
              <thead className="text-xs tracking-wide text-zinc-500 uppercase">
                <tr className="border-b border-zinc-100 dark:border-zinc-800">
                  <th className="px-4 py-3 font-medium">File</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 font-medium">Progress / result</th>
                  <th className="px-4 py-3 font-medium">Size</th>
                  <th className="px-4 py-3 text-right font-medium">Uploaded</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                {data.items.map((document) => {
                  const Icon = KIND_ICONS[document.kind];
                  const href = `/documents/${document.id}`;
                  return (
                    <tr
                      key={document.id}
                      onClick={() => router.push(href)}
                      className="cursor-pointer transition hover:bg-indigo-50/40 dark:hover:bg-zinc-800/50"
                    >
                      <td className="max-w-xs px-4 py-3">
                        <Link
                          href={href}
                          className="flex items-center gap-3"
                          onClick={(event) => event.stopPropagation()}
                        >
                          <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
                            <Icon className="size-4.5" aria-hidden />
                          </span>
                          <span className="truncate font-medium hover:underline">
                            {document.originalName}
                          </span>
                        </Link>
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge status={document.status} />
                      </td>
                      <td className="px-4 py-3">
                        <Progress document={document} />
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap text-zinc-500">
                        {formatBytes(document.sizeBytes)}
                      </td>
                      <td className="px-4 py-3 text-right whitespace-nowrap text-zinc-500">
                        {timeAgo(document.createdAt)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {pages > 1 && (
            <div className="flex items-center justify-between border-t border-zinc-100 px-4 py-3 text-sm dark:border-zinc-800">
              <span className="text-zinc-500">
                Page {page + 1} of {pages}
              </span>
              <div className="flex gap-2">
                <Button icon={ChevronLeft} disabled={page === 0} onClick={() => onPage(page - 1)}>
                  Previous
                </Button>
                <Button disabled={page + 1 >= pages} onClick={() => onPage(page + 1)}>
                  Next <ChevronRight className="size-4" aria-hidden />
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
