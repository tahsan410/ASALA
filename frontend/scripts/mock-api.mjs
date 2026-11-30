// Development-only stand-in for the ASALA catalogue API (no database needed).
//   npm run mock-api            -> http://127.0.0.1:8000
// It returns exactly the JSON shapes of backend/app/catalog/schemas.py for the three public endpoints:
//   GET /api/categories   GET /api/products   GET /api/products/{slug}
// Options (environment variables): PORT, HOST, MOCK_DELAY_MS (slow answers), MOCK_FAIL=1 (always 503),
// MOCK_CORS_ORIGINS (comma separated, default http://localhost:5173).
import http from 'node:http';
import { pathToFileURL } from 'node:url';

const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const SORTS = ['featured', 'price_asc', 'price_desc', 'newest'];

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;

export function sampleCatalog() {
  const categories = [
    ['tea', 'সিলেটি চা', 'Sylheti Tea'],
    ['honey', 'খাঁটি মধু', 'Pure Honey'],
    ['spices', 'প্রাকৃতিক মসলা', 'Natural Spices'],
    ['ghee', 'ঘি', 'Ghee'],
    ['honey-nuts', 'মধু ও বাদামের মিশ্রণ', 'Honey and Nuts'],
    ['tea-gift', 'চা গিফট সেট', 'Tea Gift Sets'],
  ].map(([slug, nameBn, nameEn], i) => ({ id: uuid(100 + i), slug, nameBn, nameEn, sortOrder: i }));

  // slug, category, Bangla name, English name, SKU, label, grams, price, previous price, featured
  const rows = [
    ['sylheti-premium-tea', 'tea', 'ASALA সিলেটি প্রিমিয়াম চা', 'ASALA Sylheti Premium Tea', 'SMP-TEA-250', '২৫০ গ্রাম', 250, 350, 420, true],
    ['signature-collection', 'honey', 'ASALA সিগনেচার কালেকশন', 'ASALA Signature Collection', 'SMP-SIG-500', '৫০০ গ্রাম', 500, 550, 650, false],
    ['premium-spice-blend', 'spices', 'ASALA প্রিমিয়াম স্পাইস ব্লেন্ড', 'ASALA Premium Spice Blend', 'SMP-SPC-200', '২০০ গ্রাম', 200, 280, 330, false],
    ['premium-cow-ghee', 'ghee', 'ASALA প্রিমিয়াম কাউ ঘি', 'ASALA Premium Cow Ghee', 'SMP-GHE-500', '৫০০ গ্রাম', 500, 650, 750, true],
    ['honey-glazed-nuts-mix', 'honey-nuts', 'ASALA হানি-গ্লেজড নাটস মিক্স', 'ASALA Honey-Glazed Nuts Mix', 'SMP-NUT-300', '৩০০ গ্রাম', 300, 450, 520, false],
    ['tea-gift-collection', 'tea-gift', 'ASALA টি গিফট কালেকশন', 'ASALA Tea Gift Collection', 'SMP-GFT-400', '৪০০ গ্রাম', 400, 500, 590, false],
  ];
  const products = rows.map(([slug, categorySlug, nameBn, nameEn, sku, label, grams, price, old, featured], i) => ({
    id: uuid(200 + i),
    slug,
    categorySlug,
    nameBn,
    nameEn,
    shortDescription: 'নমুনা পণ্য। চূড়ান্ত বিবরণ শীঘ্রই যুক্ত হবে।',
    description: null,
    ingredients: null,
    usageInstructions: null,
    specifications: {},
    seoTitle: null,
    seoDescription: null,
    isFeatured: featured,
    createdAt: Date.UTC(2026, 0, 1, 0, i),
    variants: [{ id: uuid(300 + i), sku, label, netWeightG: grams, price, compareAtPrice: old, sortOrder: 0 }],
    images: [],
  }));
  return { categories, products };
}

const discount = (price, compareAt) => {
  if (compareAt === null || compareAt <= 0 || compareAt <= price) return 0;
  return Math.floor(((compareAt - price) / compareAt) * 100 + 0.5); // half up, like the backend
};

