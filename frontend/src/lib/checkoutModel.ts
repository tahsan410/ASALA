// Everything the checkout page decides, as plain functions (no React): money shown to the customer, which
// payment fields are needed, form validation, the request that is sent, and the Bangla text for refusals.
// The server repeats every check and recalculates every amount; this file only makes the page helpful.
import { ApiError } from './apiError.ts';
import type { AdvanceMethod, CheckoutPayload, PaymentChoice, Zone } from './checkoutTypes.ts';
import { normalizeBdPhone } from './phone.ts';

// ---------------------------------------------------------------- form

export type FormState = {
  customerName: string;
  phone: string;
  district: string;
  area: string;
  addressLine: string;
  deliveryNotes: string;
  zoneCode: string;
  paymentMethod: PaymentChoice | '';
  advanceMethod: AdvanceMethod | '';
  trxId: string;
  payerLast4: string;
};

export type FormErrors = Partial<Record<keyof FormState, string>>;

export function emptyForm(): FormState {
  return {
    customerName: '',
    phone: '',
    district: '',
    area: '',
    addressLine: '',
    deliveryNotes: '',
    zoneCode: '',
    paymentMethod: '',
    advanceMethod: '',
    trxId: '',
    payerLast4: '',
  };
}

export const LIMITS = {
  name: { min: 2, max: 80 },
  district: { min: 2, max: 60 },
  area: { max: 80 },
  address: { min: 10, max: 300 },
  notes: { max: 300 },
  trx: { min: 6, max: 20 },
} as const;

export function cleanText(raw: string): string {
  // eslint-disable-next-line no-control-regex
  return raw.replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim();
}

export function normalizeTrxId(raw: string): string | null {
  const value = raw.trim().toUpperCase();
  return /^[A-Z0-9]{6,20}$/.test(value) ? value : null;
}

const MSG = {
  name: 'আপনার নাম লিখুন (কমপক্ষে ২ অক্ষর)।',
  phone: 'সঠিক বাংলাদেশি মোবাইল নম্বর দিন (যেমন: 01712345678)।',
  district: 'জেলা লিখুন।',
  address: 'পূর্ণ ঠিকানা লিখুন: বাড়ি/রোড/এলাকা (কমপক্ষে ১০ অক্ষর)।',
  zone: 'ডেলিভারি জোন বেছে নিন।',
  payment: 'পেমেন্টের মাধ্যম বেছে নিন।',
  advanceMethod: 'অ্যাডভান্স কোন মাধ্যমে পাঠিয়েছেন (বিকাশ বা নগদ) তা বেছে নিন।',
  trxId: 'অ্যাডভান্স পেমেন্টের TrxID দিন (৬–২০টি ইংরেজি অক্ষর বা সংখ্যা)।',
  payerLast4: 'শেষ ৪টি সংখ্যা দিন, অথবা ঘরটি ফাঁকা রাখুন।',
  tooLong: 'লেখাটি অনেক বড়।',
} as const;

// ---------------------------------------------------------------- money

const cents = (amount: number) => Math.round(amount * 100);

export type Charges = {
  subtotal: number;
  deliveryCharge: number;
  advanceRequired: number; // always equal to the delivery charge
  total: number;
  balanceDue: number; // paid on delivery: total - advance
  belowMinimum: boolean;
};

/** Same rule as the backend: the zone's charge, or 0 if the zone has a free-delivery threshold that the subtotal reaches. */
export function computeCharges(zone: Zone | undefined, subtotal: number): Charges | null {
  if (!zone) return null;
  const sub = cents(subtotal);
  const free = zone.freeDeliveryMinOrder !== null && sub >= cents(zone.freeDeliveryMinOrder);
  const delivery = free ? 0 : cents(zone.charge);
  return {
    subtotal: sub / 100,
    deliveryCharge: delivery / 100,
    advanceRequired: delivery / 100,
    total: (sub + delivery) / 100,
    balanceDue: sub / 100,
    belowMinimum: zone.minOrderAmount !== null && sub < cents(zone.minOrderAmount),
  };
}

export type PaymentNumbers = { bkash: string | null; nagad: string | null };

export type AdvanceInfo = {
  needed: boolean;
  amount: number;
  method: AdvanceMethod | null; // how the advance is (or will be) sent
  number: string | null; // where to send it
  /** true when an advance is needed but the shop has no receiving number for it: the order cannot be placed */
  blocked: boolean;
};

