import { createHash, timingSafeEqual } from 'node:crypto';
import type { RequestHandler } from 'express';

const digest = (value: string): Buffer => createHash('sha256').update(value).digest();

export function requireApiKey(expectedKey: string): RequestHandler {
  const expectedDigest = digest(expectedKey);

  return (req, res, next) => {
    const provided = req.header('x-api-key');
    if (provided && timingSafeEqual(digest(provided), expectedDigest)) {
      next();
      return;
    }
    res.status(401).json({ error: { message: 'Missing or invalid API key' } });
  };
}
