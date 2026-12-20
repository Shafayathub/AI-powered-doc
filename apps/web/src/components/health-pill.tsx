'use client';

import { useEffect, useState } from 'react';
import { cx } from './ui';

const HEALTH_POLL_MS = 30_000;

interface Health {
  reachable: boolean;
  health?: { checks: Record<string, 'up' | 'down'> };
}

/** Polls the API health check (database, Redis) so a stopped service is obvious. */
export function HealthPill() {
  const [health, setHealth] = useState<Health>();

  useEffect(() => {
    let cancelled = false;
    const load = () =>
      fetch('/api/health', { cache: 'no-store' })
        .then((response) => response.json() as Promise<Health>)
        .catch((): Health => ({ reachable: false }))
        .then((value) => {
          if (!cancelled) setHealth(value);
        });
    void load();
    const timer = setInterval(load, HEALTH_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  const down = Object.entries(health?.health?.checks ?? {})
    .filter(([, check]) => check !== 'up')
    .map(([name]) => name);
  const up = health?.reachable === true && down.length === 0;
  const label = !health
    ? 'Checking…'
    : !health.reachable
      ? 'API offline'
      : up
        ? 'All systems up'
        : `Down: ${down.join(', ')}`;

  return (
    <span
      className="hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium text-zinc-600 ring-1 ring-zinc-200 md:inline-flex dark:text-zinc-400 dark:ring-zinc-800"
      title="API, database and Redis health"
    >
      <span
        className={cx(
          'size-2 rounded-full',
          !health ? 'bg-zinc-300' : up ? 'bg-emerald-500' : 'bg-red-500',
        )}
      />
      {label}
    </span>
  );
}
