import type { Metadata } from 'next';
import { Suspense } from 'react';
import { SearchView } from '@/components/search-view';
import { Spinner } from '@/components/ui';

export const metadata: Metadata = { title: 'Search · DocIntel' };

export default function SearchPage() {
  return (
    <Suspense fallback={<Spinner label="Loading search…" />}>
      <SearchView />
    </Suspense>
  );
}
