import { useState } from 'react';
import { describeError } from '../lib/apiError.ts';
import type { Category, ProductSummary } from '../lib/catalogTypes.ts';
import { formatCount, formatTaka } from '../lib/format';
import { useCategories, useProducts } from '../lib/hooks.ts';
import { CATEGORY_FALLBACK_IMAGE, PLACEHOLDER_IMAGE, categoryImageSrc, productImageSrc } from '../lib/images.ts';
import { Link } from '../lib/router';
import { SORT_OPTIONS, buildSearch, isSortKey, productPath, type Filters } from '../lib/urlState.ts';
import { useCart } from '../state/cart';
import { useToast } from '../state/toast';
import { CartIcon } from './Icons';
import { SafeImage } from './SafeImage';
import { StatePanel } from './StatePanel';

const RETRY = 'আবার চেষ্টা করুন';
const WAKING = 'সার্ভার জেগে উঠছে, একটু অপেক্ষা করুন…';

function CategoryTile({ category }: { category: Category }) {
  return (
    <Link className="category" to={`/${buildSearch({ category: category.slug })}#products`}>
      <SafeImage
        loading="lazy"
        decoding="async"
        src={categoryImageSrc(category.slug, category.image)}
        fallback={CATEGORY_FALLBACK_IMAGE}
        alt=""
      />
      <div className="category-label">
        <h3>{category.name}</h3>
        <span>দেখুন ↗</span>
      </div>
    </Link>
  );
}

export function Categories() {
  const { data, error, reload, slow } = useCategories();
  return (
    <section className="section" id="categories">
      <div className="section-head">
        <div className="eyebrow">EXPLORE ASALA</div>
        <h2>আমাদের সংগ্রহ</h2>
        <p>প্রতিদিনের জন্য যত্নে বাছাই করা প্রাকৃতিক স্বাদ</p>
      </div>
      {error ? (
        <StatePanel tone="error" {...describeError(error)} actionLabel={RETRY} onAction={reload} />
      ) : data === undefined ? (
        <>
          {slow && <p className="waking">{WAKING}</p>}
          <div className="categories" aria-busy="true">
            {Array.from({ length: 6 }, (_, i) => (
              <div className="category skeleton" key={i} />
            ))}
          </div>
        </>
      ) : data.length === 0 ? (
        <StatePanel title="শীঘ্রই আসছে" message="নতুন সংগ্রহ শীঘ্রই যুক্ত হবে।" />
      ) : (
        <div className="categories">
          {data.map((c) => (
            <CategoryTile key={c.id} category={c} />
          ))}
        </div>
      )}
    </section>
  );
}

function cheapestVariant(product: ProductSummary) {
  return product.variants.reduce((best, v) => (v.price < best.price ? v : best));
}

function ProductCard({ product }: { product: ProductSummary }) {
  const { add } = useCart();
  const { show } = useToast();
  const [wished, setWished] = useState(false);
  const to = productPath(product.slug);
  const image = productImageSrc(product.slug, product.image);
  const several = product.variants.length > 1;
  const pct = product.discountPercent;

  const addDefault = () => {
    const variant = cheapestVariant(product);
    add({
      variantId: variant.id,
      productId: product.id,
      slug: product.slug,
      name: product.name,
      variantLabel: variant.label,
      price: variant.price,
      image,
    });
    show(`${product.name} কার্টে যোগ হয়েছে`);
  };

  return (
    <article className="product">
      <div className="product-photo">
        <Link className="product-photo-link" to={to} aria-label={`${product.name} — বিস্তারিত দেখুন`}>
          <SafeImage loading="lazy" decoding="async" src={image} fallback={PLACEHOLDER_IMAGE} alt={product.imageAlt ?? product.name} />
        </Link>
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
        <h3>
          <Link to={to}>{product.name}</Link>
        </h3>
        <div className="price-line">
          {several && <span className="price-from">থেকে</span>}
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
        {several ? (
          <Link className="add" to={to}>
            <CartIcon />
            <span>অপশন বেছে নিন</span>
          </Link>
        ) : (
          <button className="add" onClick={addDefault}>
            <CartIcon />
            <span>কার্টে যোগ করুন</span>
          </button>
        )}
        <Link className="text-link details-link" to={to}>
          বিস্তারিত দেখুন ↗
        </Link>
      </div>
    </article>
  );
}

