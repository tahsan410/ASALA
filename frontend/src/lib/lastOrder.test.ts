import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { KeyValueStore } from './attempt.ts';
import type { OrderConfirmation } from './checkoutTypes.ts';
import { loadLastOrder, saveLastOrder } from './lastOrder.ts';

const store = (): KeyValueStore & { data: Map<string, string> } => {
  const data = new Map<string, string>();
  return { data, getItem: (k) => data.get(k) ?? null, setItem: (k, v) => void data.set(k, v), removeItem: (k) => void data.delete(k) };
};

const order: OrderConfirmation = {
  orderNumber: 'ASALA-000123',
  status: 'pending',
  placedAt: '2026-01-01T00:00:00Z',
  replayed: false,
  customerName: 'রহিম',
  phoneMasked: '+88017•••••678',
  delivery: { zoneName: 'Dhaka City', district: 'Dhaka', area: null },
  items: [{ name: 'চা', variantLabel: '২৫০ গ্রাম', quantity: 2, unitPrice: 350, lineTotal: 700 }],
  subtotal: 700,
  deliveryCharge: 60,
  total: 760,
  paymentMethod: 'cod',
  advanceRequired: 60,
  balanceDueOnDelivery: 700,
  advanceStatus: 'awaiting_verification',
  payment: { method: 'bkash', amount: 60, status: 'awaiting_verification', trxIdMasked: '••••••5E4C' },
};

test('the last order survives a refresh of the confirmation page', () => {
  const s = store();
  saveLastOrder(s, order);
  assert.deepEqual(loadLastOrder(s), order);
});

test('nothing, damaged or wrong-shaped data gives null, never a crash', () => {
  const s = store();
  assert.equal(loadLastOrder(s), null);
  assert.equal(loadLastOrder(null), null);
  s.data.set('asala.lastOrder.v1', 'not json');
  assert.equal(loadLastOrder(s), null);
  s.data.set('asala.lastOrder.v1', JSON.stringify({ orderNumber: 'x' }));
  assert.equal(loadLastOrder(s), null);
});
