// The admin order writes, as the browser sees them.
//
// Every write posts to its own route with its own body. What is checked here
// is that the route is the right one, that the body carries exactly the field
// the server accepts (and nothing else), that the id in the path is escaped,
// and that a broken answer is refused rather than shown half-read.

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

const ACTION_ANSWER = {
  id: 'o1',
  orderNumber: 'ASALA-000123',
  status: 'confirmed',
  previousStatus: 'pending',
  verifiedPaymentAmount: 60,
};

const body = (call: Call): Record<string, unknown> =>
  JSON.parse(String(call.init?.body ?? '{}'));

test('the confirmation posts to the confirm route', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ACTION_ANSWER), calls);
  const result = await api.confirmOrder('o1');
  assert.equal(calls[0].url, '/api/admin/orders/o1/confirm');
  assert.equal(calls[0].init?.method, 'POST');
  assert.deepEqual(body(calls[0]), {});
  assert.equal(result.status, 'confirmed');
  assert.equal(result.previousStatus, 'pending');
});

test('the confirmation carries the note when there is one', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ACTION_ANSWER), calls);
  await api.confirmOrder('o1', 'advance received');
  assert.deepEqual(body(calls[0]), { note: 'advance received' });
});

test('the status move posts the state it moves to', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ ...ACTION_ANSWER, status: 'processing', previousStatus: 'confirmed' }), calls);
  await api.changeOrderStatus('o1', 'processing');
  assert.equal(calls[0].url, '/api/admin/orders/o1/status');
  assert.deepEqual(body(calls[0]), { status: 'processing' });
});

test('the cancellation posts the reason code', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ ...ACTION_ANSWER, status: 'cancelled' }), calls);
  await api.cancelOrder('o1', 'out_of_stock');
  assert.equal(calls[0].url, '/api/admin/orders/o1/cancel');
  assert.deepEqual(body(calls[0]), { reasonCode: 'out_of_stock' });
});

test('the internal note posts the note', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ACTION_ANSWER), calls);
  await api.addOrderNote('o1', 'called the customer');
  assert.equal(calls[0].url, '/api/admin/orders/o1/notes');
  assert.deepEqual(body(calls[0]), { note: 'called the customer' });
});

test('the delivery posts to the deliver route', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ ...ACTION_ANSWER, status: 'delivered' }), calls);
  await api.deliverOrder('o1');
  assert.equal(calls[0].url, '/api/admin/orders/o1/deliver');
});

test('the payment verification posts to the payment route', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ACTION_ANSWER), calls);
  await api.verifyPayment('p1');
  assert.equal(calls[0].url, '/api/admin/orders/payments/p1/verify');
  assert.deepEqual(body(calls[0]), {});
});

test('the payment rejection carries the reason', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ACTION_ANSWER), calls);
  await api.rejectPayment('p1', 'no money received');
  assert.equal(calls[0].url, '/api/admin/orders/payments/p1/reject');
  assert.deepEqual(body(calls[0]), { reason: 'no money received' });
});

test('the order id in the path is escaped', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ACTION_ANSWER), calls);
  await api.confirmOrder('a/b?c=1');
  assert.ok(!calls[0].url.includes('/a/b'));
  assert.ok(calls[0].url.includes('%2F'));
});

test('the payment id in the path is escaped', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ACTION_ANSWER), calls);
  await api.verifyPayment('p/1');
  assert.ok(calls[0].url.includes('%2F'));
});

test('a broken answer is refused rather than shown half-read', async () => {
  const api = client(() => json({ id: 'o1' }));
  await assert.rejects(
    () => api.confirmOrder('o1'),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.kind, 'parse');
      return true;
    },
  );
});

test('an answer with an unknown state is refused', async () => {
  const api = client(() => json({ ...ACTION_ANSWER, status: 'teleported' }));
  await assert.rejects(
    () => api.confirmOrder('o1'),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.kind, 'parse');
      return true;
    },
  );
});

test('a refused write carries the server code', async () => {
  const api = client(() => json({ code: 'stock_already_consumed', message: 'Stock already consumed.' }, 409));
  await assert.rejects(
    () => api.deliverOrder('o1'),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.code, 'stock_already_consumed');
      return true;
    },
  );
});

test('the write carries the session token', async () => {
  const calls: Call[] = [];
  const api = client(() => json(ACTION_ANSWER), calls);
  await api.confirmOrder('o1');
  const headers = calls[0].init?.headers as Record<string, string>;
  assert.equal(headers.Authorization, 'Bearer tok-123');
});
