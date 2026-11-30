// Checks that the storefront and the API agree. The field names are read from the REAL backend file
// (backend/app/catalog/schemas.py), a stand-in API (scripts/mock-api.mjs) is checked against them, and the
// real API client is run against that stand-in. If someone renames a backend field, this test fails.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import type { AddressInfo } from 'node:net';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
// @ts-expect-error plain JavaScript module without type declarations
import { createMockApi, sampleCatalog } from '../../scripts/mock-api.mjs';
import { createApiClient } from './api.ts';
import { ApiError, isNotFound } from './apiError.ts';

const schemaPath = fileURLToPath(new URL('../../../backend/app/catalog/schemas.py', import.meta.url));
const haveBackendFile = existsSync(schemaPath);

const camel = (s: string) => s.replace(/_([a-z])/g, (_m, c: string) => c.toUpperCase());

function schemaFields(): Record<string, string[]> {
  const source = readFileSync(schemaPath, 'utf8').replace(/\r\n/g, '\n');
  const classes = new Map<string, { base: string; own: string[] }>();
  for (const m of source.matchAll(/^class (\w+)\((\w+)\):\n((?:(?:    .*)?\n)+)/gm)) {
    classes.set(m[1], { base: m[2], own: [...m[3].matchAll(/^    (\w+): /gm)].map((x) => camel(x[1])) });
  }
  const all = (name: string): string[] => {
    const c = classes.get(name);
    return c ? [...all(c.base), ...c.own] : [];
  };
  return Object.fromEntries([...classes.keys()].map((n) => [n, all(n).sort()]));
}

const keys = (o: unknown) => Object.keys(o as object).sort();

function richCatalog() {
  const catalog = sampleCatalog();
  const tea = catalog.products[0];
  tea.description = 'বিবরণ';
  tea.ingredients = 'চা পাতা';
  tea.usageInstructions = 'ব্যবহারবিধি';
  tea.specifications = { origin: 'Sylhet' };
  tea.seoTitle = 'SEO';
  tea.seoDescription = 'SEO desc';
  tea.variants.push({ id: '00000000-0000-4000-8000-000000000399', sku: 'SMP-TEA-500', label: '৫০০ গ্রাম', netWeightG: 500, price: 650, compareAtPrice: null, sortOrder: 1 });
  tea.images = [
    { url: 'https://res.cloudinary.com/demo/image/upload/a.webp', alt: 'main', isPrimary: true },
    { url: 'https://res.cloudinary.com/demo/image/upload/b.webp', alt: null, isPrimary: false },
  ];
  return catalog;
}

let server: ReturnType<typeof createMockApi>;
let base = '';

before(async () => {
  server = createMockApi(richCatalog(), { delayMs: 0, fail: false });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
after(() => server.close());

test('the JSON of all three endpoints has exactly the fields of the backend schemas', { skip: !haveBackendFile }, async () => {
  const fields = schemaFields();
  const get = async (path: string) => (await fetch(base + path)).json();

  const categories = await get('/api/categories');
  assert.deepEqual(keys(categories), fields.CategoryList);
  assert.deepEqual(keys(categories.items[0]), fields.CategoryOut);

  const page = await get('/api/products');
  assert.deepEqual(keys(page), fields.ProductPage);
  assert.deepEqual(keys(page.items[0]), fields.ProductListItem);
  assert.deepEqual(keys(page.items[0].category), fields.CategoryRef);
  assert.deepEqual(keys(page.items[0].variants[0]), fields.VariantOut);

  const detail = await get('/api/products/sylheti-premium-tea');
  assert.deepEqual(keys(detail), fields.ProductDetail);
  assert.deepEqual(keys(detail.images[0]), fields.ImageOut);
});

test('the real API client reads all three endpoints', async () => {
  const client = createApiClient({ baseUrl: base });

  const categories = await client.categories();
  assert.equal(categories.length, 6);
  assert.equal(categories[0].slug, 'tea');
  assert.ok(categories[0].image); // the first tea product has pictures in this catalogue

  const page = await client.products({ limit: 100 });
  assert.equal(page.total, 6);
  assert.equal(page.items.length, 6);

  const detail = await client.product('sylheti-premium-tea');
  assert.equal(detail.variants.length, 2);
  assert.equal(detail.images.length, 2);
  assert.deepEqual(detail.specifications, { origin: 'Sylhet' });
  assert.equal(detail.price, 350); // cheapest variant
});

test('category filter, search and sorting reach the API correctly', async () => {
  const client = createApiClient({ baseUrl: base });

  assert.deepEqual((await client.products({ category: 'ghee' })).items.map((p) => p.slug), ['premium-cow-ghee']);
  assert.equal((await client.products({ category: 'no-such-category' })).total, 0);

  assert.deepEqual((await client.products({ q: 'sylheti' })).items.map((p) => p.slug), ['sylheti-premium-tea']);
  assert.deepEqual((await client.products({ q: 'ঘি' })).items.map((p) => p.slug), ['premium-cow-ghee']);
  assert.equal((await client.products({ q: 'sylheti ghee' })).total, 0); // every word must match
  assert.equal((await client.products({ q: 'zzzz' })).total, 0);

  const prices = async (sort: 'price_asc' | 'price_desc') => (await client.products({ sort })).items.map((p) => p.price);
  const asc = await prices('price_asc');
  assert.deepEqual(asc, [...asc].sort((a, b) => a - b));
  assert.deepEqual(await prices('price_desc'), [...asc].reverse());

  const newest = (await client.products({ sort: 'newest' })).items.map((p) => p.slug);
  assert.equal(newest[0], 'tea-gift-collection');
  const featured = (await client.products({ sort: 'featured' })).items.map((p) => p.slug);
  assert.deepEqual(featured.slice(0, 2), ['sylheti-premium-tea', 'premium-cow-ghee']);

  const second = await client.products({ limit: 2, offset: 2 });
  assert.equal(second.items.length, 2);
  assert.equal(second.total, 6);
});

test('errors from the API become ApiError', async () => {
  const client = createApiClient({ baseUrl: base });
  await assert.rejects(client.product('does-not-exist'), (e: unknown) => isNotFound(e));
  await assert.rejects(client.products({ limit: 0 }), (e: unknown) => e instanceof ApiError && e.kind === 'http' && e.status === 422);
  const down = createMockApi(richCatalog(), { delayMs: 0, fail: true });
  await new Promise<void>((resolve) => down.listen(0, '127.0.0.1', resolve));
  try {
    const failing = createApiClient({ baseUrl: `http://127.0.0.1:${(down.address() as AddressInfo).port}` });
    await assert.rejects(failing.categories(), (e: unknown) => e instanceof ApiError && e.status === 503);
  } finally {
    down.close();
  }
});
