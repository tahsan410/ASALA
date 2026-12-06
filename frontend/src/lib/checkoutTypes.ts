// Types and checks for the JSON of the checkout API. They mirror backend/app/checkout/schemas.py (camelCase on
// the wire). The request type has NO price fields on purpose: the server calculates every amount itself.
import { bool, list, num, numOrNull, rec, str, strOrNull, bad } from './catalogTypes.ts';

export type PaymentChoice = 'cod' | 'bkash' | 'nagad';
export type AdvanceMethod = 'bkash' | 'nagad';

export type Zone = {
  code: string;
  name: string;
  charge: number; // BDT
  minOrderAmount: number | null;
  freeDeliveryMinOrder: number | null;
};

export type CheckoutOptions = {
  zones: Zone[];
  paymentNumbers: { bkash: string | null; nagad: string | null };
};

export type CheckoutPayload = {
  idempotencyKey: string;
  items: { variantId: string; quantity: number }[];
  customerName: string;
  phone: string;
  deliveryZone: string;
  district: string;
  area?: string;
  addressLine: string;
  deliveryNotes?: string;
  paymentMethod: PaymentChoice;
  advanceMethod?: AdvanceMethod;
  trxId?: string;
  payerLast4?: string;
  expectedTotal: number; // what the customer saw. Only compared with the real total, never used as a price.
};

export type ConfirmationItem = { name: string; variantLabel: string; quantity: number; unitPrice: number; lineTotal: number };

export type OrderConfirmation = {
  orderNumber: string;
  status: string;
  placedAt: string;
  replayed: boolean;
  customerName: string;
  phoneMasked: string;
  delivery: { zoneName: string; district: string; area: string | null };
  items: ConfirmationItem[];
  subtotal: number;
  deliveryCharge: number;
  total: number;
  paymentMethod: PaymentChoice;
  advanceRequired: number;
  balanceDueOnDelivery: number;
  advanceStatus: string;
  payment: { method: AdvanceMethod; amount: number; status: string; trxIdMasked: string } | null;
};

const PAYMENT_CHOICES: readonly string[] = ['cod', 'bkash', 'nagad'];

function choice(value: string, path: string): PaymentChoice {
  if (!PAYMENT_CHOICES.includes(value)) bad(path, 'cod, bkash or nagad');
  return value as PaymentChoice;
}

export function parseCheckoutOptions(data: unknown): CheckoutOptions {
  const o = rec(data, 'options');
  const numbers = rec(o.paymentNumbers, 'options.paymentNumbers');
  return {
    zones: list(o.zones, 'options.zones').map((value, i) => {
      const path = `options.zones[${i}]`;
      const z = rec(value, path);
      return {
        code: str(z, 'code', path),
        name: str(z, 'name', path),
        charge: num(z, 'charge', path),
        minOrderAmount: numOrNull(z, 'minOrderAmount', path),
        freeDeliveryMinOrder: numOrNull(z, 'freeDeliveryMinOrder', path),
      };
    }),
    paymentNumbers: { bkash: strOrNull(numbers, 'bkash', 'options.paymentNumbers'), nagad: strOrNull(numbers, 'nagad', 'options.paymentNumbers') },
  };
}

export function parseOrderConfirmation(data: unknown): OrderConfirmation {
  const p = 'order';
  const o = rec(data, p);
  const delivery = rec(o.delivery, `${p}.delivery`);
  const items = list(o.items, `${p}.items`).map((value, i) => {
    const ip = `${p}.items[${i}]`;
    const item = rec(value, ip);
    return {
      name: str(item, 'name', ip),
      variantLabel: str(item, 'variantLabel', ip),
      quantity: num(item, 'quantity', ip),
      unitPrice: num(item, 'unitPrice', ip),
      lineTotal: num(item, 'lineTotal', ip),
    };
  });
  let payment: OrderConfirmation['payment'] = null;
  if (o.payment !== null && o.payment !== undefined) {
    const pp = `${p}.payment`;
    const pay = rec(o.payment, pp);
    const method = str(pay, 'method', pp);
    if (method !== 'bkash' && method !== 'nagad') bad(`${pp}.method`, 'bkash or nagad');
    payment = { method, amount: num(pay, 'amount', pp), status: str(pay, 'status', pp), trxIdMasked: str(pay, 'trxIdMasked', pp) };
  }
  return {
    orderNumber: str(o, 'orderNumber', p),
    status: str(o, 'status', p),
    placedAt: str(o, 'placedAt', p),
    replayed: bool(o, 'replayed', p),
    customerName: str(o, 'customerName', p),
    phoneMasked: str(o, 'phoneMasked', p),
    delivery: { zoneName: str(delivery, 'zoneName', `${p}.delivery`), district: str(delivery, 'district', `${p}.delivery`), area: strOrNull(delivery, 'area', `${p}.delivery`) },
    items,
    subtotal: num(o, 'subtotal', p),
    deliveryCharge: num(o, 'deliveryCharge', p),
    total: num(o, 'total', p),
    paymentMethod: choice(str(o, 'paymentMethod', p), `${p}.paymentMethod`),
    advanceRequired: num(o, 'advanceRequired', p),
    balanceDueOnDelivery: num(o, 'balanceDueOnDelivery', p),
    advanceStatus: str(o, 'advanceStatus', p),
    payment,
  };
}
