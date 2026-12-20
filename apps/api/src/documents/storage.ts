import { DeleteObjectCommand, PutObjectCommand, S3Client } from '@aws-sdk/client-s3';
import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { mkdir, readdir, rename, rm, stat } from 'node:fs/promises';
import path from 'node:path';
import { pipeline } from 'node:stream/promises';

export interface FileStorage {
  readonly tempDir: string;
  /** Moves an uploaded temp file into permanent storage under the given key. */
  save(tempPath: string, key: string): Promise<void>;
  /** Deletes a stored file; used to roll back a failed ingest. */
  remove(key: string): Promise<void>;
  discard(tempPath: string): Promise<void>;
}

/** Temp uploads older than this are leftovers from a crash and are deleted at startup. */
const STALE_TEMP_FILE_MS = 60 * 60 * 1000;

async function sweepStaleTempFiles(tempDir: string): Promise<void> {
  const cutoff = Date.now() - STALE_TEMP_FILE_MS;
  for (const name of await readdir(tempDir)) {
    const file = path.join(tempDir, name);
    const info = await stat(file).catch(() => null);
    if (info?.isFile() && info.mtimeMs < cutoff) await rm(file, { force: true });
  }
}

export function documentStorageKey(documentId: string, extension: string): string {
  return `documents/${documentId}.${extension}`;
}

export async function sha256OfFile(filePath: string): Promise<string> {
  const hash = createHash('sha256');
  await pipeline(createReadStream(filePath), hash);
  return hash.digest('hex');
}

export async function createLocalStorage(rootDir: string): Promise<FileStorage> {
  const root = path.resolve(rootDir);
  const tempDir = path.join(root, 'tmp');
  await mkdir(tempDir, { recursive: true });
  await sweepStaleTempFiles(tempDir);

  const resolveKey = (key: string): string => {
    const target = path.resolve(root, key);
    if (!target.startsWith(root + path.sep)) throw new Error(`Invalid storage key: ${key}`);
    return target;
  };

  return {
    tempDir,
    async save(tempPath, key) {
      const target = resolveKey(key);
      await mkdir(path.dirname(target), { recursive: true });
      await rename(tempPath, target);
    },
    async remove(key) {
      await rm(resolveKey(key), { force: true });
    },
    async discard(tempPath) {
      await rm(tempPath, { force: true });
    },
  };
}

export interface S3StorageOptions {
  bucket: string;
  region: string;
  endpoint?: string;
  accessKeyId?: string;
  secretAccessKey?: string;
  tempRootDir: string;
}

export async function createS3Storage(options: S3StorageOptions): Promise<FileStorage> {
  const tempDir = path.join(path.resolve(options.tempRootDir), 'tmp');
  await mkdir(tempDir, { recursive: true });
  await sweepStaleTempFiles(tempDir);

  const client = new S3Client({
    region: options.region,
    endpoint: options.endpoint,
    forcePathStyle: Boolean(options.endpoint),
    credentials:
      options.accessKeyId && options.secretAccessKey
        ? {
            accessKeyId: options.accessKeyId,
            secretAccessKey: options.secretAccessKey,
          }
        : undefined,
  });

  return {
    tempDir,
    async save(tempPath, key) {
      await client.send(
        new PutObjectCommand({
          Bucket: options.bucket,
          Key: key,
          Body: createReadStream(tempPath),
        }),
      );
      await rm(tempPath, { force: true });
    },
    async remove(key) {
      await client.send(
        new DeleteObjectCommand({
          Bucket: options.bucket,
          Key: key,
        }),
      );
    },
    async discard(tempPath) {
      await rm(tempPath, { force: true });
    },
  };
}
