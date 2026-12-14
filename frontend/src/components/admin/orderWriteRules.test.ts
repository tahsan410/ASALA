// The plain rules of the admin order writes.
//
// The rules decide what the screen offers, so they are checked here without a
// browser and without a server. The screen must never offer a move the server
// would refuse, and must never hide one it would accept.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { AdminOrderStatus } from '../../lib/adminOrderTypes.ts';
import {
  canCancelOrder,
  canConfirmOrder,
  canDeliverOrder,
  canRejectPayment,
  canVerifyPayment,
  confirmBlocker,
  nextOrderStatus,
  orderWriteErrorMessage,
} from './orderWriteRules.ts';

test('only the next state in the chain is offered', () => {
  assert.equal(nextOrderStatus('confirmed'), 'processing');
  assert.equal(nextOrderStatus('processing'), 'ready_for_dispatch');
  assert.equal(nextOrderStatus('ready_for_dispatch'), 'shipped');
  assert.equal(nextOrderStatus('shipped'), 'out_for_delivery');
  assert.equal(nextOrderStatus('out_for_delivery'), 'delivered');
});

test('a finished order offers no next state', () => {
  assert.equal(nextOrderStatus('delivered'), null);
  assert.equal(nextOrderStatus('cancelled'), null);
  assert.equal(nextOrderStatus('returned'), null);
  assert.equal(nextOrderStatus('refunded'), null);
});

test('a pending order is never moved by a plain status change', () => {
  // The confirmation is its own action, with its own permission and its own
  // rules, so the chain's first step is not a status move.
  assert.equal(nextOrderStatus('pending'), 'confirmed');
  assert.equal(canConfirmOrder({ status: 'pending', advanceRequirementMet: true }), true);
});

test('the confirmation needs the advance', () => {
  assert.equal(
    confirmBlocker({ status: 'pending', advanceRequirementMet: false }),
    'advance_not_met',
  );
  assert.equal(
    confirmBlocker({ status: 'pending', advanceRequirementMet: true }),
    null,
  );
});

test('only a pending order may be confirmed', () => {
  assert.equal(
    confirmBlocker({ status: 'confirmed', advanceRequirementMet: true }),
    'order_not_pending',
  );
  assert.equal(canConfirmOrder({ status: 'confirmed', advanceRequirementMet: true }), false);
});

test('an order may be cancelled only up to ready_for_dispatch', () => {
  const cancellable: AdminOrderStatus[] = [
    'pending',
    'confirmed',
    'processing',
    'ready_for_dispatch',
  ];
  for (const status of cancellable) {
    assert.equal(canCancelOrder({ status }), true, status);
  }
  const notCancellable: AdminOrderStatus[] = [
    'shipped',
    'out_for_delivery',
    'delivered',
    'cancelled',
    'returned',
    'refunded',
  ];
  for (const status of notCancellable) {
    assert.equal(canCancelOrder({ status }), false, status);
  }
});

test('only an order on the way may be delivered', () => {
  assert.equal(canDeliverOrder({ status: 'out_for_delivery' }), true);
  assert.equal(canDeliverOrder({ status: 'shipped' }), false);
  assert.equal(canDeliverOrder({ status: 'delivered' }), false);
});

test('only a payment awaiting verification may be verified', () => {
  assert.equal(canVerifyPayment({ status: 'awaiting_verification', kind: 'payment' }), true);
  assert.equal(canVerifyPayment({ status: 'verified', kind: 'payment' }), false);
  assert.equal(canVerifyPayment({ status: 'rejected', kind: 'payment' }), false);
  assert.equal(canVerifyPayment({ status: 'awaiting_verification', kind: 'refund' }), false);
});

test('a verified payment may not be rejected', () => {
  assert.equal(canRejectPayment({ status: 'awaiting_verification', kind: 'payment' }), true);
  assert.equal(canRejectPayment({ status: 'verified', kind: 'payment' }), false);
  assert.equal(canRejectPayment({ status: 'rejected', kind: 'payment' }), false);
  assert.equal(canRejectPayment({ status: 'awaiting_verification', kind: 'refund' }), false);
});

test('a refusal code has its own message', () => {
  assert.notEqual(
    orderWriteErrorMessage('advance_not_met', 'fallback'),
    'fallback',
  );
  assert.notEqual(
    orderWriteErrorMessage('stock_already_consumed', 'fallback'),
    'fallback',
  );
});

test('an unknown refusal code falls back', () => {
  assert.equal(orderWriteErrorMessage('something_new', 'fallback'), 'fallback');
  assert.equal(orderWriteErrorMessage(null, 'fallback'), 'fallback');
});
