import { useEffect, useRef } from 'react';
import { formatCount, formatTaka } from '../lib/format';
import { useCart } from '../state/cart';
import { useToast } from '../state/toast';
import { CartIcon } from './Icons';

export function FloatingCart() {
  const { count, total, open, isOpen } = useCart();
  const ref = useRef<HTMLButtonElement>(null);

  // small "bump" each time the number of items changes
  useEffect(() => {
    const el = ref.current;
    if (!el || count === 0) return;
    el.classList.remove('bump');
    void el.offsetWidth;
    el.classList.add('bump');
  }, [count]);

  if (isOpen) return null;
  return (
    <button ref={ref} className="floating-cart" aria-label={`কার্ট খুলুন, ${count} টি পণ্য`} onClick={open}>
      <span className="floating-cart-top">
        <CartIcon />
        <span>আমার কার্ট</span>
      </span>
      <span className="floating-cart-count">
        <b>{formatCount(count)}</b> টি পণ্য
      </span>
      <span className="floating-cart-total">{formatTaka(total)}</span>
      <span className="floating-cart-hint">কার্ট দেখুন&nbsp; ↗</span>
    </button>
  );
}

export function CartDrawer() {
  const { isOpen, close, lines, total, inc, dec, remove } = useCart();
  const { show } = useToast();
  const drawerRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!isOpen) return;
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    document.body.style.overflow = 'hidden';

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        close();
        return;
      }
      if (e.key !== 'Tab' || !drawerRef.current) return;
      const focusable = drawerRef.current.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], input, [tabindex]:not([tabindex="-1"])');
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = '';
      document.removeEventListener('keydown', onKey);
      previous?.focus?.();
    };
  }, [isOpen, close]);

  const checkout = () =>
    show(lines.length ? 'চেকআউট শীঘ্রই চালু হচ্ছে। এখনো অর্ডার নেওয়া হচ্ছে না।' : 'প্রথমে কার্টে পণ্য যোগ করুন');

  return (
    <>
      <div className={'drawer-backdrop' + (isOpen ? ' show' : '')} onClick={close} />
      <aside
        ref={drawerRef}
        className={'drawer' + (isOpen ? ' open' : '')}
        role="dialog"
        aria-modal="true"
        aria-labelledby="cartTitle"
        aria-hidden={!isOpen}
      >
        <div className="drawer-head">
          <h3 id="cartTitle">আপনার শপিং ব্যাগ</h3>
          <button ref={closeRef} className="close" aria-label="কার্ট বন্ধ করুন" onClick={close}>
            ×
          </button>
        </div>
        <div className="cart-items">
          {lines.length === 0 && <div className="empty">আপনার কার্ট এখনো খালি।</div>}
          {lines.map(({ product, qty }) => (
            <div className="cart-item" key={product.id}>
              <img src={product.image} width="72" height="76" alt="" />
              <div>
                <h4>{product.name}</h4>
                <small>{formatTaka(product.price)}</small>
                <div className="qty">
                  <button aria-label={`${product.name} কমান`} onClick={() => dec(product.id)}>
                    −
                  </button>
                  <span aria-label={`পরিমাণ ${qty}`}>{qty}</span>
                  <button aria-label={`${product.name} বাড়ান`} onClick={() => inc(product.id)}>
                    +
                  </button>
                </div>
              </div>
              <button className="remove" aria-label={`${product.name} সরান`} onClick={() => remove(product.id)}>
                ×
              </button>
            </div>
          ))}
        </div>
        <div className="cart-bottom">
          <div className="total">
            <span>সর্বমোট</span>
            <span>{formatTaka(total)}</span>
          </div>
          <button className="checkout" onClick={checkout}>
            চেকআউট করুন
          </button>
        </div>
      </aside>
    </>
  );
}