function ProductSkeletons() {
  return (
    <div className="products" aria-busy="true">
      {Array.from({ length: 4 }, (_, i) => (
        <div className="product skeleton-card" key={i}>
          <div className="product-photo skeleton" />
          <div className="product-info">
            <div className="skeleton skeleton-line" />
            <div className="skeleton skeleton-line short" />
            <div className="skeleton skeleton-button" />
          </div>
        </div>
      ))}
    </div>
  );
}

type GridProps = { filters: Filters; setFilters: (patch: Partial<Filters>) => void };

export function ProductGrid({ filters, setFilters }: GridProps) {
  const { data, error, loading, slow, reload } = useProducts(filters);
  const categories = useCategories();
  const activeCategory = filters.category ? categories.data?.find((c) => c.slug === filters.category) : undefined;
  const searchText = filters.q.trim();
  const filtered = filters.category !== null || searchText !== '';
  const clear = () => setFilters({ category: null, q: '' });

  return (
    <section className="section" id="products">
      <div className="section-head">
        <div className="eyebrow">THE ASALA SELECTION</div>
        <h2>নির্বাচিত পণ্য</h2>
        <p>যত্নে বাছাই করা, মানে আপসহীন।</p>
      </div>

      <div className="toolbar">
        <div className="toolbar-info" aria-live="polite">
          {data && <span>{formatCount(data.total)}টি পণ্য</span>}
          {filters.category !== null && (
            <span className="chip">
              {activeCategory ? activeCategory.name : filters.category}
              <button type="button" aria-label="ক্যাটাগরি ফিল্টার সরান" onClick={() => setFilters({ category: null })}>
                ×
              </button>
            </span>
          )}
          {searchText !== '' && (
            <span className="chip">
              “{searchText}”
              <button type="button" aria-label="সার্চ মুছে ফেলুন" onClick={() => setFilters({ q: '' })}>
                ×
              </button>
            </span>
          )}
        </div>
        <label className="sort">
          <span>সাজান:</span>
          <select
            value={filters.sort}
            onChange={(e) => {
              const value = e.target.value;
              if (isSortKey(value)) setFilters({ sort: value });
            }}
          >
            {SORT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {error ? (
        <StatePanel tone="error" {...describeError(error)} actionLabel={RETRY} onAction={reload} />
      ) : data === undefined ? (
        <>
          {slow && <p className="waking">{WAKING}</p>}
          <ProductSkeletons />
        </>
      ) : data.items.length === 0 ? (
        filtered ? (
          <StatePanel title="কোনো পণ্য পাওয়া যায়নি" message="অন্য শব্দ দিয়ে খুঁজুন বা ফিল্টার সরিয়ে দিন।" actionLabel="সব পণ্য দেখুন" onAction={clear} />
        ) : (
          <StatePanel title="শীঘ্রই নতুন পণ্য আসছে" message="আমাদের সংগ্রহ এখনো সাজানো হচ্ছে। একটু পরে আবার দেখুন।" />
        )
      ) : (
        <>
          {slow && loading && <p className="waking">{WAKING}</p>}
          <div className={'products' + (loading ? ' is-refreshing' : '')} id="productGrid" aria-busy={loading}>
            {data.items.map((p) => (
              <ProductCard key={p.id} product={p} />
            ))}
          </div>
          {data.total > data.items.length && <p className="demo-note">আরও পণ্য দেখতে সার্চ বা ক্যাটাগরি ব্যবহার করুন।</p>}
          {filtered && (
            <p className="clear-row">
              <button className="text-link" onClick={clear}>
                সব পণ্য দেখুন
              </button>
            </p>
          )}
        </>
      )}
    </section>
  );
}
