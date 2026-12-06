// Development-only stand-in for the ASALA catalogue API (no database needed).
//   npm run mock-api            -> http://127.0.0.1:8000
// It returns exactly the JSON shapes of backend/app/catalog/schemas.py for the three public endpoints:
//   GET /api/categories   GET /api/products   GET /api/products/{slug}
// Guest checkout is mocked too (GET /api/checkout/options, POST /api/checkout/orders) with the same rules as
// backend/app/checkout: server-side charges, advance = delivery charge, TrxID needed for an advance, stock check
// without reserving, idempotency keys, price check. Orders live in memory only and vanish when the mock stops.
// Options (environment variables): PORT, HOST, MOCK_DELAY_MS (slow answers), MOCK_FAIL=1 (always 503),
// MOCK_CORS_ORIGINS (comma separated, default http://localhost:5173), MOCK_STOCK (stock of every variant, default 50),
// MOCK_BKASH_NUMBER / MOCK_NAGAD_NUMBER (fake receiving numbers), MOCK_NO_NUMBERS=1 (no numbers configured).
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


// ------------------------------------------------------------------ guest checkout (mirrors backend/app/checkout)

const ZONES = [
  { code: 'bpatc', name: 'BPATC', charge: 0, minOrderAmount: null, freeDeliveryMinOrder: null },
  { code: 'dhaka_city', name: 'Dhaka City', charge: 60, minOrderAmount: null, freeDeliveryMinOrder: null },
  { code: 'outside_dhaka', name: 'Outside Dhaka', charge: 110, minOrderAmount: null, freeDeliveryMinOrder: null },
];
const REQUEST_FIELDS = ['idempotencyKey', 'items', 'customerName', 'phone', 'deliveryZone', 'district', 'area', 'addressLine', 'deliveryNotes', 'paymentMethod', 'advanceMethod', 'trxId', 'payerLast4', 'expectedTotal'];
const BENGALI = '০১২৩৪৫৬৭৮৯';

export function normalizeBdPhone(raw) {
  const text = String(raw).replace(/[০-৯]/g, (d) => String(BENGALI.indexOf(d))).replace(/[\s\-().]/g, '');
  const intl = /^(?:\+|00)?880(1[3-9][0-9]{8})$/.exec(text);
  if (intl) return `+880${intl[1]}`;
  const national = /^0(1[3-9][0-9]{8})$/.exec(text);
  return national ? `+880${national[1]}` : null;
}

const clean = (v) => String(v).replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim();
const maskPhone = (p) => p.slice(0, 6) + '•'.repeat(p.length - 9) + p.slice(-3);
const maskTrx = (t) => '•'.repeat(Math.max(t.length - 4, 0)) + t.slice(-4);
const cents = (n) => Math.round(n * 100);

