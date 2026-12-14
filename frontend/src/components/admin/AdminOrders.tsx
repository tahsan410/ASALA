// The admin order manager.
//
// The list on the left, the order in full on the right.
//
// The order detail shows the customer's name, phone, address and the payment
// details. That is what the person answering the phone needs, and the screen
// is behind `orders.view`, so only an account that was granted it may see it.
//
// Nothing on this screen writes. The confirmation, the status change, the
// cancellation, the payment verification and the internal notes all come in a
// later phase, each with its own permission.

import { useState } from 'react';
import type {
  AdminOrder,
  AdminOrderListItem,
  AdminOrderStatus,
} from '../../lib/adminOrderTypes.ts';
import type { AdminCancelReason } from '../../lib/adminOrderActionTypes.ts';
import {
  formatDeliveryAddress,
  formatMoney,
  ORDER_STATUS_OPTIONS,
  orderPage,
  orderStatusLabel,
} from './orderManagerRules.ts';
import { OrderActions, type OrderActionHandlers } from './OrderActions.tsx';
import type { OrderWritePermissions } from './orderWriteRules.ts';

export { ORDER_STATUS_OPTIONS, formatMoney, orderStatusLabel } from './orderManagerRules.ts';

export type AdminOrdersProps = {
  orders: AdminOrderListItem[];
  total: number;
  limit: number;
  offset: number;
  loading?: boolean;
  error?: string | null;
  selected: AdminOrder | null;
  selectedLoading?: boolean;
  filters: {
    search: string;
    status: AdminOrderStatus | '';
  };
  onFiltersChange: (filters: { search: string; status: AdminOrderStatus | '' }) => void;
  onSelect: (orderId: string) => void;
  onPage: (offset: number) => void;
  /** What the staff member may do. Every button is hidden without it. */
  permissions?: OrderWritePermissions;
  /** True while a write is running, so the buttons cannot be pressed twice. */
  actionBusy?: boolean;
  /** The message of the last failed write. */
  actionError?: string | null;
  actions?: OrderActionHandlers;
};

