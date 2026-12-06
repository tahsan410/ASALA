import { useMemo, useRef, useState, type ReactNode } from 'react';
import { api } from '../lib/api.ts';
import { describeError, toApiError } from '../lib/apiError.ts';
import { clearAttempt, keyForAttempt } from '../lib/attempt.ts';
import { buildPayload, describeRefusal, emptyForm, payloadFingerprint, validateForm, LIMITS } from '../lib/checkoutModel.ts';
import type { AdvanceInfo, Charges, FormErrors, FormState, Refusal } from '../lib/checkoutModel.ts';
import type { AdvanceMethod, Zone } from '../lib/checkoutTypes.ts';
import { formatTaka } from '../lib/format';
import { usePageMeta, useCheckoutOptions } from '../lib/hooks.ts';
import { saveLastOrder } from '../lib/lastOrder.ts';
import { normalizeBdPhone } from '../lib/phone.ts';
import { Link, useRouter } from '../lib/router';
import { getSessionStore } from '../lib/storage.ts';
import { useCart } from '../state/cart';
import { useToast } from '../state/toast';
import { StatePanel } from './StatePanel';

const EMPTY_ZONES: Zone[] = [];
const NO_NUMBERS = { bkash: null, nagad: null };
const PLACEHOLDER_KEY = 'placeholder-placeholder';
const FIELD_ORDER: (keyof FormState)[] = ['customerName', 'phone', 'district', 'area', 'addressLine', 'deliveryNotes', 'zoneCode', 'paymentMethod', 'advanceMethod', 'trxId', 'payerLast4'];

const METHOD_NAME: Record<AdvanceMethod, string> = { bkash: 'বিকাশ (bKash)', nagad: 'নগদ (Nagad)' };
const ZONE_NAME_BN: Record<string, string> = { bpatc: 'BPATC', dhaka_city: 'ঢাকা সিটি', outside_dhaka: 'ঢাকার বাইরে' };
const zoneLabel = (zone: Zone) => ZONE_NAME_BN[zone.code] ?? zone.name;

// ---------------------------------------------------------------- small form pieces

