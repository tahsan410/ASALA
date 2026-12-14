// The write actions of one order.
//
// Every button here is backed by its own permission, and the server refuses
// the same things the screen hides, so the screen never offers a move that
// would fail.
//
// The panel shows what each action needs:
//
// * the confirmation needs the advance to be covered by a verified payment;
// * a status move needs the next state in the chain, and nothing else;
// * a cancellation needs one of the reason codes the server accepts;
// * a delivery consumes the stock, and a second delivery is refused;
// * a payment verification is separate from the confirmation: it never moves
//   the order by itself.

import { useState } from 'react';
import type { AdminOrder, AdminOrderStatus } from '../../lib/adminOrderTypes.ts';
import type { AdminCancelReason } from '../../lib/adminOrderActionTypes.ts';
import { ADMIN_CANCEL_REASONS } from '../../lib/adminOrderActionTypes.ts';
import { orderStatusLabel } from './orderManagerRules.ts';
import {
  canCancelOrder,
  canConfirmOrder,
  canDeliverOrder,
  canRejectPayment,
  canVerifyPayment,
  confirmBlocker,
  nextOrderStatus,
  orderWriteErrorMessage,
  type OrderWritePermissions,
} from './orderWriteRules.ts';

export type OrderActionHandlers = {
  onConfirm: (orderId: string) => Promise<void>;
  onChangeStatus: (orderId: string, status: AdminOrderStatus) => Promise<void>;
  onCancel: (orderId: string, reasonCode: AdminCancelReason, note: string) => Promise<void>;
  onDeliver: (orderId: string) => Promise<void>;
  onAddNote: (orderId: string, note: string) => Promise<void>;
  onVerifyPayment: (paymentId: string) => Promise<void>;
  onRejectPayment: (paymentId: string, reason: string) => Promise<void>;
};

export type OrderActionsProps = {
  order: AdminOrder;
  permissions: OrderWritePermissions;
  busy: boolean;
  error: string | null;
  handlers: OrderActionHandlers;
};

