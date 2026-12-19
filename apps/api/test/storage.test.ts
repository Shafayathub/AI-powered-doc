import { mkdtemp, readdir, rm, utimes, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { createLocalStorage } from '../src/documents/storage.js';

let dir: string;

afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
});

describe('local storage', () => {
  it('removes temp uploads left over from a crash, keeping recent ones', async () => {
    dir = await mkdtemp(path.join(os.tmpdir(), 'doc-intel-storage-'));
    const tmp = path.join(dir, 'tmp');
    await createLocalStorage(dir);
    await writeFile(path.join(tmp, 'old'), 'x');
    await writeFile(path.join(tmp, 'recent'), 'x');
    const twoHoursAgo = new Date(Date.now() - 2 * 60 * 60 * 1000);
    await utimes(path.join(tmp, 'old'), twoHoursAgo, twoHoursAgo);

    await createLocalStorage(dir);

    expect(await readdir(tmp)).toEqual(['recent']);
  });

  it('refuses storage keys that escape the storage directory', async () => {
    dir = await mkdtemp(path.join(os.tmpdir(), 'doc-intel-storage-'));
    const storage = await createLocalStorage(dir);
    await expect(storage.remove('../outside.txt')).rejects.toThrow(/Invalid storage key/);
  });
});
