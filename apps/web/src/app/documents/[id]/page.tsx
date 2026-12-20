import { Suspense } from 'react';
import { DocumentView } from '@/components/document-view';
import { Spinner } from '@/components/ui';

async function Loader({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <DocumentView key={id} id={id} />;
}

export default function DocumentPage({ params }: PageProps<'/documents/[id]'>) {
  return (
    <Suspense fallback={<Spinner label="Loading document…" />}>
      <Loader params={params} />
    </Suspense>
  );
}
