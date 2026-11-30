import { useMemo, useState } from 'react';
import { describeError, isNotFound } from '../lib/apiError.ts';
import type { ProductDetail } from '../lib/catalogTypes.ts';
import { formatCount, formatTaka } from '../lib/format';
import { usePageMeta, useProduct } from '../lib/hooks.ts';
import { PLACEHOLDER_IMAGE, productImageSrc } from '../lib/images.ts';
import { Link } from '../lib/router';
import { buildSearch } from '../lib/urlState.ts';
import { useCart } from '../state/cart';
import { useToast } from '../state/toast';
import { CartIcon } from './Icons';
import { NotFound } from './NotFound';
import { SafeImage } from './SafeImage';
import { StatePanel } from './StatePanel';

function specValue(value: unknown): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (value === null || value === undefined) return '—';
  try {
    return JSON.stringify(value);
  } catch {
    return '—';
  }
}

function TextSection({ title, text }: { title: string; text: string | null }) {
  if (!text || text.trim() === '') return null;
  return (
    <section className="pdp-section">
      <h2>{title}</h2>
      <p>{text}</p>
    </section>
  );
}

function ProductView({ product }: { product: ProductDetail }) {
  const { add } = useCart();
  const { show } = useToast();
  const cheapest = product.variants.reduce((best, v) => (v.price < best.price ? v : best));
  const [variantId, setVariantId] = useState(cheapest.id);
  const [imageIndex, setImageIndex] = useState(0);
  const variant = product.variants.find((v) => v.id === variantId) ?? cheapest;

  const gallery = useMemo(
    () =>
      product.images.length > 0
        ? product.images.map((i) => ({ url: i.url, alt: i.alt ?? product.name }))
        : [{ url: productImageSrc(product.slug, product.image), alt: product.imageAlt ?? product.name }],
    [product],
  );
  const active = gallery[Math.min(imageIndex, gallery.length - 1)];
  const specs = Object.entries(product.specifications);
  const pct = variant.discountPercent;

  const addToCart = () => {
    add({
      variantId: variant.id,
      productId: product.id,
      slug: product.slug,
      name: product.name,
      variantLabel: variant.label,
      price: variant.price,
      image: gallery[0].url,
    });
    show(`${product.name} (${variant.label}) কার্টে যোগ হয়েছে`);
  };

  return (
    <>
      <nav className="breadcrumb" aria-label="পথ">
        <Link to="/">হোম</Link>
        <span aria-hidden="true">›</span>
        <Link to="/#products">সকল পণ্য</Link>
        <span aria-hidden="true">›</span>
        <Link to={`/${buildSearch({ category: product.category.slug })}#products`}>{product.category.name}</Link>
        <span aria-hidden="true">›</span>
        <span aria-current="page">{product.name}</span>
      </nav>

      <div className="pdp-grid">
        <div className="pdp-gallery">
          <div className="pdp-photo">
            <SafeImage src={active.url} fallback={PLACEHOLDER_IMAGE} alt={active.alt} />
            {pct > 0 && <div className="sale-ribbon">SPECIAL PRICE</div>}
          </div>
          {gallery.length > 1 && (
            <div className="pdp-thumbs">
              {gallery.map((g, i) => (
                <button key={g.url} type="button" aria-label={`ছবি ${i + 1}`} aria-current={i === imageIndex} onClick={() => setImageIndex(i)}>
                  <SafeImage src={g.url} fallback={PLACEHOLDER_IMAGE} alt="" loading="lazy" />
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="pdp-info">
          <div className="eyebrow">{product.category.name}</div>
          <h1>{product.name}</h1>
          {product.nameEn && product.nameEn !== product.name && <div className="pdp-sub">{product.nameEn}</div>}
          {product.shortDescription && <p className="pdp-short">{product.shortDescription}</p>}

          <div className="pdp-price price-line">
            <span className="price">{formatTaka(variant.price)}</span>
            {pct > 0 && variant.compareAtPrice !== null && (
              <>
                <span className="old">
                  <span className="sr-only">আগের দাম </span>
                  {formatTaka(variant.compareAtPrice)}
                </span>
                <span className="discount-pill">{formatCount(pct)}% OFF</span>
              </>
            )}
          </div>

          {product.variants.length > 1 && (
            <fieldset className="variants">
              <legend>সাইজ / ওজন বেছে নিন</legend>
              <div className="variant-list">
                {product.variants.map((v) => (
                  <button key={v.id} type="button" className="variant" aria-pressed={v.id === variant.id} onClick={() => setVariantId(v.id)}>
                    {v.label}
                  </button>
                ))}
              </div>
            </fieldset>
          )}
          <p className="pdp-meta">
            নিট ওজন: {formatCount(variant.netWeightG)} গ্রাম · SKU: {variant.sku}
          </p>

          <div className="pdp-actions">
            <button type="button" className="add" onClick={addToCart}>
              <CartIcon />
              <span>কার্টে যোগ করুন</span>
            </button>
          </div>
          <Link className="text-link pdp-back" to="/#products">
            ← সব পণ্যে ফিরে যান
          </Link>

          <div className="pdp-sections">
            <TextSection title="পণ্যের বিবরণ" text={product.description} />
            <TextSection title="উপাদান" text={product.ingredients} />
            <TextSection title="ব্যবহারবিধি" text={product.usageInstructions} />
            {specs.length > 0 && (
              <section className="pdp-section">
                <h2>বৈশিষ্ট্য</h2>
                <dl className="spec-list">
                  {specs.map(([key, value]) => (
                    <div className="spec-row" key={key}>
                      <dt>{key}</dt>
                      <dd>{specValue(value)}</dd>
                    </div>
                  ))}
                </dl>
              </section>
            )}
          </div>
        </div>
      </div>
    </>
  );
}

function PdpSkeleton({ slow }: { slow: boolean }) {
  return (
    <div aria-busy="true">
      {slow && <p className="waking">সার্ভার জেগে উঠছে, একটু অপেক্ষা করুন…</p>}
      <div className="pdp-grid">
        <div className="pdp-photo skeleton" />
        <div className="pdp-info">
          <div className="skeleton skeleton-line short" />
          <div className="skeleton skeleton-title" />
          <div className="skeleton skeleton-line" />
          <div className="skeleton skeleton-line short" />
          <div className="skeleton skeleton-button" />
        </div>
      </div>
    </div>
  );
}

export function ProductPage({ slug }: { slug: string }) {
  const { data, error, slow, reload } = useProduct(slug);
  usePageMeta(data ? (data.seoTitle ?? `${data.name} — ASALA`) : null, data ? (data.seoDescription ?? data.shortDescription) : null);

  if (error && isNotFound(error)) {
    return <NotFound title="পণ্যটি পাওয়া যায়নি" message="এই পণ্যটি এখন বিক্রি হচ্ছে না বা লিংকটি ভুল।" />;
  }
  return (
    <section className="pdp" id="product-detail">
      {error ? (
        <StatePanel tone="error" {...describeError(error)} actionLabel="আবার চেষ্টা করুন" onAction={reload}>
          <p>
            <Link className="text-link" to="/#products">
              ← সব পণ্যে ফিরে যান
            </Link>
          </p>
        </StatePanel>
      ) : data === undefined ? (
        <PdpSkeleton slow={slow} />
      ) : (
        <ProductView key={data.slug} product={data} />
      )}
    </section>
  );
}
