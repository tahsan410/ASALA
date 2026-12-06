import { useState } from 'react';
import { formatTaka } from '../lib/format';
import { usePageMeta } from '../lib/hooks.ts';
import { loadLastOrder } from '../lib/lastOrder.ts';
import { Link } from '../lib/router';
import { getSessionStore } from '../lib/storage.ts';
import { useToast } from '../state/toast';
import { StatePanel } from './StatePanel';

const METHOD_NAME = { bkash: 'বিকাশ (bKash)', nagad: 'নগদ (Nagad)', cod: 'ক্যাশ অন ডেলিভারি' } as const;

export function OrderConfirmationPage() {
  usePageMeta('অর্ডার গৃহীত — ASALA', null);
  const { show } = useToast();
  const [order] = useState(() => loadLastOrder(getSessionStore()));

  if (order === null) {
    return (
      <section className="checkout-page">
        <StatePanel title="কোনো সাম্প্রতিক অর্ডার পাওয়া যায়নি" message="এই পাতাটি শুধু অর্ডার জমা দেওয়ার ঠিক পরে দেখা যায়।">
          <Link className="btn" to="/#products">
            পণ্য দেখুন
          </Link>
        </StatePanel>
      </section>
    );
  }

  const advanceNeeded = order.advanceRequired > 0;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(order.orderNumber);
      show('অর্ডার নম্বর কপি হয়েছে');
    } catch {
      /* the number is on screen */
    }
  };

  return (
    <section className="checkout-page confirm">
      <div className="confirm-head">
        <div className="eyebrow">ORDER RECEIVED</div>
        <h1>আপনার অর্ডার গ্রহণ করা হয়েছে</h1>
        <p className="confirm-number">
          অর্ডার নম্বর: <b>{order.orderNumber}</b>{' '}
          <button type="button" className="text-link" onClick={copy}>
            কপি
          </button>
        </p>
        <p className="notice">
          <b>অবস্থা: অপেক্ষমাণ (পেন্ডিং)।</b> অর্ডারটি এখনো নিশ্চিত হয়নি। আমাদের টিম যাচাই করে নিশ্চিত করবে।
        </p>
      </div>

      <div className="co-grid">
        <div className="co-main">
          <div className="co-card">
            <h2>আপনার অর্ডার</h2>
            <ul className="sum-items">
              {order.items.map((item, i) => (
                <li key={`${item.name}-${item.variantLabel}-${i}`}>
                  <span>
                    {item.name}
                    <small>
                      {item.variantLabel} × {item.quantity} · প্রতিটি {formatTaka(item.unitPrice)}
                    </small>
                  </span>
                  <b>{formatTaka(item.lineTotal)}</b>
                </li>
              ))}
            </ul>
            <dl className="sum-rows">
              <div>
                <dt>পণ্যের মূল্য</dt>
                <dd>{formatTaka(order.subtotal)}</dd>
              </div>
              <div>
                <dt>ডেলিভারি চার্জ</dt>
                <dd>{formatTaka(order.deliveryCharge)}</dd>
              </div>
              <div className="sum-total">
                <dt>সর্বমোট</dt>
                <dd>{formatTaka(order.total)}</dd>
              </div>
              <div>
                <dt>অ্যাডভান্স (ডেলিভারি চার্জ)</dt>
                <dd>{advanceNeeded ? formatTaka(order.advanceRequired) : 'লাগবে না'}</dd>
              </div>
              <div>
                <dt>ডেলিভারির সময় দেবেন</dt>
                <dd>{formatTaka(order.balanceDueOnDelivery)}</dd>
              </div>
            </dl>
          </div>

          <div className="co-card">
            <h2>ডেলিভারি ও পেমেন্ট</h2>
            <dl className="review-rows">
              <div>
                <dt>নাম</dt>
                <dd>{order.customerName}</dd>
              </div>
              <div>
                <dt>মোবাইল</dt>
                <dd>{order.phoneMasked}</dd>
              </div>
              <div>
                <dt>ডেলিভারি</dt>
                <dd>
                  {order.delivery.zoneName} — {order.delivery.area ? `${order.delivery.area}, ` : ''}
                  {order.delivery.district}
                </dd>
              </div>
              <div>
                <dt>পেমেন্ট মাধ্যম</dt>
                <dd>{METHOD_NAME[order.paymentMethod]}</dd>
              </div>
              <div>
                <dt>অ্যাডভান্স পেমেন্ট</dt>
                <dd>
                  {order.payment === null ? (
                    'প্রয়োজন নেই'
                  ) : (
                    <>
                      {formatTaka(order.payment.amount)} — {METHOD_NAME[order.payment.method]}, TrxID {order.payment.trxIdMasked}
                      <br />
                      <small>{order.payment.status === 'awaiting_verification' ? 'যাচাইয়ের অপেক্ষায় (এখনো পরিশোধিত ধরা হয়নি)' : order.payment.status}</small>
                    </>
                  )}
                </dd>
              </div>
            </dl>
          </div>
        </div>

        <aside className="co-summary">
          <div className="co-card sum-card">
            <h2>এরপর কী হবে?</h2>
            <ol className="next-steps">
              {advanceNeeded ? (
                <>
                  <li>আমাদের টিম আপনার পাঠানো TrxID যাচাই করবে। যাচাই না হওয়া পর্যন্ত অর্ডার নিশ্চিত হবে না।</li>
                  <li>যাচাই ও স্টক দেখার পর আমরা অর্ডারটি নিশ্চিত করব।</li>
                  <li>ডেলিভারির সময় পণ্যের টাকা {formatTaka(order.balanceDueOnDelivery)} পরিশোধ করবেন।</li>
                </>
              ) : (
                <>
                  <li>আমাদের টিম আপনার অর্ডার ও স্টক দেখে অর্ডারটি নিশ্চিত করবে।</li>
                  <li>ডেলিভারির সময় সম্পূর্ণ টাকা {formatTaka(order.balanceDueOnDelivery)} পরিশোধ করবেন।</li>
                </>
              )}
              <li>অর্ডার নম্বর <b>{order.orderNumber}</b> সংরক্ষণ করে রাখুন।</li>
            </ol>
            <Link className="btn" to="/#products">
              আরও কেনাকাটা করুন
            </Link>
          </div>
        </aside>
      </div>
    </section>
  );
}
