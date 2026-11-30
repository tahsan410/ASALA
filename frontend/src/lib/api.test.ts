import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildUrl, createApiClient } from './api.ts';
import { ApiError, describeError, isNotFound } from './apiError.ts';
import { normalizeBaseUrl } from './config.ts';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const variant = { id: 'v1', sku: 'S-1', label: '250 g', netWeightG: 250, price: 350, compareAtPrice: 420, discountPercent: 17 };
const summary = {
  id: 'p1',
  slug: 'tea',
  name: 'Tea',
  nameEn: null,
  shortDescription: null,
  category: { slug: 'tea', name: 'Tea' },
  price: 350,
  compareAtPrice: 420,
  discountPercent: 17,
  image: null,
  imageAlt: null,
  isFeatured: false,
  variants: [variant],
};
const detail = { ...summary, description: null, ingredients: null, usageInstructions: null, specifications: {}, images: [], seoTitle: null, seoDescription: null };

type Call = { url: string; init?: RequestInit };
function client(respond: (url: string) => Response | Promise<Response>, baseUrl = '', calls: Call[] = []) {
  return createApiClient({
    baseUrl,
    fetchImpl: async (url, init) => {
      calls.push({ url, init });
      return respond(url);
    },
  });
}

test('buildUrl skips empty values and encodes the rest', () => {
  assert.equal(buildUrl('', '/api/categories'), '/api/categories');
  assert.equal(buildUrl('', '/api/products', { a: null, b: undefined, c: '', d: 0 }), '/api/products?d=0');
  const url = buildUrl('https://api.example.com', '/api/products', { q: 'সিলেটি চা & ঘি' });
  assert.equal(new URL(url).searchParams.get('q'), 'সিলেটি চা & ঘি');
  assert.ok(url.startsWith('https://api.example.com/api/products?q='));
});

test('categories(): GET /api/categories with only the Accept header', async () => {
  const calls: Call[] = [];
  const c = client(() => json({ items: [{ id: 'c1', slug: 'tea', name: 'চা', nameEn: null, sortOrder: 0, productCount: 2, image: null }] }), '', calls);
  const result = await c.categories();
  assert.equal(result[0].slug, 'tea');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/categories');
  assert.equal(calls[0].init?.method, 'GET');
  assert.deepEqual(calls[0].init?.headers, { Accept: 'application/json' }); // nothing that would trigger a CORS preflight
});

test('products(): sends category, q, sort and paging; leaves out the default sort', async () => {
  const calls: Call[] = [];
  const c = client(() => json({ items: [summary], total: 1, limit: 100, offset: 0 }), '', calls);
  const page = await c.products({ category: 'tea', q: 'সিলেটি চা', sort: 'price_asc', limit: 100 });
  assert.equal(page.total, 1);
  assert.equal(page.items[0].variants[0].netWeightG, 250);
  const params = new URL(calls[0].url, 'http://x').searchParams;
  assert.equal(new URL(calls[0].url, 'http://x').pathname, '/api/products');
  assert.deepEqual(Object.fromEntries(params), { category: 'tea', q: 'সিলেটি চা', sort: 'price_asc', limit: '100' });

  await c.products({ sort: 'featured' });
  assert.equal(calls[1].url, '/api/products');
});

test('product(): path is encoded and the detail is parsed', async () => {
  const calls: Call[] = [];
  const c = client(() => json(detail), 'https://api.example.com', calls);
  const product = await c.product('a b/c');
  assert.equal(calls[0].url, 'https://api.example.com/api/products/a%20b%2Fc');
  assert.equal(product.slug, 'tea');
  assert.deepEqual(product.specifications, {});
});

test('404 becomes a not-found ApiError', async () => {
  const c = client(() => json({ detail: 'Product not found' }, 404));
  await assert.rejects(c.product('nope'), (e: unknown) => e instanceof ApiError && isNotFound(e) && e.status === 404);
});

test('5xx, network failure, timeout, bad JSON and wrong shape each get their own error kind', async () => {
  await assert.rejects(client(() => json({ detail: 'x' }, 503)).categories(), (e: unknown) => e instanceof ApiError && e.kind === 'http' && e.status === 503);

  const offline = createApiClient({ baseUrl: '', fetchImpl: async () => Promise.reject(new TypeError('Failed to fetch')) });
  await assert.rejects(offline.categories(), (e: unknown) => e instanceof ApiError && e.kind === 'network');

  const hanging = createApiClient({
    baseUrl: '',
    timeoutMs: 20,
    fetchImpl: (_url, init) => new Promise((_resolve, reject) => init?.signal?.addEventListener('abort', () => reject(new Error('aborted')))),
  });
  await assert.rejects(hanging.categories(), (e: unknown) => e instanceof ApiError && e.kind === 'timeout');

  await assert.rejects(client(() => new Response('<html>oops</html>', { status: 200 })).categories(), (e: unknown) => e instanceof ApiError && e.kind === 'parse');
  await assert.rejects(client(() => json({ items: [{ id: 'c1' }] })).categories(), (e: unknown) => e instanceof ApiError && e.kind === 'parse');
  await assert.rejects(client(() => json({ items: [{ ...summary, variants: [] }], total: 1, limit: 1, offset: 0 })).products(), (e: unknown) => e instanceof ApiError && e.kind === 'parse');
  await assert.rejects(client(() => json({ ...detail, images: 'nope' })).product('tea'), (e: unknown) => e instanceof ApiError && e.kind === 'parse');
});

test('error messages for visitors never contain server details', () => {
  for (const error of [new ApiError('network', 'secret-host'), new ApiError('timeout', 'x'), new ApiError('parse', 'path'), new ApiError('http', 'raw', 503), new ApiError('http', 'raw', 422)]) {
    const text = describeError(error);
    assert.ok(text.title.length > 0 && text.message.length > 0);
    assert.ok(!/secret-host|raw|path/.test(text.title + text.message));
  }
});

test('normalizeBaseUrl accepts http(s) addresses only and trims trailing slashes', () => {
  assert.equal(normalizeBaseUrl(undefined), '');
  assert.equal(normalizeBaseUrl('   '), '');
  assert.equal(normalizeBaseUrl('https://asala-api.onrender.com/'), 'https://asala-api.onrender.com');
  assert.equal(normalizeBaseUrl('http://127.0.0.1:8000'), 'http://127.0.0.1:8000');
  assert.equal(normalizeBaseUrl('https://example.com/base//'), 'https://example.com/base');
  assert.equal(normalizeBaseUrl('javascript:alert(1)'), '');
  assert.equal(normalizeBaseUrl('not a url'), '');
  assert.equal(normalizeBaseUrl('ftp://example.com'), '');
});