export function resolveAdvance(paymentMethod: PaymentChoice | '', advanceMethod: AdvanceMethod | '', charges: Charges | null, numbers: PaymentNumbers): AdvanceInfo {
  const needed = charges !== null && charges.advanceRequired > 0;
  if (!needed || charges === null) return { needed: false, amount: 0, method: null, number: null, blocked: false };
  const method: AdvanceMethod | null = paymentMethod === 'bkash' || paymentMethod === 'nagad' ? paymentMethod : paymentMethod === 'cod' && advanceMethod ? advanceMethod : null;
  const number = method ? numbers[method] : null;
  const blocked = method === null ? numbers.bkash === null && numbers.nagad === null : number === null;
  return { needed, amount: charges.advanceRequired, method, number, blocked };
}

// ---------------------------------------------------------------- validation

export type ValidationContext = { zones: Zone[]; subtotal: number; paymentNumbers: PaymentNumbers };
export type Validation = { errors: FormErrors; charges: Charges | null; advance: AdvanceInfo; ok: boolean };

export function validateForm(form: FormState, ctx: ValidationContext): Validation {
  const errors: FormErrors = {};

  const name = cleanText(form.customerName);
  if (name.length < LIMITS.name.min) errors.customerName = MSG.name;
  else if (name.length > LIMITS.name.max) errors.customerName = MSG.tooLong;

  if (normalizeBdPhone(form.phone) === null) errors.phone = MSG.phone;

  const district = cleanText(form.district);
  if (district.length < LIMITS.district.min) errors.district = MSG.district;
  else if (district.length > LIMITS.district.max) errors.district = MSG.tooLong;

  if (cleanText(form.area).length > LIMITS.area.max) errors.area = MSG.tooLong;

  const address = cleanText(form.addressLine);
  if (address.length < LIMITS.address.min) errors.addressLine = MSG.address;
  else if (address.length > LIMITS.address.max) errors.addressLine = MSG.tooLong;

  if (cleanText(form.deliveryNotes).length > LIMITS.notes.max) errors.deliveryNotes = MSG.tooLong;

  const zone = ctx.zones.find((z) => z.code === form.zoneCode);
  const charges = computeCharges(zone, ctx.subtotal);
  if (!zone) errors.zoneCode = MSG.zone;
  else if (charges?.belowMinimum) errors.zoneCode = `এই জোনের জন্য ন্যূনতম অর্ডার ৳${zone.minOrderAmount}।`;

  if (form.paymentMethod === '') errors.paymentMethod = MSG.payment;

  const advance = resolveAdvance(form.paymentMethod, form.advanceMethod, charges, ctx.paymentNumbers);
  if (advance.needed) {
    if (form.paymentMethod === 'cod' && form.advanceMethod === '') errors.advanceMethod = MSG.advanceMethod;
    if (normalizeTrxId(form.trxId) === null) errors.trxId = MSG.trxId;
    if (form.payerLast4.trim() !== '' && !/^[0-9]{4}$/.test(form.payerLast4.trim())) errors.payerLast4 = MSG.payerLast4;
  }

  return { errors, charges, advance, ok: Object.keys(errors).length === 0 && !advance.blocked };
}

// ---------------------------------------------------------------- the request

export type CartLineInput = { variantId: string; qty: number };

/**
 * The request body. It has no prices, no delivery charge and no status: only what the customer chose.
 * Payment fields are included only when an advance is needed (the server refuses them otherwise).
 */
export function buildPayload(form: FormState, lines: CartLineInput[], idempotencyKey: string, expectedTotal: number, advance: AdvanceInfo): CheckoutPayload {
  const phone = normalizeBdPhone(form.phone);
  if (phone === null) throw new Error('invalid phone');
  if (form.paymentMethod === '') throw new Error('payment method missing');
  const payload: CheckoutPayload = {
    idempotencyKey,
    items: lines.map((l) => ({ variantId: l.variantId, quantity: l.qty })),
    customerName: cleanText(form.customerName),
    phone,
    deliveryZone: form.zoneCode,
    district: cleanText(form.district),
    addressLine: cleanText(form.addressLine),
    paymentMethod: form.paymentMethod,
    expectedTotal,
  };
  const area = cleanText(form.area);
  if (area) payload.area = area;
  const notes = cleanText(form.deliveryNotes);
  if (notes) payload.deliveryNotes = notes;
  if (advance.needed) {
    if (form.paymentMethod === 'cod' && form.advanceMethod !== '') payload.advanceMethod = form.advanceMethod;
    const trx = normalizeTrxId(form.trxId);
    if (trx) payload.trxId = trx;
    if (/^[0-9]{4}$/.test(form.payerLast4.trim())) payload.payerLast4 = form.payerLast4.trim();
  }
  return payload;
}

