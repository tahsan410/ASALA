// The rules of the admin order API, as the browser sees them.
//
// The browser checks the shape of every answer before it puts anything on the
// screen, so a broken answer must give an empty list rather than a crash.
//
// The admin order answer holds the customer's name, phone, address and the
// payment details. That is the point of the admin screen. The public
// tracking answer is a different shape and a different file.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  isKnownOrderStatus,
  parseAdminOrder,
  parseAdminOrderList,
  parseAdminOrderListItem,
} from './adminOrderTypes.ts';

// ---- reading one list row --------------------------------------------------

test('parseAdminOrderListItem reads the whole row', () => {
  const item = parseAdminOrderListItem({
    id: 'o1',
    orderNumber: 'ASALA-000123',
    status: 'pending',
    placedAt: '2026-02-01T10:00:00Z',
    customerName: 'Rahim Uddin',
    customerPhone: '+8801712345678',
    deliveryZoneName: 'Dhaka City',
    shipDistrict: 'Dhaka',
    shipArea: 'Mirpur',
    itemCount: 2,
    totalQuantity: 3,
    subtotal: 700,
    discountTotal: 0,
    deliveryCharge: 60,
    total: 760,
    paymentMethod: 'cod',
    advanceRequired: 60,
    balanceDueOnDelivery: 700,
    advanceRequirementMet: false,
    verifiedPaymentAmount: 0,
    hasActivePayment: true,
    attentionFlaggedAt: null,
  });

  assert.ok(item);
  assert.equal(item.id, 'o1');
  assert.equal(item.orderNumber, 'ASALA-000123');
  assert.equal(item.status, 'pending');
  assert.equal(item.customerPhone, '+8801712345678');
  assert.equal(item.itemCount, 2);
  assert.equal(item.totalQuantity, 3);
  assert.equal(item.total, 760);
  assert.equal(item.advanceRequirementMet, false);
  assert.equal(item.hasActivePayment, true);
});

test('parseAdminOrderListItem refuses a row without an id', () => {
  assert.equal(parseAdminOrderListItem({ orderNumber: 'ASALA-000123' }), null);
  assert.equal(parseAdminOrderListItem({ id: 'o1' }), null);
  assert.equal(parseAdminOrderListItem(null), null);
  assert.equal(parseAdminOrderListItem('nonsense'), null);
});

test('an unknown status becomes pending rather than a broken row', () => {
  const item = parseAdminOrderListItem({ id: 'o1', orderNumber: 'ASALA-000123', status: 'teleported' });
  assert.ok(item);
  assert.equal(item.status, 'pending');
  assert.equal(isKnownOrderStatus('teleported'), false);
  assert.equal(isKnownOrderStatus('shipped'), true);
});

// ---- reading the list ------------------------------------------------------

test('parseAdminOrderList reads the items and the page', () => {
  const list = parseAdminOrderList({
    items: [{ id: 'o1', orderNumber: 'ASALA-000123', status: 'pending' }],
    total: 1,
    limit: 50,
    offset: 0,
  });
  assert.equal(list.items.length, 1);
  assert.equal(list.total, 1);
  assert.equal(list.limit, 50);
  assert.equal(list.offset, 0);
});

test('parseAdminOrderList drops the broken rows and keeps the good ones', () => {
  const list = parseAdminOrderList({
    items: [
      { id: 'o1', orderNumber: 'ASALA-000123' },
      { orderNumber: 'ASALA-000124' },
      null,
      'nonsense',
    ],
    total: 4,
  });
  assert.equal(list.items.length, 1);
  assert.equal(list.items[0].id, 'o1');
});

test('a broken list gives an empty list and no crash', () => {
  const list = parseAdminOrderList(null);
  assert.deepEqual(list.items, []);
  assert.equal(list.total, 0);
});

// ---- reading one order -----------------------------------------------------

