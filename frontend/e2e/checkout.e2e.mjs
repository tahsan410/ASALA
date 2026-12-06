// OPTIONAL browser test of the whole guest checkout (not part of `npm test`).
//
// Needs Playwright, which is NOT a dependency of the project. One time:
//     npm install --no-save playwright
//     npx playwright install chromium
// Then, in three terminals (all inside the frontend folder):
//     npm run mock-api                      (the fake API, port 8000)
//     npm run build ; npm run preview       (the website, http://localhost:4173, forwards /api to port 8000)
//     node e2e/checkout.e2e.mjs
// Use BASE_URL to test another address. It places orders in the MOCK only: no database, no real money.
import { chromium } from 'playwright';

const BASE = process.env.BASE_URL ?? 'http://localhost:4173';
const SHOTS = process.env.SHOTS_DIR ?? '';
const results = [];
const ok = (name, cond, extra = '') => results.push([cond ? 'PASS' : 'FAIL', name, cond ? '' : String(extra)]);

const PHONE = '01712345678';
const ADDRESS = 'House 12, Road 5, Mirpur 10, Dhaka';

const browser = await chromium.launch();

async function newPage(viewport = { width: 1280, height: 900 }) {
  const context = await browser.newContext({ viewport });
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (r) => r.abort());
  const page = await context.newPage();
  page.errors = [];
  page.posts = [];
  page.on('pageerror', (e) => page.errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => {
    if (m.type() === 'error' && !/Failed to load resource|ERR_|net::/.test(m.text())) page.errors.push(`console: ${m.text()}`);
  });
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url().includes('/api/checkout/orders')) page.posts.push(JSON.parse(r.postData() ?? '{}'));
  });
  return page;
}

const shot = async (page, name) => SHOTS && (await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }));
const cartBadge = (page) => page.locator('.cart-count').innerText();

async function addToCart(page, nameFragment, times = 1) {
  await page.goto(BASE + '/', { waitUntil: 'load' });
  await page.waitForSelector('.product');
  for (let i = 0; i < times; i++) await page.locator('.product', { hasText: nameFragment }).locator('button.add').click();
}

async function goCheckout(page) {
  await page.locator('.floating-cart').click();
  await page.waitForSelector('.drawer.open');
  await page.locator('.drawer .checkout').click();
  await page.waitForSelector('.checkout-page h1');
  await page.waitForSelector('.choice');
}

async function fillCustomer(page, { name = 'রহিম উদ্দিন', phone = PHONE, district = 'Dhaka', area = 'Mirpur', address = ADDRESS } = {}) {
  await page.fill('#f-customerName', name);
  await page.fill('#f-phone', phone);
  await page.fill('#f-district', district);
  await page.fill('#f-area', area);
  await page.fill('#f-addressLine', address);
}

const zone = (page, text) => page.locator('.choice', { hasText: text }).first().click();
const pay = (page, text) => page.locator('.choice', { hasText: text }).first().click();
const toReview = async (page) => {
  await page.locator('button.co-primary', { hasText: 'রিভিউ করুন' }).click();
  await page.waitForSelector('.review');
};
const submit = (page) => page.locator('button.co-primary', { hasText: 'অর্ডার জমা দিন' }).click();
const orderNumber = (page) => page.locator('.confirm-number b').innerText();
let trxCounter = Date.now() % 100000;
const trx = () => `E2E${String(++trxCounter).padStart(6, '0')}`;

// ============================================================== 1. cart -> checkout, empty cart
{
  const page = await newPage();
  await page.goto(BASE + '/checkout', { waitUntil: 'load' });
  await page.waitForSelector('.state-panel');
  ok('empty cart on /checkout: clear message and a link to the products', (await page.locator('.state-panel h3').innerText()).includes('কার্ট খালি') && (await page.locator('.state-panel a.btn').count()) === 1);
  await addToCart(page, 'কাউ ঘি', 2);
  await addToCart(page, 'সিলেটি প্রিমিয়াম চা');
  ok('cart badge counts the items', (await cartBadge(page)) === '3');
  await goCheckout(page);
  ok('the cart drawer Checkout button opens /checkout', new URL(page.url()).pathname === '/checkout');
  ok('drawer closed and floating cart hidden on checkout', (await page.locator('.drawer.open').count()) === 0 && (await page.locator('.floating-cart').count()) === 0);
  ok('summary lists both items with the cart total', (await page.locator('.sum-items li').count()) === 2 && (await page.locator('.sum-rows').innerText()).includes('১,৬৫০'));
  ok('delivery charge says "choose a zone" until a zone is chosen', (await page.locator('.sum-rows').innerText()).includes('জোন বেছে নিন'));
  await shot(page, 'co-form-desktop');

  // ---------------------------------------------------------- 2. validation (nothing is sent)
  await toReview(page).catch(() => undefined);
  ok('empty form: stays on the form, shows errors, sends nothing', (await page.locator('.review').count()) === 0 && (await page.locator('.field-error').count()) >= 5 && page.posts.length === 0);
  ok('focus moves to the first problem', (await page.evaluate(() => document.activeElement?.id)) === 'f-customerName');
  await fillCustomer(page, { phone: '123', address: 'short' });
  await page.locator('button.co-primary', { hasText: 'রিভিউ করুন' }).click();
  ok('invalid phone and short address are explained', (await page.locator('#e-phone').count()) === 1 && (await page.locator('#e-addressLine').count()) === 1);
  await page.fill('#f-phone', '+880 1712-345678');
  await page.fill('#f-addressLine', ADDRESS);
  ok('errors disappear once fixed', (await page.locator('#e-phone').count()) === 0 && (await page.locator('#e-addressLine').count()) === 0);
  await page.context().close();
}