function validateCheckout(body) {
  const errors = [];
  const add = (field, message) => errors.push({ field, message });
  if (typeof body !== 'object' || body === null || Array.isArray(body)) return { errors: [{ field: '', message: 'Input should be an object' }] };
  for (const key of Object.keys(body)) if (!REQUEST_FIELDS.includes(key)) add(key, 'Extra inputs are not permitted');
  const text = (key, min, max, required) => {
    const v = body[key];
    if (v === undefined || v === null) {
      if (required) add(key, 'Field required');
      return null;
    }
    if (typeof v !== 'string') return add(key, 'Input should be a valid string'), null;
    const c = clean(v);
    if (c.length > max || v.trim().length > max) return add(key, `String should have at most ${max} characters`), null;
    if (c.length < min) return (required || c.length > 0) && add(key, `must have at least ${min} characters`), null;
    return c || null;
  };
  const v = {};
  v.idempotencyKey = typeof body.idempotencyKey === 'string' && /^[A-Za-z0-9_-]{16,64}$/.test(body.idempotencyKey) ? body.idempotencyKey : (add('idempotencyKey', 'String should match pattern'), null);
  v.customerName = text('customerName', 2, 80, true);
  v.district = text('district', 2, 60, true);
  v.addressLine = text('addressLine', 10, 300, true);
  v.area = text('area', 0, 80, false);
  v.deliveryNotes = text('deliveryNotes', 0, 300, false);
  const phone = typeof body.phone === 'string' ? normalizeBdPhone(body.phone) : null;
  if (phone === null) add('phone', 'must be a valid Bangladeshi mobile number');
  v.phone = phone;
  v.deliveryZone = typeof body.deliveryZone === 'string' && /^[a-z0-9_]{1,40}$/.test(body.deliveryZone) ? body.deliveryZone : (add('deliveryZone', 'String should match pattern'), null);
  v.paymentMethod = ['cod', 'bkash', 'nagad'].includes(body.paymentMethod) ? body.paymentMethod : (add('paymentMethod', "Input should be 'cod', 'bkash' or 'nagad'"), null);
  if (body.advanceMethod !== undefined && body.advanceMethod !== null && !['bkash', 'nagad'].includes(body.advanceMethod)) add('advanceMethod', "Input should be 'bkash' or 'nagad'");
  v.advanceMethod = body.advanceMethod ?? null;
  if (body.trxId === undefined || body.trxId === null || String(body.trxId).trim() === '') v.trxId = null;
  else if (/^[A-Z0-9]{6,20}$/.test(String(body.trxId).trim().toUpperCase())) v.trxId = String(body.trxId).trim().toUpperCase();
  else (add('trxId', 'must be 6 to 20 letters or digits'), (v.trxId = null));
  if (body.payerLast4 !== undefined && body.payerLast4 !== null && !/^[0-9]{4}$/.test(String(body.payerLast4))) add('payerLast4', 'String should match pattern');
  v.payerLast4 = body.payerLast4 ?? null;
  if (body.expectedTotal !== undefined && body.expectedTotal !== null && !(typeof body.expectedTotal === 'number' && body.expectedTotal >= 0 && Math.abs(body.expectedTotal * 100 - Math.round(body.expectedTotal * 100)) < 1e-6)) add('expectedTotal', 'Input should be a valid decimal');
  v.expectedTotal = body.expectedTotal ?? null;
  if (!Array.isArray(body.items) || body.items.length < 1 || body.items.length > 30) add('items', 'List should have between 1 and 30 items');
  else {
    const seen = new Set();
    body.items.forEach((line, i) => {
      if (typeof line !== 'object' || line === null) return add(`items.${i}`, 'Input should be an object');
      for (const key of Object.keys(line)) if (!['variantId', 'quantity'].includes(key)) add(`items.${i}.${key}`, 'Extra inputs are not permitted');
      if (typeof line.variantId !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(line.variantId)) add(`items.${i}.variantId`, 'Input should be a valid UUID');
      if (!Number.isInteger(line.quantity) || line.quantity < 1 || line.quantity > 99) add(`items.${i}.quantity`, 'Input should be between 1 and 99');
      if (seen.has(line.variantId)) add('items', 'the same product variant appears twice');
      seen.add(line.variantId);
    });
  }
  v.items = body.items;
  return { errors, value: v };
}

