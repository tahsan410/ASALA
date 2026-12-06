// The checkout API as the storefront uses it. The field names come from the REAL backend file
// (backend/app/checkout/schemas.py); a stand-in API with the same rules (scripts/mock-api.mjs) is checked against
// them, and the real API client plus the checkout logic are run against that stand-in.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import type { AddressInfo } from 'node:net';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
// @ts-expect-error plain JavaScript module without type declarations
import { createMockApi, sampleCatalog } from '../../scripts/mock-api.mjs';
import { createApiClient } from './api.ts';
import { ApiError } from './apiError.ts';
import { buildPayload, describeRefusal, emptyForm, payloadFingerprint, validateForm } from './checkoutModel.ts';
import type { FormState } from './checkoutModel.ts';
import type { CheckoutPayload } from './checkoutTypes.ts';

const schemaPath = fileURLToPath(new URL('../../../backend/app/checkout/schemas.py', import.meta.url));
const haveBackendFile = existsSync(schemaPath);
const camel = (s: string) => s.replace(/_([a-z])/g, (_m, c: string) => c.toUpperCase());

type Field = { name: string; required: boolean };

function schemaFields(): Record<string, Field[]> {
  const source = readFileSync(schemaPath, 'utf8').replace(/\r\n/g, '\n');
  const classes = new Map<string, { base: string; own: Field[] }>();
  for (const m of source.matchAll(/^class (\w+)\((\w+)\):\n((?:(?:    .*)?\n)+)/gm)) {
    const own = [...m[3].matchAll(/^    (\w+): ([^\n]*)$/gm)].map((x) => ({ name: camel(x[1]), required: !x[2].includes('=') }));
    classes.set(m[1], { base: m[2], own });
  }
  const all = (name: string): Field[] => {
    const c = classes.get(name);
    return c ? [...all(c.base), ...c.own] : [];
  };
  return Object.fromEntries([...classes.keys()].map((n) => [n, all(n)]));
}
const names = (fields: Field[]) => fields.map((f) => f.name).sort();
const keys = (o: unknown) => Object.keys(o as object).sort();

const catalog = sampleCatalog();
const VARIANT = catalog.products[0].variants[0]; // tea, ৳350
const VARIANT_2 = catalog.products[3].variants[0]; // ghee, ৳650
const NUMBERS = { bkash: '01700000001', nagad: '01700000002' };

let server: ReturnType<typeof createMockApi>;
let base = '';
let client: ReturnType<typeof createApiClient>;
let zones: { code: string; name: string; charge: number; minOrderAmount: number | null; freeDeliveryMinOrder: number | null }[] = [];

before(async () => {
  server = createMockApi(catalog, { delayMs: 0, fail: false });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  client = createApiClient({ baseUrl: base });
  zones = (await client.checkoutOptions()).zones;
});
after(() => server.close());

let counter = 0;
const uniqueKey = () => `k${Date.now().toString(16)}${String(++counter).padStart(16, '0')}`;
const uniqueTrx = () => `T${Date.now().toString(36).toUpperCase()}${String(++counter).padStart(4, '0')}`.slice(0, 18);

function form(overrides: Partial<FormState> = {}): FormState {
  return { ...emptyForm(), customerName: 'রহিম উদ্দিন', phone: '01712345678', district: 'Dhaka', area: 'Mirpur', addressLine: 'House 12, Road 5, Mirpur 10', zoneCode: 'dhaka_city', paymentMethod: 'cod', advanceMethod: 'bkash', trxId: uniqueTrx(), ...overrides };
}

/** The request exactly as the checkout page builds it. */
function payloadFor(f: FormState, qty = 2, extra = true): CheckoutPayload {
  const lines = [{ variantId: VARIANT.id, qty }, ...(extra ? [{ variantId: VARIANT_2.id, qty: 1 }] : [])];
  const subtotal = lines.reduce((sum, l) => sum + (l.variantId === VARIANT.id ? VARIANT.price : VARIANT_2.price) * l.qty, 0);
  const v = validateForm(f, { zones, subtotal, paymentNumbers: NUMBERS });
  assert.equal(v.ok, true, JSON.stringify(v.errors));
  return buildPayload(f, lines, uniqueKey(), v.charges?.total ?? 0, v.advance);
}

async function refused(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (e) {
    assert.ok(e instanceof ApiError, 'expected an ApiError');
    return e;
  }
  assert.fail('expected the request to be refused');
}

