import request from 'supertest';
import { describe, expect, it } from 'vitest';
import { createTestContext } from './helpers.js';
import type { HealthCheck } from '../src/routes/health.js';

async function buildTestApp(healthChecks: HealthCheck[] = []) {
  return (await createTestContext({ healthChecks })).app;
}

const up = async () => undefined;
const down = async () => {
  throw new Error('connection refused');
};

describe('GET /health', () => {
  it('returns 200 and ok when every dependency is up', async () => {
    const app = await buildTestApp([
      { name: 'database', check: up },
      { name: 'redis', check: up },
    ]);

    const res = await request(app).get('/health');

    expect(res.status).toBe(200);
    expect(res.body).toEqual({ status: 'ok', checks: { database: 'up', redis: 'up' } });
  });

  it('returns 503 and degraded when a dependency is down', async () => {
    const app = await buildTestApp([
      { name: 'database', check: up },
      { name: 'redis', check: down },
    ]);

    const res = await request(app).get('/health');

    expect(res.status).toBe(503);
    expect(res.body).toEqual({ status: 'degraded', checks: { database: 'up', redis: 'down' } });
  });

  it('does not require an API key', async () => {
    const res = await request(await buildTestApp()).get('/health');
    expect(res.status).toBe(200);
  });
});
