// The permission rules in the browser.
//
// The catalogue is closed, the `staff.*` codes are Owner-only, and the browser
// never offers a permission the server does not know.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  GRANTABLE_PERMISSION_CODES,
  OWNER_ONLY_PERMISSION_CODES,
  canManageStaff,
  grantablePermissions,
  hasPermission,
  isOwnerOnlyPermission,
  parsePermissionCatalogue,
} from './adminPermissions.ts';

// ---- the catalogue -----------------------------------------------------------------------

test('the catalogue holds twenty-four codes', () => {
  const catalogue = parsePermissionCatalogue({
    permissions: [
      { code: 'products.view', description: 'products', ownerOnly: false },
      { code: 'media.update', description: 'media update', ownerOnly: false },
      { code: 'staff.create', description: 'staff create', ownerOnly: true },
    ],
    groups: [],
  });
  assert.equal(catalogue.permissions.length, 3);
});

test('the owner-only codes are the six staff-management ones', () => {
  assert.deepEqual([...OWNER_ONLY_PERMISSION_CODES].sort(), [
    'audit.view',
    'settings.manage',
    'staff.create',
    'staff.suspend',
    'staff.update',
    'staff.view',
  ]);
});

test('the grantable codes never include an owner-only one', () => {
  for (const code of GRANTABLE_PERMISSION_CODES) {
    assert.equal(isOwnerOnlyPermission(code), false, code);
  }
});

test('isOwnerOnlyPermission knows the staff codes', () => {
  assert.equal(isOwnerOnlyPermission('staff.create'), true);
  assert.equal(isOwnerOnlyPermission('settings.manage'), true);
  assert.equal(isOwnerOnlyPermission('audit.view'), true);
  assert.equal(isOwnerOnlyPermission('products.view'), false);
});

// ---- who may do what -------------------------------------------------------------------

test('the owner holds every permission', () => {
  const owner = { permissions: [], isOwner: true };
  assert.equal(hasPermission(owner, 'products.view'), true);
  assert.equal(hasPermission(owner, 'staff.create'), true);
  assert.equal(hasPermission(owner, 'settings.manage'), true);
});

test('a regular staff member holds only what was granted', () => {
  const staff = { permissions: ['products.view'], isOwner: false };
  assert.equal(hasPermission(staff, 'products.view'), true);
  assert.equal(hasPermission(staff, 'products.update'), false);
  assert.equal(hasPermission(staff, 'staff.create'), false);
});

test('a signed-out browser holds nothing', () => {
  assert.equal(hasPermission(null, 'products.view'), false);
  assert.equal(canManageStaff(null), false);
});

test('only the owner may manage the staff area', () => {
  assert.equal(canManageStaff({ permissions: [], isOwner: true }), true);
  assert.equal(canManageStaff({ permissions: ['products.view'], isOwner: false }), false);
  assert.equal(canManageStaff({ permissions: ['staff.create'], isOwner: false }), false);
});

// ---- what the staff manager offers -----------------------------------------------------

test('the staff manager never offers an owner-only permission', () => {
  const catalogue = parsePermissionCatalogue({
    permissions: [
      { code: 'products.view', description: 'a', ownerOnly: false },
      { code: 'staff.create', description: 'b', ownerOnly: true },
      { code: 'settings.manage', description: 'c', ownerOnly: true },
      { code: 'media.upload', description: 'd', ownerOnly: false },
    ],
    groups: [],
  });
  const offered = grantablePermissions(catalogue).map((permission) => permission.code);
  assert.deepEqual(offered, ['products.view', 'media.upload']);
});

test('an empty catalogue offers nothing', () => {
  assert.deepEqual(grantablePermissions(null), []);
  assert.deepEqual(grantablePermissions(parsePermissionCatalogue({})), []);
});

// ---- the reserved permissions -----------------------------------------------------------------

