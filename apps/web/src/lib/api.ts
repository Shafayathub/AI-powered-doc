import 'server-only';
import { healthResponseSchema, type HealthResponse } from '@repo/shared';

const REQUEST_TIMEOUT_MS = 3_000;

function apiBaseUrl(): string {
  const url = process.env.API_URL;
  if (!url) throw new Error('API_URL is not configured. Set it in the root .env file.');
  return url;
}

export type ApiHealth = { reachable: true; health: HealthResponse } | { reachable: false };

export async function getApiHealth(): Promise<ApiHealth> {
  const baseUrl = apiBaseUrl();
  try {
    const res = await fetch(`${baseUrl}/health`, {
      cache: 'no-store',
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
    return { reachable: true, health: healthResponseSchema.parse(await res.json()) };
  } catch (error) {
    console.error('API health check failed', error);
    return { reachable: false };
  }
}
