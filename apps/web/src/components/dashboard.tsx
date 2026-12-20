'use client';

import {
  AlertTriangle,
  CheckCircle2,
  FileStack,
  Loader2,
  XCircle,
  type LucideIcon,
} from 'lucide-react';
import { useState } from 'react';
import { useApi } from '@/lib/client';
import { ACTIVE_STATUSES } from '@/lib/format';
import type { DocumentStatus, DocumentSummary, Paged } from '@/lib/types';
import { DocumentsTable } from './documents-table';
import { Card, cx } from './ui';
import { UploadDropzone } from './upload-dropzone';

const PAGE_SIZE = 20;
const POLL_MS = 2000;
const IDLE_POLL_MS = 15000;

function Stat({
  label,
  value,
  icon: Icon,
  tone,
}: {
  label: string;
  value: number | undefined;
  icon: LucideIcon;
  tone: string;
}) {
  return (
    <Card className="flex items-center gap-3 p-4">
      <span className={cx('grid size-10 shrink-0 place-items-center rounded-xl', tone)}>
        <Icon className="size-5" aria-hidden />
      </span>
      <div className="min-w-0">
        <p className="text-2xl leading-none font-semibold tabular-nums">{value ?? '–'}</p>
        <p className="mt-1 truncate text-xs text-zinc-500">{label}</p>
      </div>
    </Card>
  );
}

function useCount(status?: DocumentStatus) {
  const query = status ? `?status=${status}&limit=1` : '?limit=1';
  return useApi<Paged<DocumentSummary>>(`/documents${query}`, IDLE_POLL_MS / 3).data?.total;
}

export function Dashboard() {
  const [status, setStatus] = useState<DocumentStatus | 'ALL'>('ALL');
  const [page, setPage] = useState(0);
  const query = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
  if (status !== 'ALL') query.set('status', status);

  const documents = useApi<Paged<DocumentSummary>>(`/documents?${query}`, (data) =>
    data?.items.some((document) => ACTIVE_STATUSES.includes(document.status))
      ? POLL_MS
      : IDLE_POLL_MS,
  );
  const total = useCount();
  const processing = (useCount('PROCESSING') ?? 0) + (useCount('QUEUED') ?? 0);
  const review = useCount('NEEDS_REVIEW');
  const completed = useCount('COMPLETED');
  const failed = useCount('FAILED');

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-2">
        <h1 className="bg-gradient-to-r from-zinc-900 via-indigo-800 to-violet-700 bg-clip-text text-3xl font-bold tracking-tight text-transparent sm:text-4xl dark:from-white dark:via-indigo-200 dark:to-violet-300">
          Invoice intelligence
        </h1>
        <p className="max-w-2xl text-zinc-600 dark:text-zinc-400">
          Upload PDFs, scans, photos and spreadsheets. Text is read or OCR’d, invoice fields are
          extracted by an LLM that is never allowed to invent values, and every invoice is validated
          before it is trusted.
        </p>
      </header>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <Stat
          label="Documents"
          value={total}
          icon={FileStack}
          tone="bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300"
        />
        <Stat
          label="In progress"
          value={processing}
          icon={Loader2}
          tone="bg-sky-50 text-sky-600 dark:bg-sky-950 dark:text-sky-300"
        />
        <Stat
          label="Needs review"
          value={review}
          icon={AlertTriangle}
          tone="bg-amber-50 text-amber-600 dark:bg-amber-950 dark:text-amber-300"
        />
        <Stat
          label="Completed"
          value={completed}
          icon={CheckCircle2}
          tone="bg-emerald-50 text-emerald-600 dark:bg-emerald-950 dark:text-emerald-300"
        />
        <Stat
          label="Failed"
          value={failed}
          icon={XCircle}
          tone="bg-red-50 text-red-600 dark:bg-red-950 dark:text-red-300"
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)] xl:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
        <Card className="h-fit p-4 sm:p-5 lg:sticky lg:top-24">
          <h2 className="mb-4 text-lg font-semibold">Upload documents</h2>
          <UploadDropzone
            onUploaded={() => {
              setStatus('ALL');
              setPage(0);
              documents.reload();
            }}
          />
        </Card>
        <Card className="min-w-0 overflow-hidden">
          <DocumentsTable
            data={documents.data}
            loading={documents.loading}
            error={documents.error}
            status={status}
            onStatus={(value) => {
              setStatus(value);
              setPage(0);
            }}
            page={page}
            pageSize={PAGE_SIZE}
            onPage={setPage}
            onReload={documents.reload}
          />
        </Card>
      </div>
    </div>
  );
}