export function OrderActions({ order, permissions, busy, error, handlers }: OrderActionsProps) {
  const [cancelReason, setCancelReason] = useState<AdminCancelReason>('customer_request');
  const [cancelNote, setCancelNote] = useState('');
  const [noteDraft, setNoteDraft] = useState('');
  const [rejectReason, setRejectReason] = useState('');
  const [rejectFor, setRejectFor] = useState<string | null>(null);

  const blocker = confirmBlocker(order);
  const next = nextOrderStatus(order.status);
  const advanceRequired = order.advanceRequired > 0;
  const hasAwaitingPayment = order.payments.some((payment) =>
    canVerifyPayment({ status: payment.status, kind: payment.kind }),
  );

  const anyPermission =
    permissions.canUpdate || permissions.canCancel || permissions.canVerifyPayments;
  if (!anyPermission) return null;

  return (
    <section className="admin-order-actions">
      <h3>কাজ</h3>

      {error ? <p className="admin-error">{error}</p> : null}

      <div className="admin-action-row">
        {permissions.canUpdate ? (
          <button
            type="button"
            className="btn"
            disabled={busy || !canConfirmOrder(order)}
            title={
              blocker === 'advance_not_met'
                ? 'অগ্রিম পরিশোধিত হওয়া দরকার'
                : blocker === 'order_not_pending'
                  ? 'অর্ডারটি অপেক্ষমাণ নয়'
                  : undefined
            }
            onClick={() => void handlers.onConfirm(order.id)}
          >
            নিশ্চিত করুন
          </button>
        ) : null}

        {permissions.canUpdate && next ? (
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => void handlers.onChangeStatus(order.id, next)}
          >
            {orderStatusLabel(next)}
          </button>
        ) : null}

        {permissions.canUpdate ? (
          <button
            type="button"
            className="btn"
            disabled={busy || !canDeliverOrder(order)}
            onClick={() => void handlers.onDeliver(order.id)}
          >
            ডেলিভার করুন
          </button>
        ) : null}
      </div>

      {permissions.canUpdate && blocker === 'advance_not_met' ? (
        <p className="admin-note-hint">
          অগ্রিম পরিশোধিত হলে অর্ডার নিশ্চিত করা যাবে।
        </p>
      ) : null}

      {permissions.canCancel && canCancelOrder(order) ? (
        <div className="admin-action-block">
          <div className="admin-field">
            <label htmlFor="admin-cancel-reason">বাতিলের কারণ</label>
            <select
              id="admin-cancel-reason"
              value={cancelReason}
              onChange={(event) => setCancelReason(event.target.value as AdminCancelReason)}
            >
              {ADMIN_CANCEL_REASONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
          <div className="admin-field">
            <label htmlFor="admin-cancel-note">নোট (ঐচ্ছিক)</label>
            <input
              id="admin-cancel-note"
              type="text"
              value={cancelNote}
              onChange={(event) => setCancelNote(event.target.value)}
              placeholder="কারণটি লিখুন"
            />
          </div>
          <button
            type="button"
            className="btn admin-danger"
            disabled={busy}
            onClick={() => void handlers.onCancel(order.id, cancelReason, cancelNote.trim())}
          >
            অর্ডার বাতিল করুন
          </button>
        </div>
      ) : null}

      {permissions.canUpdate ? (
        <div className="admin-action-block">
          <div className="admin-field">
            <label htmlFor="admin-note">ভেতরের নোট</label>
            <input
              id="admin-note"
              type="text"
              value={noteDraft}
              onChange={(event) => setNoteDraft(event.target.value)}
              placeholder="শুধু কর্মীদের দেখা যায়"
            />
          </div>
          <button
            type="button"
            className="btn"
            disabled={busy || noteDraft.trim() === ''}
            onClick={() => {
              const note = noteDraft.trim();
              setNoteDraft('');
              void handlers.onAddNote(order.id, note);
            }}
          >
            নোট লিখুন
          </button>
        </div>
      ) : null}

      {permissions.canVerifyPayments && order.payments.length > 0 ? (
        <div className="admin-action-block">
          {order.payments.map((payment) => {
            const verifiable = canVerifyPayment({ status: payment.status, kind: payment.kind });
            const rejectable = canRejectPayment({ status: payment.status, kind: payment.kind });
            if (!verifiable && !rejectable) return null;
            return (
              <div key={payment.id} className="admin-payment-action">
                <span className="admin-order-payment-method">{payment.method.toUpperCase()}</span>
                <span className="admin-order-payment-amount">৳{payment.amount.toFixed(2)}</span>
                {verifiable ? (
                  <button
                    type="button"
                    className="btn"
                    disabled={busy}
                    onClick={() => void handlers.onVerifyPayment(payment.id)}
                  >
                    পেমেন্ট যাচাই করুন
                  </button>
                ) : null}
                {rejectable ? (
                  <button
                    type="button"
                    className="btn admin-danger"
                    disabled={busy}
                    onClick={() => setRejectFor(rejectFor === payment.id ? null : payment.id)}
                  >
                    পেমেন্ট বাতিল করুন
                  </button>
                ) : null}
                {rejectFor === payment.id ? (
                  <div className="admin-field">
                    <label htmlFor={`admin-reject-${payment.id}`}>বাতিলের কারণ</label>
                    <input
                      id={`admin-reject-${payment.id}`}
                      type="text"
                      value={rejectReason}
                      onChange={(event) => setRejectReason(event.target.value)}
                      placeholder="কারণটি লিখুন (কমপক্ষে ৩ অক্ষর)"
                    />
                    <button
                      type="button"
                      className="btn admin-danger"
                      disabled={busy || rejectReason.trim().length < 3}
                      onClick={() => {
                        const reason = rejectReason.trim();
                        setRejectReason('');
                        setRejectFor(null);
                        void handlers.onRejectPayment(payment.id, reason);
                      }}
                    >
                      নিশ্চিত করুন
                    </button>
                  </div>
                ) : null}
              </div>
            );
          })}
          {!hasAwaitingPayment ? (
            <p className="admin-note-hint">যাচাইয়ের অপেক্ষায় কোনো পেমেন্ট নেই।</p>
          ) : null}
        </div>
      ) : null}

      {advanceRequired && order.advanceRequirementMet ? (
        <p className="admin-note-hint">অগ্রিম পরিশোধিত হয়েছে।</p>
      ) : null}
    </section>
  );
}

export { orderWriteErrorMessage };
