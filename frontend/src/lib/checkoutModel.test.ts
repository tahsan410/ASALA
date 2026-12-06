import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError } from './apiError.ts';
import { cartReducer, cartTotals } from './cartModel.ts';
import type { CartItem } from './cartModel.ts';
import { buildPayload, computeCharges, describeRefusal, emptyForm, payloadFingerprint, resolveAdvance, validateForm } from './checkoutModel.ts';
import type { FormState } from './checkoutModel.ts';
import type { Zone } from './checkoutTypes.ts';

const ZONES: Zone[] = [
  { code: 'bpatc', name: 'BPATC', charge: 0, minOrderAmount: null, freeDeliveryMinOrder: null },
  { code: 'dhaka_city', name: 'Dhaka City', charge: 60, minOrderAmount: null, freeDeliveryMinOrder: null },
  { code: 'outside_dhaka', name: 'Outside Dhaka', charge: 110, minOrderAmount: null, freeDeliveryMinOrder: null },
];
const NUMBERS = { bkash: '01700000001', nagad: '01700000002' };
const ctx = (subtotal = 700, paymentNumbers = NUMBERS, zones = ZONES) => ({ zones, subtotal, paymentNumbers });

function form(overrides: Partial<FormState> = {}): FormState {
  return {
    ...emptyForm(),
    customerName: 'রহিম উদ্দিন',
    phone: '01712345678',
    district: 'Dhaka',
    area: 'Mirpur',
    addressLine: 'House 12, Road 5, Mirpur 10',
    zoneCode: 'dhaka_city',
    paymentMethod: 'cod',
    advanceMethod: 'bkash',
    trxId: '8n7a6d5e4c',
    ...overrides,
  };
}

const ALLOWED_KEYS = ['idempotencyKey', 'items', 'customerName', 'phone', 'deliveryZone', 'district', 'area', 'addressLine', 'deliveryNotes', 'paymentMethod', 'advanceMethod', 'trxId', 'payerLast4', 'expectedTotal'];

// ---- money -----------------------------------------------------------------------------------------

test('delivery charge, advance and balance for the three zones', () => {
  const at = (code: string, subtotal: number) => computeCharges(ZONES.find((z) => z.code === code), subtotal);
  assert.deepEqual(at('bpatc', 700), { subtotal: 700, deliveryCharge: 0, advanceRequired: 0, total: 700, balanceDue: 700, belowMinimum: false });
  assert.deepEqual(at('dhaka_city', 700), { subtotal: 700, deliveryCharge: 60, advanceRequired: 60, total: 760, balanceDue: 700, belowMinimum: false });
  assert.deepEqual(at('outside_dhaka', 700), { subtotal: 700, deliveryCharge: 110, advanceRequired: 110, total: 810, balanceDue: 700, belowMinimum: false });
  assert.equal(computeCharges(undefined, 700), null);
});

test('money is calculated in whole cents, not floating point', () => {
  const c = computeCharges(ZONES[1], 0.1 + 0.2);
  assert.equal(c?.subtotal, 0.3);
  assert.equal(c?.total, 60.3);
});

test('free-delivery threshold and minimum order of a zone are honoured like on the server', () => {
  const zone: Zone = { code: 'z', name: 'Z', charge: 60, minOrderAmount: 300, freeDeliveryMinOrder: 1000 };
  assert.equal(computeCharges(zone, 999.99)?.deliveryCharge, 60);
  assert.equal(computeCharges(zone, 1000)?.deliveryCharge, 0);
  assert.equal(computeCharges(zone, 250)?.belowMinimum, true);
  assert.equal(computeCharges(zone, 300)?.belowMinimum, false);
});

// ---- advance payment --------------------------------------------------------------------------------

test('BPATC needs no advance whatever the payment method', () => {
  const charges = computeCharges(ZONES[0], 700);
  for (const method of ['cod', 'bkash', 'nagad'] as const) {
    const a = resolveAdvance(method, '', charges, NUMBERS);
    assert.deepEqual(a, { needed: false, amount: 0, method: null, number: null, blocked: false });
  }
});

