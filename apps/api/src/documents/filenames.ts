const MAX_NAME_LENGTH = 255;

/** Original names are display metadata only; they are never used to build file paths. */
export function sanitizeOriginalName(name: string): string {
  const base = name.split(/[\\/]/).pop() ?? '';
  // eslint-disable-next-line no-control-regex
  const cleaned = base.replace(/[\u0000-\u001f\u007f]/g, '').trim();
  return (cleaned || 'unnamed').slice(0, MAX_NAME_LENGTH);
}
