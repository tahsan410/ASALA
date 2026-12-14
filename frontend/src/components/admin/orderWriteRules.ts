// The rules of the admin order writes: what the screen offers.
//
// The rules mirror `backend/app/admin/orders_rules.py`, so the screen never
// offers a move the server would refuse, and never hides one it would accept.
//
// The permissions are separate, and this file keeps them separate:
// `orders.view` reads, `orders.update` moves the order and writes notes,
// `orders.cancel` cancels, `payments.verify` verifies a payment. A button is
// only shown when the staff member holds the permission that backs it.

import type { AdminOrderStatus } from '../../lib/adminOrderTypes.ts';

/** What the staff member may do with orders. */
export type OrderWritePermissions = {
  canView: boolean;
  canUpdate: boolean;
  canCancel: boolean;
  canVerifyPayments: boolean;
};

/** The permissions a staff member must hold for each write. */
export const ORDER_WRITE_PERMISSION_CODES = {
  update: 'orders.update',
  cancel: 'orders.cancel',
  verifyPayment: 'payments.verify',
} as const;

/**
 * The fulfilment chain. Each state may only move to the one after it.
 *
 * The same chain the server uses. `pending` is never a target: the
 * confirmation is its own action, with its own rules.
 */
export const FULFILMENT_CHAIN: readonly AdminOrderStatus[] = [
  'pending',
  'confirmed',
  'processing',
  'ready_for_dispatch',
  'shipped',
  'out_for_delivery',
  'delivered',
];

/** The states an order may still be cancelled from. */
export const CANCELLABLE_STATUSES: readonly AdminOrderStatus[] = [
  'pending',
  'confirmed',
  'processing',
  'ready_for_dispatch',
];

/** The state a delivery may be made from. */
export const DELIVERABLE_STATUS = 'out_for_delivery';

/**
 * The state an order may move to, or null when there is none.
 *
 * Only the next state in the chain is legal, so a jump is never offered.
 */
export function nextOrderStatus(current: AdminOrderStatus): AdminOrderStatus | null {
  const index = FULFILMENT_CHAIN.indexOf(current);
  if (index < 0) return null;
  if (index + 1 >= FULFILMENT_CHAIN.length) return null;
  return FULFILMENT_CHAIN[index + 1];
}

/** True when the order may be confirmed right now. */
export function canConfirmOrder(order: {
  status: AdminOrderStatus;
  advanceRequirementMet: boolean;
}): boolean {
  return order.status === 'pending' && order.advanceRequirementMet;
}

/** Why the order may not be confirmed, or null when it may. */
export function confirmBlocker(order: {
  status: AdminOrderStatus;
  advanceRequirementMet: boolean;
}): 'order_not_pending' | 'advance_not_met' | null {
  if (order.status !== 'pending') return 'order_not_pending';
  if (!order.advanceRequirementMet) return 'advance_not_met';
  return null;
}

/** True when the order may be cancelled right now. */
export function canCancelOrder(order: { status: AdminOrderStatus }): boolean {
  return CANCELLABLE_STATUSES.includes(order.status);
}

/** True when the order may be delivered right now. */
export function canDeliverOrder(order: { status: AdminOrderStatus }): boolean {
  return order.status === DELIVERABLE_STATUS;
}

/** True when the payment may be verified right now. */
export function canVerifyPayment(payment: { status: string; kind: string }): boolean {
  return payment.kind === 'payment' && payment.status === 'awaiting_verification';
}

/** True when the payment may be rejected right now. */
export function canRejectPayment(payment: { status: string; kind: string }): boolean {
  if (payment.kind !== 'payment') return false;
  return payment.status !== 'verified' && payment.status !== 'rejected';
}

/** The Bangla message for a refusal code the server sent. */
export function orderWriteErrorMessage(code: string | null, fallback: string): string {
  const messages: Record<string, string> = {
    order_not_pending: 'অর্ডারটি অপেক্ষমাণ নয়, তাই নিশ্চিত করা যায়নি।',
    advance_not_met: 'অগ্রিম পরিশোধিত হওয়ার আগে অর্ডার নিশ্চিত করা যাবে না।',
    order_not_cancellable: 'এই অবস্থায় অর্ডার বাতিল করা যায় না।',
    order_not_advanceable: 'এই অবস্থায় অর্ডারের পরবর্তী ধাপে নেওয়া যায় না।',
    order_not_deliverable: 'ডেলিভারির জন্য অর্ডারটি প্রস্তুত নয়।',
    stock_already_consumed: 'স্টক আগেই বেরিয়ে গেছে, তাই আবার ডেলিভারি করা যায়নি।',
    payment_not_awaiting: 'পেমেন্টটি ইতোমধ্যে যাচাই করা হয়েছে।',
    payment_already_verified: 'পেমেন্টটি ইতোমধ্যে যাচাই করা হয়েছে।',
    payment_already_rejected: 'পেমেন্টটি ইতোমধ্যে বাতিল করা হয়েছে।',
    order_cancelled: 'অর্ডার বাতিল হওয়ায় এটি করা যায় না।',
    forbidden: 'এই কাজটি আপনার অনুমতির মধ্যে নেই।',
  };
  if (code && messages[code]) return messages[code];
  return fallback;
}
