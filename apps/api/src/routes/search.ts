import { Router } from 'express';
import { HttpError } from '../http-error.js';
import { searchQuerySchema, toSearchRequest } from '../search/query.js';
import { SemanticSearchUnavailableError, type SearchService } from '../search/service.js';
import { parseOrThrow } from './parse.js';

/**
 * GET /search: keyword (full text), semantic (meaning) or hybrid search over processed
 * documents, narrowed by invoice filters. Without `q` it lists the invoices that match the
 * filters, newest invoice date first.
 */
export function createSearchRouter(service: SearchService): Router {
  const router = Router();

  router.get('/search', async (req, res) => {
    const request = toSearchRequest(parseOrThrow(searchQuerySchema, req.query, 'search'));
    try {
      res.json(await service.search(request));
    } catch (error) {
      if (error instanceof SemanticSearchUnavailableError) throw new HttpError(503, error.message);
      throw error;
    }
  });

  return router;
}