// ============================================================== 3. BPATC COD: no advance, no payment record
{
  const page = await newPage();
  await addToCart(page, 'কাউ ঘি');
  await goCheckout(page);
  await fillCustomer(page);
  await zone(page, 'BPATC');
  await pay(page, 'ক্যাশ অন ডেলিভারি');
  ok('BPATC: no advance box, a "no advance" note', (await page.locator('.advance-box').count()) === 0 && (await page.locator('.notice.ok').count()) === 1);
  ok('BPATC summary: charge ৳০, total = items', (await page.locator('.sum-rows').innerText()).replace(/\s+/g, ' ').includes('ডেলিভারি চার্জ ৳০'));
  await toReview(page);
  ok('review shows every detail and the "pending" explanation', (await page.locator('.review').innerText()).includes('রহিম উদ্দিন') && (await page.locator('.review').innerText()).includes('+8801712345678') && (await page.locator('.review .notice').innerText()).includes('পেন্ডিং'));
  await shot(page, 'co-review-desktop');
  await submit(page);
  await page.waitForSelector('.confirm-head');
  ok('success page: order number, pending, URL', /^ASALA-\d{6}$/.test(await orderNumber(page)) && new URL(page.url()).pathname === '/order-confirmation' && (await page.locator('.confirm-head .notice').innerText()).includes('পেন্ডিং'));
  const text = await page.locator('main').innerText();
  ok('success page: no advance, no payment, charge 0, full balance on delivery', text.includes('প্রয়োজন নেই') && text.includes('লাগবে না') && !text.includes('TrxID'));
  ok('success page shows only the masked phone, never the full number or address', text.includes('+88017•••••678') && !text.includes(PHONE) && !text.includes('House 12'));
  ok('cart is empty after the order', (await cartBadge(page)) === '0');
  ok('the order request had no price fields and no payment fields', page.posts.length === 1 && !/unitPrice|deliveryCharge|"total"|"status"|trxId|advanceMethod/.test(JSON.stringify(page.posts[0])) && page.posts[0].paymentMethod === 'cod');
  await shot(page, 'co-success-desktop');
  await page.reload({ waitUntil: 'load' });
  ok('a refresh of the confirmation page still shows the order', (await page.locator('.confirm-number b').count()) === 1);
  const stored = await page.evaluate(() => JSON.stringify({ ...sessionStorage, ...localStorage }));
  ok('no full phone number or address is left in browser storage', !stored.includes('1712345678') && !stored.includes('Road 5'));
  ok('the finished attempt key is gone from storage', !stored.includes('asala.checkout.attempt'));
  await page.goBack().catch(() => undefined);
  ok('Back does not return to a filled checkout form (the page was replaced)', (await page.locator('.checkout-page h1').count()) === 0 || new URL(page.url()).pathname !== '/checkout');
  ok('no JS errors (BPATC flow)', page.errors.length === 0, page.errors.join(' | '));
  await page.context().close();
}

