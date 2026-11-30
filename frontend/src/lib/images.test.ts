import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CATEGORY_FALLBACK_IMAGE, PLACEHOLDER_IMAGE, categoryImageSrc, productImageSrc } from './images.ts';

test('the API picture always wins', () => {
  assert.equal(productImageSrc('premium-cow-ghee', 'https://res.cloudinary.com/x/a.webp'), 'https://res.cloudinary.com/x/a.webp');
  assert.equal(categoryImageSrc('tea', 'https://res.cloudinary.com/x/c.webp'), 'https://res.cloudinary.com/x/c.webp');
});

test('sample products fall back to their local sample picture, other products to the placeholder', () => {
  assert.equal(productImageSrc('premium-cow-ghee', null), '/images/ghee.webp');
  assert.equal(productImageSrc('my-new-product', null), PLACEHOLDER_IMAGE);
  assert.equal(productImageSrc('constructor', null), PLACEHOLDER_IMAGE);
  assert.equal(categoryImageSrc('tea', null), '/images/tea-tin.webp');
  assert.equal(categoryImageSrc('unknown', null), CATEGORY_FALLBACK_IMAGE);
});
