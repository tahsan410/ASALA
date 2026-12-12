// The regression test for the EXPORTED admin API singleton.
//
// `adminApiSingleton.test.ts` tests the token provider and the wiring of the
// singleton. This file does the thing that only a runtime test can do: it calls
// a request method on the real exported singleton and checks the
// `Authorization` header that goes out.
//
// The singleton is built at module load with
// `doFetch = (input, init) => fetch(input, init)`, so it resolves the global
// `fetch` at CALL time. That is what makes this possible: the recorder below
// replaces `globalThis.fetch` and keeps it replaced for the whole file, so the
// singleton always talks to the recorder no matter when the module was loaded.
//
// If the singleton is ever rebuilt without a token provider, or with a provider
// that does not read the session, the header assertions below fail.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { adminApi } from './adminApi.ts';
import { clearSession, saveSession } from './adminSession.ts';

// ---- the environment the singleton sees --------------------------------------------------------

type Call = { url: string; init?: RequestInit };

const calls: Call[] = [];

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

const storage = fakeSessionStorage();

// The browser the singleton reads its session from.
(globalThis as Record<string, unknown>).window = { sessionStorage: storage };
(globalThis as Record<string, unknown>).sessionStorage = storage;

// The recorder. It is installed ONCE and never restored, so the singleton's
// lazy `fetch` reference always resolves to it.
globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
  const url = String(input);
  calls.push({ url, init });
  if (url.endsWith('/api/admin/auth/login')) {
    return new Response(
      JSON.stringify({ token: 'tok-new', expiresInMinutes: 480, staff: { id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['super_admin'] } }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  }
  if (url.includes('/api/products') && !url.includes('/images')) {
    return new Response(JSON.stringify({ items: [], total: 0, limit: 200, offset: 0 }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }
  return new Response(JSON.stringify({ id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['super_admin'] }), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}) as typeof fetch;

const STAFF = { id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['super_admin'] };

function authHeader(call: Call | undefined): string | undefined {
  const init = call?.init as (RequestInit & { headers?: Record<string, string> }) | undefined;
  return init?.headers?.Authorization;
}

/** The calls made so far, so a test can look at the last one. */
function lastCall(): Call | undefined {
  return calls[calls.length - 1];
}

// ---- the tests -----------------------------------------------------------------------------------

test('the exported singleton sends the session token on a real request', async () => {
  saveSession({ token: 'tok-singleton-1', staff: STAFF }, storage);

  await adminApi.me();

  assert.equal(authHeader(lastCall()), 'Bearer tok-singleton-1');
  assert.ok(String(lastCall()?.url).endsWith('/api/admin/auth/me'));
});

test('the exported singleton sends the session token on the product list', async () => {
  saveSession({ token: 'tok-singleton-2', staff: STAFF }, storage);

  await adminApi.products();

  assert.equal(authHeader(lastCall()), 'Bearer tok-singleton-2');
});

test('the exported singleton picks up a token saved after the module was loaded', async () => {
  // The singleton was created when this file was imported. A session that only
  // exists now must still be used.
  clearSession(storage);
  await adminApi.me();
  assert.equal(authHeader(lastCall()), undefined, 'no session means no token');

  saveSession({ token: 'tok-singleton-3', staff: STAFF }, storage);
  await adminApi.me();
  assert.equal(authHeader(lastCall()), 'Bearer tok-singleton-3');
});

test('the exported singleton stops sending the token after the session is cleared', async () => {
  saveSession({ token: 'tok-singleton-4', staff: STAFF }, storage);
  await adminApi.me();
  assert.equal(authHeader(lastCall()), 'Bearer tok-singleton-4');

  clearSession(storage);
  await adminApi.me();
  assert.equal(authHeader(lastCall()), undefined);
});

test('signing in, calling the API and signing out works on the exported singleton', async () => {
  clearSession(storage);

  // 1. Sign in. The answer carries the token; the sign-in itself carries none.
  const result = await adminApi.login('owner@example.com', 'a long enough password', '123456');
  assert.equal(result.token, 'tok-new');
  assert.equal(result.staff.email, 'owner@example.com');
  assert.equal(authHeader(lastCall()), undefined, 'the sign-in itself carries no token');

  // 2. The session is kept, and the next call carries the token.
  saveSession(result, storage);
  await adminApi.me();
  assert.equal(authHeader(lastCall()), 'Bearer tok-new');

  // 3. Sign out. The request carries the token, and the browser forgets it.
  await adminApi.logout();
  assert.equal(authHeader(lastCall()), 'Bearer tok-new');

  clearSession(storage);
  await adminApi.me();
  assert.equal(authHeader(lastCall()), undefined);
});

test('the token of the exported singleton never appears in a url', async () => {
  saveSession({ token: 'tok-singleton-5', staff: STAFF }, storage);

  await adminApi.me();
  await adminApi.products();

  for (const call of calls) {
    assert.ok(!call.url.includes('tok-singleton-5'), `the token leaked into ${call.url}`);
  }
});
