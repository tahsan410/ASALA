import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildSearch, matchRoute, normalizeQuery, parseFilters, productPath } from './urlState.ts';

test('parseFilters reads category, search and sort, and ignores bad values', () => {
  assert.deepEqual(parseFilters('?category=honey-nuts&q=%E0%A6%9A%E0%A6%BE&sort=price_desc'), { category: 'honey-nuts', q: 'চা', sort: 'price_desc' });
  assert.deepEqual(parseFilters(''), { category: null, q: '', sort: 'featured' });
  assert.deepEqual(parseFilters('?category=Bad_Slug&sort=bogus'), { category: null, q: '', sort: 'featured' });
  assert.equal(parseFilters('?q=' + 'x'.repeat(300)).q.length, 100);
});

test('buildSearch leaves out default values and round-trips through parseFilters', () => {
  assert.equal(buildSearch({}), '');
  assert.equal(buildSearch({ category: null, q: '   ', sort: 'featured' }), '');
  const filters = { category: 'tea', q: 'সিলেটি চা ', sort: 'newest' as const };
  assert.deepEqual(parseFilters(buildSearch(filters)), filters); // a trailing space survives while typing
  assert.equal(buildSearch({ category: 'Bad Slug' }), '');
});

test('normalizeQuery matches what the backend does to a search text', () => {
  assert.equal(normalizeQuery('  সিলেটি \t  চা \n'), 'সিলেটি চা');
  assert.equal(normalizeQuery('te\u0000a'), 'te a');
  assert.equal(normalizeQuery('a'.repeat(500)).length, 100);
});

test('matchRoute', () => {
  assert.deepEqual(matchRoute('/'), { name: 'home' });
  assert.deepEqual(matchRoute(''), { name: 'home' });
  assert.deepEqual(matchRoute('/products/premium-cow-ghee'), { name: 'product', slug: 'premium-cow-ghee' });
  assert.deepEqual(matchRoute('/products/premium-cow-ghee/'), { name: 'product', slug: 'premium-cow-ghee' });
  assert.deepEqual(matchRoute('/products/Bad_Slug'), { name: 'notFound' });
  assert.deepEqual(matchRoute('/products/%E0%A6'), { name: 'notFound' });
  assert.deepEqual(matchRoute('/products'), { name: 'notFound' });
  assert.deepEqual(matchRoute('/products/a/b'), { name: 'notFound' });
  assert.deepEqual(matchRoute('/admin'), { name: 'notFound' });
});

test('productPath', () => {
  assert.equal(productPath('premium-cow-ghee'), '/products/premium-cow-ghee');
});

test('matchRoute knows the checkout pages', () => {
  assert.deepEqual(matchRoute('/checkout'), { name: 'checkout' });
  assert.deepEqual(matchRoute('/checkout/'), { name: 'checkout' });
  assert.deepEqual(matchRoute('/order-confirmation'), { name: 'orderConfirmation' });
  assert.deepEqual(matchRoute('/checkout/extra'), { name: 'notFound' });
  assert.deepEqual(matchRoute('/order-confirmation/ASALA-000123'), { name: 'notFound' }); // an order is never opened by its number
});

test('matchRoute knows the public tracking page', () => {
  assert.deepEqual(matchRoute('/track-order'), { name: 'tracking' });
  assert.deepEqual(matchRoute('/track-order/'), { name: 'tracking' });
  assert.deepEqual(matchRoute('/track-order/ASALA-000123'), { name: 'notFound' }); // an order is never opened by its number
  assert.deepEqual(matchRoute('/track-order/extra'), { name: 'notFound' });
});
