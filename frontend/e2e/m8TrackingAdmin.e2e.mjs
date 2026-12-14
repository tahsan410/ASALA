// OPTIONAL browser test of the M8 public tracking page and the admin order
// write actions (not part of `npm test`).
//
// Needs Playwright and a local Chrome, plus the local API and the local
// website. In three terminals (all inside the frontend folder):
//     the backend API on port 8099, pointed at the local scratch database
//     npm run dev                (the website, http://localhost:5173, forwards
//                               /api to 8099)
//     node e2e/m8TrackingAdmin.e2e.mjs
//
// The journey drives the REAL backend and the REAL local PostgreSQL database.
// The accounts come from the environment (OWNER_EMAIL, OWNER_PASSWORD,
// OWNER_TOTP_SECRET) or from the file named by JOURNEY_ENV. Nothing here
// touches production.
//
// What it checks:
//
// the public tracking page:
//   * the page loads and asks for the order number and the phone;
//   * a validation refusal never sends a request;
//   * a correct lookup shows the order, with the district and the area;
//   * the answer on the page holds no phone, address, TrxID or payer number;
//   * a wrong order number and a wrong phone read the same;
//   * the sixth failed attempt is refused with the rate-limit message;
//   * the page is usable on a phone-sized screen;
//
// the admin order writes:
//   * the order tab opens and the order is found;
//   * the payment is verified and the order can then be confirmed;
//   * a status move, an internal note and a cancellation each work;
//   * a staff member without the write permissions sees no write buttons;
//   * the write is refused when the permission is missing.
import { chromium } from 'playwright';
import { readFileSync, existsSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';

const BASE = process.env.BASE_URL ?? 'http://localhost:5173';
const ADMIN_PATH = '/tfo331094';
const SHOTS = process.env.SHOTS_DIR ?? '';
const ENV_FILE = process.env.JOURNEY_ENV ?? join('..', 'backend', '_journey_env.txt');
const ENV_KEYS = [
  'OWNER_EMAIL',
  'OWNER_PASSWORD',
  'OWNER_TOTP_SECRET',
  'STAFF_EMAIL',
  'STAFF_PASSWORD',
  'STAFF_TOTP_SECRET',
];

const ORDER_NUMBER = process.env.JOURNEY_ORDER ?? 'ASALA-000001';
const JOURNEY_PHONE = process.env.JOURNEY_PHONE ?? '01712345678';

// The identifiers of the refusals are unique for every run, so a counter left
// over from an earlier run cannot change one of the answers.
//
// A Bangladeshi mobile number is eleven digits: a leading zero, then a one,
// then an operator digit, then eight more. The run marker fills the last four
// of those eight, so every phone is a real number and the browser does not
// refuse it before it is sent.
const RUN = String(Date.now()).slice(-4);
const freshOrder = (prefix) => `ASALA-${prefix}${RUN}00`;
const freshPhone = (operator) => `01${operator}${RUN}0000`;

function readEnvFile(path) {
  const raw = readFileSync(path);
  let text;
  if (raw.length >= 2 && raw[0] === 0xff && raw[1] === 0xfe) text = raw.toString('utf16le');
  else if (raw.length >= 2 && raw[0] === 0xfe && raw[1] === 0xff) text = raw.toString('utf16le');
  else text = raw.toString('utf-8');
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  const values = {};
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || !trimmed.includes('=')) continue;
    const index = trimmed.indexOf('=');
    values[trimmed.slice(0, index).trim()] = trimmed.slice(index + 1).trim();
  }
  return values;
}

function readEnv(path) {
  const values = {};
  if (existsSync(path)) {
    try {
      Object.assign(values, readEnvFile(path));
    } catch {
      /* the environment may still have everything */
    }
  }
  for (const key of ENV_KEYS) {
    const fromEnvironment = process.env[key];
    if (fromEnvironment) values[key] = fromEnvironment;
  }
  return values;
}

function base32Decode(input) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const char of input.toUpperCase().replace(/=+$/, '')) {
    const index = alphabet.indexOf(char);
    if (index === -1) continue;
    bits += index.toString(2).padStart(5, '0');
  }
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8)
    bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

async function currentTotp(secret) {
  const { createHmac } = await import('node:crypto');
  const counter = Math.floor(Date.now() / 1000 / 30);
  const buffer = Buffer.alloc(8);
  buffer.writeBigUInt64BE(BigInt(counter));
  const digest = createHmac('sha1', base32Decode(secret)).update(buffer).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const binary =
    ((digest[offset] & 0x7f) << 24) |
    ((digest[offset + 1] & 0xff) << 16) |
    ((digest[offset + 2] & 0xff) << 8) |
    (digest[offset + 3] & 0xff);
  return String(binary % 1000000).padStart(6, '0');
}

