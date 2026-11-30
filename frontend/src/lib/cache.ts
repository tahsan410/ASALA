// Tiny request cache: identical requests that are in flight share ONE network call (this also absorbs
// React StrictMode's double effects), and a successful answer is reused for 30 seconds, the same time the
// API allows browsers to cache it. Failed requests are never reused.
type Entry = { at: number; settled: boolean; ok: boolean; promise: Promise<unknown> };

const TTL_MS = 30_000;
const MAX_ENTRIES = 100;
const entries = new Map<string, Entry>();

export function cached<T>(key: string, load: () => Promise<T>): Promise<T> {
  const hit = entries.get(key);
  if (hit && (!hit.settled || (hit.ok && Date.now() - hit.at < TTL_MS))) return hit.promise as Promise<T>;

  const entry: Entry = { at: Date.now(), settled: false, ok: false, promise: Promise.resolve() };
  entry.promise = load().then(
    (value) => {
      entry.settled = true;
      entry.ok = true;
      entry.at = Date.now();
      return value;
    },
    (error: unknown) => {
      entry.settled = true;
      entry.ok = false;
      throw error;
    },
  );
  entries.set(key, entry);
  if (entries.size > MAX_ENTRIES) {
    const oldest = entries.keys().next().value;
    if (oldest !== undefined) entries.delete(oldest);
  }
  return entry.promise as Promise<T>;
}

export function invalidate(key: string): void {
  entries.delete(key);
}

export function clearCache(): void {
  entries.clear();
}