function createCheckout({ products, delayMs, alwaysFail }) {
  const stock = new Map();
  const defaultStock = Number(process.env.MOCK_STOCK ?? 50);
  for (const p of products) for (const variant of p.variants) stock.set(variant.id, variant.stock ?? defaultStock);
  const noNumbers = process.env.MOCK_NO_NUMBERS === '1';
  const numbers = { bkash: noNumbers ? null : process.env.MOCK_BKASH_NUMBER ?? '01700000001', nagad: noNumbers ? null : process.env.MOCK_NAGAD_NUMBER ?? '01700000002' };
  const ordersByKey = new Map();
  const usedTrx = new Set();
  let counter = 0;

  const refuse = (status, code, detail, extra = {}) => ({ status, body: { detail, code, ...extra }, cache: 'no-store' });

  function options() {
    return { status: 200, body: { zones: ZONES, paymentNumbers: numbers }, cache: 'no-store' };
  }

  function placeOrder(body) {
    const { errors, value } = validateCheckout(body);
    if (errors.length) return { status: 422, body: { detail: 'Invalid request.', errors }, cache: 'no-store' };
    const fingerprint = JSON.stringify({ ...value, idempotencyKey: undefined, items: [...value.items].sort((a, b) => a.variantId.localeCompare(b.variantId)) });
    const existing = ordersByKey.get(value.idempotencyKey);
    if (existing) {
      if (existing.fingerprint !== fingerprint) return refuse(409, 'idempotency_conflict', 'This checkout attempt was already used with different details.');
      return { status: 200, body: { ...existing.confirmation, replayed: true }, cache: 'no-store' };
    }

    const lines = [];
    const missing = [];
    for (const item of value.items) {
      const product = products.find((p) => p.variants.some((x) => x.id === item.variantId));
      if (!product) missing.push(item.variantId);
      else lines.push({ product, variant: product.variants.find((x) => x.id === item.variantId), quantity: item.quantity });
    }
    if (missing.length) return refuse(409, 'variant_unavailable', 'Some items are no longer available.', { variantIds: missing });
    const subtotal = lines.reduce((sum, l) => sum + cents(l.variant.price) * l.quantity, 0);

    const zone = ZONES.find((z) => z.code === value.deliveryZone);
    if (!zone) return refuse(422, 'zone_unavailable', 'This delivery zone is not available.');
    if (zone.minOrderAmount !== null && subtotal < cents(zone.minOrderAmount)) return refuse(422, 'below_minimum_order', 'The order is below the minimum amount for this zone.', { minimumAmount: zone.minOrderAmount });
    const charge = zone.freeDeliveryMinOrder !== null && subtotal >= cents(zone.freeDeliveryMinOrder) ? 0 : cents(zone.charge);

    let advanceMethod = null;
    if (charge <= 0) {
      if (value.advanceMethod || value.trxId || value.payerLast4) return refuse(422, 'payment_not_required', 'No advance payment is needed for this order.');
    } else {
      if (value.paymentMethod === 'cod') {
        if (!value.advanceMethod) return refuse(422, 'payment_details_required', 'Choose bKash or Nagad for the advance payment.');
        advanceMethod = value.advanceMethod;
      } else {
        if (value.advanceMethod && value.advanceMethod !== value.paymentMethod) return refuse(422, 'payment_details_invalid', 'The advance payment method does not match the chosen payment method.');
        advanceMethod = value.paymentMethod;
      }
      if (!value.trxId) return refuse(422, 'payment_details_required', 'The TrxID of the advance payment is required.');
    }

    const total = subtotal + charge;
    if (value.expectedTotal !== null && cents(value.expectedTotal) !== total) {
      return refuse(409, 'price_changed', 'Prices or the delivery charge changed. Please review the order again.', {
        total: total / 100,
        subtotal: subtotal / 100,
        deliveryCharge: charge / 100,
        items: lines.map((l) => ({ variantId: l.variant.id, unitPrice: l.variant.price })),
      });
    }
    const short = lines.filter((l) => (stock.get(l.variant.id) ?? 0) < l.quantity);
    if (short.length) {
      return refuse(409, 'insufficient_stock', 'Not enough stock for some items.', {
        items: short.map((l) => ({ variantId: l.variant.id, name: l.product.nameBn, variantLabel: l.variant.label, requested: l.quantity, available: Math.max(stock.get(l.variant.id) ?? 0, 0) })),
      });
    }
    if (advanceMethod && usedTrx.has(`${advanceMethod}:${value.trxId}`)) return refuse(409, 'trxid_in_use', 'This TrxID has already been used for another order.');

    // Stock is only CHECKED above: like the real backend, checkout never reserves or deducts it.
    counter += 1;
    if (advanceMethod) usedTrx.add(`${advanceMethod}:${value.trxId}`);
    const confirmation = {
      orderNumber: `ASALA-${String(counter).padStart(6, '0')}`,
      status: 'pending',
      placedAt: new Date().toISOString(),
      replayed: false,
      customerName: value.customerName,
      phoneMasked: maskPhone(value.phone),
      delivery: { zoneName: zone.name, district: value.district, area: value.area },
      items: lines.map((l) => ({ name: l.product.nameBn, variantLabel: l.variant.label, quantity: l.quantity, unitPrice: l.variant.price, lineTotal: (cents(l.variant.price) * l.quantity) / 100 })),
      subtotal: subtotal / 100,
      deliveryCharge: charge / 100,
      total: total / 100,
      paymentMethod: value.paymentMethod,
      advanceRequired: charge / 100,
      balanceDueOnDelivery: subtotal / 100,
      advanceStatus: charge > 0 ? 'awaiting_verification' : 'not_required',
      payment: advanceMethod ? { method: advanceMethod, amount: charge / 100, status: 'awaiting_verification', trxIdMasked: maskTrx(value.trxId) } : null,
    };
    ordersByKey.set(value.idempotencyKey, { fingerprint, confirmation });
    return { status: 201, body: confirmation, cache: 'no-store' };
  }

  return { options, placeOrder };
}