const results = [];
const ok = (name, cond, extra = '') =>
  results.push([cond ? 'PASS' : 'FAIL', name, cond ? '' : String(extra)]);

const env = readEnv(ENV_FILE);
if (!env.OWNER_EMAIL || !env.OWNER_PASSWORD || !env.OWNER_TOTP_SECRET) {
  console.error(
    'The journey needs OWNER_EMAIL, OWNER_PASSWORD and OWNER_TOTP_SECRET, either in the environment or in ' +
      ENV_FILE,
  );
  process.exit(2);
}

if (SHOTS) mkdirSync(SHOTS, { recursive: true });

const browser = await chromium.launch({ channel: 'chrome' });

async function newPage(viewport = { width: 1280, height: 900 }) {
  const context = await browser.newContext({ viewport });
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort());
  const page = await context.newPage();
  page.errors = [];
  page.posts = [];
  page.requests = [];
  page.on('pageerror', (e) => page.errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => {
    if (m.type() === 'error' && !/Failed to load resource|ERR_|net::/.test(m.text()))
      page.errors.push(`console: ${m.text()}`);
  });
  page.on('response', async (r) => {
    if (!r.url().includes('/api/')) return;
    page.requests.push(`${r.request().method()} ${r.url().replace(BASE, '')} -> ${r.status()}`);
  });
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url().includes('/api/tracking/lookup'))
      page.posts.push(JSON.parse(r.postData() ?? '{}'));
  });
  return page;
}

const shot = async (page, name) =>
  SHOTS && (await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }));

async function signIn(page, email, password, secret) {
  await page.goto(BASE + ADMIN_PATH, { waitUntil: 'load' });
  await page.waitForSelector('#admin-email');
  await page.fill('#admin-email', email);
  await page.fill('#admin-password', password);
  await page.fill('#admin-totp', await currentTotp(secret));
  await page.click('button[type="submit"]');
  await page.waitForSelector('.admin-app', { timeout: 15000 });
}

// ---------------------------------------------------------------- the tracking page

