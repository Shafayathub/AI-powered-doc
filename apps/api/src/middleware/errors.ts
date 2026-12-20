import type { ErrorRequestHandler, RequestHandler } from 'express';
import { HttpError } from '../http-error.js';

export const notFoundHandler: RequestHandler = (_req, res) => {
  res.status(404).json({ error: { message: 'Not found' } });
};

function statusOf(err: unknown): number {
  if (typeof err === 'object' && err !== null && 'status' in err) {
    const { status } = err;
    if (typeof status === 'number' && status >= 400 && status <= 599) return status;
  }
  return 500;
}

export const errorHandler: ErrorRequestHandler = (err: unknown, req, res, next) => {
  if (res.headersSent) {
    next(err);
    return;
  }
  const status = statusOf(err);
  if (status >= 500) {
    req.log.error({ err }, 'Unhandled request error');
  } else {
    req.log.warn({ err }, 'Client request error');
  }
  // HttpError messages are written for clients (e.g. "the queue is unavailable; try again
  // shortly"); other 5xx errors may carry internals and are never echoed.
  const message =
    err instanceof HttpError || (status < 500 && err instanceof Error)
      ? err.message
      : 'Internal server error';
  res.status(status).json({ error: { message } });
};
