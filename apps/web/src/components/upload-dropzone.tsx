'use client';

import { CheckCircle2, CloudUpload, FileWarning, X } from 'lucide-react';
import Link from 'next/link';
import { useRef, useState, type DragEvent } from 'react';
import { api } from '@/lib/client';
import { formatBytes } from '@/lib/format';
import type { UploadResult } from '@/lib/types';
import { Alert, Button, cx } from './ui';

const ACCEPT = '.pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv';
const MAX_FILES_PER_REQUEST = 20;
const FORMATS = ['PDF', 'JPG', 'PNG', 'TIFF', 'XLSX', 'XLS', 'CSV'];

export function UploadDropzone({ onUploaded }: { onUploaded: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<UploadResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  function addFiles(list: FileList | null) {
    if (!list) return;
    const incoming = Array.from(list);
    setFiles((current) => {
      const seen = new Set(current.map((file) => `${file.name}:${file.size}`));
      return [...current, ...incoming.filter((file) => !seen.has(`${file.name}:${file.size}`))];
    });
    setResult(null);
    setError(null);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    addFiles(event.dataTransfer.files);
  }

  async function upload() {
    setBusy(true);
    setError(null);
    const combined: UploadResult = { accepted: [], rejected: [] };
    try {
      for (let start = 0; start < files.length; start += MAX_FILES_PER_REQUEST) {
        const form = new FormData();
        for (const file of files.slice(start, start + MAX_FILES_PER_REQUEST))
          form.append('files', file);
        try {
          const batch = await api<UploadResult>('/documents', { method: 'POST', body: form });
          combined.accepted.push(...batch.accepted);
          combined.rejected.push(...batch.rejected);
        } catch (failure) {
          // 422 means every file in the batch was rejected; the body still lists why.
          const message = failure instanceof Error ? failure.message : 'Upload failed';
          if (combined.accepted.length === 0 && combined.rejected.length === 0) setError(message);
          else combined.rejected.push({ originalName: 'Batch', code: 'UPLOAD_FAILED', message });
        }
      }
      setResult(combined);
      if (combined.accepted.length > 0) {
        setFiles([]);
        onUploaded();
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div
        role="button"
        tabIndex={0}
        aria-label="Choose documents to upload"
        onClick={() => input.current?.click()}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            input.current?.click();
          }
        }}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={cx(
          'group relative flex cursor-pointer flex-col items-center justify-center gap-3 overflow-hidden rounded-2xl border-2 border-dashed px-6 py-10 text-center transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500',
          dragging
            ? 'border-indigo-500 bg-indigo-50/80 dark:bg-indigo-950/40'
            : 'border-zinc-300 bg-white/60 hover:border-indigo-400 hover:bg-indigo-50/40 dark:border-zinc-700 dark:bg-zinc-900/40 dark:hover:bg-indigo-950/20',
        )}
      >
        <div className="grid size-14 place-items-center rounded-2xl bg-gradient-to-br from-indigo-500 to-violet-500 text-white shadow-lg shadow-indigo-500/30 transition group-hover:scale-105">
          <CloudUpload className="size-7" aria-hidden />
        </div>
        <div>
          <p className="text-base font-semibold">
            Drop invoices here, or{' '}
            <span className="text-indigo-600 dark:text-indigo-400">browse</span>
          </p>
          <p className="mt-1 text-sm text-zinc-500">Several files at once · up to 50 MB each</p>
        </div>
        <div className="flex flex-wrap justify-center gap-1.5">
          {FORMATS.map((format) => (
            <span
              key={format}
              className="rounded-md bg-zinc-100 px-2 py-0.5 font-mono text-[11px] font-medium text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"
            >
              {format}
            </span>
          ))}
        </div>
        <input
          ref={input}
          type="file"
          multiple
          accept={ACCEPT}
          className="sr-only"
          tabIndex={-1}
          onChange={(event) => {
            addFiles(event.target.files);
            event.target.value = '';
          }}
        />
      </div>

      {files.length > 0 && (
        <div className="flex flex-col gap-3">
          <ul className="flex max-h-52 flex-col divide-y divide-zinc-100 overflow-y-auto rounded-xl border border-zinc-200 bg-white dark:divide-zinc-800 dark:border-zinc-800 dark:bg-zinc-900">
            {files.map((file, index) => (
              <li
                key={`${file.name}-${file.size}`}
                className="flex items-center gap-3 px-3 py-2 text-sm"
              >
                <span className="min-w-0 flex-1 truncate font-medium">{file.name}</span>
                <span className="shrink-0 text-xs text-zinc-500">{formatBytes(file.size)}</span>
                <button
                  type="button"
                  aria-label={`Remove ${file.name}`}
                  onClick={() =>
                    setFiles((current) => current.filter((_, position) => position !== index))
                  }
                  className="rounded-md p-1 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800"
                >
                  <X className="size-4" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button variant="ghost" onClick={() => setFiles([])} disabled={busy}>
              Clear
            </Button>
            <Button variant="primary" icon={CloudUpload} busy={busy} onClick={upload}>
              Upload {files.length} {files.length === 1 ? 'file' : 'files'}
            </Button>
          </div>
        </div>
      )}

      {error && <Alert title="Upload failed">{error}</Alert>}

      {result && (
        <div className="flex flex-col gap-2" aria-live="polite">
          {result.accepted.length > 0 && (
            <Alert tone="green" title={`${result.accepted.length} queued for processing`}>
              <span className="flex flex-wrap gap-x-3 gap-y-1">
                {result.accepted.map((document) => (
                  <Link
                    key={document.id}
                    href={`/documents/${document.id}`}
                    className="underline underline-offset-2"
                  >
                    {document.originalName}
                  </Link>
                ))}
              </span>
            </Alert>
          )}
          {result.rejected.length > 0 && (
            <Alert tone="amber" title={`${result.rejected.length} rejected`}>
              <ul className="flex flex-col gap-0.5">
                {result.rejected.map((file, index) => (
                  <li key={`${file.originalName}-${index}`} className="flex gap-1.5">
                    <FileWarning className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                    <span>
                      <strong>{file.originalName}</strong>: {file.message}
                    </span>
                  </li>
                ))}
              </ul>
            </Alert>
          )}
        </div>
      )}
      {!result && !error && files.length === 0 && (
        <p className="flex items-center gap-1.5 text-xs text-zinc-500">
          <CheckCircle2 className="size-3.5 text-emerald-500" aria-hidden />
          Files are checked by content, not extension. Scans are OCR’d automatically.
        </p>
      )}
    </div>
  );
}