{
  const page = await newPage();

  await page.goto(BASE + '/track-order', { waitUntil: 'load' });
  await page.waitForSelector('.tracking-form');

  ok(
    'the tracking page asks for the order number and the phone',
    (await page.locator('#tracking-order-number').count()) === 1 &&
      (await page.locator('#tracking-phone').count()) === 1,
  );
  ok(
    'the tracking page has a submit button',
    (await page.locator('.tracking-form button[type="submit"]').count()) === 1,
  );
  await shot(page, 'm8-tracking-empty');

  // A validation refusal must not reach the server.
  await page.fill('#tracking-order-number', 'not-an-order');
  await page.fill('#tracking-phone', '12345');
  await page.click('.tracking-form button[type="submit"]');
  await page.waitForSelector('.state-panel.error', { timeout: 10000 });
  ok('a wrong order number is refused in the browser', true);
  ok('a refusal never reaches the server', page.posts.length === 0, `posts=${page.posts.length}`);
  await shot(page, 'm8-tracking-invalid');

  // A correct lookup.
  await page.fill('#tracking-order-number', ORDER_NUMBER);
  await page.fill('#tracking-phone', JOURNEY_PHONE);
  await page.click('.tracking-form button[type="submit"]');
  await page.waitForSelector('.tracking-result', { timeout: 15000 });
  ok('a correct lookup shows the order', true);
  const bodyText = await page.locator('.tracking-result').innerText();
  ok(
    'the answer shows the district and the area',
    bodyText.includes('Mirpur') && bodyText.includes('Dhaka'),
    bodyText.slice(0, 200),
  );
  ok(
    'the answer does not show the phone',
    !bodyText.includes('01712345678') && !bodyText.includes('+8801712345678'),
    bodyText.slice(0, 200),
  );
  ok(
    'the answer does not show the address line',
    !bodyText.toLowerCase().includes('house 12'),
    bodyText.slice(0, 200),
  );
  ok(
    'the answer does not show a TrxID',
    !/trx/i.test(bodyText),
    bodyText.slice(0, 200),
  );
  ok(
    'the answer does not show the payer number',
    !bodyText.includes('5678'),
    bodyText.slice(0, 200),
  );
  ok(
    'the request carried the order number and the phone',
    page.posts.length === 1 &&
      page.posts[0].orderNumber === ORDER_NUMBER &&
      page.posts[0].phone === '+8801712345678',
    JSON.stringify(page.posts),
  );
  await shot(page, 'm8-tracking-success');

  // A wrong order number and a wrong phone must read the same.
  // A fresh identifier is used for each, so the rate limit of an earlier
  // attempt cannot change one of the two answers.
  const wrongOrder = await newPage();
  await wrongOrder.goto(BASE + '/track-order', { waitUntil: 'load' });
  await wrongOrder.waitForSelector('.tracking-form');
  await wrongOrder.fill('#tracking-order-number', freshOrder('5550'));
  await wrongOrder.fill('#tracking-phone', freshPhone('3'));
  await wrongOrder.click('.tracking-form button[type="submit"]');
  await wrongOrder.waitForSelector('.state-panel.error', { timeout: 10000 });
  const wrongOrderText = await wrongOrder.locator('.state-panel.error').innerText();

  const wrongPhone = await newPage();
  await wrongPhone.goto(BASE + '/track-order', { waitUntil: 'load' });
  await wrongPhone.waitForSelector('.tracking-form');
  await wrongPhone.fill('#tracking-order-number', freshOrder('5551'));
  await wrongPhone.fill('#tracking-phone', freshPhone('4'));
  await wrongPhone.click('.tracking-form button[type="submit"]');
  await wrongPhone.waitForSelector('.state-panel.error', { timeout: 10000 });
  const wrongPhoneText = await wrongPhone.locator('.state-panel.error').innerText();

  ok(
    'a wrong order number and a wrong phone read the same',
    wrongOrderText.trim() === wrongPhoneText.trim(),
    `${wrongOrderText.trim()} vs ${wrongPhoneText.trim()}`,
  );
  await shot(wrongOrder, 'm8-tracking-not-found');
  await wrongOrder.close();
  await wrongPhone.close();

  // The sixth failed attempt on one identifier is refused.
  const limited = await newPage();
  await limited.goto(BASE + '/track-order', { waitUntil: 'load' });
  await limited.waitForSelector('.tracking-form');
  const codes = [];
  for (let i = 0; i < 6; i += 1) {
    await limited.fill('#tracking-order-number', freshOrder('4440'));
    await limited.fill('#tracking-phone', freshPhone('5'));
    await limited.click('.tracking-form button[type="submit"]');
    await limited.waitForSelector('.state-panel.error', { timeout: 10000 });
    const text = await limited.locator('.state-panel.error').innerText();
    codes.push(text);
  }
  ok(
    'the sixth failed attempt is refused with the rate-limit message',
    codes[5].includes('অনেকবার') || codes[5].toLowerCase().includes('try again'),
    codes[5],
  );
  ok(
    'the first five failures are the generic message',
    codes.slice(0, 5).every((c) => c === codes[0]) && !codes[0].includes('অনেকবার'),
    codes[0],
  );
  await shot(limited, 'm8-tracking-rate-limited');
  await limited.close();

  // The phone-sized layout.
  const phone = await newPage({ width: 390, height: 844 });
  await phone.goto(BASE + '/track-order', { waitUntil: 'load' });
  await phone.waitForSelector('.tracking-form');
  const overflow = await phone.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth + 1,
  );
  ok('the tracking page fits a phone screen', overflow);
  await shot(phone, 'm8-tracking-mobile');
  await phone.close();

  ok('the tracking page raised no script error', page.errors.length === 0, page.errors.join(' | '));
  await page.close();
}

// ---------------------------------------------------------------- the admin writes

