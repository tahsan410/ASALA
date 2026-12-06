import type { KeyValueStore } from './attempt.ts';

/** sessionStorage, or null when the browser blocks it (private mode, strict settings). */
export function getSessionStore(): KeyValueStore | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}
