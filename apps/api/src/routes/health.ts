import { Router } from 'express';
import type { DependencyStatus, HealthResponse } from '@repo/shared';

export interface HealthCheck {
  name: string;
  check: () => Promise<unknown>;
}

const CHECK_TIMEOUT_MS = 2_000;

async function runCheck({ check }: HealthCheck): Promise<DependencyStatus> {
  let timer: NodeJS.Timeout | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error('Health check timed out')), CHECK_TIMEOUT_MS);
  });
  try {
    await Promise.race([check(), timeout]);
    return 'up';
  } catch {
    return 'down';
  } finally {
    clearTimeout(timer);
  }
}

export function createHealthRouter(checks: readonly HealthCheck[]): Router {
  const router = Router();

  router.get('/health', async (_req, res) => {
    const statuses = await Promise.all(checks.map(runCheck));
    const body: HealthResponse = {
      status: statuses.every((status) => status === 'up') ? 'ok' : 'degraded',
      checks: Object.fromEntries(checks.map((c, i) => [c.name, statuses[i] ?? 'down'])),
    };
    res.status(body.status === 'ok' ? 200 : 503).json(body);
  });

  return router;
}
