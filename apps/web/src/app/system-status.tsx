import { connection } from 'next/server';
import { getApiHealth } from '@/lib/api';

function StatusDot({ up }: { up: boolean }) {
  return (
    <span
      aria-hidden
      className={`inline-block h-2.5 w-2.5 rounded-full ${up ? 'bg-emerald-500' : 'bg-red-500'}`}
    />
  );
}

function Row({ label, up }: { label: string; up: boolean }) {
  return (
    <li className="flex items-center justify-between py-2">
      <span className="capitalize">{label}</span>
      <span className="flex items-center gap-2 text-sm text-zinc-600 dark:text-zinc-400">
        <StatusDot up={up} />
        {up ? 'Up' : 'Down'}
      </span>
    </li>
  );
}

export async function SystemStatus() {
  await connection();
  const result = await getApiHealth();

  return (
    <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
      <Row label="API" up={result.reachable} />
      {result.reachable &&
        Object.entries(result.health.checks).map(([name, status]) => (
          <Row key={name} label={name} up={status === 'up'} />
        ))}
    </ul>
  );
}

export function SystemStatusSkeleton() {
  return <p className="py-2 text-sm text-zinc-500">Checking services…</p>;
}