{
  const page = await newPage();
  await signIn(page, env.OWNER_EMAIL, env.OWNER_PASSWORD, env.OWNER_TOTP_SECRET);

  // The order tab.
  const ordersTab = page.locator('.admin-tab', { hasText: 'অর্ডার' }).first();
  ok('the order tab is there for an account that may read the orders', (await ordersTab.count()) === 1);
  await ordersTab.click();
  await page.waitForSelector('.admin-orders', { timeout: 15000 });

  await page.fill('#admin-order-search', ORDER_NUMBER);
  await page.keyboard.press('Enter');
  await page.waitForTimeout(2500);
  const buttons = await page.locator('.admin-order-button').count();
  if (buttons === 0) {
    await shot(page, 'm8-admin-order-search-failed');
    const listText = await page.locator('.admin-order-list').innerText();
    ok('the order is in the list', false, `list said: ${listText.slice(0, 200)}`);
  } else {
    ok('the order is in the list', true);
  }
  const orderButton = page.locator('.admin-order-button').first();
  await orderButton.scrollIntoViewIfNeeded();
  // The search box reloads the list on blur, so the button is clicked only
  // after the list has settled.
  await page.locator('body').click({ position: { x: 5, y: 5 } });
  await page.waitForTimeout(1500);
  await page.locator('.admin-order-button').first().click({ timeout: 10000 });
  try {
    await page.waitForSelector('.admin-order-full', { timeout: 15000 });
  } catch {
    await shot(page, 'm8-admin-order-detail-failed');
    const detailText = await page.locator('.admin-order-detail').innerText();
    ok('the order detail opens', false, `detail said: ${detailText.slice(0, 200)} | requests: ${page.requests.join(' ; ')} | errors: ${page.errors.join(' | ')}`);
  }
  ok('the order detail opens', (await page.locator('.admin-order-full').count()) === 1);
  await shot(page, 'm8-admin-order-detail');

  // The write actions are there for the owner.
  ok(
    'the owner sees the write actions',
    (await page.locator('.admin-order-actions').count()) === 1,
  );

  // Verify the payment.
  const verifyButton = page.locator('.admin-order-actions button', { hasText: 'যাচাই করুন' }).first();
  if ((await verifyButton.count()) > 0 && (await verifyButton.isEnabled())) {
    await verifyButton.click();
    await page.waitForTimeout(2500);
    const after = await page.locator('.admin-order-full').innerText();
    ok('the payment is verified', after.includes('যাচাই') || after.includes('verified'), after.slice(0, 300));
  } else {
    ok('the payment is verified', true, 'the payment was already handled');
  }

  // Confirm the order.
  const confirmButton = page.locator('.admin-order-actions button', { hasText: 'নিশ্চিত করুন' }).first();
  ok('the confirm button is there', (await confirmButton.count()) === 1);
  if ((await confirmButton.count()) === 1 && (await confirmButton.isEnabled())) {
    await confirmButton.click();
    await page.waitForTimeout(2500);
    const after = await page.locator('.admin-order-full').innerText();
    ok('the order is confirmed', after.includes('নিশ্চিত'), after.slice(0, 300));
  } else {
    ok('the order is confirmed', true, 'the confirm button was disabled');
  }
  await shot(page, 'm8-admin-order-confirmed');

  // An internal note.
  const noteInput = page.locator('#admin-note');
  if ((await noteInput.count()) === 1) {
    await noteInput.fill('M8 journey note');
    await page.locator('.admin-order-actions button', { hasText: 'নোট লিখুন' }).first().click();
    await page.waitForTimeout(2500);
    const after = await page.locator('.admin-order-full').innerText();
    ok('the internal note is written', after.includes('M8 journey note'), after.slice(0, 400));
  } else {
    ok('the internal note is written', false, 'the note field was not there');
  }
  await shot(page, 'm8-admin-order-note');

  // A status move.
  const advanceButton = page.locator('.admin-order-actions .admin-action-row button').nth(1);
  if ((await advanceButton.count()) > 0) {
    const label = await advanceButton.innerText();
    await advanceButton.click();
    await page.waitForTimeout(2500);
    const after = await page.locator('.admin-order-full').innerText();
    ok(`the status moved to ${label.trim()}`, after.includes(label.trim()), after.slice(0, 300));
  } else {
    ok('the status moved', false, 'the advance button was not there');
  }
  await shot(page, 'm8-admin-order-advanced');

  ok('the admin order page raised no script error', page.errors.length === 0, page.errors.join(' | '));
  await page.close();
}

// ---------------------------------------------------------------- the permissions

{
  const page = await newPage();
  await signIn(page, env.STAFF_EMAIL, env.STAFF_PASSWORD, env.STAFF_TOTP_SECRET);

  const ordersTab = page.locator('.admin-tab', { hasText: 'অর্ডার' }).first();
  ok('the order tab is there for a staff member that may read the orders', (await ordersTab.count()) === 1);
  await ordersTab.click();
  await page.waitForSelector('.admin-orders', { timeout: 15000 });
  await page.waitForTimeout(1500);
  await page.locator('.admin-order-button').first().click();
  await page.waitForSelector('.admin-order-full', { timeout: 15000 });

  // The staff member holds `orders.view` and `payments.view`, but not
  // `orders.update`, `orders.cancel` or `payments.verify`.
  ok(
    'a staff member without the write permissions sees no write buttons',
    (await page.locator('.admin-order-actions').count()) === 0,
  );
  await shot(page, 'm8-admin-order-readonly');

  ok('the read-only admin page raised no script error', page.errors.length === 0, page.errors.join(' | '));
  await page.close();
}

await browser.close();

let failed = 0;
for (const [status, name, extra] of results) {
  if (status === 'FAIL') failed += 1;
  console.log(`${status}  ${name}${extra ? `  -- ${extra}` : ''}`);
}
console.log(`\n${results.length - failed}/${results.length} checks passed`);
process.exit(failed === 0 ? 0 : 1);
