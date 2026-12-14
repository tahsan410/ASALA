// The public tracking client, as the browser sees it.
//
// The tracking is public: there is no token and no session. What matters here
// is that the two fields are read the way the server reads them, that the two
// ordinary refusals (404 and 429) are answers rather than crashes, and that
// the answer is an allow-list: a field the server did not name never reaches
// the screen.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from './apiError.ts';
import {
  createTrackingApi,
  normalizeOrderNumberInput,
  normalizeTrackingPhoneInput,
  validateTrackingInput,
} from './trackingApi.ts';
import { holdsForbiddenField, parseTrackingOrder } from './trackingTypes.ts';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

type Call = { url: string; init?: RequestInit };

function client(respond: (url: string, init?: RequestInit) => Response | Promise<Response>, calls: Call[] = []) {
  return createTrackingApi({
    baseUrl: '',
    fetchImpl: async (url, init) => {
      calls.push({ url, init });
      return respond(url, init);
    },
  });
}

const ORDER_ANSWER = {
  orderNumber: 'ASALA-000123',
  status: 'confirmed',
  placedAt: '2026-02-01T10:00:00Z',
  deliveryZoneName: 'Dhaka City',
  shipDistrict: 'Dhaka',
  shipArea: 'Mirpur',
  items: [
    {
      productName: 'আমা চিফি',
      variantLabel: '250g',
      quantity: 2,
      unitPrice: 175,
      lineTotal: 350,
    },
  ],
  subtotal: 350,
  discountTotal: 0,
  deliveryCharge: 60,
  total: 410,
  advanceRequired: 60,
  balanceDueOnDelivery: 350,
  advanceStatus: 'advance_met',
};

test('the order number is read the way the server reads it', () => {
  assert.equal(normalizeOrderNumberInput('ASALA-000123'), 'ASALA-000123');
  assert.equal(normalizeOrderNumberInput('asala-000123'), 'ASALA-000123');
  assert.equal(normalizeOrderNumberInput('ASALA-000001'), 'ASALA-000001');
  assert.equal(normalizeOrderNumberInput('  ASALA-000123  '), 'ASALA-000123');
  assert.equal(normalizeOrderNumberInput('ASALA-0001-23'), 'ASALA-000123');
});

test('a text that is not an order number is refused', () => {
  assert.equal(normalizeOrderNumberInput('12345'), null);
  assert.equal(normalizeOrderNumberInput('ASALA-123'), null); // fewer than six digits
  assert.equal(normalizeOrderNumberInput(''), null);
  assert.equal(normalizeOrderNumberInput('ORDER-000123'), null);
});

test('the phone is read the way the checkout reads it', () => {
  assert.equal(normalizeTrackingPhoneInput('01712345678'), '+8801712345678');
  assert.equal(normalizeTrackingPhoneInput('+8801712345678'), '+8801712345678');
  assert.equal(normalizeTrackingPhoneInput('017 1234-5678'), '+8801712345678');
  assert.equal(normalizeTrackingPhoneInput('12345'), null);
  assert.equal(normalizeTrackingPhoneInput(''), null);
});

test('the two fields are checked before a request is sent', () => {
  assert.deepEqual(validateTrackingInput('ASALA-000123', '01712345678'), {
    orderNumber: 'ASALA-000123',
    phone: '+8801712345678',
  });
  assert.deepEqual(validateTrackingInput('', '01712345678'), {
    error: 'tracking_error_order_required',
  });
  assert.deepEqual(validateTrackingInput('ASALA-000123', ''), {
    error: 'tracking_error_phone_required',
  });
  assert.deepEqual(validateTrackingInput('nonsense', '01712345678'), {
    error: 'tracking_error_order_invalid',
  });
  assert.deepEqual(validateTrackingInput('ASALA-000123', '12345'), {
    error: 'tracking_error_phone_invalid',
  });
});

test('the lookup posts the two fields to the tracking route', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ORDER_ANSWER), calls);
  const result = await api.lookup('ASALA-000123', '+8801712345678');
  assert.equal(calls[0].url, '/api/tracking/lookup');
  assert.equal(calls[0].init?.method, 'POST');
  assert.deepEqual(JSON.parse(String(calls[0].init?.body)), {
    orderNumber: 'ASALA-000123',
    phone: '+8801712345678',
  });
  assert.ok(result.ok);
  assert.equal(result.ok && result.order.orderNumber, 'ASALA-000123');
});

test('a wrong order number and a wrong phone get the same answer', async () => {
  const api = client(() =>
    json({ detail: { code: 'order_not_found', message: 'We could not find an order with these details.' } }, 404),
  );
  const result = await api.lookup('ASALA-000123', '+8801712345678');
  assert.equal(result.ok, false);
  assert.equal(!result.ok && result.code, 'order_not_found');
});

test('the rate-limit answer is a refusal, not a crash', async () => {
  const api = client(() =>
    json(
      {
        detail: {
          code: 'rate_limited',
          message: 'Too many attempts. Please try again in a few minutes.',
          retry_after_seconds: 300,
        },
      },
      429,
    ),
  );
  const result = await api.lookup('ASALA-000123', '+8801712345678');
  assert.equal(result.ok, false);
  assert.equal(!result.ok && result.code, 'rate_limited');
});

test('a tracking endpoint that is switched off is a failure, not an empty order', async () => {
  const api = client(() => json({ code: 'tracking_unavailable' }, 503));
  await assert.rejects(
    () => api.lookup('ASALA-000123', '+8801712345678'),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 503);
      return true;
    },
  );
});

test('an answer that holds a private field is refused whole', () => {
  const answer = { ...ORDER_ANSWER, contactPhone: '+8801712345678' };
  assert.equal(holdsForbiddenField(answer), true);
  assert.equal(parseTrackingOrder(answer), null);
});

test('an answer with a TrxID is refused whole', () => {
  const answer = { ...ORDER_ANSWER, gatewayTxnId: 'ABC123XYZ' };
  assert.equal(holdsForbiddenField(answer), true);
  assert.equal(parseTrackingOrder(answer), null);
});

test('a broken answer is refused rather than shown half-read', () => {
  assert.equal(parseTrackingOrder({ status: 'confirmed' }), null);
  assert.equal(parseTrackingOrder(null), null);
  assert.equal(parseTrackingOrder('nonsense'), null);
});

test('the public answer carries only the named fields', () => {
  const order = parseTrackingOrder(ORDER_ANSWER);
  assert.ok(order);
  assert.equal(order.shipDistrict, 'Dhaka');
  assert.equal(order.shipArea, 'Mirpur');
  assert.equal(order.items.length, 1);
  assert.equal(order.items[0].lineTotal, 350);
  assert.equal(order.advanceStatus, 'advance_met');
  assert.ok(!('contactPhone' in order));
  assert.ok(!('addressLine' in order));
});
