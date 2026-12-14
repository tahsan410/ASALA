// The rules of the order manager: how an order is labelled and how the pager
// counts.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  formatDeliveryAddress,
  formatMoney,
  ORDER_STATUS_OPTIONS,
  orderPage,
  orderStatusLabel,
} from './orderManagerRules.ts';

// ---- the status labels -----------------------------------------------------

test('every status of an order has a label', () => {
  const statuses = [
    'pending',
    'confirmed',
    'processing',
    'ready_for_dispatch',
    'shipped',
    'out_for_delivery',
    'delivered',
    'cancelled',
    'returned',
    'refunded',
  ];
  assert.deepEqual(
    ORDER_STATUS_OPTIONS.map((option) => option.value),
    statuses,
  );
  for (const status of statuses) {
    const label = orderStatusLabel(status);
    assert.ok(label.length > 0, status);
    assert.notEqual(label, status, `${status} must not fall back to its own name`);
  }
});

test('an unknown status shows its own name rather than an empty one', () => {
  assert.equal(orderStatusLabel('teleported'), 'teleported');
});

// ---- the money -------------------------------------------------------------

test('the money always shows two decimals', () => {
  assert.equal(formatMoney(410), '৳410.00');
  assert.equal(formatMoney(0), '৳0.00');
  assert.equal(formatMoney(60.5), '৳60.50');
});

// ---- the address -----------------------------------------------------------

test('the address joins only the parts that are there', () => {
  const address = formatDeliveryAddress({
    recipientName: 'Rahim Uddin',
    addressLine: 'House 12, Road 5',
    area: 'Mirpur',
    district: 'Dhaka',
    zoneName: 'Dhaka City',
  });
  assert.equal(address, 'Rahim Uddin — House 12, Road 5 — Mirpur, Dhaka — Dhaka City');
});

test('a missing part is left out, not shown as a blank', () => {
  const address = formatDeliveryAddress({
    recipientName: null,
    addressLine: 'House 12, Road 5',
    area: null,
    district: 'Dhaka',
    zoneName: 'Dhaka City',
  });
  assert.equal(address, 'House 12, Road 5 — Dhaka — Dhaka City');
  assert.ok(!address.includes('  '));
  assert.ok(!address.includes('—  —'));
});

test('an address with nothing in it is empty, not a row of dashes', () => {
  const address = formatDeliveryAddress({
    recipientName: null,
    addressLine: null,
    area: null,
    district: null,
    zoneName: '',
  });
  assert.equal(address, '');
});

// ---- the pager -------------------------------------------------------------

test('the pager counts the pages', () => {
  assert.deepEqual(orderPage(0, 50, 120), { page: 1, pages: 3 });
  assert.deepEqual(orderPage(50, 50, 120), { page: 2, pages: 3 });
  assert.deepEqual(orderPage(100, 50, 120), { page: 3, pages: 3 });
});

test('a short list is still one page', () => {
  assert.deepEqual(orderPage(0, 50, 5), { page: 1, pages: 1 });
  assert.deepEqual(orderPage(0, 50, 0), { page: 1, pages: 1 });
});

test('a broken page size does not divide by zero', () => {
  // A page size of zero would divide by zero. One row per page is the safe
  // reading: every order is still reachable and no page is a blank.
  assert.deepEqual(orderPage(0, 0, 10), { page: 1, pages: 10 });
  assert.deepEqual(orderPage(0, -5, 10), { page: 1, pages: 10 });
  assert.deepEqual(orderPage(0, 0, 0), { page: 1, pages: 1 });
});

test('a negative offset does not give a page before the first one', () => {
  assert.deepEqual(orderPage(-10, 50, 120), { page: 1, pages: 3 });
});
