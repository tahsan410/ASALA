import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ADMIN_PATH, matchRoute } from './urlState.ts';

test('the admin area has its own path', () => {
  assert.equal(ADMIN_PATH, '/tfo331094');
  assert.deepEqual(matchRoute('/tfo331094'), { name: 'admin' });
});

test('the admin path works with a trailing slash', () => {
  assert.deepEqual(matchRoute('/tfo331094/'), { name: 'admin' });
});

test('the shop pages still work', () => {
  assert.deepEqual(matchRoute('/'), { name: 'home' });
  assert.deepEqual(matchRoute(''), { name: 'home' });
  assert.deepEqual(matchRoute('/checkout'), { name: 'checkout' });
  assert.deepEqual(matchRoute('/order-confirmation'), { name: 'orderConfirmation' });
  assert.deepEqual(matchRoute('/products/sylheti-premium-tea'), { name: 'product', slug: 'sylheti-premium-tea' });
});

test('an unknown path is still not found', () => {
  assert.deepEqual(matchRoute('/admin'), { name: 'notFound' });
  assert.deepEqual(matchRoute('/tfo331094/x'), { name: 'notFound' });
  assert.deepEqual(matchRoute('/tfo331095'), { name: 'notFound' });
});