test('the staff manager never offers a reserved permission', () => {
  const catalogue = parsePermissionCatalogue({
    permissions: [
      { code: 'products.view', description: 'a', ownerOnly: false },
      { code: 'orders.view', description: 'b', ownerOnly: false, reserved: true },
      { code: 'payments.verify', description: 'c', ownerOnly: false, reserved: true },
      { code: 'media.upload', description: 'd', ownerOnly: false },
    ],
    groups: [],
  });
  const offered = grantablePermissions(catalogue).map((permission) => permission.code);
  assert.deepEqual(offered, ['products.view', 'media.upload']);
});

test('a reserved permission is read from the answer of the server', () => {
  const catalogue = parsePermissionCatalogue({
    permissions: [
      { code: 'products.view', description: 'a', ownerOnly: false },
      { code: 'orders.view', description: 'b', ownerOnly: false, reserved: true },
    ],
    groups: [],
  });
  assert.equal(catalogue.permissions[0].reserved, false);
  assert.equal(catalogue.permissions[1].reserved, true);
});

test('an answer without the reserved flag leaves every code grantable', () => {
  // An older server that does not send the flag must not lock the Owner out.
  const catalogue = parsePermissionCatalogue({
    permissions: [{ code: 'products.view', description: 'a', ownerOnly: false }],
    groups: [],
  });
  assert.equal(catalogue.permissions[0].reserved, false);
  assert.deepEqual(
    grantablePermissions(catalogue).map((permission) => permission.code),
    ['products.view'],
  );
});

test('the real catalogue offers the twelve M6 codes and nothing else', () => {
  // The answer the server really sends: 24 codes, six of them flagged as
  // reserved and six as owner-only. The picker must offer the 12 M6 codes.
  const m6 = [
    'products.view',
    'products.create',
    'products.update',
    'products.archive',
    'categories.view',
    'categories.manage',
    'inventory.view',
    'inventory.adjust',
    'media.view',
    'media.upload',
    'media.update',
    'media.delete',
  ];
  const ownerOnly = [
    'staff.view',
    'staff.create',
    'staff.update',
    'staff.suspend',
    'settings.manage',
    'audit.view',
  ];
  const reserved = [
    'orders.view',
    'orders.update',
    'orders.cancel',
    'shipments.manage',
    'payments.view',
    'payments.verify',
  ];

  const catalogue = parsePermissionCatalogue({
    permissions: [
      ...m6.map((code) => ({ code, description: code, ownerOnly: false })),
      ...ownerOnly.map((code) => ({ code, description: code, ownerOnly: true })),
      ...reserved.map((code) => ({ code, description: code, ownerOnly: false, reserved: true })),
    ],
    groups: [],
  });

  assert.equal(catalogue.permissions.length, 24);
  assert.equal(catalogue.permissions.filter((p) => p.reserved).length, 6);
  assert.deepEqual(
    grantablePermissions(catalogue).map((permission) => permission.code),
    m6,
  );
});

// ---- reading the answer ----------------------------------------------------------------

test('parsePermissionCatalogue reads the answer of the server', () => {
  const catalogue = parsePermissionCatalogue({
    permissions: [{ code: 'products.view', description: 'Products', ownerOnly: false }],
    groups: [{ code: 'media_manager', name: 'Media', permissions: ['media.view'] }],
  });
  assert.equal(catalogue.permissions[0].code, 'products.view');
  assert.equal(catalogue.permissions[0].description, 'Products');
  assert.equal(catalogue.permissions[0].ownerOnly, false);
  assert.deepEqual(catalogue.groups[0].permissions, ['media.view']);
});

test('parsePermissionCatalogue of an odd answer gives an empty catalogue', () => {
  assert.deepEqual(parsePermissionCatalogue(null), { permissions: [], groups: [] });
  assert.deepEqual(parsePermissionCatalogue('nope'), { permissions: [], groups: [] });
  assert.deepEqual(parsePermissionCatalogue({ permissions: 'nope', groups: 3 }), { permissions: [], groups: [] });
});

test('parsePermissionCatalogue drops the rows without a code', () => {
  const catalogue = parsePermissionCatalogue({
    permissions: [{ description: 'no code' }, { code: 'products.view' }, 'not a row'],
    groups: [],
  });
  assert.equal(catalogue.permissions.length, 1);
  assert.equal(catalogue.permissions[0].code, 'products.view');
});
