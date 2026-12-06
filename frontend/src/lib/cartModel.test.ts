import assert from 'node:assert/strict';
import { test } from 'node:test';
import { MAX_QTY, cartReducer, cartTotals, parseStoredCart, serializeCart } from './cartModel.ts';
import type { CartItem, CartItemInput } from './cartModel.ts';

const tea: CartItemInput = { variantId: 'v-tea', productId: 'p-tea', slug: 'tea', name: 'চা', variantLabel: '২৫০ গ্রাম', price: 350, image: '/images/tea-tin.webp' };
const ghee: CartItemInput = { variantId: 'v-ghee', productId: 'p-ghee', slug: 'ghee', name: 'ঘি', variantLabel: '৫০০ গ্রাম', price: 650, image: 'https://res.cloudinary.com/x/y.webp' };

test('add, add again, inc, dec and remove work per variant', () => {
  let items: CartItem[] = [];
  items = cartReducer(items, { type: 'add', item: tea });
  items = cartReducer(items, { type: 'add', item: ghee });
  items = cartReducer(items, { type: 'add', item: tea });
  assert.deepEqual(items.map((i) => [i.variantId, i.qty]), [['v-tea', 2], ['v-ghee', 1]]);
  items = cartReducer(items, { type: 'inc', variantId: 'v-ghee' });
  assert.equal(items[1].qty, 2);
  items = cartReducer(items, { type: 'dec', variantId: 'v-tea' });
  items = cartReducer(items, { type: 'dec', variantId: 'v-tea' });
  assert.deepEqual(items.map((i) => i.variantId), ['v-ghee']); // quantity 1 -> dec removes the line
  items = cartReducer(items, { type: 'remove', variantId: 'v-ghee' });
  assert.deepEqual(items, []);
});

test('two variants of one product are separate lines; re-adding refreshes the saved price', () => {
  let items = cartReducer([], { type: 'add', item: tea });
  items = cartReducer(items, { type: 'add', item: { ...tea, variantId: 'v-tea-500', variantLabel: '৫০০ গ্রাম', price: 650 } });
  assert.equal(items.length, 2);
  items = cartReducer(items, { type: 'add', item: { ...tea, price: 360 } });
  assert.equal(items[0].price, 360);
  assert.equal(items[0].qty, 2);
});

test('quantity is capped', () => {
  let items = cartReducer([], { type: 'add', item: tea });
  for (let i = 0; i < 200; i++) items = cartReducer(items, { type: 'inc', variantId: 'v-tea' });
  assert.equal(items[0].qty, MAX_QTY);
});

test('totals', () => {
  const items = cartReducer(cartReducer(cartReducer([], { type: 'add', item: tea }), { type: 'add', item: tea }), { type: 'add', item: ghee });
  assert.deepEqual(cartTotals(items), { count: 3, total: 350 * 2 + 650 });
  assert.deepEqual(cartTotals([]), { count: 0, total: 0 });
});

test('saved cart round-trips', () => {
  const items = cartReducer(cartReducer([], { type: 'add', item: tea }), { type: 'add', item: ghee });
  assert.deepEqual(parseStoredCart(serializeCart(items)), items);
});

test('a damaged or hostile saved cart is cleaned, not trusted', () => {
  assert.deepEqual(parseStoredCart(null), []);
  assert.deepEqual(parseStoredCart('not json'), []);
  assert.deepEqual(parseStoredCart('{"a":1}'), []);
  assert.deepEqual(parseStoredCart('{"sylheti-premium-tea":2}'), []); // the old v1 shape
  const good = { ...tea, qty: 500 };
  const raw = JSON.stringify([
    good,
    { ...tea, qty: 1 }, // duplicate variant
    { ...ghee, qty: 0 },
    { ...ghee, qty: 1.5 },
    { ...ghee, qty: 1, price: -1 },
    { ...ghee, qty: 1, price: 'free' },
    { ...ghee, qty: 1, image: 'javascript:alert(1)' },
    { ...ghee, qty: 1, name: '' },
    null,
    'text',
  ]);
  const cleaned = parseStoredCart(raw);
  assert.equal(cleaned.length, 1);
  assert.equal(cleaned[0].variantId, 'v-tea');
  assert.equal(cleaned[0].qty, MAX_QTY);
});

test('set quantity, refresh prices from the server, and clear', () => {
  let items = cartReducer([], { type: 'add', item: tea });
  items = cartReducer(items, { type: 'add', item: ghee });
  items = cartReducer(items, { type: 'set', variantId: 'v-tea', qty: 7 });
  assert.equal(items[0].qty, 7);
  assert.equal(cartReducer(items, { type: 'set', variantId: 'v-tea', qty: 500 })[0].qty, MAX_QTY);
  assert.deepEqual(cartReducer(items, { type: 'set', variantId: 'v-tea', qty: 0 }).map((i) => i.variantId), ['v-ghee']); // 0 removes the line
  const refreshed = cartReducer(items, { type: 'refresh', prices: [{ variantId: 'v-tea', unitPrice: 400 }, { variantId: 'unknown', unitPrice: 1 }, { variantId: 'v-ghee', unitPrice: -5 }] });
  assert.deepEqual(refreshed.map((i) => i.price), [400, 650]); // unknown ids and negative prices are ignored
  assert.deepEqual(cartReducer(items, { type: 'clear' }), []);
});