test('Dhaka and outside-Dhaka COD need the delivery charge in advance, sent by bKash or Nagad', () => {
  for (const zone of [ZONES[1], ZONES[2]]) {
    const charges = computeCharges(zone, 700);
    const before = resolveAdvance('cod', '', charges, NUMBERS);
    assert.equal(before.needed, true);
    assert.equal(before.amount, zone.charge);
    assert.equal(before.method, null);
    assert.equal(resolveAdvance('cod', 'nagad', charges, NUMBERS).number, '01700000002');
  }
});

test('bKash and Nagad need the delivery charge in advance, in every zone that charges one', () => {
  const charges = computeCharges(ZONES[2], 700);
  assert.deepEqual(resolveAdvance('bkash', '', charges, NUMBERS), { needed: true, amount: 110, method: 'bkash', number: '01700000001', blocked: false });
  assert.deepEqual(resolveAdvance('nagad', '', charges, NUMBERS), { needed: true, amount: 110, method: 'nagad', number: '01700000002', blocked: false });
});

test('without a receiving number an advance order cannot be placed', () => {
  const charges = computeCharges(ZONES[1], 700);
  assert.equal(resolveAdvance('bkash', '', charges, { bkash: null, nagad: '01700000002' }).blocked, true);
  assert.equal(resolveAdvance('nagad', '', charges, { bkash: null, nagad: '01700000002' }).blocked, false);
  assert.equal(resolveAdvance('cod', '', charges, { bkash: null, nagad: null }).blocked, true);
  assert.equal(resolveAdvance('cod', 'bkash', charges, { bkash: null, nagad: '01700000002' }).blocked, true);
  assert.equal(resolveAdvance('cod', '', charges, { bkash: null, nagad: '01700000002' }).blocked, false);
  assert.equal(validateForm(form({ paymentMethod: 'bkash' }), ctx(700, { bkash: null, nagad: null })).ok, false);
  assert.equal(validateForm(form({ zoneCode: 'bpatc', paymentMethod: 'cod', advanceMethod: '', trxId: '' }), ctx(700, { bkash: null, nagad: null })).ok, true);
});

// ---- validation -------------------------------------------------------------------------------------

test('valid forms pass: BPATC COD, Dhaka COD with advance, bKash and Nagad', () => {
  assert.equal(validateForm(form({ zoneCode: 'bpatc', paymentMethod: 'cod', advanceMethod: '', trxId: '' }), ctx()).ok, true);
  assert.equal(validateForm(form(), ctx()).ok, true);
  assert.equal(validateForm(form({ zoneCode: 'outside_dhaka', paymentMethod: 'bkash', advanceMethod: '' }), ctx()).ok, true);
  assert.equal(validateForm(form({ paymentMethod: 'nagad', advanceMethod: '', payerLast4: '5678' }), ctx()).ok, true);
});

test('invalid phone numbers are refused', () => {
  for (const phone of ['', '123', '01212345678', 'abc', '+8801712345678 99']) {
    const v = validateForm(form({ phone }), ctx());
    assert.equal(v.ok, false);
    assert.ok(v.errors.phone, phone);
  }
  assert.equal(validateForm(form({ phone: '+880 1712-345678' }), ctx()).errors.phone, undefined);
  assert.equal(validateForm(form({ phone: '০১৭১২৩৪৫৬৭৮' }), ctx()).errors.phone, undefined);
});

test('a missing or too short address is refused', () => {
  for (const addressLine of ['', '   ', 'short', 'x'.repeat(9)]) assert.ok(validateForm(form({ addressLine }), ctx()).errors.addressLine, addressLine);
  assert.equal(validateForm(form({ addressLine: 'x'.repeat(10) }), ctx()).errors.addressLine, undefined);
  assert.ok(validateForm(form({ addressLine: 'x'.repeat(301) }), ctx()).errors.addressLine);
});

test('name, district and optional fields have limits', () => {
  assert.ok(validateForm(form({ customerName: 'A' }), ctx()).errors.customerName);
  assert.ok(validateForm(form({ customerName: 'x'.repeat(81) }), ctx()).errors.customerName);
  assert.ok(validateForm(form({ district: '' }), ctx()).errors.district);
  assert.ok(validateForm(form({ area: 'x'.repeat(81) }), ctx()).errors.area);
  assert.ok(validateForm(form({ deliveryNotes: 'x'.repeat(301) }), ctx()).errors.deliveryNotes);
  assert.equal(validateForm(form({ area: '', deliveryNotes: '' }), ctx()).ok, true);
});