test('parseAdminOrder reads the customer, the items and the payments', () => {
  const order = parseAdminOrder({
    id: 'o1',
    orderNumber: 'ASALA-000123',
    status: 'confirmed',
    placedAt: '2026-02-01T10:00:00Z',
    paymentMethod: 'cod',
    contact: { name: 'Rahim Uddin', phone: '+8801712345678', email: 'rahim@example.com' },
    delivery: {
      recipientName: 'Rahim Uddin',
      phone: '+8801712345678',
      district: 'Dhaka',
      area: 'Mirpur',
      addressLine: 'House 12, Road 5',
      notes: null,
      zoneName: 'Dhaka City',
    },
    items: [
      {
        id: 'i1',
        variantId: 'v1',
        productName: 'Tea',
        variantLabel: '250 g',
        sku: 'SKU-1',
        netWeightG: 250,
        unitPrice: 350,
        quantity: 2,
        lineDiscount: 0,
        lineTotal: 700,
      },
    ],
    subtotal: 700,
    discountTotal: 0,
    deliveryCharge: 60,
    total: 760,
    advanceRequired: 60,
    balanceDueOnDelivery: 700,
    advanceRequirementMet: true,
    verifiedPaymentAmount: 60,
    hasActivePayment: true,
    confirmedAt: '2026-02-01T12:00:00Z',
    confirmedByStaffId: 's1',
    confirmedVia: 'admin',
    attentionFlaggedAt: null,
    attentionReason: null,
    cancelledAt: null,
    cancelReasonCode: null,
    cancelNote: null,
    payments: [
      {
        id: 'p1',
        method: 'bkash',
        purpose: 'delivery_charge_advance',
        kind: 'payment',
        amount: 60,
        status: 'verified',
        gatewayTxnId: 'TABCDEF123',
        payerNumberLast4: '5678',
        verifiedAt: '2026-02-01T11:00:00Z',
        rejectedReason: null,
        createdAt: '2026-02-01T10:30:00Z',
      },
    ],
    events: [
      {
        id: 'e1',
        eventType: 'confirmed',
        fromStatus: 'pending',
        toStatus: 'confirmed',
        actor: 'Owner',
        note: null,
        createdAt: '2026-02-01T12:00:00Z',
      },
    ],
    notes: [{ id: 'n1', note: 'Called the customer', staffName: 'Owner', createdAt: '2026-02-01T13:00:00Z' }],
    reservations: [
      { id: 'r1', orderItemId: 'i1', variantId: 'v1', quantity: 2, status: 'consumed' },
    ],
    shipment: {
      id: 'sh1',
      status: 'shipped',
      courierName: 'Pathao',
      trackingRef: 'TRK-1',
      codAmountToCollect: 700,
    },
  });

  assert.ok(order);
  assert.equal(order.orderNumber, 'ASALA-000123');
  assert.equal(order.status, 'confirmed');
  assert.equal(order.contact.phone, '+8801712345678');
  assert.equal(order.delivery.addressLine, 'House 12, Road 5');
  assert.equal(order.items.length, 1);
  assert.equal(order.items[0].lineTotal, 700);
  assert.equal(order.payments.length, 1);
  assert.equal(order.payments[0].gatewayTxnId, 'TABCDEF123');
  assert.equal(order.payments[0].status, 'verified');
  assert.equal(order.events.length, 1);
  assert.equal(order.events[0].actor, 'Owner');
  assert.equal(order.notes.length, 1);
  assert.equal(order.reservations.length, 1);
  assert.equal(order.shipment?.trackingRef, 'TRK-1');
});

test('parseAdminOrder refuses an answer without an order number', () => {
  assert.equal(parseAdminOrder({ id: 'o1' }), null);
  assert.equal(parseAdminOrder(null), null);
  assert.equal(parseAdminOrder('nonsense'), null);
});

test('an order without a shipment gives null, not a crash', () => {
  const order = parseAdminOrder({ id: 'o1', orderNumber: 'ASALA-000123', shipment: null });
  assert.ok(order);
  assert.equal(order.shipment, null);
  assert.deepEqual(order.payments, []);
  assert.deepEqual(order.events, []);
  assert.deepEqual(order.items, []);
});

test('an unknown payment status becomes awaiting_verification', () => {
  const order = parseAdminOrder({
    id: 'o1',
    orderNumber: 'ASALA-000123',
    payments: [{ id: 'p1', status: 'teleported' }],
  });
  assert.ok(order);
  assert.equal(order.payments[0].status, 'awaiting_verification');
});
