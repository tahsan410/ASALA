// Tests for the category calls of the admin API client.
//
// These check the two things that matter for a category manager: that the
// MANAGER list and the product DROPDOWN list are two different calls to two
// different endpoints, and that every category write goes to the right path
// with the right method.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createAdminApi } from './adminApi.ts';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

type Call = { url: string; init?: RequestInit };

function client(
  respond: (url: string, init?: RequestInit) => Response | Promise<Response>,
  calls: Call[] = [],
) {
  return createAdminApi({
    baseUrl: '',
    token: () => 'tok-123',
    fetchImpl: async (url, init) => {
      calls.push({ url, init });
      return respond(url, init);
    },
  });
}

const CATEGORY = {
  id: 'c1',
  slug: 'cha-pata',
  nameBn: 'চা পাতা',
  nameEn: null,
  parentId: null,
  sortOrder: 0,
  isActive: true,
  isArchived: false,
  productCount: 0,
};

test('the dropdown list and the manager list are two different calls', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ items: [CATEGORY] }), calls);

  await api.categories();
  await api.categoryManagerList();

  assert.equal(calls[0].url, '/api/admin/products/categories');
  assert.equal(calls[1].url, '/api/admin/products/categories/all');
});

test('the manager list keeps the archived categories', async () => {
  const api = client(() =>
    json({ items: [{ ...CATEGORY, isArchived: true, isActive: false }] }),
  );
  const list = await api.categoryManagerList();
  assert.equal(list.items.length, 1);
  assert.equal(list.items[0].isArchived, true);
  assert.equal(list.items[0].isActive, false);
});

test('a category is created with a POST to the categories path', async () => {
  const calls: Call[] = [];
  const api = client(() => json(CATEGORY, 201), calls);

  const category = await api.createCategory({ nameBn: 'চা পাতা', nameEn: null, slug: null, sortOrder: 0 });

  assert.equal(calls[0].url, '/api/admin/products/categories');
  assert.equal((calls[0].init as RequestInit).method, 'POST');
  assert.equal(category.id, 'c1');
  assert.equal(category.nameBn, 'চা পাতা');
});

test('a category is updated with a PATCH to its own path', async () => {
  const calls: Call[] = [];
  const api = client(() => json(CATEGORY), calls);

  await api.updateCategory('c1', { nameBn: 'নতুন নাম' });

  assert.equal(calls[0].url, '/api/admin/products/categories/c1');
  assert.equal((calls[0].init as RequestInit).method, 'PATCH');
});

test('the lifecycle calls each have their own path', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ category: CATEGORY }), calls);

  await api.activateCategory('c1');
  await api.deactivateCategory('c1');
  await api.archiveCategory('c1');

  assert.equal(calls[0].url, '/api/admin/products/categories/c1/activate');
  assert.equal(calls[1].url, '/api/admin/products/categories/c1/deactivate');
  assert.equal(calls[2].url, '/api/admin/products/categories/c1/archive');
  for (const call of calls) {
    assert.equal((call.init as RequestInit).method, 'POST');
  }
});

test('a category id is escaped in the path', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ category: CATEGORY }), calls);

  await api.archiveCategory('a/b c');

  assert.equal(calls[0].url, '/api/admin/products/categories/a%2Fb%20c/archive');
});

test('a broken answer to a lifecycle call is refused', async () => {
  const api = client(() => json({ notACategory: true }));
  await assert.rejects(() => api.archiveCategory('c1'));
});

test('a broken answer to the manager list gives an empty list', async () => {
  const api = client(() => json({ items: 'nope' }));
  const list = await api.categoryManagerList();
  assert.deepEqual(list.items, []);
});