export function AdminOrders({
  orders,
  total,
  limit,
  offset,
  loading = false,
  error = null,
  selected,
  selectedLoading = false,
  filters,
  onFiltersChange,
  onSelect,
  onPage,
  permissions,
  actionBusy = false,
  actionError = null,
  actions,
}: AdminOrdersProps) {
  const [searchDraft, setSearchDraft] = useState(filters.search);

  const applySearch = () => onFiltersChange({ ...filters, search: searchDraft });

  const { page, pages } = orderPage(offset, limit, total);

  return (
    <div className="admin-orders">
      <aside className="admin-order-list">
        <div className="admin-field">
          <label htmlFor="admin-order-search">অর্ডার খুঁজুন</label>
          <input
            id="admin-order-search"
            type="search"
            value={searchDraft}
            onChange={(event) => setSearchDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') applySearch();
            }}
            onBlur={applySearch}
            placeholder="অর্ডার নম্বর, ফোন বা এলাকা"
          />
        </div>

        <div className="admin-field">
          <label htmlFor="admin-order-status">অবস্থা</label>
          <select
            id="admin-order-status"
            value={filters.status}
            onChange={(event) =>
              onFiltersChange({
                ...filters,
                status: event.target.value as AdminOrderStatus | '',
              })
            }
          >
            <option value="">সব</option>
            {ORDER_STATUS_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>

        {error ? <p className="admin-error">{error}</p> : null}

        {loading ? (
          <p className="admin-empty">অর্ডার আনা হচ্ছে...</p>
        ) : orders.length === 0 ? (
          <p className="admin-empty">কোনো অর্ডার পাওয়া যায়নি।</p>
        ) : (
          <ul>
            {orders.map((order) => (
              <li key={order.id}>
                <button
                  type="button"
                  className={
                    'admin-order-button' + (order.id === selected?.id ? ' is-selected' : '')
                  }
                  aria-current={order.id === selected?.id}
                  onClick={() => onSelect(order.id)}
                >
                  <span className="admin-order-number">{order.orderNumber}</span>
                  <span className="admin-order-status">{orderStatusLabel(order.status)}</span>
                  <span className="admin-order-customer">{order.customerName ?? '—'}</span>
                  <span className="admin-order-total">{formatMoney(order.total)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}

        {pages > 1 ? (
          <nav className="admin-order-pager" aria-label="অর্ডারের পাতা">
            <button
              type="button"
              disabled={offset <= 0 || loading}
              onClick={() => onPage(Math.max(0, offset - limit))}
            >
              আগের
            </button>
            <span>
              পাতা {page} / {pages}
            </span>
            <button
              type="button"
              disabled={offset + limit >= total || loading}
              onClick={() => onPage(offset + limit)}
            >
              পরের
            </button>
          </nav>
        ) : null}
      </aside>

      <section className="admin-order-detail">
        {selectedLoading ? (
          <p className="admin-empty">অর্ডার আনা হচ্ছে...</p>
        ) : selected === null ? (
          <p className="admin-empty">বিস্তারিত দেখতে একটি অর্ডার বেছে নিন।</p>
        ) : (
          <OrderDetail
            order={selected}
            permissions={permissions}
            actionBusy={actionBusy}
            actionError={actionError}
            actions={actions}
          />
        )}
      </section>
    </div>
  );
}

/** One order in full. */
function OrderDetail({
  order,
  permissions,
  actionBusy,
  actionError,
  actions,
}: {
  order: AdminOrder;
  permissions?: OrderWritePermissions;
  actionBusy: boolean;
  actionError: string | null;
  actions?: OrderActionHandlers;
}) {
  return (
    <div className="admin-order-full">
      <header className="admin-order-header">
        <h2>{order.orderNumber}</h2>
        <span className="admin-order-status">{orderStatusLabel(order.status)}</span>
      </header>

      <dl className="admin-order-facts">
        <div>
          <dt>গ্রাহক</dt>
          <dd>{order.contact.name ?? '—'}</dd>
        </div>
        <div>
          <dt>ফোন</dt>
          <dd>{order.contact.phone ?? '—'}</dd>
        </div>
        <div>
          <dt>ইমেইল</dt>
          <dd>{order.contact.email ?? '—'}</dd>
        </div>
        <div>
          <dt>ঠিকানা</dt>
          <dd>
            {formatDeliveryAddress({
              recipientName: order.delivery.recipientName,
              addressLine: order.delivery.addressLine,
              area: order.delivery.area,
              district: order.delivery.district,
              zoneName: order.delivery.zoneName,
            })}
          </dd>
        </div>
        <div>
          <dt>ডেলিভারি ফোন</dt>
          <dd>{order.delivery.phone ?? '—'}</dd>
        </div>
      </dl>

      <section className="admin-order-items">
        <h3>পণ্য</h3>
        <table>
          <thead>
            <tr>
              <th scope="col">পণ্য</th>
              <th scope="col">SKU</th>
              <th scope="col">পরিমাণ</th>
              <th scope="col">একক দাম</th>
              <th scope="col">মোট</th>
            </tr>
          </thead>
          <tbody>
            {order.items.map((item) => (
              <tr key={item.id}>
                <td>{item.productName}</td>
                <td>{item.sku}</td>
                <td>{item.quantity}</td>
                <td>{formatMoney(item.unitPrice)}</td>
                <td>{formatMoney(item.lineTotal)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="admin-order-money">
        <h3>হিসাব</h3>
        <dl>
          <div>
            <dt>সাবটোটাল</dt>
            <dd>{formatMoney(order.subtotal)}</dd>
          </div>
          <div>
            <dt>ছাড়</dt>
            <dd>{formatMoney(order.discountTotal)}</dd>
          </div>
          <div>
            <dt>ডেলিভারি চার্জ</dt>
            <dd>{formatMoney(order.deliveryCharge)}</dd>
          </div>
          <div>
            <dt>সর্বমোট</dt>
            <dd>{formatMoney(order.total)}</dd>
          </div>
          <div>
            <dt>অগ্রিম</dt>
            <dd>{formatMoney(order.advanceRequired)}</dd>
          </div>
          <div>
            <dt>ডেলিভারিতে দিতে হবে</dt>
            <dd>{formatMoney(order.balanceDueOnDelivery)}</dd>
          </div>
          <div>
            <dt>অগ্রিম পূরণ</dt>
            <dd>{order.advanceRequirementMet ? 'পূরণ হয়েছে' : 'পূরণ হয়নি'}</dd>
          </div>
          <div>
            <dt>যাচাইকৃত পেমেন্ট</dt>
            <dd>{formatMoney(order.verifiedPaymentAmount)}</dd>
          </div>
        </dl>
      </section>

      <section className="admin-order-payments">
        <h3>পেমেন্ট</h3>
        {order.payments.length === 0 ? (
          <p className="admin-empty">কোনো পেমেন্ট নেই।</p>
        ) : (
          <ul>
            {order.payments.map((payment) => (
              <li key={payment.id}>
                <span className="admin-order-payment-method">{payment.method.toUpperCase()}</span>
                <span className="admin-order-payment-amount">{formatMoney(payment.amount)}</span>
                <span className="admin-order-payment-status">{payment.status}</span>
                {payment.gatewayTxnId ? (
                  <span className="admin-order-payment-trx">TrxID: {payment.gatewayTxnId}</span>
                ) : null}
                {payment.rejectedReason ? (
                  <span className="admin-order-payment-reason">{payment.rejectedReason}</span>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="admin-order-events">
        <h3>ঘটনা</h3>
        {order.events.length === 0 ? (
          <p className="admin-empty">কোনো ঘটনা নেই।</p>
        ) : (
          <ul>
            {order.events.map((event) => (
              <li key={event.id}>
                <span className="admin-order-event-type">{event.eventType}</span>
                <span className="admin-order-event-actor">{event.actor}</span>
                {event.note ? <span className="admin-order-event-note">{event.note}</span> : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      {permissions && actions ? (
        <OrderActions
          order={order}
          permissions={permissions}
          busy={actionBusy}
          error={actionError}
          handlers={actions}
        />
      ) : null}

      {order.notes.length > 0 ? (
        <section className="admin-order-notes">
          <h3>ভেতরের নোট</h3>
          <ul>
            {order.notes.map((note) => (
              <li key={note.id}>
                <span className="admin-order-note-text">{note.note}</span>
                <span className="admin-order-note-staff">{note.staffName}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
