// The shapes of the admin order writes.
//
// Every write answers with the same thin shape: the order, its number, the
// state it was in and the state it is in now. The browser then reads the order
// again from the detail route, so the answer does not have to carry the
// customer's details a second time.

import type { AdminOrderStatus } from './adminOrderTypes.ts';

/** What one admin action did. */
export type OrderActionResult = {
  id: string;
  orderNumber: string;
  status: AdminOrderStatus;
  previousStatus: AdminOrderStatus;
  verifiedPaymentAmount: number;
};

/** The reasons an admin may cancel an order with. */
export type AdminCancelReason =
  | 'customer_request'
  | 'payment_rejected'
  | 'out_of_stock'
  | 'fraud_suspected'
  | 'other';

export const ADMIN_CANCEL_REASONS: readonly { value: AdminCancelReason; label: string }[] = [
  { value: 'customer_request', label: 'গ্রাহকের অনুরোধ' },
  { value: 'payment_rejected', label: 'পেমেন্ট বাতিল' },
  { value: 'out_of_stock', label: 'স্টক নেই' },
  { value: 'fraud_suspected', label: 'প্রতারণার আশঙ্কা' },
  { value: 'other', label: 'অন্যান্য' },
];

const ORDER_STATUSES: readonly string[] = [
  'pending',
  'confirmed',
  'processing',
  'ready_for_dispatch',
  'shipped',
  'out_for_delivery',
  'delivered',
  'cancelled',
  'returned',
  'refunded',
];

function asObject(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function asNumber(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

/**
 * Reads the answer of one admin write.
 *
 * An odd answer gives null, so the screen never shows a half-read state: it
 * shows the refusal and the order is read again.
 */
export function parseOrderActionResult(data: unknown): OrderActionResult | null {
  const raw = asObject(data);
  const id = asString(raw.id);
  const orderNumber = asString(raw.orderNumber);
  const status = asString(raw.status);
  if (!id || !orderNumber || !ORDER_STATUSES.includes(status)) return null;
  const previousStatus = asString(raw.previousStatus);
  return {
    id,
    orderNumber,
    status: status as AdminOrderStatus,
    previousStatus: (ORDER_STATUSES.includes(previousStatus)
      ? previousStatus
      : status) as AdminOrderStatus,
    verifiedPaymentAmount: asNumber(raw.verifiedPaymentAmount),
  };
}