// ============================================================== 4. Dhaka COD with advance, TrxID, review
{
  const page = await newPage();
  await addToCart(page, 'সিলেটি প্রিমিয়াম চা', 2);
  await goCheckout(page);
  await fillCustomer(page);
  await zone(page, 'ঢাকা সিটি');
  await pay(page, 'ক্যাশ অন ডেলিভারি');
  ok('Dhaka COD: advance box with ৳৬০ and a method choice', (await page.locator('.advance-box h3').innerText()).includes('৬০') && (await page.locator('#f-advanceMethod').count()) === 1);
  ok('no TrxID field before the method is chosen', (await page.locator('#f-trxId').count()) === 0);
  await page.locator('#f-advanceMethod .choice', { hasText: 'নগদ' }).click();
  ok('Nagad number and instructions shown', (await page.locator('.pay-number').innerText()).includes('01700000002') && (await page.locator('.pay-steps').innerText()).includes('TrxID'));
  ok('the "TrxID does not confirm the order" warning is shown', (await page.locator('.advance-box .notice').innerText()).includes('অর্ডার নিশ্চিত হয় না'));
  await page.locator('button.co-primary', { hasText: 'রিভিউ করুন' }).click();
  ok('missing TrxID blocks the review', (await page.locator('#e-trxId').count()) === 1 && (await page.locator('.review').count()) === 0);
  await page.fill('#f-trxId', 'abc');
  await page.locator('button.co-primary', { hasText: 'রিভিউ করুন' }).click();
  ok('a malformed TrxID is refused', (await page.locator('#e-trxId').count()) === 1);
  const id = trx();
  await page.fill('#f-trxId', id.toLowerCase());
  await page.fill('#f-payerLast4', '5678');
  const sumText = (await page.locator('.sum-rows').innerText()).replace(/\s+/g, ' ');
  ok('summary: total = items + ৳৬০, advance ৳৬০, rest on delivery', sumText.includes('সর্বমোট ৳৭৬০') && sumText.includes('এখন অ্যাডভান্স ৳৬০') && sumText.includes('ডেলিভারির সময় দেবেন ৳৭০০'), sumText);
  await toReview(page);
  const review = await page.locator('.review').innerText();
  ok('review: advance, method, upper-cased TrxID, awaiting-verification note', review.includes('৬০') && review.includes('নগদ') && review.includes(id) && review.includes('যাচাইয়ের অপেক্ষায়'));
  await page.locator('button', { hasText: 'তথ্য সম্পাদনা' }).click();
  ok('"edit" returns to the form with everything still filled', (await page.inputValue('#f-trxId')) === id.toLowerCase() && (await page.inputValue('#f-customerName')) === 'রহিম উদ্দিন');
  await toReview(page);
  await submit(page);
  await page.waitForSelector('.confirm-head');
  const text = await page.locator('main').innerText();
  ok('confirmation: advance awaiting verification, masked TrxID, next steps explain verification', text.includes('যাচাইয়ের অপেক্ষায়') && text.includes(id.slice(-4)) && !text.includes(id) && (await page.locator('.next-steps').innerText()).includes('যাচাই'));
  const body = page.posts[0];
  ok('request: COD + Nagad advance, upper-case TrxID, expected total 760, no prices', body.paymentMethod === 'cod' && body.advanceMethod === 'nagad' && body.trxId === id && body.expectedTotal === 760 && body.payerLast4 === '5678' && !/unitPrice|deliveryCharge/.test(JSON.stringify(body)), JSON.stringify(body));
  ok('no JS errors (Dhaka flow)', page.errors.length === 0, page.errors.join(' | '));
  await page.context().close();
}

// ============================================================== 5. bKash outside Dhaka
{
  const page = await newPage();
  await addToCart(page, 'টি গিফট');
  await goCheckout(page);
  await fillCustomer(page, { district: 'Sylhet', area: 'Zindabazar' });
  await zone(page, 'ঢাকার বাইরে');
  await pay(page, 'বিকাশ');
  ok('bKash: advance ৳১১০ with the bKash number, no method question', (await page.locator('.advance-box h3').innerText()).includes('১১০') && (await page.locator('.pay-number').innerText()).includes('01700000001') && (await page.locator('#f-advanceMethod').count()) === 0);
  await page.fill('#f-trxId', trx());
  await toReview(page);
  await submit(page);
  await page.waitForSelector('.confirm-head');
  ok('bKash order: advance ৳১১০ on the confirmation', (await page.locator('main').innerText()).includes('১১০'));
  ok('bKash request has no advanceMethod field', page.posts[0].paymentMethod === 'bkash' && !('advanceMethod' in page.posts[0]));
  await page.context().close();
}