test('zone and payment method must be chosen; the zone must exist', () => {
  assert.ok(validateForm(form({ zoneCode: '' }), ctx()).errors.zoneCode);
  assert.ok(validateForm(form({ zoneCode: 'mars' }), ctx()).errors.zoneCode);
  assert.ok(validateForm(form({ paymentMethod: '' }), ctx()).errors.paymentMethod);
});

test('a TrxID is required when an advance is needed, and not when it is not', () => {
  for (const trxId of ['', '   ', 'ABC', 'ABC-123456', 'A'.repeat(21)]) assert.ok(validateForm(form({ trxId }), ctx()).errors.trxId, trxId);
  assert.ok(validateForm(form({ paymentMethod: 'bkash', advanceMethod: '', trxId: '' }), ctx()).errors.trxId);
  assert.equal(validateForm(form({ trxId: ' 8n7a6d5e4c ' }), ctx()).errors.trxId, undefined);
  assert.equal(validateForm(form({ zoneCode: 'bpatc', advanceMethod: '', trxId: '' }), ctx()).errors.trxId, undefined);
});

test('COD with an advance must say whether it was sent by bKash or Nagad', () => {
  assert.ok(validateForm(form({ advanceMethod: '' }), ctx()).errors.advanceMethod);
  assert.equal(validateForm(form({ zoneCode: 'bpatc', advanceMethod: '', trxId: '' }), ctx()).errors.advanceMethod, undefined);
  assert.equal(validateForm(form({ paymentMethod: 'bkash', advanceMethod: '' }), ctx()).errors.advanceMethod, undefined);
});

test('the optional last four digits must be exactly four digits', () => {
  assert.ok(validateForm(form({ payerLast4: '12' }), ctx()).errors.payerLast4);
  assert.ok(validateForm(form({ payerLast4: '12ab' }), ctx()).errors.payerLast4);
  assert.equal(validateForm(form({ payerLast4: '' }), ctx()).errors.payerLast4, undefined);
});

test('an order below the zone minimum is refused', () => {
  const zones = [{ ...ZONES[1], minOrderAmount: 1000 }];
  assert.ok(validateForm(form(), ctx(700, NUMBERS, zones)).errors.zoneCode);
  assert.equal(validateForm(form(), ctx(1000, NUMBERS, zones)).errors.zoneCode, undefined);
});

// ---- the request ------------------------------------------------------------------------------------

const lines = [{ variantId: '6f1c2a40-5d7e-4a53-9b53-2b6f0a1d9c11', qty: 2 }, { variantId: '7a1c2a40-5d7e-4a53-9b53-2b6f0a1d9c22', qty: 1 }];
const KEY = 'a1b2c3d4e5f60718a1b2c3d4e5f60718';

function payloadFor(f: FormState, subtotal = 700) {
  const v = validateForm(f, ctx(subtotal));
  assert.equal(v.ok, true, JSON.stringify(v.errors));
  return buildPayload(f, lines, KEY, v.charges?.total ?? 0, v.advance);
}

test('the request contains only fields the backend accepts and never a price, charge or status', () => {
  for (const f of [form(), form({ zoneCode: 'bpatc', advanceMethod: '', trxId: '' }), form({ paymentMethod: 'nagad', advanceMethod: '', payerLast4: '1234', deliveryNotes: 'Call me' })]) {
    const payload = payloadFor(f);
    for (const key of Object.keys(payload)) assert.ok(ALLOWED_KEYS.includes(key), key);
    for (const line of payload.items) assert.deepEqual(Object.keys(line).sort(), ['quantity', 'variantId']);
    assert.ok(!JSON.stringify(payload).match(/unitPrice|deliveryCharge|advanceRequired|"total"|"status"|subtotal/));
  }
});