test('the checkout JSON has exactly the fields of the backend schemas', { skip: !haveBackendFile }, async () => {
  const fields = schemaFields();
  const options = await (await fetch(`${base}/api/checkout/options`)).json();
  assert.deepEqual(keys(options), names(fields.CheckoutOptions));
  assert.deepEqual(keys(options.zones[0]), names(fields.ZoneOut));
  assert.deepEqual(keys(options.paymentNumbers), names(fields.PaymentNumbersOut));

  const withAdvance = await client.placeOrder(payloadFor(form()));
  const raw = await (await fetch(`${base}/api/checkout/orders`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payloadFor(form({ zoneCode: 'bpatc', advanceMethod: '', trxId: '' }))) })).json();
  assert.deepEqual(keys(raw), names(fields.OrderConfirmation));
  assert.deepEqual(keys(raw.items[0]), names(fields.ConfirmationItem));
  assert.deepEqual(keys(raw.delivery), names(fields.ConfirmationDelivery));
  assert.equal(raw.payment, null);
  const paid = await (await fetch(`${base}/api/checkout/orders`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payloadFor(form())) })).json();
  assert.deepEqual(keys(paid.payment), names(fields.ConfirmationPayment));
  assert.equal(withAdvance.created, true);
});

test('every field the page sends is a field the backend accepts, and every required one is sent', { skip: !haveBackendFile }, () => {
  const fields = schemaFields();
  const accepted = names(fields.CheckoutRequest);
  const required = fields.CheckoutRequest.filter((f) => f.required).map((f) => f.name);
  const lineFields = names(fields.OrderLineIn);
  for (const f of [form(), form({ zoneCode: 'bpatc', advanceMethod: '', trxId: '' }), form({ paymentMethod: 'nagad', advanceMethod: '', payerLast4: '1234', deliveryNotes: 'Call first' })]) {
    const payload = payloadFor(f);
    for (const key of Object.keys(payload)) assert.ok(accepted.includes(key), `the backend does not accept "${key}"`);
    for (const key of required) assert.ok(key in payload, `the backend requires "${key}"`);
    for (const line of payload.items) assert.deepEqual(keys(line), lineFields);
  }
  assert.ok(!accepted.some((k) => /price|total|charge|subtotal|status/i.test(k) && k !== 'expectedTotal'));
});

test('options: three zones with the confirmed charges, and the payment numbers', async () => {
  const options = await client.checkoutOptions();
  assert.deepEqual(options.zones.map((z) => [z.code, z.charge]), [['bpatc', 0], ['dhaka_city', 60], ['outside_dhaka', 110]]);
  assert.deepEqual(options.paymentNumbers, NUMBERS);
});

test('BPATC COD: no advance and no payment record', async () => {
  const { confirmation, created } = await client.placeOrder(payloadFor(form({ zoneCode: 'bpatc', advanceMethod: '', trxId: '' })));
  assert.equal(created, true);
  assert.match(confirmation.orderNumber, /^ASALA-\d{6}$/);
  assert.equal(confirmation.status, 'pending');
  assert.equal(confirmation.deliveryCharge, 0);
  assert.equal(confirmation.advanceRequired, 0);
  assert.equal(confirmation.advanceStatus, 'not_required');
  assert.equal(confirmation.payment, null);
  assert.equal(confirmation.balanceDueOnDelivery, confirmation.total);
});

test('Dhaka and outside-Dhaka COD: the delivery charge is paid in advance, the rest on delivery', async () => {
  for (const [zoneCode, charge] of [['dhaka_city', 60], ['outside_dhaka', 110]] as const) {
    const { confirmation } = await client.placeOrder(payloadFor(form({ zoneCode, advanceMethod: 'nagad' })));
    assert.equal(confirmation.deliveryCharge, charge);
    assert.equal(confirmation.advanceRequired, charge);
    assert.equal(confirmation.total, 1350 + charge);
    assert.equal(confirmation.balanceDueOnDelivery, 1350);
    assert.equal(confirmation.paymentMethod, 'cod');
    assert.equal(confirmation.payment?.method, 'nagad');
  }
});

test('bKash and Nagad: the delivery charge is paid in advance in every zone that charges one', async () => {
  for (const method of ['bkash', 'nagad'] as const) {
    const { confirmation } = await client.placeOrder(payloadFor(form({ zoneCode: 'dhaka_city', paymentMethod: method, advanceMethod: '' })));
    assert.equal(confirmation.payment?.method, method);
    assert.equal(confirmation.advanceRequired, 60);
  }
  const bpatc = await client.placeOrder(payloadFor(form({ zoneCode: 'bpatc', paymentMethod: 'bkash', advanceMethod: '', trxId: '' })));
  assert.equal(bpatc.confirmation.payment, null);
});

