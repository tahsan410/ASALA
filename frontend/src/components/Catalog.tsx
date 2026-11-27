import { useState } from 'react';
import { categories, type Category, type Product } from '../data/products';
import { discountPercent, formatCount, formatTaka } from '../lib/format';
import { useCart } from '../state/cart';
import { useToast } from '../state/toast';
import { CartIcon } from './Icons';

export function Categories({ onPick }: { onPick: (category: Category) => void }) {
  return (
    <section className="section" id="categories">
      <div className="section-head">
        <div className="eyebrow">EXPLORE ASALA</div>
        <h2>আমাদের সংগ্রহ</h2>
        <p>প্রতিদিনের জন্য যত্নে বাছাই করা প্রাকৃতিক স্বাদ</p>
      </div>
      <div className="categories">
        {categories.map((c) => (
          <a key={c.id} className="category" href="#products" onClick={() => onPick(c)}>
            <img loading="lazy" decoding="async" src={c.image} alt={c.alt} />
            <div className="category-label">
              <h3>{c.label}</h3>
              <span>দেখুন ↗</span>
            </div>
          </a>
        ))}
      </div>
    </section>
  );
}

function ProductCard({ product }: { product: Product }) {
  const { add } = useCart();
  const { show } = useToast();
  const [wished, setWished] = useState(false);
  const pct = discountPercent(product.price, product.compareAtPrice);

  return (
    <article className="product">
      <div className="product-photo">
        <img loading="lazy" decoding="async" src={product.image} alt={product.alt} />
        {pct > 0 && <div className="sale-ribbon">SPECIAL PRICE</div>}
        <button
          className={'wish' + (wished ? ' active' : '')}
          aria-label={wished ? 'পছন্দের তালিকা থেকে সরান' : 'পছন্দের তালিকায় যোগ করুন'}
          aria-pressed={wished}
          onClick={() => {
            setWished(!wished);
            show(wished ? 'পছন্দের তালিকা থেকে সরানো হয়েছে' : 'পছন্দের তালিকায় যোগ হয়েছে');
          }}
        >
          {wished ? '♥' : '♡'}
        </button>
      </div>
      <div className="product-info">
        <h3>{product.name}</h3>
        <div className="price-line">
          <span className="price">{formatTaka(product.price)}</span>
          {pct > 0 && product.compareAtPrice !== null && (
            <>
              <span className="old">
                <span className="sr-only">আগের দাম </span>
                {formatTaka(product.compareAtPrice)}
              </span>
              <span className="discount-pill">{formatCount(pct)}% OFF</span>
            </>
          )}
        </div>
        <button
          className="add"
          onClick={() => {
            add(product.id);
            show(`${product.name} কার্টে যোগ হয়েছে`);
          }}
        >
          <CartIcon />
          <span>কার্টে যোগ করুন</span>
        </button>
      </div>
    </article>
  );
}

type GridProps = { items: Product[]; filtered: boolean; onClear: () => void };

export function ProductGrid({ items, filtered, onClear }: GridProps) {
  return (
    <section className="section" id="products">
      <div className="section-head">
        <div className="eyebrow">THE ASALA SELECTION</div>
        <h2>নির্বাচিত পণ্য</h2>
        <p>যত্নে বাছাই করা, মানে আপসহীন।</p>
      </div>
      <div className="products" id="productGrid">
        {items.map((p) => (
          <ProductCard key={p.id} product={p} />
        ))}
      </div>
      {items.length === 0 && <p className="no-results">কোনো পণ্য পাওয়া যায়নি।</p>}
      {filtered && (
        <p className="clear-row">
          <button className="text-link" onClick={onClear}>
            সব পণ্য দেখুন
          </button>
        </p>
      )}
      <p className="demo-note">* এগুলো নমুনা পণ্য ও মূল্য। চূড়ান্ত তালিকা শীঘ্রই যুক্ত হবে।</p>
    </section>
  );
}
