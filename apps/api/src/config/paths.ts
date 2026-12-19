import path from 'node:path';
import { fileURLToPath } from 'node:url';

/** Repository root; this file lives at apps/api/{src,dist}/config/. */
export const REPO_ROOT = fileURLToPath(new URL('../../../../', import.meta.url));

export function resolveFromRepoRoot(target: string): string {
  return path.isAbsolute(target) ? target : path.resolve(REPO_ROOT, target);
}