test('request values are cleaned and normalised', () => {
  const payload = payloadFor(form({ customerName: '  রহিম   উদ্দিন ', phone: '০১৭১২৩৪৫৬৭৮', trxId: ' 8n7a6d5e4c ', area: '  ', addressLine: 'House 12,\n  Road 5,   Mirpur 10' }));
  assert.equal(payload.customerName, 'রহিম উদ্দিন');
  assert.equal(payload.phone, '+8801712345678');
  assert.equal(payload.trxId, '8N7A6D5E4C');
  assert.equal(payload.addressLine, 'House 12, Road 5, Mirpur 10');
  assert.equal('area' in payload, false);
  assert.deepEqual(payload.items, [{ variantId: lines[0].variantId, quantity: 2 }, { variantId: lines[1].variantId, quantity: 1 }]);
  assert.equal(payload.expectedTotal, 760);
  assert.equal(payload.idempotencyKey, KEY);
});

test('BPATC sends no payment fields, COD sends the advance method, bKash/Nagad do not', () => {
  const bpatc = payloadFor(form({ zoneCode: 'bpatc', advanceMethod: '', trxId: '' }));
  assert.equal(bpatc.paymentMethod, 'cod');
  assert.ok(!('trxId' in bpatc) && !('advanceMethod' in bpatc) && !('payerLast4' in bpatc));
  assert.equal(bpatc.expectedTotal, 700);

  const staleFields = payloadFor(form({ zoneCode: 'bpatc', advanceMethod: 'bkash', trxId: 'ABC123XYZ9', payerLast4: '1234' }));
  assert.ok(!('trxId' in staleFields) && !('advanceMethod' in staleFields) && !('payerLast4' in staleFields)); // never sent when not needed

  const cod = payloadFor(form({ paymentMethod: 'cod', advanceMethod: 'nagad' }));
  assert.equal(cod.advanceMethod, 'nagad');
  assert.equal(cod.trxId, '8N7A6D5E4C');
  const online = payloadFor(form({ paymentMethod: 'bkash', advanceMethod: 'nagad' }));
  assert.ok(!('advanceMethod' in online));
  assert.equal(online.trxId, '8N7A6D5E4C');
});

test('building a request from invalid data fails loudly instead of sending it', () => {
  const advance = resolveAdvance('cod', 'bkash', computeCharges(ZONES[1], 700), NUMBERS);
  assert.throws(() => buildPayload(form({ phone: '123' }), lines, KEY, 760, advance));
  assert.throws(() => buildPayload(form({ paymentMethod: '' }), lines, KEY, 760, advance));
});

test('the fingerprint ignores the key and the order of the items but notices every real change', () => {
  const base = payloadFor(form());
  const same = { ...base, idempotencyKey: 'zzzzzzzzzzzzzzzzzzzzzzzz', items: [...base.items].reverse() };
  assert.equal(payloadFingerprint(base), payloadFingerprint(same));
  for (const change of [{ phone: '+8801812345678' }, { addressLine: 'Another address entirely' }, { trxId: 'ZZZ999AAA1' }, { expectedTotal: 761 }, { items: [{ variantId: lines[0].variantId, quantity: 3 }] }]) {
    assert.notEqual(payloadFingerprint({ ...base, ...change }), payloadFingerprint(base), JSON.stringify(change));
  }
});

test('cart to checkout: cart lines become the request lines and the displayed totals', () => {
  const item = (variantId: string, price: number): Omit<CartItem, 'qty'> => ({ variantId, productId: 'p', slug: 's', name: 'চা', variantLabel: '২৫০ গ্রাম', price, image: '/images/tea-tin.webp' });
  let cart: CartItem[] = [];
  cart = cartReducer(cart, { type: 'add', item: item(lines[0].variantId, 350) });
  cart = cartReducer(cart, { type: 'add', item: item(lines[0].variantId, 350) });
  cart = cartReducer(cart, { type: 'add', item: item(lines[1].variantId, 200) });
  const { total: subtotal } = cartTotals(cart);
  assert.equal(subtotal, 900);
  const f = form({ zoneCode: 'outside_dhaka', paymentMethod: 'bkash', advanceMethod: '' });
  const v = validateForm(f, ctx(subtotal));
  assert.equal(v.ok, true);
  assert.deepEqual(v.charges, { subtotal: 900, deliveryCharge: 110, advanceRequired: 110, total: 1010, balanceDue: 900, belowMinimum: false });
  const payload = buildPayload(f, cart.map((c) => ({ variantId: c.variantId, qty: c.qty })), KEY, v.charges?.total ?? 0, v.advance);
  assert.deepEqual(payload.items, [{ variantId: lines[0].variantId, quantity: 2 }, { variantId: lines[1].variantId, quantity: 1 }]);
  assert.equal(payload.expectedTotal, 1010);
  // after a price change the server reports its prices and the cart is refreshed from them
  cart = cartReducer(cart, { type: 'refresh', prices: [{ variantId: lines[0].variantId, unitPrice: 400 }] });
  assert.equal(cartTotals(cart).total, 1000);
  assert.equal(cartReducer(cart, { type: 'clear' }).length, 0);
});

