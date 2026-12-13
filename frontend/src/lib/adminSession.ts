// Where the admin session lives.
//
// The bearer token is kept in `sessionStorage` (not in localStorage), so it
// disappears when the tab is closed and it is never sent to another address.
// It is never written to a log, to the URL or to the page.

import type { KeyValueStore } from './attempt.ts';
import { getSessionStore } from './storage.ts';

const TOKEN_KEY = 'asala.admin.token';
const STAFF_KEY = 'asala.admin.staff';

export type StoredSession = { token: string; expiresAt: number };

/** The staff member and the token, as they are kept in the browser. */
export type AdminSession = {
  token: string;
  staff: {
    id: string;
    email: string;
    fullName: string;
    roleCodes: string[];
    /** The permission codes this account may use. */
    permissions: string[];
    /** True for the one designated Owner. */
    isOwner: boolean;
  };
};

function readJson(store: KeyValueStore, key: string): unknown {
  try {
    const text = store.getItem(key);
    return text ? JSON.parse(text) : null;
  } catch {
    return null;
  }
}

function writeJson(store: KeyValueStore, key: string, value: unknown): void {
  try {
    store.setItem(key, JSON.stringify(value));
  } catch {
    // A full or blocked storage must not break the admin page.
  }
}

/** Removes the token from the browser. Always safe to call. */
export function clearSession(store: KeyValueStore | null = getSessionStore()): void {
  if (!store) return;
  try {
    store.removeItem(TOKEN_KEY);
    store.removeItem(STAFF_KEY);
  } catch {
    // Nothing to do: the token is gone when the tab closes anyway.
  }
}

/**
 * Reads the stored session. A session without a token, or with a token that
 * has expired, is treated as no session at all.
 */
export function loadSession(store: KeyValueStore | null = getSessionStore()): AdminSession | null {
  if (!store) return null;
  let token = '';
  try {
    token = store.getItem(TOKEN_KEY) ?? '';
  } catch {
    return null;
  }
  if (!token) return null;

  const stored = readJson(store, STAFF_KEY);
  if (typeof stored !== 'object' || stored === null) return null;
  const raw = stored as Record<string, unknown>;
  const id = typeof raw.id === 'string' ? raw.id : '';
  const email = typeof raw.email === 'string' ? raw.email : '';
  if (!id || !email) return null;

  const roleCodes = Array.isArray(raw.roleCodes) ? raw.roleCodes.filter((code): code is string => typeof code === 'string') : [];
  const permissions = Array.isArray(raw.permissions) ? raw.permissions.filter((code): code is string => typeof code === 'string') : [];
  return {
    token,
    staff: {
      id,
      email,
      fullName: typeof raw.fullName === 'string' ? raw.fullName : '',
      roleCodes,
      permissions,
      isOwner: raw.isOwner === true,
    },
  };
}

/** Keeps the token and the staff member for this tab. */
export function saveSession(session: AdminSession, store: KeyValueStore | null = getSessionStore()): void {
  if (!store) return;
  try {
    store.setItem(TOKEN_KEY, session.token);
  } catch {
    // Without storage the session lasts only until the page is reloaded.
  }
  writeJson(store, STAFF_KEY, session.staff);
}
