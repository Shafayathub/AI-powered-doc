import { createApp } from './app.js';
import { loadEnv } from './config/env.js';
import { createDependencies } from './infra/dependencies.js';
import { createLogger } from './logger.js';

const SHUTDOWN_TIMEOUT_MS = 10_000;

const env = loadEnv();
const logger = createLogger(env.LOG_LEVEL);
const deps = await createDependencies(env, logger);

const app = createApp({
  apiKey: env.API_KEY,
  corsOrigin: env.CORS_ORIGIN,
  healthChecks: deps.healthChecks,
  documents: {
    repository: deps.repository,
    review: deps.review,
    queue: deps.queue,
    storage: deps.storage,
    maxUploadBytes: env.MAX_UPLOAD_MB * 1024 * 1024,
    maxFilesPerUpload: env.MAX_FILES_PER_UPLOAD,
  },
  search: deps.search,
  logger,
});

const server = app.listen(env.API_PORT, '0.0.0.0', (err?: Error) => {
  if (err) {
    logger.fatal({ err }, 'API failed to start');
    process.exit(1);
  }
  logger.info(`API listening on http://0.0.0.0:${env.API_PORT}`);
});

let shuttingDown = false;
async function shutdown(signal: NodeJS.Signals): Promise<void> {
  if (shuttingDown) return;
  shuttingDown = true;
  logger.info({ signal }, 'Shutting down');

  const forceExit = setTimeout(() => {
    logger.error('Graceful shutdown timed out; forcing exit');
    process.exit(1);
  }, SHUTDOWN_TIMEOUT_MS);
  forceExit.unref();

  await new Promise<void>((resolve) => {
    server.close(() => resolve());
    server.closeIdleConnections();
  });
  await deps.close();
  process.exitCode = 0;
}

process.on('SIGINT', (signal) => void shutdown(signal));
process.on('SIGTERM', (signal) => void shutdown(signal));
