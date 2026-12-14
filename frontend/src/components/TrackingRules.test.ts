// The plain rules of the public tracking screen.
//
// The messages are the important part: a wrong order number and a wrong phone
// must read the same, so the screen cannot help anybody guess an order.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  trackingAdvanceLabel,
  trackingFailureMessage,
  trackingMessage,
  trackingPlacedAt,
  trackingStatusLabel,
  trackingZoneLine,
} from './TrackingRules.ts';

test('a status has its own label, and an unknown one shows itself', () => {
  assert.equal(trackingStatusLabel('pending'), 'অপেক্ষমাণ');
  assert.equal(trackingStatusLabel('out_for_delivery'), 'ডেলিভারির পথে');
  assert.equal(trackingStatusLabel('something_new'), 'something_new');
});

test('the advance state has its own label', () => {
  assert.equal(trackingAdvanceLabel('advance_met'), 'অগ্রিম পরিশোধিত');
  assert.equal(trackingAdvanceLabel('advance_outstanding'), 'অগ্রিম বাকি আছে');
});

test('a wrong order number and a wrong phone read the same', () => {
  assert.equal(trackingFailureMessage('order_not_found'), trackingFailureMessage('anything_else'));
  assert.notEqual(trackingFailureMessage('order_not_found'), trackingFailureMessage('rate_limited'));
});

test('the rate limit has its own message', () => {
  assert.equal(trackingFailureMessage('rate_limited'), trackingMessage('tracking_rate_limited'));
});

test('an unknown message key falls back to the generic one', () => {
  assert.equal(trackingMessage('nope'), trackingMessage('tracking_not_found'));
});

test('the zone line keeps the zone, the area and the district', () => {
  assert.equal(trackingZoneLine('Dhaka City', 'Dhaka', 'Mirpur'), 'Dhaka City — Mirpur, Dhaka');
});

test('the zone line drops the parts that are not there', () => {
  assert.equal(trackingZoneLine('Dhaka City', '', ''), 'Dhaka City');
  assert.equal(trackingZoneLine('', 'Dhaka', ''), 'Dhaka');
  assert.equal(trackingZoneLine('', '', ''), '');
});

test('the date is written the way the shop reads it', () => {
  const written = trackingPlacedAt('2026-02-01T10:00:00Z');
  assert.ok(written.length > 0);
  assert.notEqual(written, '2026-02-01T10:00:00Z');
});

test('an empty date stays empty', () => {
  assert.equal(trackingPlacedAt(''), '');
});