const lowest = (p) => [...p.variants].sort((a, b) => a.price - b.price || a.sortOrder - b.sortOrder || a.label.localeCompare(b.label))[0];

function variantOut(v) {
  return {
    id: v.id,
    sku: v.sku,
    label: v.label,
    netWeightG: v.netWeightG,
    price: v.price,
    compareAtPrice: v.compareAtPrice,
    discountPercent: discount(v.price, v.compareAtPrice),
  };
}

export function createMockApi(catalog = sampleCatalog(), options = {}) {
  const { categories, products } = catalog;
  const delayMs = options.delayMs ?? Number(process.env.MOCK_DELAY_MS ?? 0);
  const alwaysFail = options.fail ?? process.env.MOCK_FAIL === '1';
  const corsOrigins = (options.corsOrigins ?? process.env.MOCK_CORS_ORIGINS ?? 'http://localhost:5173').split(',').map((s) => s.trim());

  const categoryOf = (p) => categories.find((c) => c.slug === p.categorySlug);
  const mainImage = (p) => p.images.find((i) => i.isPrimary) ?? p.images[0] ?? null;

  function listItem(p) {
    const c = categoryOf(p);
    const d = lowest(p);
    const img = mainImage(p);
    return {
      id: p.id,
      slug: p.slug,
      name: p.nameBn,
      nameEn: p.nameEn,
      shortDescription: p.shortDescription,
      category: { slug: c.slug, name: c.nameBn },
      price: d.price,
      compareAtPrice: d.compareAtPrice,
      discountPercent: discount(d.price, d.compareAtPrice),
      image: img ? img.url : null,
      imageAlt: img ? img.alt || p.nameBn : null,
      isFeatured: p.isFeatured,
      variants: [...p.variants].sort((a, b) => a.sortOrder - b.sortOrder || a.price - b.price).map(variantOut),
    };
  }

  function detail(p) {
    return {
      ...listItem(p),
      description: p.description,
      ingredients: p.ingredients,
      usageInstructions: p.usageInstructions,
      specifications: p.specifications,
      images: p.images.map((i) => ({ url: i.url, alt: i.alt || p.nameBn, isPrimary: i.isPrimary })),
      seoTitle: p.seoTitle,
      seoDescription: p.seoDescription,
    };
  }

  function categoryList() {
    const items = categories
      .map((c) => {
        const inCat = products.filter((p) => p.categorySlug === c.slug);
        const first = [...inCat].sort((a, b) => Number(b.isFeatured) - Number(a.isFeatured) || a.createdAt - b.createdAt).find((p) => mainImage(p));
        return {
          id: c.id,
          slug: c.slug,
          name: c.nameBn,
          nameEn: c.nameEn,
          sortOrder: c.sortOrder,
          productCount: inCat.length,
          image: first ? mainImage(first).url : null,
        };
      })
      .filter((c) => c.productCount > 0);
    return { items };
  }

  function productPage(params) {
    const errors = [];
    const category = params.get('category');
    const sort = params.get('sort') ?? 'featured';
    const limit = params.has('limit') ? Number(params.get('limit')) : 24;
    const offset = params.has('offset') ? Number(params.get('offset')) : 0;
    const q = params.get('q');
    if (category !== null && (category.length > 100 || !SLUG.test(category))) errors.push('category');
    if (!SORTS.includes(sort)) errors.push('sort');
    if (!Number.isInteger(limit) || limit < 1 || limit > 100) errors.push('limit');
    if (!Number.isInteger(offset) || offset < 0 || offset > 10000) errors.push('offset');
    if (q !== null && q.length > 200) errors.push('q');
    if (errors.length) return { status: 422, body: { detail: 'Invalid request.', errors: errors.map((field) => ({ field, message: 'Invalid value' })) } };

    const terms = (q ?? '').split(/\s+/).filter(Boolean).slice(0, 5).map((t) => t.toLowerCase());
    let rows = products.filter((p) => !category || p.categorySlug === category);
    rows = rows.filter((p) => {
      const c = categoryOf(p);
      const haystack = [p.nameBn, p.nameEn, p.shortDescription, p.slug, c.nameBn, c.nameEn].filter(Boolean).join('\n').toLowerCase();
      return terms.every((t) => haystack.includes(t));
    });
    const byName = (a, b) => a.nameBn.localeCompare(b.nameBn);
    if (sort === 'price_asc') rows.sort((a, b) => lowest(a).price - lowest(b).price || byName(a, b));
    else if (sort === 'price_desc') rows.sort((a, b) => lowest(b).price - lowest(a).price || byName(a, b));
    else if (sort === 'newest') rows.sort((a, b) => b.createdAt - a.createdAt || byName(a, b));
    else rows.sort((a, b) => Number(b.isFeatured) - Number(a.isFeatured) || a.createdAt - b.createdAt || byName(a, b));
    return { status: 200, body: { items: rows.slice(offset, offset + limit).map(listItem), total: rows.length, limit, offset } };
  }

  function route(method, url) {
    if (url.pathname === '/health') return { status: 200, body: { status: 'ok' }, cache: 'no-store' };
    const detailMatch = /^\/api\/products\/([^/]+)$/.exec(url.pathname);
    const known = url.pathname === '/api/categories' || url.pathname === '/api/products' || detailMatch;
    if (!known) return { status: 404, body: { detail: 'Not Found' }, cache: 'no-store' };
    if (method !== 'GET' && method !== 'HEAD') return { status: 405, body: { detail: 'Method Not Allowed' }, cache: 'no-store' };
    if (alwaysFail) return { status: 503, body: { detail: 'The service is temporarily unavailable. Please try again in a moment.' }, cache: 'no-store' };
    if (url.pathname === '/api/categories') return { status: 200, body: categoryList() };
    if (url.pathname === '/api/products') return productPage(url.searchParams);
    let slug;
    try {
      slug = decodeURIComponent(detailMatch[1]);
    } catch {
      return { status: 422, body: { detail: 'Invalid request.', errors: [{ field: 'slug', message: 'Invalid value' }] }, cache: 'no-store' };
    }
    if (slug.length > 100 || !SLUG.test(slug)) return { status: 422, body: { detail: 'Invalid request.', errors: [{ field: 'slug', message: 'Invalid value' }] }, cache: 'no-store' };
    const product = products.find((p) => p.slug === slug);
    if (!product) return { status: 404, body: { detail: 'Product not found' }, cache: 'no-store' };
    return { status: 200, body: detail(product) };
  }

  return http.createServer((req, res) => {
    const url = new URL(req.url ?? '/', 'http://localhost');
    const { status, body, cache } = route(req.method ?? 'GET', url);
    const headers = {
      'Content-Type': 'application/json',
      'Cache-Control': cache ?? (status === 200 ? 'public, max-age=30, stale-while-revalidate=120' : 'no-store'),
      Vary: 'Origin',
    };
    const origin = req.headers.origin;
    if (origin && corsOrigins.includes(origin)) headers['Access-Control-Allow-Origin'] = origin;
    setTimeout(() => {
      res.writeHead(status, headers);
      res.end(req.method === 'HEAD' ? undefined : JSON.stringify(body));
    }, delayMs);
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.PORT ?? 8000);
  const host = process.env.HOST ?? '127.0.0.1';
  createMockApi().listen(port, host, () => {
    console.log(`ASALA mock catalogue API: http://${host}:${port}  (development only, no database)`);
    console.log('Try: /api/categories  /api/products  /api/products/sylheti-premium-tea');
    if (process.env.MOCK_FAIL === '1') console.log('MOCK_FAIL=1: every catalogue request answers 503.');
    if (Number(process.env.MOCK_DELAY_MS ?? 0) > 0) console.log(`MOCK_DELAY_MS=${process.env.MOCK_DELAY_MS}: answers are delayed.`);
  });
}