export function createMockApi(catalog = sampleCatalog(), options = {}) {
  const { categories, products } = catalog;
  const delayMs = options.delayMs ?? Number(process.env.MOCK_DELAY_MS ?? 0);
  const alwaysFail = options.fail ?? process.env.MOCK_FAIL === '1';
  const corsOrigins = (options.corsOrigins ?? process.env.MOCK_CORS_ORIGINS ?? 'http://localhost:5173').split(',').map((s) => s.trim());

  const checkout = createCheckout({ products, delayMs, alwaysFail });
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
    if (url.pathname === '/api/checkout/options') {
      if (method !== 'GET') return { status: 405, body: { detail: 'Method Not Allowed' }, cache: 'no-store' };
      return alwaysFail ? { status: 503, body: { detail: 'The service is temporarily unavailable. Please try again in a moment.' }, cache: 'no-store' } : checkout.options();
    }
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

  const MAX_BODY = 32 * 1024;

  function send(req, res, { status, body, cache }) {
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
  }

  return http.createServer((req, res) => {
    const url = new URL(req.url ?? '/', 'http://localhost');

    if (req.method === 'OPTIONS' && url.pathname.startsWith('/api/checkout')) {
      const origin = req.headers.origin;
      if (!origin || !corsOrigins.includes(origin)) {
        res.writeHead(400);
        res.end('Disallowed CORS origin');
        return;
      }
      res.writeHead(200, {
        'Access-Control-Allow-Origin': origin,
        'Access-Control-Allow-Methods': 'GET, POST',
        'Access-Control-Allow-Headers': 'Content-Type',
        Vary: 'Origin',
      });
      res.end();
      return;
    }

    if (req.method === 'POST' && url.pathname === '/api/checkout/orders') {
      if (alwaysFail) return send(req, res, { status: 503, body: { detail: 'The service is temporarily unavailable. Please try again in a moment.' }, cache: 'no-store' });
      const declared = Number(req.headers['content-length'] ?? 0);
      if (declared > MAX_BODY) return send(req, res, { status: 413, body: { detail: 'Request body too large.' }, cache: 'no-store' });
      let size = 0;
      const chunks = [];
      let tooLarge = false;
      req.on('data', (chunk) => {
        size += chunk.length;
        if (size > MAX_BODY) tooLarge = true;
        else chunks.push(chunk);
      });
      req.on('end', () => {
        if (tooLarge) return send(req, res, { status: 413, body: { detail: 'Request body too large.' }, cache: 'no-store' });
        let parsed;
        try {
          parsed = JSON.parse(Buffer.concat(chunks).toString('utf8'));
        } catch {
          return send(req, res, { status: 422, body: { detail: 'Invalid request.', errors: [{ field: '', message: 'JSON decode error' }] }, cache: 'no-store' });
        }
        send(req, res, checkout.placeOrder(parsed));
      });
      return;
    }

    send(req, res, route(req.method ?? 'GET', url));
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