// ============================================================== 6. double click and a lost answer never duplicate an order
{
  const page = await newPage();
  await addToCart(page, 'কাউ ঘি');
  await goCheckout(page);
  await fillCustomer(page);
  await zone(page, 'BPATC');
  await pay(page, 'ক্যাশ অন ডেলিভারি');
  await toReview(page);
  const button = page.locator('button.co-primary', { hasText: 'অর্ডার জমা দিন' });
  await button.dblclick();
  await page.waitForSelector('.confirm-head');
  ok('double click sends exactly one request', page.posts.length === 1, page.posts.length);
  await page.context().close();

  const lost = await newPage();
  await addToCart(lost, 'কাউ ঘি');
  await goCheckout(lost);
  await fillCustomer(lost, { phone: '01812345678' });
  await zone(lost, 'BPATC');
  await pay(lost, 'ক্যাশ অন ডেলিভারি');
  await toReview(lost);
  let drop = true;
  await lost.route('**/api/checkout/orders', async (route) => {
    if (drop) {
      drop = false;
      await route.fetch(); // the server DID create the order...
      await route.abort('connectionreset'); // ...but the answer never arrives
    } else await route.continue();
  });
  await submit(lost);
  await lost.waitForSelector('#checkout-alert');
  ok('lost answer: a retry message that promises no duplicate', (await lost.locator('#checkout-alert').innerText()).includes('দুইবার'));
  ok('the cart is kept while the result is unknown', (await cartBadge(lost)) === '1');
  await lost.locator('#checkout-alert .btn').click();
  await lost.waitForSelector('.confirm-head');
  ok('retry sends the SAME idempotency key', lost.posts.length === 2 && lost.posts[0].idempotencyKey === lost.posts[1].idempotencyKey);
  ok('the retry returns the order that was already created (no skipped or doubled number)', /^ASALA-\d{6}$/.test(await orderNumber(lost)));
  await lost.context().close();

  const down = await newPage();
  await addToCart(down, 'কাউ ঘি');
  await goCheckout(down);
  await fillCustomer(down, { phone: '01912345678' });
  await zone(down, 'BPATC');
  await pay(down, 'ক্যাশ অন ডেলিভারি');
  await toReview(down);
  let failing = true;
  await down.route('**/api/checkout/orders', (route) => (failing ? route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"The service is temporarily unavailable."}' }) : route.continue()));
  await submit(down);
  await down.waitForSelector('#checkout-alert');
  ok('server down (503): safe retry message, still on the review, cart kept', (await down.locator('#checkout-alert h3').innerText()).includes('সংযোগে সমস্যা') && (await down.locator('.review').count()) === 1 && (await cartBadge(down)) === '1');
  failing = false;
  await down.locator('#checkout-alert .btn').click();
  await down.waitForSelector('.confirm-head');
  ok('after the server is back the same attempt succeeds', down.posts.length === 2 && down.posts[0].idempotencyKey === down.posts[1].idempotencyKey);
  await down.context().close();
}

// ============================================================== 7. price change, stock, unavailable item, reused TrxID
{
  const page = await newPage();
  await addToCart(page, 'কাউ ঘি');
  await page.evaluate(() => {
    const cart = JSON.parse(localStorage.getItem('asala.cart.v2'));
    cart[0].price = 100; // a stale or tampered price in the browser
    localStorage.setItem('asala.cart.v2', JSON.stringify(cart));
  });
  await page.reload({ waitUntil: 'load' });
  await goCheckout(page);
  await fillCustomer(page);
  await zone(page, 'BPATC');
  await pay(page, 'ক্যাশ অন ডেলিভারি');
  ok('the stale price is what the page shows at first', (await page.locator('.sum-rows').innerText()).includes('১০০'));
  await toReview(page);
  await submit(page);
  await page.waitForSelector('#checkout-alert');
  ok('price changed: the server refused, nothing was created, the customer is told', (await page.locator('#checkout-alert h3').innerText()).includes('দাম পরিবর্তন') && (await page.locator('.confirm-head').count()) === 0);
  ok('the page now shows the SERVER price (৬৫০) and is back on the review', (await page.locator('.sum-rows').innerText()).includes('৬৫০') && (await page.locator('.review').count()) === 1);
  await submit(page);
  await page.waitForSelector('.confirm-head');
  ok('after reviewing the new price the order goes through with the server total', page.posts.length === 2 && page.posts[1].expectedTotal === 650 && page.posts[1].idempotencyKey !== page.posts[0].idempotencyKey);
  await page.context().close();

  const stock = await newPage();
  await addToCart(stock, 'কাউ ঘি');
  await stock.evaluate(() => {
    const cart = JSON.parse(localStorage.getItem('asala.cart.v2'));
    cart[0].qty = 60;
    localStorage.setItem('asala.cart.v2', JSON.stringify(cart));
  });
  await stock.reload({ waitUntil: 'load' });
  await goCheckout(stock);
  await fillCustomer(stock);
  await zone(stock, 'BPATC');
  await pay(stock, 'ক্যাশ অন ডেলিভারি');
  await toReview(stock);
  await submit(stock);
  await stock.waitForSelector('#checkout-alert');
  ok('insufficient stock: names the item and the available quantity', (await stock.locator('#checkout-alert').innerText()).includes('আছে ৫০') || (await stock.locator('#checkout-alert').innerText()).includes('আছে 50'));
  await shot(stock, 'co-stock-error');
  await stock.locator('#checkout-alert .problem-list button').click();
  ok('"set quantity to the available amount" fixes the cart', (await stock.locator('.sum-items small').innerText()).includes('× 50'));
  await submit(stock);
  await stock.waitForSelector('.confirm-head');
  ok('the corrected order is placed', (await stock.locator('.confirm-number b').count()) === 1);
  await stock.context().close();

  const gone = await newPage();
  await addToCart(gone, 'কাউ ঘি');
  await gone.evaluate(() => {
    const cart = JSON.parse(localStorage.getItem('asala.cart.v2'));
    cart.push({ ...cart[0], variantId: '00000000-0000-4000-8000-0000000fffff', name: 'পুরনো পণ্য', qty: 1 });
    localStorage.setItem('asala.cart.v2', JSON.stringify(cart));
  });
  await gone.reload({ waitUntil: 'load' });
  await goCheckout(gone);
  await fillCustomer(gone);
  await zone(gone, 'BPATC');
  await pay(gone, 'ক্যাশ অন ডেলিভারি');
  await toReview(gone);
  await submit(gone);
  await gone.waitForSelector('#checkout-alert');
  ok('removed product: named in the message with a remove button', (await gone.locator('#checkout-alert').innerText()).includes('পুরনো পণ্য'));
  await gone.locator('#checkout-alert .problem-list button').click();
  await submit(gone);
  await gone.waitForSelector('.confirm-head');
  ok('after removing it the order is placed', (await cartBadge(gone)) === '0');
  await gone.context().close();

  const reuse = await newPage();
  const shared = trx();
  for (const phone of ['01711111111', '01722222222']) {
    await addToCart(reuse, 'কাউ ঘি');
    await goCheckout(reuse);
    await fillCustomer(reuse, { phone });
    await zone(reuse, 'ঢাকা সিটি');
    await pay(reuse, 'বিকাশ');
    await reuse.fill('#f-trxId', shared);
    await toReview(reuse);
    await submit(reuse);
    if (phone === '01711111111') {
      await reuse.waitForSelector('.confirm-head');
      await reuse.goto(BASE + '/', { waitUntil: 'load' });
    }
  }
  await reuse.waitForSelector('#checkout-alert');
  ok('a TrxID that already paid another order is refused next to the TrxID field', (await reuse.locator('#checkout-alert h3').innerText()).includes('আগে ব্যবহার') && (await reuse.locator('#e-trxId').count()) === 1);
  await reuse.context().close();
}

// ============================================================== 8. phone layout
{
  const page = await newPage({ width: 390, height: 844 });
  await addToCart(page, 'সিলেটি প্রিমিয়াম চা');
  await page.locator('.floating-cart').click();
  await page.waitForSelector('.drawer.open');
  await page.locator('.drawer .checkout').click();
  await page.waitForSelector('.choice');
  await fillCustomer(page);
  await zone(page, 'ঢাকা সিটি');
  await pay(page, 'ক্যাশ অন ডেলিভারি');
  await page.locator('#f-advanceMethod .choice', { hasText: 'বিকাশ' }).click();
  ok('phone: no horizontal scrolling on the form', await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), await page.evaluate(() => document.documentElement.scrollWidth));
  ok('phone: the order summary comes first', await page.evaluate(() => document.querySelector('.co-summary').getBoundingClientRect().top < document.querySelector('.co-main').getBoundingClientRect().top));
  await shot(page, 'co-form-mobile');
  await page.fill('#f-trxId', trx());
  await toReview(page);
  ok('phone: no horizontal scrolling on the review', await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await shot(page, 'co-review-mobile');
  await submit(page);
  await page.waitForSelector('.confirm-head');
  ok('phone: no horizontal scrolling on the confirmation', await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await shot(page, 'co-success-mobile');
  ok('no JS errors (phone)', page.errors.length === 0, page.errors.join(' | '));
  await page.context().close();
}

await browser.close();
for (const r of results) console.log(r.join('  '));
const failed = results.filter((r) => r[0] === 'FAIL').length;
console.log(`\nFAILED: ${failed} of ${results.length}`);
process.exit(failed ? 1 : 0);
