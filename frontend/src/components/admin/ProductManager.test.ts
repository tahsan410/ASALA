// The rules of the product manager: who may do what, and how a product is
// named and labelled on the screen.
//
// The screen itself is React, so it is checked in the browser journey. What is
// checked here is the plain logic that decides what the screen offers.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { listItemLabel, productPermissions, stateLabel } from './productManagerRules.ts';

// ---- the permissions ------------------------------------------------------------------------

test('the owner may do everything in the product area', () => {
  const permissions = productPermissions({ permissions: [], isOwner: true });
  assert.equal(permissions.canView, true);
  assert.equal(permissions.canCreate, true);
  assert.equal(permissions.canUpdate, true);
  assert.equal(permissions.canArchive, true);
  assert.equal(permissions.canAdjustStock, true);
});

test('a staff member holds only what was granted', () => {
  const permissions = productPermissions({
    permissions: ['products.view', 'products.update'],
    isOwner: false,
  });
  assert.equal(permissions.canView, true);
  assert.equal(permissions.canUpdate, true);
  assert.equal(permissions.canCreate, false);
  assert.equal(permissions.canArchive, false);
  assert.equal(permissions.canAdjustStock, false);
});

test('the stock needs the inventory permission, not the product one', () => {
  const permissions = productPermissions({
    permissions: ['products.view', 'products.update', 'products.archive'],
    isOwner: false,
  });
  assert.equal(permissions.canAdjustStock, false);
  assert.equal(permissions.canArchive, true);
});

test('a signed-out browser may do nothing', () => {
  const permissions = productPermissions(null);
  assert.equal(permissions.canView, false);
  assert.equal(permissions.canCreate, false);
  assert.equal(permissions.canUpdate, false);
  assert.equal(permissions.canArchive, false);
  assert.equal(permissions.canAdjustStock, false);
});

test('a staff member with no permissions may do nothing', () => {
  const permissions = productPermissions({ permissions: [], isOwner: false });
  assert.equal(permissions.canView, false);
});

test('the product codes are the ones the server defines', () => {
  // The same five codes the router asks for. A typo here would hide a button
  // the server would have allowed.
  const permissions = productPermissions({
    permissions: [
      'products.view',
      'products.create',
      'products.update',
      'products.archive',
      'inventory.adjust',
    ],
    isOwner: false,
  });
  assert.deepEqual(permissions, {
    canView: true,
    canCreate: true,
    canUpdate: true,
    canArchive: true,
    canAdjustStock: true,
  });
});

// ---- the names ------------------------------------------------------------------------------

test('the label of a row is the Bangla name', () => {
  assert.equal(listItemLabel({ nameBn: 'সিলেটি চা', nameEn: 'Sylheti Tea', slug: 'sylheti-tea' }), 'সিলেটি চা');
});

test('a row without a Bangla name falls back to the English one', () => {
  assert.equal(listItemLabel({ nameBn: '', nameEn: 'Sylheti Tea', slug: 'sylheti-tea' }), 'Sylheti Tea');
});

test('a row without any name falls back to the slug', () => {
  assert.equal(listItemLabel({ nameBn: '', nameEn: null, slug: 'sylheti-tea' }), 'sylheti-tea');
});

// ---- the state labels ----------------------------------------------------------------------

test('every state has a label', () => {
  assert.equal(typeof stateLabel('archived'), 'string');
  assert.equal(typeof stateLabel('public'), 'string');
  assert.equal(typeof stateLabel('draft'), 'string');
  assert.notEqual(stateLabel('archived'), stateLabel('public'));
});
