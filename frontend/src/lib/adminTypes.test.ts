import assert from 'node:assert/strict';
import { test } from 'node:test';
import { hasAdminRole, parseImage, parseImageList, parseStaff } from './adminTypes.ts';

const staff = { id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['super_admin'], permissions: [], isOwner: false };

test('parseStaff reads the camelCase answer of the server', () => {
  const parsed = parseStaff({ id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['admin'] });
  assert.deepEqual(parsed, { ...staff, roleCodes: ['admin'] });
});

test('parseStaff reads the permissions and the owner flag', () => {
  const parsed = parseStaff({
    id: 's1',
    email: 'owner@example.com',
    fullName: 'Owner',
    roleCodes: ['super_admin'],
    permissions: ['products.view', 'media.upload'],
    isOwner: true,
  });
  assert.deepEqual(parsed?.permissions, ['products.view', 'media.upload']);
  assert.equal(parsed?.isOwner, true);
});

test('parseStaff of an answer without permissions gives an empty set', () => {
  const parsed = parseStaff({ id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: [] });
  assert.deepEqual(parsed?.permissions, []);
  assert.equal(parsed?.isOwner, false);
});

test('parseStaff refuses an answer without an id or an e-mail', () => {
  assert.equal(parseStaff({ email: 'owner@example.com' }), null);
  assert.equal(parseStaff({ id: 's1' }), null);
  assert.equal(parseStaff(null), null);
  assert.equal(parseStaff('nope'), null);
});

test('only super_admin and admin may work on the shop', () => {
  assert.equal(hasAdminRole({ ...staff, roleCodes: ['super_admin'] }), true);
  assert.equal(hasAdminRole({ ...staff, roleCodes: ['admin'] }), true);
  assert.equal(hasAdminRole({ ...staff, roleCodes: ['customer_support'] }), false);
  assert.equal(hasAdminRole({ ...staff, roleCodes: [] }), false);
  assert.equal(hasAdminRole(null), false);
});

test('parseImage reads one picture', () => {
  const parsed = parseImage({
    id: 'i1',
    productId: 'p1',
    cloudinaryPublicId: 'abc123',
    url: 'https://res.cloudinary.com/x/image/upload/a1.jpg',
    altText: 'a tin of tea',
    sortOrder: 2,
    isPrimary: true,
  });
  assert.equal(parsed?.id, 'i1');
  assert.equal(parsed?.productId, 'p1');
  assert.equal(parsed?.altText, 'a tin of tea');
  assert.equal(parsed?.sortOrder, 2);
  assert.equal(parsed?.isPrimary, true);
});

test('parseImage drops an answer that is not a picture', () => {
  assert.equal(parseImage({ id: 'i1' }), null);
  assert.equal(parseImage(null), null);
});

test('parseImageList keeps the pictures and drops the rest', () => {
  const list = parseImageList({
    items: [
      { id: 'i1', productId: 'p1', cloudinaryPublicId: 'a', url: 'u', altText: null, sortOrder: 0, isPrimary: true },
      { id: 'i2', productId: 'p1', cloudinaryPublicId: 'b', url: 'u', altText: null, sortOrder: 1, isPrimary: false },
      { nope: true },
    ],
  });
  assert.equal(list.length, 2);
  assert.equal(list[0].id, 'i1');
  assert.equal(list[1].id, 'i2');
});

test('parseImageList of a wrong answer is an empty list', () => {
  assert.deepEqual(parseImageList(null), []);
  assert.deepEqual(parseImageList({ items: 'nope' }), []);
});
