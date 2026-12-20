'use client';

import { useCallback, useEffect, useState } from 'react';

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/** Calls the REST API through the app's server-side proxy (which adds the API key). */
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (typeof init.body === 'string') headers.set('content-type', 'application/json');
  const response = await fetch(`/api/v1${path}`, { ...init, headers, cache: 'no-store' });
  const body = (await response.json().catch(() => null)) as { error?: { message?: string } } | null;
  if (!response.ok) {
    throw new ApiError(
      response.status,
      body?.error?.message ?? `Request failed (${response.status})`,
    );
  }
  return body as T;
}

type Refresh<T> =
  number | false | ((data: T | undefined, error: string | undefined) => number | false);

/**
 * Loads `path` (null = don't load) and reloads it every `refresh` ms while that is a number.
 * The previous data stays on screen during reloads, so polling never flickers.
 */
export function useApi<T>(path: string | null, refresh: Refresh<T> = false) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    api<T>(path, { signal: controller.signal }).then(
      (data) => setState({ path, data }),
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const message = error instanceof Error ? error.message : 'Request failed';
        setState((previous) => ({
          path,
          data: previous.path === path ? previous.data : undefined,
          error: message,
        }));
      },
    );
    return () => controller.abort();
  }, [path, tick]);

  const current = state.path === path;
  const data = current ? state.data : undefined;
  const error = current ? state.error : undefined;
  const interval = typeof refresh === 'function' ? refresh(data, error) : refresh;

  useEffect(() => {
    if (!interval) return;
    const timer = setInterval(() => setTick((value) => value + 1), interval);
    return () => clearInterval(timer);
  }, [interval]);

  const reload = useCallback(() => setTick((value) => value + 1), []);
  return {
    data,
    error,
    loading: Boolean(path) && !data && !error,
    reload,
  };
}
