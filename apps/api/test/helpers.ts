import { pino } from 'pino';
import { createApp } from '../src/app.js';
import type { HealthCheck } from '../src/routes/health.js';

export const TEST_API_KEY = 'test-api-key-0123456789';

export function buildTestApp(healthChecks: HealthCheck[] = []) {
  return createApp({
    apiKey: TEST_API_KEY,
    corsOrigin: 'http://localhost:3000',
    healthChecks,
    logger: pino({ level: 'silent' }),
  });
}
