// The public order-tracking page.
//
// A guest types the order number and the phone number that was used on the
// order, and the page shows where the order is.
//
// The page is deliberately thin: it holds no order of its own beyond the one
// answer, it never keeps the phone in a URL, and it never shows a field the
// server did not name. The privacy boundary is on the server
// (`backend/app/tracking/schemas.py`); this page does not widen it.

import { useState } from 'react';
import { usePageMeta } from '../lib/hooks.ts';
import { trackingApi, validateTrackingInput } from '../lib/trackingApi.ts';
import type { TrackingOrder } from '../lib/trackingTypes.ts';
import { ApiError, toApiError } from '../lib/apiError.ts';
import { StatePanel } from './StatePanel';
import {
  trackingAdvanceLabel,
  trackingFailureMessage,
  trackingMessage,
  trackingPlacedAt,
  trackingStatusLabel,
  trackingZoneLine,
} from './TrackingRules.ts';

type FormState = {
  orderNumber: string;
  phone: string;
};

export function TrackingPage() {
  usePageMeta('অর্ডার ট্র্যাকিং — ASALA', 'অর্ডার নম্বর ও ফোন নম্বর দিয়ে আপনার অর্ডারের অবস্থা দেখুন।');

  const [form, setForm] = useState<FormState>({ orderNumber: '', phone: '' });
  const [order, setOrder] = useState<TrackingOrder | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setOrder(null);

    const checked = validateTrackingInput(form.orderNumber, form.phone);
    if ('error' in checked) {
      setError(trackingMessage(checked.error));
      return;
    }

    setBusy(true);
    try {
      const result = await trackingApi.lookup(checked.orderNumber, checked.phone);
      if (result.ok) {
        setOrder(result.order);
      } else {
        setError(trackingFailureMessage(result.code));
      }
    } catch (cause) {
      const apiError: ApiError = toApiError(cause);
      setError(
        apiError.status !== null && apiError.status >= 500
          ? trackingMessage('tracking_error_unavailable')
          : trackingMessage('tracking_error_network'),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="tracking-page">
      <div className="tracking-head">
        <div className="eyebrow">ORDER TRACKING</div>
        <h1>আপনার অর্ডার কোথায় আছে</h1>
        <p className="tracking-lead">
          অর্ডার নম্বর আর সেই ফোন নম্বরটি দিন যেটি দিয়ে অর্ডার করা হয়েছিল।
        </p>
      </div>

      <form className="tracking-form" onSubmit={submit} noValidate>
        <div className="tracking-field">
          <label htmlFor="tracking-order-number">অর্ডার নম্বর</label>
          <input
            id="tracking-order-number"
            name="orderNumber"
            type="text"
            autoComplete="off"
            spellCheck={false}
            placeholder="ASALA-000123"
            value={form.orderNumber}
            onChange={(event) =>
              setForm((prev) => ({ ...prev, orderNumber: event.target.value }))
            }
          />
        </div>

        <div className="tracking-field">
          <label htmlFor="tracking-phone">ফোন নম্বর</label>
          <input
            id="tracking-phone"
            name="phone"
            type="tel"
            autoComplete="tel"
            inputMode="tel"
            placeholder="01712345678"
            value={form.phone}
            onChange={(event) => setForm((prev) => ({ ...prev, phone: event.target.value }))}
          />
        </div>

        <button type="submit" className="btn co-primary" disabled={busy}>
          {busy ? 'খোঁজা হচ্ছে…' : 'অর্ডার খুঁজুন'}
        </button>
      </form>

      {error ? (
        <StatePanel tone="error" title="অর্ডার পাওয়া যায়নি" message={error} />
      ) : null}

      {order ? <TrackingResult order={order} /> : null}
    </section>
  );
}

/** The answer of a successful lookup. */
function TrackingResult({ order }: { order: TrackingOrder }) {
  return (
    <div className="tracking-result" aria-live="polite">
      <div className="tracking-result-head">
        <div>
          <span className="tracking-result-number">{order.orderNumber}</span>
          <span className="tracking-result-status">{trackingStatusLabel(order.status)}</span>
        </div>
        <span className="tracking-result-date">
          {trackingPlacedAt(order.placedAt)}
        </span>
      </div>

      <section className="tracking-card">
        <h2>পণ্য</h2>
        <ul className="tracking-items">
          {order.items.map((item, index) => (
            <li key={`${item.productName}-${item.variantLabel}-${index}`}>
              <span>
                {item.productName}
                <small>
                  {item.variantLabel} × {order.items[index].quantity}
                </small>
              </span>
              <b>৳{item.lineTotal.toFixed(2)}</b>
            </li>
          ))}
        </ul>
        <dl className="tracking-money">
          <div>
            <dt>সাবটোটাল</dt>
            <dd>৳{order.subtotal.toFixed(2)}</dd>
          </div>
          <div>
            <dt>ছাড়</dt>
            <dd>৳{order.discountTotal.toFixed(2)}</dd>
          </div>
          <div>
            <dt>ডেলিভারি চার্জ</dt>
            <dd>৳{order.deliveryCharge.toFixed(2)}</dd>
          </div>
          <div className="tracking-total">
            <dt>সর্বমোট</dt>
            <dd>৳{order.total.toFixed(2)}</dd>
          </div>
          <div>
            <dt>অগ্রিম</dt>
            <dd>৳{order.advanceRequired.toFixed(2)}</dd>
          </div>
          <div>
            <dt>ডেলিভারির সময় বাকি</dt>
            <dd>৳{order.balanceDueOnDelivery.toFixed(2)}</dd>
          </div>
          <div>
            <dt>অগ্রিমের অবস্থা</dt>
            <dd>{trackingAdvanceLabel(order.advanceStatus)}</dd>
          </div>
        </dl>
      </section>

      <section className="tracking-card">
        <h2>ডেলিভারি</h2>
        <p className="tracking-zone">
          {trackingZoneLine(order.deliveryZoneName, order.shipDistrict, order.shipArea)}
        </p>
      </section>
    </div>
  );
}
