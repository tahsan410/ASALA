// Tests for the admin category types.
//
// The parsers are the boundary between the server's answer and the screen, so
// they are tested against the real wire shape, against a broken answer, and
// against an answer that is missing something.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  parseAdminCategory,
  parseAdminCategoryManagerList,
  parseAdminCategoryState,
} from './adminCategoryTypes.ts';

const WIRE = {
  id: 'c1',
  slug: 'cha-pata',
  nameBn: 'চা পাতা',
  nameEn: 'Tea Leaves',
  parentId: null,
  sortOrder: 3,
  isActive: true,
  isArchived: false,
  productCount: 2,
  createdAt: '2026-12-01T00:00:00Z',
  updatedAt: '2026-12-02T00:00:00Z',
};

test('a category is read from the camelCase names', () => {
  const category = parseAdminCategory(WIRE);
  assert.ok(category);
  assert.equal(category.id, 'c1');
  assert.equal(category.slug, 'cha-pata');
  assert.equal(category.nameBn, 'চা পাতা');
  assert.equal(category.nameEn, 'Tea Leaves');
  assert.equal(category.parentId, null);
  assert.equal(category.sortOrder, 3);
  assert.equal(category.isActive, true);
  assert.equal(category.isArchived, false);
  assert.equal(category.productCount, 2);
});

test('an answer without an id is not a category', () => {
  assert.equal(parseAdminCategory({ ...WIRE, id: '' }), null);
  assert.equal(parseAdminCategory({ ...WIRE, id: 42 }), null);
});

test('an answer that is not an object is not a category', () => {
  assert.equal(parseAdminCategory(null), null);
  assert.equal(parseAdminCategory('nope'), null);
  assert.equal(parseAdminCategory([1, 2]), null);
});

test('a missing flag is false and a missing count is zero', () => {
  const category = parseAdminCategory({ id: 'c1' });
  assert.ok(category);
  assert.equal(category.isActive, false);
  assert.equal(category.isArchived, false);
  assert.equal(category.productCount, 0);
  assert.equal(category.sortOrder, 0);
  assert.equal(category.nameEn, null);
  assert.equal(category.parentId, null);
});

test('the manager list reads every category, archived ones included', () => {
  const list = parseAdminCategoryManagerList({
    items: [
      WIRE,
      { ...WIRE, id: 'c2', slug: 'archived-one', isArchived: true, isActive: false },
    ],
  });
  assert.equal(list.items.length, 2);
  assert.equal(list.items[1].isArchived, true);
  assert.equal(list.items[1].isActive, false);
});

test('a broken list gives an empty list, never a crash', () => {
  assert.deepEqual(parseAdminCategoryManagerList(null).items, []);
  assert.deepEqual(parseAdminCategoryManagerList({ items: 'nope' }).items, []);
  assert.deepEqual(parseAdminCategoryManagerList({}).items, []);
  assert.deepEqual(parseAdminCategoryManagerList({ items: [null, 7] }).items, []);
});

test('the lifecycle answer is read from inside the category key', () => {
  const state = parseAdminCategoryState({ category: WIRE });
  assert.ok(state);
  assert.equal(state.category.id, 'c1');
  assert.equal(state.category.productCount, 2);
});

test('a lifecycle answer without a category is refused', () => {
  assert.equal(parseAdminCategoryState({}), null);
  assert.equal(parseAdminCategoryState({ category: { id: '' } }), null);
  assert.equal(parseAdminCategoryState(null), null);
});