// ---- what the server can answer -----------------------------------------------------------------------

const refusal = (status: number, code: string | null, details: Record<string, unknown> | null = null) => describeRefusal(new ApiError('http', 'x', status, code, details));

test('network problems, timeouts and server errors are safe to retry', () => {
  for (const error of [new ApiError('network', 'x'), new ApiError('timeout', 'x'), new ApiError('http', 'x', 503), new ApiError('http', 'x', 500), new ApiError('parse', 'x')]) {
    const r = describeRefusal(error);
    assert.equal(r.kind, 'retry');
    assert.equal(r.retryable, true);
    assert.ok(r.message.includes('দুইবার'));
  }
});

test('price change: keeps the new prices and total so the page can refresh', () => {
  const r = refusal(409, 'price_changed', { total: 800, items: [{ variantId: 'v1', unitPrice: 400 }, { variantId: 5, unitPrice: 'x' }] });
  assert.equal(r.kind, 'price');
  assert.equal(r.newTotal, 800);
  assert.deepEqual(r.prices, [{ variantId: 'v1', unitPrice: 400 }]);
});

test('insufficient stock and unavailable variants name the affected items', () => {
  const stock = refusal(409, 'insufficient_stock', { items: [{ variantId: 'v1', name: 'চা', variantLabel: '২৫০ গ্রাম', requested: 3, available: 1 }, { nonsense: true }] });
  assert.equal(stock.kind, 'stock');
  assert.deepEqual(stock.stock, [{ variantId: 'v1', name: 'চা', variantLabel: '২৫০ গ্রাম', requested: 3, available: 1 }]);
  const gone = refusal(409, 'variant_unavailable', { variantIds: ['v1', 7, 'v2'] });
  assert.equal(gone.kind, 'unavailable');
  assert.deepEqual(gone.unavailableVariantIds, ['v1', 'v2']);
});

test('a reused TrxID points at the TrxID field; a conflict can be retried with a new attempt', () => {
  assert.ok(refusal(409, 'trxid_in_use').fieldErrors.trxId);
  const conflict = refusal(409, 'idempotency_conflict');
  assert.equal(conflict.kind, 'conflict');
  assert.equal(conflict.retryable, true);
});

test('validation answers of the server are mapped to the form fields', () => {
  const r = refusal(422, null, { detail: 'Invalid request.', errors: [{ field: 'phone', message: 'x' }, { field: 'addressLine', message: 'x' }, { field: 'deliveryZone', message: 'x' }, { field: 'items.0.quantity', message: 'x' }, { field: 'unitPrice', message: 'Extra inputs are not permitted' }] });
  assert.equal(r.kind, 'validation');
  assert.deepEqual(Object.keys(r.fieldErrors).sort(), ['addressLine', 'phone', 'zoneCode']);
});

test('other refusals have a clear Bangla message and never show server details', () => {
  for (const [status, code] of [[422, 'zone_mismatch'], [422, 'zone_unavailable'], [422, 'below_minimum_order'], [422, 'payment_details_required'], [422, 'payment_details_invalid'], [422, 'payment_not_required'], [413, null], [404, null]] as const) {
    const r = refusal(status, code, { minimumAmount: 500, secret: 'server-detail' });
    assert.ok(r.title.length > 0 && r.message.length > 0);
    assert.ok(!(r.title + r.message).includes('server-detail'));
  }
  assert.ok(refusal(422, 'below_minimum_order', { minimumAmount: 500 }).message.includes('500'));
});