function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value !== null && typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${canonical(v)}`).join(',')}}`;
  }
  return JSON.stringify(value) ?? 'null';
}

/** A short stable text for "is this the same order as before?". The idempotency key is not part of it. */
export function payloadFingerprint(payload: CheckoutPayload): string {
  const { idempotencyKey: _ignored, items, ...rest } = payload;
  const text = canonical({ ...rest, items: [...items].sort((a, b) => (a.variantId < b.variantId ? -1 : a.variantId > b.variantId ? 1 : 0)) });
  let h1 = 0x811c9dc5;
  let h2 = 5381;
  for (let i = 0; i < text.length; i++) {
    h1 = Math.imul(h1 ^ text.charCodeAt(i), 0x01000193) >>> 0;
    h2 = (Math.imul(h2, 33) + text.charCodeAt(i)) >>> 0;
  }
  return `${h1.toString(16)}-${h2.toString(16)}-${text.length}`;
}

// ---------------------------------------------------------------- refusals from the server

export type StockProblem = { variantId: string; name: string; variantLabel: string; requested: number; available: number };
export type PriceUpdate = { variantId: string; unitPrice: number };

export type Refusal = {
  /** what happened, for choosing the screen behaviour */
  kind: 'validation' | 'stock' | 'price' | 'unavailable' | 'trxid' | 'conflict' | 'retry' | 'other';
  title: string;
  message: string;
  fieldErrors: FormErrors;
  /** safe to press "try again" with the same details (the same idempotency key keeps it from duplicating) */
  retryable: boolean;
  stock: StockProblem[];
  prices: PriceUpdate[];
  newTotal: number | null;
  unavailableVariantIds: string[];
};

const FIELD_OF: Record<string, keyof FormState> = {
  customerName: 'customerName',
  phone: 'phone',
  district: 'district',
  area: 'area',
  addressLine: 'addressLine',
  deliveryNotes: 'deliveryNotes',
  deliveryZone: 'zoneCode',
  paymentMethod: 'paymentMethod',
  advanceMethod: 'advanceMethod',
  trxId: 'trxId',
  payerLast4: 'payerLast4',
};

const FIELD_MESSAGE: Record<keyof FormState, string> = {
  customerName: MSG.name,
  phone: MSG.phone,
  district: MSG.district,
  area: MSG.tooLong,
  addressLine: MSG.address,
  deliveryNotes: MSG.tooLong,
  zoneCode: MSG.zone,
  paymentMethod: MSG.payment,
  advanceMethod: MSG.advanceMethod,
  trxId: MSG.trxId,
  payerLast4: MSG.payerLast4,
};

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);

function readList(details: Record<string, unknown> | null, key: string): Record<string, unknown>[] {
  const value = details?.[key];
  return Array.isArray(value) ? value.filter(isRecord) : [];
}