test('a submitted TrxID is awaiting verification, never verified, and the order stays pending', async () => {
  const trx = uniqueTrx();
  const { confirmation } = await client.placeOrder(payloadFor(form({ trxId: trx })));
  assert.equal(confirmation.status, 'pending');
  assert.equal(confirmation.advanceStatus, 'awaiting_verification');
  assert.equal(confirmation.payment?.status, 'awaiting_verification');
  assert.ok(!JSON.stringify(confirmation).includes(trx)); // only the masked TrxID comes back
  assert.ok(confirmation.payment?.trxIdMasked.endsWith(trx.slice(-4)));
});

test('the same checkout attempt sent again returns the same order, not a second one', async () => {
  const payload = payloadFor(form());
  const first = await client.placeOrder(payload);
  const second = await client.placeOrder(payload);
  const third = await client.placeOrder(payload);
  assert.deepEqual([first.created, second.created, third.created], [true, false, false]);
  assert.equal(first.confirmation.replayed, false);
  assert.equal(second.confirmation.replayed, true);
  assert.equal(second.confirmation.orderNumber, first.confirmation.orderNumber);
  assert.equal(third.confirmation.orderNumber, first.confirmation.orderNumber);
});

test('parallel sends of one attempt create exactly one order', async () => {
  const payload = payloadFor(form());
  const results = await Promise.all(Array.from({ length: 6 }, () => client.placeOrder(payload)));
  assert.equal(new Set(results.map((r) => r.confirmation.orderNumber)).size, 1);
  assert.equal(results.filter((r) => r.created).length, 1);
});

test('the same key with different details is refused', async () => {
  const payload = payloadFor(form());
  await client.placeOrder(payload);
  const error = await refused(client.placeOrder({ ...payload, addressLine: 'Another address entirely, 99' }));
  assert.equal(error.status, 409);
  assert.equal(error.code, 'idempotency_conflict');
  assert.equal(describeRefusal(error).kind, 'conflict');
});

test('price tampering: unknown price fields are refused and a wrong expected total changes nothing', async () => {
  const payload = payloadFor(form());
  for (const extra of [{ unitPrice: 1 }, { total: 1 }, { deliveryCharge: 0 }, { advanceRequired: 0 }, { status: 'confirmed' }]) {
    const error = await refused(client.placeOrder({ ...payload, idempotencyKey: uniqueKey(), ...extra } as CheckoutPayload));
    assert.equal(error.status, 422);
    assert.ok(Object.keys(extra).every((k) => JSON.stringify(error.details).includes(k)));
  }
  const cheap = { ...payload, idempotencyKey: uniqueKey(), expectedTotal: 1 };
  const error = await refused(client.placeOrder(cheap));
  const r = describeRefusal(error);
  assert.equal(r.kind, 'price');
  assert.equal(r.newTotal, 1350 + 60);
  assert.deepEqual(r.prices.map((p) => p.unitPrice).sort(), [350, 650]);
  // nothing was created: the very same attempt with the honest total is a NEW order
  const honest = await client.placeOrder({ ...cheap, expectedTotal: r.newTotal ?? 0 });
  assert.equal(honest.created, true);
});

test('a missing TrxID or advance method is refused when an advance is needed', async () => {
  const good = payloadFor(form());
  const noTrx = { ...good, idempotencyKey: uniqueKey() };
  delete noTrx.trxId;
  assert.equal((await refused(client.placeOrder(noTrx))).code, 'payment_details_required');
  const noMethod = { ...good, idempotencyKey: uniqueKey(), trxId: uniqueTrx() };
  delete noMethod.advanceMethod;
  assert.equal((await refused(client.placeOrder(noMethod))).code, 'payment_details_required');
  const bpatcWithTrx = { ...payloadFor(form({ zoneCode: 'bpatc', advanceMethod: '', trxId: '' })), idempotencyKey: uniqueKey(), trxId: uniqueTrx() };
  assert.equal((await refused(client.placeOrder(bpatcWithTrx))).code, 'payment_not_required');
});

test('a TrxID can pay only one order', async () => {
  const trx = uniqueTrx();
  await client.placeOrder(payloadFor(form({ trxId: trx })));
  const error = await refused(client.placeOrder(payloadFor(form({ trxId: trx }))));
  assert.equal(error.code, 'trxid_in_use');
  assert.ok(describeRefusal(error).fieldErrors.trxId);
});

