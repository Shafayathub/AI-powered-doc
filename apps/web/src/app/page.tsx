import { Suspense } from 'react';
import { SystemStatus, SystemStatusSkeleton } from './system-status';

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-8 px-6 py-16">
      <header className="flex flex-col gap-2">
        <h1 className="text-3xl font-semibold tracking-tight">Document Intelligence</h1>
        <p className="text-zinc-600 dark:text-zinc-400">
          Upload invoices, receipts and spreadsheets to extract and validate invoice data.
        </p>
      </header>

      <section
        aria-labelledby="system-status-heading"
        className="rounded-xl border border-zinc-200 p-6 dark:border-zinc-800"
      >
        <h2 id="system-status-heading" className="mb-2 text-lg font-medium">
          System status
        </h2>
        <Suspense fallback={<SystemStatusSkeleton />}>
          <SystemStatus />
        </Suspense>
      </section>
    </main>
  );
}
