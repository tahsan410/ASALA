// One idempotency key per checkout ATTEMPT. The same key is reused for the same order details (so a retry after a
// network error can never create a second order) and a new key is made as soon as the details change.

export type KeyValueStore = {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
};

const STORAGE_KEY = 'asala.checkout.attempt.v1';
// Same rule as the backend (CheckoutRequest.idempotency_key).
const VALID_KEY = /^[A-Za-z0-9_-]{16,64}$/;

export function newIdempotencyKey(): string {
  const c = globalThis.crypto;
  if (c && typeof c.randomUUID === 'function') return c.randomUUID().replace(/-/g, '');
  const bytes = new Uint8Array(16);
  if (c && typeof c.getRandomValues === 'function') c.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export function keyForAttempt(store: KeyValueStore | null, fingerprint: string, makeKey: () => string = newIdempotencyKey): string {
  try {
    const raw = store?.getItem(STORAGE_KEY);
    if (raw) {
      const saved: unknown = JSON.parse(raw);
      if (typeof saved === 'object' && saved !== null) {
        const { key, fingerprint: savedFingerprint } = saved as Record<string, unknown>;
        if (typeof key === 'string' && VALID_KEY.test(key) && savedFingerprint === fingerprint) return key;
      }
    }
  } catch {
    /* unreadable: start a new attempt */
  }
  const key = makeKey();
  try {
    store?.setItem(STORAGE_KEY, JSON.stringify({ key, fingerprint }));
  } catch {
    /* storage unavailable: the key still works for this page visit */
  }
  return key;
}

export function clearAttempt(store: KeyValueStore | null): void {
  try {
    store?.removeItem(STORAGE_KEY);
  } catch {
    /* ignore */
  }
}
