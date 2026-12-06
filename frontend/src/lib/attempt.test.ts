import assert from 'node:assert/strict';
import { test } from 'node:test';
import { clearAttempt, keyForAttempt, newIdempotencyKey } from './attempt.ts';
import type { KeyValueStore } from './attempt.ts';

function memoryStore(): KeyValueStore & { data: Map<string, string> } {
  const data = new Map<string, string>();
  return { data, getItem: (k) => data.get(k) ?? null, setItem: (k, v) => void data.set(k, v), removeItem: (k) => void data.delete(k) };
}

test('generated keys fit the backend rule and are unique', () => {
  const keys = new Set(Array.from({ length: 50 }, () => newIdempotencyKey()));
  assert.equal(keys.size, 50);
  for (const key of keys) assert.match(key, /^[A-Za-z0-9_-]{16,64}$/);
});

test('the same order details reuse the same key (a retry never makes a second order)', () => {
  const store = memoryStore();
  let made = 0;
  const make = () => `key${String(++made).padStart(20, '0')}`;
  const first = keyForAttempt(store, 'fingerprint-A', make);
  assert.equal(keyForAttempt(store, 'fingerprint-A', make), first);
  assert.equal(keyForAttempt(store, 'fingerprint-A', make), first);
  assert.equal(made, 1);
});

test('changed order details get a new key', () => {
  const store = memoryStore();
  let made = 0;
  const make = () => `key${String(++made).padStart(20, '0')}`;
  const a = keyForAttempt(store, 'A', make);
  const b = keyForAttempt(store, 'B', make);
  assert.notEqual(a, b);
  assert.equal(keyForAttempt(store, 'B', make), b);
});

test('after clearing (a finished order) the next order gets a new key', () => {
  const store = memoryStore();
  const first = keyForAttempt(store, 'A');
  clearAttempt(store);
  assert.notEqual(keyForAttempt(store, 'A'), first);
});

test('a damaged or hostile saved value is ignored', () => {
  const store = memoryStore();
  for (const bad of ['not json', '{"key":"short","fingerprint":"A"}', '{"key":123,"fingerprint":"A"}', 'null', '[]']) {
    store.data.set('asala.checkout.attempt.v1', bad);
    assert.match(keyForAttempt(store, 'A'), /^[A-Za-z0-9_-]{16,64}$/);
  }
});

test('works without any storage', () => {
  assert.match(keyForAttempt(null, 'A'), /^[A-Za-z0-9_-]{16,64}$/);
  clearAttempt(null);
  const broken: KeyValueStore = {
    getItem: () => {
      throw new Error('blocked');
    },
    setItem: () => {
      throw new Error('blocked');
    },
    removeItem: () => {
      throw new Error('blocked');
    },
  };
  assert.match(keyForAttempt(broken, 'A'), /^[A-Za-z0-9_-]{16,64}$/);
  clearAttempt(broken);
});