test('stock is checked: asking for more than is available is refused with the available quantity', async () => {
  const payload = payloadFor(form(), 60, false); // the stand-in has 50 of each
  const error = await refused(client.placeOrder(payload));
  assert.equal(error.status, 409);
  const r = describeRefusal(error);
  assert.equal(r.kind, 'stock');
  assert.deepEqual(r.stock.map((s) => [s.variantId, s.requested, s.available]), [[VARIANT.id, 60, 50]]);
  // checkout does not reserve or deduct: two orders for the full stock both go through
  assert.equal((await client.placeOrder(payloadFor(form(), 50, false))).created, true);
  assert.equal((await client.placeOrder(payloadFor(form(), 50, false))).created, true);
});

test('an unknown product variant is refused', async () => {
  const payload = { ...payloadFor(form()), idempotencyKey: uniqueKey(), items: [{ variantId: '00000000-0000-4000-8000-0000000fffff', quantity: 1 }] };
  const error = await refused(client.placeOrder(payload));
  const r = describeRefusal(error);
  assert.equal(r.kind, 'unavailable');
  assert.deepEqual(r.unavailableVariantIds, ['00000000-0000-4000-8000-0000000fffff']);
});

test('invalid details are refused by the server too (the page must not rely on its own checks)', async () => {
  const payload = payloadFor(form());
  const error = await refused(client.placeOrder({ ...payload, idempotencyKey: uniqueKey(), phone: '123', addressLine: 'short' }));
  assert.equal(error.status, 422);
  const r = describeRefusal(error);
  assert.equal(r.kind, 'validation');
  assert.deepEqual(Object.keys(r.fieldErrors).sort(), ['addressLine', 'phone']);
});

test('the request is POST with JSON and carries no price field', async () => {
  const seen: { url: string; init?: RequestInit }[] = [];
  const spy = createApiClient({ baseUrl: base, fetchImpl: async (url, init) => (seen.push({ url, init }), fetch(url, init)) });
  const payload = payloadFor(form());
  await spy.placeOrder(payload);
  assert.equal(seen[0].url, `${base}/api/checkout/orders`);
  assert.equal(seen[0].init?.method, 'POST');
  assert.deepEqual(seen[0].init?.headers, { Accept: 'application/json', 'Content-Type': 'application/json' });
  assert.equal(seen[0].init?.credentials, undefined); // no cookies, no accounts
  assert.deepEqual(JSON.parse(String(seen[0].init?.body)), JSON.parse(JSON.stringify(payload)));
  assert.ok(!/unitPrice|deliveryCharge|subtotal|"status"/.test(String(seen[0].init?.body)));
});

test('an unreachable or slow server is reported as safe to retry with the same attempt', async () => {
  const offline = createApiClient({ baseUrl: base, fetchImpl: async () => Promise.reject(new TypeError('Failed to fetch')) });
  const e1 = await refused(offline.placeOrder(payloadFor(form())));
  assert.equal(describeRefusal(e1).retryable, true);
  const slow = createApiClient({ baseUrl: base, timeoutMs: 10, fetchImpl: (_url, init) => new Promise((_res, rej) => init?.signal?.addEventListener('abort', () => rej(new Error('aborted')))) });
  const e2 = await refused(slow.placeOrder(payloadFor(form())));
  assert.equal(e2.kind, 'timeout');
  assert.equal(describeRefusal(e2).retryable, true);
  // retrying with the key of the attempt that "failed" cannot duplicate
  const payload = payloadFor(form());
  const lost = createApiClient({ baseUrl: base, fetchImpl: async (url, init) => { await fetch(url, init); throw new TypeError('connection dropped after the server had answered'); } });
  await refused(lost.placeOrder(payload));
  const retry = await client.placeOrder(payload);
  assert.equal(retry.created, false);
  assert.equal(retry.confirmation.replayed, true);
});

test('an oversized request is refused', async () => {
  const error = await refused(client.placeOrder({ ...payloadFor(form()), deliveryNotes: 'x'.repeat(40_000) }));
  assert.equal(error.status, 413);
});

test('the idempotency fingerprint changes when the customer changes the order', () => {
  const a = payloadFor(form({ trxId: 'ABC123XYZ9' }));
  assert.equal(payloadFingerprint(a), payloadFingerprint({ ...a, idempotencyKey: 'another-key-another-key' }));
  assert.notEqual(payloadFingerprint(a), payloadFingerprint({ ...a, district: 'Gazipur' }));
});
