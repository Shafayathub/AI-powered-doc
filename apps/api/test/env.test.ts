import { describe, expect, it } from 'vitest';
import { loadEnv } from '../src/config/env.js';

const valid = {
  API_KEY: 'a-sufficiently-long-key',
  DATABASE_URL: 'postgresql://u:p@localhost:5432/db',
  REDIS_URL: 'redis://localhost:6379',
};

describe('loadEnv', () => {
  it('applies defaults for optional settings', () => {
    const env = loadEnv(valid);
    expect(env.API_PORT).toBe(4000);
    expect(env.CORS_ORIGIN).toBe('http://localhost:3000');
  });

  it('rejects a short API key', () => {
    expect(() => loadEnv({ ...valid, API_KEY: 'short' })).toThrow(/API_KEY/);
  });

  it('rejects the placeholder key from .env.example', () => {
    expect(() => loadEnv({ ...valid, API_KEY: 'change-me-to-a-long-random-string' })).toThrow(
      /placeholder/,
    );
  });

  it('normalises the CORS origin so it matches the browser Origin header', () => {
    expect(loadEnv({ ...valid, CORS_ORIGIN: 'http://localhost:3000/' }).CORS_ORIGIN).toBe(
      'http://localhost:3000',
    );
  });

  it('rejects a missing database URL', () => {
    const { DATABASE_URL: _omit, ...rest } = valid;
    expect(() => loadEnv(rest)).toThrow(/DATABASE_URL/);
  });
});
