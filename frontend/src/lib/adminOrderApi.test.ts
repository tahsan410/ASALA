// The order calls of the admin API, as the browser sees them.
//
// The list carries the filters in the query string, and the order number in
// the path is escaped, so an id can never break out of the path.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createAdminApi } from './adminApi.ts';
import { ApiError } from './apiError.ts';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

type Call = { url: string; init?: RequestInit };

function client(respond: (url: string, init?: RequestInit) => Response | Promise<Response>, calls: Call[] = []) {
  return createAdminApi({
    baseUrl: '',
    token: () => 'tok-123',
    fetchImpl: async (url, init) => {
      calls.push({ url, init });
      return respond(url, init);
    },
  });
}

const LIST_ANSWER = {
  items: [
    {
      id: 'o1',
      orderNumber: 'ASALA-000123',
      status: 'pending',
      placedAt: '2026-02-01T10:00:00Z',
      customerName: 'Rahim Uddin',
      customerPhone: '+8801712345678',
      deliveryZoneName: 'Dhaka City',
      shipDistrict: 'Dhaka',
      shipArea: 'Mirpur',
      itemCount: 1,
      totalQuantity: 1,
      subtotal: 350,
      discountTotal: 0,
      deliveryCharge: 60,
      total: 410,
      paymentMethod: 'cod',
      advanceRequired: 60,
      balanceDueOnDelivery: 350,
      advanceRequirementMet: false,
      verifiedPaymentAmount: 0,
      hasActivePayment: true,
      attentionFlaggedAt: null,
    },
  ],
  total: 1,
  limit: 50,
  offset: 0,
};

const ORDER_ANSWER = {
  id: 'o1',
  orderNumber: 'ASALA-000123',
  status: 'pending',
  placedAt: '2026-02-01T10:00:00Z',
  paymentMethod: 'cod',
  contact: { name: 'Rahim Uddin', phone: '+8801712345678', email: null },
  delivery: {
    recipientName: 'Rahim Uddin',
    phone: '+8801712345678',
    district: 'Dhaka',
    area: 'Mirpur',
    addressLine: 'House 12, Road 5',
    notes: null,
    zoneName: 'Dhaka City',
  },
  items: [],
  subtotal: 350,
  discountTotal: 0,
  deliveryCharge: 60,
  total: 410,
  advanceRequired: 60,
  balanceDueOnDelivery: 350,
  advanceRequirementMet: false,
  verifiedPaymentAmount: 0,
  hasActivePayment: true,
  confirmedAt: null,
  confirmedByStaffId: null,
  confirmedVia: null,
  attentionFlaggedAt: null,
  attentionReason: null,
  cancelledAt: null,
  cancelReasonCode: null,
  cancelNote: null,
  payments: [],
  events: [],
  notes: [],
  reservations: [],
  shipment: null,
};

test('the order list asks for the plain path when there is no filter', async () => {
  const calls: Call[] = [];
  const api = client(() => json(LIST_ANSWER), calls);
  const list = await api.adminOrders();
  assert.equal(calls[0].url, '/api/admin/orders');
  assert.equal(list.items.length, 1);
  assert.equal(list.items[0].orderNumber, 'ASALA-000123');
  assert.equal(list.total, 1);
});

test('the filters travel in the query string', async () => {
  const calls: Call[] = [];
  const api = client(() => json(LIST_ANSWER), calls);
  await api.adminOrders({
    search: 'ASALA-000123',
    status: 'pending',
    zoneId: 'z1',
    paymentMethod: 'cod',
    placedFrom: '2026-01-01T00:00:00Z',
    placedTo: '2026-03-01T00:00:00Z',
    attentionOnly: true,
    limit: 25,
    offset: 50,
  });
  const url = new URL(calls[0].url, 'http://localhost');
  assert.equal(url.pathname, '/api/admin/orders');
  assert.equal(url.searchParams.get('search'), 'ASALA-000123');
  assert.equal(url.searchParams.get('status'), 'pending');
  assert.equal(url.searchParams.get('zone_id'), 'z1');
  assert.equal(url.searchParams.get('payment_method'), 'cod');
  assert.equal(url.searchParams.get('placed_from'), '2026-01-01T00:00:00Z');
  assert.equal(url.searchParams.get('placed_to'), '2026-03-01T00:00:00Z');
  assert.equal(url.searchParams.get('attention_only'), 'true');
  assert.equal(url.searchParams.get('limit'), '25');
  assert.equal(url.searchParams.get('offset'), '50');
});

test('an empty filter is left out of the query string', async () => {
  const calls: Call[] = [];
  const api = client(() => json(LIST_ANSWER), calls);
  await api.adminOrders({ search: '', status: undefined });
  assert.equal(calls[0].url, '/api/admin/orders');
});

test('the order detail asks for one order', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ORDER_ANSWER), calls);
  const order = await api.adminOrder('o1');
  assert.equal(calls[0].url, '/api/admin/orders/o1');
  assert.equal(order.orderNumber, 'ASALA-000123');
  assert.equal(order.contact.phone, '+8801712345678');
});

test('the order id in the path is escaped', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ORDER_ANSWER), calls);
  await api.adminOrder('a/b?c=1');
  assert.ok(!calls[0].url.includes('/a/b'));
  assert.ok(calls[0].url.includes('%2F'));
});

test('a broken order answer is refused rather than shown half-read', async () => {
  const api = client(() => json({ id: 'o1' }));
  await assert.rejects(
    () => api.adminOrder('o1'),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.kind, 'parse');
      return true;
    },
  );
});

test('a refused order call carries the server code', async () => {
  const api = client(() => json({ code: 'forbidden', message: 'This account may not do this.' }, 403));
  await assert.rejects(
    () => api.adminOrders(),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 403);
      assert.equal(error.code, 'forbidden');
      return true;
    },
  );
});

test('a broken list answer gives an empty list, not a crash', async () => {
  const api = client(() => json({ items: 'nonsense' }));
  const list = await api.adminOrders();
  assert.deepEqual(list.items, []);
  assert.equal(list.total, 0);
});