function Field({ id, label, error, hint, optional, children }: { id: keyof FormState; label: string; error?: string; hint?: string; optional?: boolean; children: ReactNode }) {
  return (
    <div className={'field' + (error ? ' has-error' : '')}>
      <label htmlFor={`f-${id}`}>
        {label}
        {optional && <span className="optional"> (ঐচ্ছিক)</span>}
      </label>
      {children}
      {hint && !error && <p className="field-hint" id={`h-${id}`}>{hint}</p>}
      {error && (
        <p className="field-error" id={`e-${id}`} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

function describedBy(id: keyof FormState, error?: string, hasHint = false) {
  return error ? `e-${id}` : hasHint ? `h-${id}` : undefined;
}

function Choice({ name, value, checked, onChange, title, sub, aside }: { name: string; value: string; checked: boolean; onChange: () => void; title: string; sub?: string; aside?: string }) {
  return (
    <label className={'choice' + (checked ? ' checked' : '')}>
      <input type="radio" name={name} value={value} checked={checked} onChange={onChange} />
      <span className="choice-body">
        <b>{title}</b>
        {sub && <small>{sub}</small>}
      </span>
      {aside && <span className="choice-aside">{aside}</span>}
    </label>
  );
}

// ---------------------------------------------------------------- the page

export function CheckoutPage() {
  usePageMeta('চেকআউট — ASALA', null);
  const cart = useCart();
  const { show } = useToast();
  const { navigate } = useRouter();
  const options = useCheckoutOptions();

  const [form, setForm] = useState<FormState>(emptyForm);
  const [step, setStep] = useState<'form' | 'review'>('form');
  const [showErrors, setShowErrors] = useState(false);
  const [serverErrors, setServerErrors] = useState<FormErrors>({});
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState(false);
  const busy = useRef(false);

  const zones = useMemo(() => options.data?.zones ?? EMPTY_ZONES, [options.data]);
  const paymentNumbers = options.data?.paymentNumbers ?? NO_NUMBERS;
  const validation = useMemo(() => validateForm(form, { zones, subtotal: cart.total, paymentNumbers }), [form, zones, cart.total, paymentNumbers]);
  const { charges, advance } = validation;
  const errors: FormErrors = showErrors ? { ...validation.errors, ...serverErrors } : serverErrors;

  const update = <K extends keyof FormState>(field: K, value: FormState[K]) => {
    setForm((f) => ({ ...f, [field]: value }));
    setServerErrors((e) => (e[field] ? { ...e, [field]: undefined } : e));
    setRefusal(null);
  };

  const scrollTo = (id: string) => window.setTimeout(() => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 0);

  const goReview = () => {
    setShowErrors(true);
    if (!validation.ok) {
      const first = FIELD_ORDER.find((key) => validation.errors[key]);
      window.setTimeout(() => {
        const el = first ? document.getElementById(`f-${first}`) : null;
        el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        el?.focus({ preventScroll: true });
      }, 0);
      return;
    }
    setRefusal(null);
    setStep('review');
    window.scrollTo({ top: 0, behavior: 'instant' });
  };

  const submit = async () => {
    if (busy.current) return; // a second click, or a second tap, while the first is still running
    if (!validation.ok || charges === null) {
      setStep('form');
      setShowErrors(true);
      return;
    }
    busy.current = true;
    setSubmitting(true);
    setRefusal(null);
    const store = getSessionStore();
    try {
      const lines = cart.lines.map((l) => ({ variantId: l.variantId, qty: l.qty }));
      const unkeyed = buildPayload(form, lines, PLACEHOLDER_KEY, charges.total, advance);
      // the same details always use the same key, so pressing "try again" after a lost answer cannot duplicate the order
      const idempotencyKey = keyForAttempt(store, payloadFingerprint(unkeyed));
      const { confirmation } = await api.placeOrder({ ...unkeyed, idempotencyKey });
      saveLastOrder(store, confirmation);
      clearAttempt(store);
      setDone(true);
      cart.clear();
      navigate('/order-confirmation', { replace: true });
      window.scrollTo({ top: 0, behavior: 'instant' });
    } catch (error) {
      const r = describeRefusal(toApiError(error));
      setRefusal(r);
      if (r.kind === 'price') cart.refreshPrices(r.prices); // the new total is shown on this review screen
      if (r.kind === 'conflict') clearAttempt(store);
      if (Object.keys(r.fieldErrors).length > 0) {
        setServerErrors(r.fieldErrors);
        setShowErrors(true);
        setStep('form');
      }
      scrollTo('checkout-alert');
    } finally {
      busy.current = false;
      setSubmitting(false);
    }
  };

  if (done) return null;

  if (cart.lines.length === 0) {
    return (
      <section className="checkout-page">
        <StatePanel title="আপনার কার্ট খালি" message="চেকআউট করতে প্রথমে কার্টে পণ্য যোগ করুন।">
          <Link className="btn" to="/#products">
            পণ্য দেখুন
          </Link>
        </StatePanel>
      </section>
    );
  }

  return (
    <section className="checkout-page">
      <h1>চেকআউট</h1>
      <ol className="co-steps" aria-label="ধাপ">
        <li aria-current={step === 'form' ? 'step' : undefined}>১. আপনার তথ্য</li>
        <li aria-current={step === 'review' ? 'step' : undefined}>২. রিভিউ ও জমা</li>
      </ol>

      {refusal && <RefusalPanel refusal={refusal} onRetry={submit} submitting={submitting} />}

      {options.error ? (
        <StatePanel tone="error" {...describeError(options.error)} actionLabel="আবার চেষ্টা করুন" onAction={options.reload} />
      ) : options.data === undefined ? (
        <div className="co-grid" aria-busy="true">
          <div className="skeleton skeleton-form" />
          <div className="skeleton skeleton-form" />
        </div>
      ) : (
        <div className="co-grid">
          <div className="co-main">
            {step === 'form' ? (
              <form
                noValidate
                onSubmit={(e) => {
                  e.preventDefault();
                  goReview();
                }}
              >
                <CustomerSection form={form} errors={errors} update={update} />
                <ZoneSection form={form} errors={errors} zones={zones} update={update} />
                <PaymentSection form={form} errors={errors} update={update} advance={advance} charges={charges} onCopy={() => show('নম্বর কপি হয়েছে')} />
                {showErrors && !validation.ok && (
                  <p className="field-error form-error" role="alert">
                    ফর্মে কিছু তথ্য ঠিক করতে হবে। লাল চিহ্নিত ঘরগুলো দেখুন।
                  </p>
                )}
                <button type="submit" className="btn co-primary" disabled={advance.blocked}>
                  রিভিউ করুন →
                </button>
              </form>
            ) : (
              <ReviewStep form={form} zones={zones} advance={advance} charges={charges} submitting={submitting} onEdit={() => setStep('form')} onSubmit={submit} />
            )}
          </div>
          <aside className="co-summary" aria-label="অর্ডারের সারসংক্ষেপ">
            <SummaryCard charges={charges} onEditCart={cart.open} />
          </aside>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- sections

type Update = <K extends keyof FormState>(field: K, value: FormState[K]) => void;

function CustomerSection({ form, errors, update }: { form: FormState; errors: FormErrors; update: Update }) {
  return (
    <>
      <fieldset className="co-card">
        <legend>১. আপনার তথ্য</legend>
        <Field id="customerName" label="আপনার নাম" error={errors.customerName}>
          <input id="f-customerName" type="text" autoComplete="name" maxLength={LIMITS.name.max} value={form.customerName} aria-invalid={!!errors.customerName} aria-describedby={describedBy('customerName', errors.customerName)} onChange={(e) => update('customerName', e.target.value)} />
        </Field>
        <Field id="phone" label="মোবাইল নম্বর" error={errors.phone} hint="যেমন: 01712345678">
          <input id="f-phone" type="tel" inputMode="tel" autoComplete="tel" maxLength={32} value={form.phone} aria-invalid={!!errors.phone} aria-describedby={describedBy('phone', errors.phone, true)} onChange={(e) => update('phone', e.target.value)} />
        </Field>
      </fieldset>

      <fieldset className="co-card">
        <legend>২. ডেলিভারি ঠিকানা</legend>
        <div className="field-row">
          <Field id="district" label="জেলা" error={errors.district}>
            <input id="f-district" type="text" autoComplete="address-level1" maxLength={LIMITS.district.max} value={form.district} aria-invalid={!!errors.district} aria-describedby={describedBy('district', errors.district)} onChange={(e) => update('district', e.target.value)} />
          </Field>
          <Field id="area" label="এলাকা / থানা" optional error={errors.area}>
            <input id="f-area" type="text" autoComplete="address-level2" maxLength={LIMITS.area.max} value={form.area} aria-invalid={!!errors.area} aria-describedby={describedBy('area', errors.area)} onChange={(e) => update('area', e.target.value)} />
          </Field>
        </div>
        <Field id="addressLine" label="পূর্ণ ঠিকানা" error={errors.addressLine} hint="বাড়ি/ফ্ল্যাট, রোড, এলাকা ও কাছের কোনো পরিচিত স্থান">
          <textarea id="f-addressLine" rows={3} autoComplete="street-address" maxLength={LIMITS.address.max} value={form.addressLine} aria-invalid={!!errors.addressLine} aria-describedby={describedBy('addressLine', errors.addressLine, true)} onChange={(e) => update('addressLine', e.target.value)} />
        </Field>
        <Field id="deliveryNotes" label="ডেলিভারি নোট" optional error={errors.deliveryNotes}>
          <textarea id="f-deliveryNotes" rows={2} maxLength={LIMITS.notes.max} value={form.deliveryNotes} aria-invalid={!!errors.deliveryNotes} aria-describedby={describedBy('deliveryNotes', errors.deliveryNotes)} onChange={(e) => update('deliveryNotes', e.target.value)} />
        </Field>
      </fieldset>
    </>
  );
}

function ZoneSection({ form, errors, zones, update }: { form: FormState; errors: FormErrors; zones: Zone[]; update: Update }) {
  return (
    <fieldset className={'co-card' + (errors.zoneCode ? ' has-error' : '')} id="f-zoneCode" tabIndex={-1}>
      <legend>৩. ডেলিভারি জোন</legend>
      <div className="choices">
        {zones.map((z) => (
          <Choice key={z.code} name="zone" value={z.code} checked={form.zoneCode === z.code} onChange={() => update('zoneCode', z.code)} title={zoneLabel(z)} sub={z.charge === 0 ? 'ডেলিভারি চার্জ নেই' : 'ডেলিভারি চার্জ'} aside={formatTaka(z.charge)} />
        ))}
      </div>
      {errors.zoneCode && (
        <p className="field-error" role="alert">
          {errors.zoneCode}
        </p>
      )}
      <p className="field-hint">ঠিকানার সাথে মেলে এমন জোন বেছে নিন। অর্ডার নিশ্চিত করার সময় আমাদের টিম ঠিকানা ও জোন যাচাই করবে।</p>
    </fieldset>
  );
}

function PaymentSection({ form, errors, update, advance, charges, onCopy }: { form: FormState; errors: FormErrors; update: Update; advance: AdvanceInfo; charges: Charges | null; onCopy: () => void }) {
  const zoneChosen = charges !== null;
  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      onCopy();
    } catch {
      /* the number is shown on screen anyway */
    }
  };
  return (
    <fieldset className={'co-card' + (errors.paymentMethod ? ' has-error' : '')}>
      <legend>৪. পেমেন্ট</legend>
      <div className="choices" id="f-paymentMethod" tabIndex={-1}>
        <Choice name="payment" value="cod" checked={form.paymentMethod === 'cod'} onChange={() => update('paymentMethod', 'cod')} title="ক্যাশ অন ডেলিভারি" sub="পণ্যের টাকা ডেলিভারির সময়" />
        <Choice name="payment" value="bkash" checked={form.paymentMethod === 'bkash'} onChange={() => update('paymentMethod', 'bkash')} title="বিকাশ (bKash)" sub="ডেলিভারি চার্জ এখন, পণ্যের টাকা ডেলিভারির সময়" />
        <Choice name="payment" value="nagad" checked={form.paymentMethod === 'nagad'} onChange={() => update('paymentMethod', 'nagad')} title="নগদ (Nagad)" sub="ডেলিভারি চার্জ এখন, পণ্যের টাকা ডেলিভারির সময়" />
      </div>
      {errors.paymentMethod && (
        <p className="field-error" role="alert">
          {errors.paymentMethod}
        </p>
      )}

      {zoneChosen && !advance.needed && form.paymentMethod !== '' && (
        <p className="notice ok">এই জোনে ডেলিভারি চার্জ ৳০, তাই কোনো অ্যাডভান্স পেমেন্ট লাগবে না। সম্পূর্ণ টাকা ডেলিভারির সময় দিতে হবে।</p>
      )}
      {!zoneChosen && form.paymentMethod !== '' && <p className="field-hint">ডেলিভারি জোন বেছে নিলে অ্যাডভান্সের পরিমাণ দেখানো হবে।</p>}

      {advance.needed && form.paymentMethod !== '' && (
        <div className="advance-box">
          <h3>অ্যাডভান্স পেমেন্ট: {formatTaka(advance.amount)}</h3>
          <p>ডেলিভারি চার্জ {formatTaka(advance.amount)} এখনই পাঠাতে হবে। পণ্যের টাকা ডেলিভারির সময় দিতে হবে।</p>

          {form.paymentMethod === 'cod' && (
            <Field id="advanceMethod" label="অ্যাডভান্স কোন মাধ্যমে পাঠাবেন?" error={errors.advanceMethod}>
              <div className="choices compact" id="f-advanceMethod" tabIndex={-1}>
                {(['bkash', 'nagad'] as const).map((m) => (
                  <Choice key={m} name="advance" value={m} checked={form.advanceMethod === m} onChange={() => update('advanceMethod', m)} title={METHOD_NAME[m]} />
                ))}
              </div>
            </Field>
          )}

          {advance.blocked ? (
            <p className="notice warn" role="alert">
              দুঃখিত, এই মুহূর্তে অ্যাডভান্স গ্রহণের নম্বর সেট করা নেই, তাই এই পেমেন্ট পদ্ধতিতে অর্ডার করা যাচ্ছে না। পরে আবার চেষ্টা করুন।
            </p>
          ) : advance.method !== null && advance.number !== null ? (
            <>
              <ol className="pay-steps">
                <li>আপনার {METHOD_NAME[advance.method]} অ্যাপ থেকে নিচের নম্বরে <b>{formatTaka(advance.amount)}</b> পাঠান।</li>
                <li>পাঠানো শেষ হলে যে TrxID (ট্রানজ্যাকশন আইডি) পাবেন, তা নিচের ঘরে লিখুন।</li>
              </ol>
              <div className="pay-number">
                <span>{METHOD_NAME[advance.method]} নম্বর</span>
                <b>{advance.number}</b>
                <button type="button" className="text-link" onClick={() => copy(advance.number ?? '')}>
                  কপি করুন
                </button>
              </div>
              <Field id="trxId" label="TrxID (ট্রানজ্যাকশন আইডি)" error={errors.trxId}>
                <input id="f-trxId" type="text" autoCapitalize="characters" autoComplete="off" spellCheck={false} maxLength={LIMITS.trx.max} value={form.trxId} aria-invalid={!!errors.trxId} aria-describedby={describedBy('trxId', errors.trxId)} onChange={(e) => update('trxId', e.target.value)} />
              </Field>
              <Field id="payerLast4" label="যে নম্বর থেকে পাঠিয়েছেন তার শেষ ৪ সংখ্যা" optional error={errors.payerLast4}>
                <input id="f-payerLast4" type="text" inputMode="numeric" autoComplete="off" maxLength={4} value={form.payerLast4} aria-invalid={!!errors.payerLast4} aria-describedby={describedBy('payerLast4', errors.payerLast4)} onChange={(e) => update('payerLast4', e.target.value)} />
              </Field>
            </>
          ) : (
            <p className="field-hint">অ্যাডভান্স কোন মাধ্যমে পাঠাবেন তা বেছে নিলে নম্বর দেখানো হবে।</p>
          )}

          <p className="notice">
            <b>গুরুত্বপূর্ণ:</b> TrxID জমা দিলেই অর্ডার নিশ্চিত হয় না। আমাদের টিম ট্রানজ্যাকশনটি হাতে যাচাই করবে এবং তারপর অর্ডার নিশ্চিত করবে। যাচাই না হওয়া পর্যন্ত পেমেন্ট "পরিশোধিত" ধরা হবে না।
          </p>
        </div>
      )}
    </fieldset>
  );
}

// ---------------------------------------------------------------- summary and review

function SummaryCard({ charges, onEditCart }: { charges: Charges | null; onEditCart: () => void }) {
  const cart = useCart();
  const advance = charges?.advanceRequired ?? 0;
  return (
    <div className="co-card sum-card">
      <h2>আপনার অর্ডার</h2>
      <ul className="sum-items">
        {cart.lines.map((l) => (
          <li key={l.variantId}>
            <span>
              {l.name}
              <small>
                {l.variantLabel} × {l.qty}
              </small>
            </span>
            <b>{formatTaka(l.price * l.qty)}</b>
          </li>
        ))}
      </ul>
      <dl className="sum-rows">
        <div>
          <dt>পণ্যের মূল্য</dt>
          <dd>{formatTaka(cart.total)}</dd>
        </div>
        <div>
          <dt>ডেলিভারি চার্জ</dt>
          <dd>{charges ? formatTaka(charges.deliveryCharge) : 'জোন বেছে নিন'}</dd>
        </div>
        <div className="sum-total">
          <dt>সর্বমোট</dt>
          <dd>{charges ? formatTaka(charges.total) : '—'}</dd>
        </div>
        {charges && (
          <>
            <div>
              <dt>এখন অ্যাডভান্স</dt>
              <dd>{formatTaka(advance)}</dd>
            </div>
            <div>
              <dt>ডেলিভারির সময় দেবেন</dt>
              <dd>{formatTaka(charges.balanceDue)}</dd>
            </div>
          </>
        )}
      </dl>
      <p className="field-hint">দাম ও ডেলিভারি চার্জ জমা দেওয়ার সময় সার্ভার আবার হিসাব করে নেয়।</p>
      <button type="button" className="text-link" onClick={onEditCart}>
        কার্ট সম্পাদনা করুন
      </button>
    </div>
  );
}

function ReviewStep({ form, zones, advance, charges, submitting, onEdit, onSubmit }: { form: FormState; zones: Zone[]; advance: AdvanceInfo; charges: Charges | null; submitting: boolean; onEdit: () => void; onSubmit: () => void }) {
  const zone = zones.find((z) => z.code === form.zoneCode);
  const phone = normalizeBdPhone(form.phone) ?? form.phone;
  const method = form.paymentMethod === 'cod' ? 'ক্যাশ অন ডেলিভারি' : form.paymentMethod === 'bkash' ? 'বিকাশ (bKash)' : form.paymentMethod === 'nagad' ? 'নগদ (Nagad)' : '';
  return (
    <div className="co-card review">
      <h2>অর্ডার রিভিউ</h2>
      <p className="field-hint">জমা দেওয়ার আগে সব তথ্য আরেকবার দেখে নিন।</p>
      <dl className="review-rows">
        <div>
          <dt>নাম</dt>
          <dd>{form.customerName.trim()}</dd>
        </div>
        <div>
          <dt>মোবাইল</dt>
          <dd>{phone}</dd>
        </div>
        <div>
          <dt>ঠিকানা</dt>
          <dd>
            {form.addressLine.trim()}
            {form.area.trim() ? `, ${form.area.trim()}` : ''}, {form.district.trim()}
          </dd>
        </div>
        {form.deliveryNotes.trim() && (
          <div>
            <dt>নোট</dt>
            <dd>{form.deliveryNotes.trim()}</dd>
          </div>
        )}
        <div>
          <dt>ডেলিভারি জোন</dt>
          <dd>
            {zone ? zoneLabel(zone) : '—'} ({charges ? formatTaka(charges.deliveryCharge) : '—'})
          </dd>
        </div>
        <div>
          <dt>পেমেন্ট</dt>
          <dd>{method}</dd>
        </div>
        {advance.needed && advance.method && (
          <div>
            <dt>অ্যাডভান্স</dt>
            <dd>
              {formatTaka(advance.amount)} — {METHOD_NAME[advance.method]}, TrxID: <b>{form.trxId.trim().toUpperCase()}</b>
              <br />
              <small>যাচাইয়ের অপেক্ষায় থাকবে। এটি অর্ডার নিশ্চিত করে না।</small>
            </dd>
          </div>
        )}
        {charges && (
          <>
            <div className="sum-total">
              <dt>সর্বমোট</dt>
              <dd>{formatTaka(charges.total)}</dd>
            </div>
            <div>
              <dt>ডেলিভারির সময় দেবেন</dt>
              <dd>{formatTaka(charges.balanceDue)}</dd>
            </div>
          </>
        )}
      </dl>
      <p className="notice">অর্ডার জমা দিলে তা "অপেক্ষমাণ" (পেন্ডিং) থাকবে। আমাদের টিম স্টক ও পেমেন্ট যাচাই করে অর্ডার নিশ্চিত করবে।</p>
      <div className="co-actions">
        <button type="button" className="btn btn-outline" onClick={onEdit} disabled={submitting}>
          ← তথ্য সম্পাদনা
        </button>
        <button type="button" className="btn co-primary" onClick={onSubmit} disabled={submitting}>
          {submitting ? 'জমা হচ্ছে…' : 'অর্ডার জমা দিন'}
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- what went wrong

function RefusalPanel({ refusal, onRetry, submitting }: { refusal: Refusal; onRetry: () => void; submitting: boolean }) {
  const cart = useCart();
  return (
    <div className="state-panel error checkout-alert" id="checkout-alert" role="alert">
      <h3>{refusal.title}</h3>
      <p>{refusal.message}</p>

      {refusal.stock.length > 0 && (
        <ul className="problem-list">
          {refusal.stock.map((s) => (
            <li key={s.variantId}>
              <span>
                {s.name} {s.variantLabel}: আপনি চেয়েছেন {s.requested}টি, আছে {s.available}টি
              </span>
              <button type="button" className="text-link" onClick={() => (s.available > 0 ? cart.setQty(s.variantId, s.available) : cart.remove(s.variantId))}>
                {s.available > 0 ? `পরিমাণ ${s.available}টি করুন` : 'কার্ট থেকে সরান'}
              </button>
            </li>
          ))}
        </ul>
      )}

      {refusal.unavailableVariantIds.length > 0 && (
        <ul className="problem-list">
          {refusal.unavailableVariantIds.map((id) => {
            const line = cart.lines.find((l) => l.variantId === id);
            return (
              <li key={id}>
                <span>{line ? `${line.name} (${line.variantLabel})` : 'একটি পণ্য'}</span>
                {line && (
                  <button type="button" className="text-link" onClick={() => cart.remove(id)}>
                    কার্ট থেকে সরান
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {refusal.retryable && (
        <button type="button" className="btn" onClick={onRetry} disabled={submitting}>
          {submitting ? 'চেষ্টা হচ্ছে…' : 'আবার চেষ্টা করুন'}
        </button>
      )}
    </div>
  );
}
