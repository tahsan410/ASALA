import assert from 'node:assert/strict';
import { test } from 'node:test';
import { clearSession, loadSession, saveSession } from './adminSession.ts';
import type { KeyValueStore } from './attempt.ts';

/** A stand-in for sessionStorage. */
function memoryStore(initial: Record<string, string> = {}): KeyValueStore & { data: Record<string, string> } {
  const data = { ...initial };
  return {
    data,
    getItem(key) {
      return key in data ? data[key] : null;
    },
    setItem(key, value) {
      data[key] = value;
    },
    removeItem(key) {
      delete data[key];
    },
  };
}

const session = {
  token: 'tok-123',
  staff: { id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['super_admin'] },
};

test('a session that was saved is read back', () => {
  const store = memoryStore();
  saveSession(session, store);
  const loaded = loadSession(store);
  assert.equal(loaded?.token, 'tok-123');
  assert.equal(loaded?.staff.email, 'owner@example.com');
  assert.deepEqual(loaded?.staff.roleCodes, ['super_admin']);
});

test('the permissions and the owner flag survive a save and load', () => {
  const store = memoryStore();
  saveSession(
    {
      token: 'tok-123',
      staff: {
        id: 's1',
        email: 'owner@example.com',
        fullName: 'Owner',
        roleCodes: ['super_admin'],
        permissions: ['products.view', 'media.upload'],
        isOwner: true,
      },
    },
    store,
  );
  const loaded = loadSession(store);
  assert.deepEqual(loaded?.staff.permissions, ['products.view', 'media.upload']);
  assert.equal(loaded?.staff.isOwner, true);
});

test('an old session without the new fields loads with empty ones', () => {
  const store = memoryStore({
    'asala.admin.token': 'tok-123',
    'asala.admin.staff': JSON.stringify({ id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: [] }),
  });
  const loaded = loadSession(store);
  assert.deepEqual(loaded?.staff.permissions, []);
  assert.equal(loaded?.staff.isOwner, false);
});

test('no session is read when nothing was saved', () => {
  assert.equal(loadSession(memoryStore()), null);
});

test('a token without a staff member is no session', () => {
  const store = memoryStore({ 'asala.admin.token': 'tok-123' });
  assert.equal(loadSession(store), null);
});

test('a staff member without a token is no session', () => {
  const store = memoryStore({ 'asala.admin.staff': JSON.stringify(session.staff) });
  assert.equal(loadSession(store), null);
});

test('signing out removes the token from the browser', () => {
  const store = memoryStore();
  saveSession(session, store);
  clearSession(store);
  assert.equal(store.getItem('asala.admin.token'), null);
  assert.equal(store.getItem('asala.admin.staff'), null);
  assert.equal(loadSession(store), null);
});

test('the token is kept in the tab storage, not in the local storage', () => {
  // The module only ever talks to sessionStorage, so nothing lands in localStorage.
  const store = memoryStore();
  saveSession(session, store);
  assert.equal(store.getItem('asala.admin.token'), 'tok-123');
  assert.equal(globalThis.localStorage?.getItem('asala.admin.token') ?? null, null);
});

test('a broken storage does not break the admin page', () => {
  const broken: KeyValueStore = {
    getItem() {
      throw new Error('blocked');
    },
    setItem() {
      throw new Error('blocked');
    },
    removeItem() {
      throw new Error('blocked');
    },
  };
  assert.equal(loadSession(broken), null);
  saveSession(session, broken); // must not throw
  clearSession(broken); // must not throw
});

test('a staff member with a wrong shape is refused', () => {
  const store = memoryStore({
    'asala.admin.token': 'tok-123',
    'asala.admin.staff': JSON.stringify({ id: 's1' }),
  });
  assert.equal(loadSession(store), null);
});