export function describeRefusal(error: ApiError): Refusal {
  const base: Refusal = {
    kind: 'other',
    title: 'অর্ডার জমা দেওয়া যায়নি',
    message: 'কিছু একটা সমস্যা হয়েছে। আবার চেষ্টা করুন।',
    fieldErrors: {},
    retryable: false,
    stock: [],
    prices: [],
    newTotal: null,
    unavailableVariantIds: [],
  };
  const details = error.details;

  if (error.kind === 'network' || error.kind === 'timeout' || (error.kind === 'http' && (error.status ?? 0) >= 500)) {
    return {
      ...base,
      kind: 'retry',
      title: 'সংযোগে সমস্যা',
      message: 'অর্ডার জমা হয়েছে কি না নিশ্চিত নই। "আবার চেষ্টা করুন" চাপুন: একই অর্ডার দুইবার তৈরি হবে না।',
      retryable: true,
    };
  }
  if (error.kind === 'parse') {
    return { ...base, kind: 'retry', title: 'অপ্রত্যাশিত উত্তর', message: 'সার্ভার থেকে সঠিক উত্তর আসেনি। "আবার চেষ্টা করুন" চাপুন: একই অর্ডার দুইবার তৈরি হবে না।', retryable: true };
  }

  switch (error.code) {
    case 'price_changed': {
      const total = typeof details?.total === 'number' ? details.total : null;
      const prices = readList(details, 'items').flatMap((i) => (typeof i.variantId === 'string' && typeof i.unitPrice === 'number' ? [{ variantId: i.variantId, unitPrice: i.unitPrice }] : []));
      return { ...base, kind: 'price', title: 'দাম পরিবর্তন হয়েছে', message: 'দাম বা ডেলিভারি চার্জ বদলেছে। নতুন মোট দেখে আবার রিভিউ করুন।', prices, newTotal: total };
    }
    case 'insufficient_stock': {
      const stock = readList(details, 'items').flatMap((i) =>
        typeof i.variantId === 'string' && typeof i.requested === 'number' && typeof i.available === 'number'
          ? [{ variantId: i.variantId, name: typeof i.name === 'string' ? i.name : '', variantLabel: typeof i.variantLabel === 'string' ? i.variantLabel : '', requested: i.requested, available: i.available }]
          : [],
      );
      return { ...base, kind: 'stock', title: 'পর্যাপ্ত স্টক নেই', message: 'কিছু পণ্যের স্টক আপনার চাওয়া পরিমাণের চেয়ে কম। কার্টে পরিমাণ কমিয়ে আবার চেষ্টা করুন।', stock };
    }
    case 'variant_unavailable': {
      const ids = Array.isArray(details?.variantIds) ? details.variantIds.filter((v): v is string => typeof v === 'string') : [];
      return { ...base, kind: 'unavailable', title: 'কিছু পণ্য আর পাওয়া যাচ্ছে না', message: 'নিচের পণ্যগুলো এখন বিক্রি হচ্ছে না। কার্ট থেকে সরিয়ে আবার চেষ্টা করুন।', unavailableVariantIds: ids };
    }
    case 'trxid_in_use':
      return { ...base, kind: 'trxid', title: 'TrxID আগে ব্যবহার হয়েছে', message: 'এই TrxID অন্য একটি অর্ডারে ব্যবহার হয়েছে। সঠিক TrxID দিন।', fieldErrors: { trxId: 'এই TrxID আগে ব্যবহার হয়েছে। সঠিক TrxID দিন।' } };
    case 'idempotency_conflict':
      return { ...base, kind: 'conflict', title: 'অর্ডার চেষ্টাটি মেলেনি', message: 'এই চেষ্টাটি আগে অন্য তথ্য দিয়ে জমা হয়েছিল। "আবার চেষ্টা করুন" চাপুন: নতুন চেষ্টা শুরু হবে।', retryable: true };
    case 'zone_mismatch':
      return { ...base, title: 'জোন ও ঠিকানা মিলছে না', message: 'নির্বাচিত ডেলিভারি জোন এই ঠিকানার সাথে মেলে না। জোন বা ঠিকানা পরীক্ষা করুন।', fieldErrors: { zoneCode: 'এই ঠিকানার জন্য অন্য জোন প্রযোজ্য।' } };
    case 'zone_unavailable':
      return { ...base, title: 'জোন চালু নেই', message: 'এই ডেলিভারি জোনে এখন অর্ডার নেওয়া হচ্ছে না। অন্য জোন বেছে নিন।', fieldErrors: { zoneCode: MSG.zone } };
    case 'below_minimum_order': {
      const min = typeof details?.minimumAmount === 'number' ? details.minimumAmount : null;
      return { ...base, title: 'ন্যূনতম অর্ডার', message: min !== null ? `এই জোনের জন্য ন্যূনতম অর্ডার ৳${min}।` : 'অর্ডারের পরিমাণ এই জোনের ন্যূনতম সীমার চেয়ে কম।' };
    }
    case 'payment_details_required':
    case 'payment_details_invalid':
    case 'payment_not_required':
      return { ...base, title: 'পেমেন্টের তথ্য মেলেনি', message: 'পেমেন্টের তথ্য এই অর্ডারের সাথে মেলে না। পেমেন্ট অংশটি আবার দেখুন।' };
    default:
      break;
  }

  if (error.status === 422 || error.status === 400) {
    const fieldErrors: FormErrors = {};
    for (const item of readList(details, 'errors')) {
      const field = typeof item.field === 'string' ? FIELD_OF[item.field.split('.')[0]] : undefined;
      if (field && !fieldErrors[field]) fieldErrors[field] = FIELD_MESSAGE[field];
    }
    return { ...base, kind: 'validation', title: 'তথ্য সঠিক নয়', message: 'ফর্মের তথ্য পরীক্ষা করে আবার চেষ্টা করুন।', fieldErrors };
  }
  if (error.status === 413) return { ...base, message: 'পাঠানো তথ্য অনেক বড়। লেখা ছোট করে আবার চেষ্টা করুন।' };
  return base;
}
