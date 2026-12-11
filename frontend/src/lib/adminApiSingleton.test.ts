// The regression test for the admin API singleton.
//
// The unit tests in `adminApi.test.ts` use an injected client. This file
// exercises the REAL token provider - the same one the exported singleton uses -
// so a singleton that was created without it is caught.
//
// The client is rebuilt for each test with an injected `fetch` (so the calls
// can be recorded) but with the REAL `currentSessionToken` provider, which is
// the production wiring.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { createAdminApi, currentSessionToken } from './adminApi.ts';
import { clearSession, saveSession } from './adminSession.ts';

/** A stand-in for the browser's sessionStorage. */
function fakeSessionStorage() {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (key: string) => (data.has(key) ? data.get(key)! : null),
    setItem: (key: string, value: string) => {
      data.set(key, value);
    },
    removeItem: (key: string) => {
      data.delete(key);
    },
    clear: () => data.clear(),
    key: (index: number) => Array.from(data.keys())[index] ?? null,
    get length() {
      return data.size;
    },
  };
}

/** The window/sessionStorage pair the admin session module reads. */
function installStorage() {
  const storage = fakeSessionStorage();
  const previous = (globalThis as Record<string, unknown>).window;
  (globalThis as Record<string, unknown>).window = { sessionStorage: storage };
  return {
    storage,
    restore: () => {
      (globalThis as Record<string, unknown>).window = previous;
    },
  };
}

type Call = { url: string; init?: RequestInit };

const STAFF = { id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['super_admin'] };

function staffAnswer(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function authHeader(call: Call | undefined): string | undefined {
  const init = call?.init as (RequestInit & { headers?: Record<string, string> }) | undefined;
  return init?.headers?.Authorization;
}

/** The production wiring: the real token provider, a recording fetch. */
function buildClient(respond: (url: string) => Response) {
  const calls: Call[] = [];
  const client = createAdminApi({
    baseUrl: '',
    token: currentSessionToken,
    fetchImpl: async (url, init) => {
      calls.push({ url, init });
      return respond(url);
    },
  });
  return { client, calls };
}

test('the token provider reads the session that is open right now', () => {
  const { storage, restore } = installStorage();
  try {
    // No session yet.
    assert.equal(currentSessionToken(), null);

    saveSession({ token: 'tok-live-123', staff: STAFF }, storage.storage);
    assert.equal(currentSessionToken(), 'tok-live-123');

    // Signing out removes the token again.
    clearSession(storage.storage);
    assert.equal(currentSessionToken(), null);
  } finally {
    restore();
  }
});

test('the token provider finds a session that was saved after the module was loaded', () => {
  const { storage, restore } = installStorage();
  try {
    // The provider is called on every request, so a later sign-in is seen.
    assert.equal(currentSessionToken(), null);
    saveSession({ token: 'tok-after-load', staff: STAFF }, storage.storage);
    assert.equal(currentSessionToken(), 'tok-after-load');
  } finally {
    restore();
  }
});

test('an authenticated request carries the token of the open session', async () => {
  const { storage, restore } = installStorage();
  const { client, calls } = buildClient(() => staffAnswer(STAFF));
  try {
    saveSession({ token: 'tok-live-123', staff: STAFF }, storage.storage);

    await client.me();

    assert.equal(authHeader(calls[0]), 'Bearer tok-live-123');
    assert.equal(calls[0].url, '/api/admin/auth/me');
  } finally {
    restore();
  }
});

test('a request without a session carries no token', async () => {
  const { restore } = installStorage();
  const { client, calls } = buildClient(() => staffAnswer(STAFF));
  try {
    await client.me();
    assert.equal(authHeader(calls[0]), undefined);
  } finally {
    restore();
  }
});

test('signing in, calling the API and signing out works end to end', async () => {
  const { storage, restore } = installStorage();
  const { client, calls } = buildClient((url) => {
    if (url.endsWith('/api/admin/auth/login')) {
      return staffAnswer({ token: 'tok-new', expiresInMinutes: 480, staff: STAFF });
    }
    return staffAnswer(STAFF);
  });
  try {
    // 1. Sign in. The answer carries the token.
    const result = await client.login('owner@example.com', 'a long enough password', '123456');
    assert.equal(result.token, 'tok-new');
    assert.equal(result.staff.email, 'owner@example.com');
    assert.equal(authHeader(calls[0]), undefined, 'the sign-in itself carries no token');

    // 2. The session is kept, and every later call carries the token.
    saveSession(result, storage.storage);
    await client.me();
    assert.equal(authHeader(calls[1]), 'Bearer tok-new');

    // 3. Sign out. The request itself carries the token, and the browser
    //    forgets it afterwards.
    await client.logout();
    assert.equal(authHeader(calls[2]), 'Bearer tok-new');

    clearSession(storage.storage);
    await client.me();
    assert.equal(authHeader(calls[3]), undefined);
  } finally {
    restore();
  }
});

test('the token never appears in a url', async () => {
  const { storage, restore } = installStorage();
  const { client, calls } = buildClient((url) => {
    if (url.endsWith('/api/admin/auth/me')) return staffAnswer(STAFF);
    return staffAnswer({ items: [] });
  });
  try {
    saveSession({ token: 'tok-live-123', staff: STAFF }, storage.storage);
    await client.me();
    await client.products();
    for (const call of calls) {
      assert.ok(!call.url.includes('tok-live-123'), `the token leaked into ${call.url}`);
    }
  } finally {
    restore();
  }
});

test('a browser that blocks sessionStorage still works', () => {
  const previous = (globalThis as Record<string, unknown>).window;
  (globalThis as Record<string, unknown>).window = {
    get sessionStorage(): never {
      throw new Error('blocked by the browser');
    },
  };
  try {
    // The token provider must not throw; it simply finds no session.
    assert.equal(currentSessionToken(), null);
  } finally {
    (globalThis as Record<string, unknown>).window = previous;
  }
});

test('the exported singleton is built with the token provider', async () => {
  // The singleton itself must use the same provider. Its wiring is checked by
  // reading the module source, so a future change that drops the provider is
  // caught here.
  const { readFileSync } = await import('node:fs');
  const source = readFileSync(new URL('./adminApi.ts', import.meta.url), 'utf8');
  const singletonLine = source.split('\n').find((line) => line.includes('export const adminApi')) ?? '';
  assert.ok(singletonLine.includes('token:'), `the singleton has no token provider: ${singletonLine}`);
  assert.ok(singletonLine.includes('currentSessionToken'), `the singleton does not use currentSessionToken: ${singletonLine}`);
});
