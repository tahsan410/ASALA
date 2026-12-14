// OPTIONAL browser test of the M8 admin order manager (not part of `npm test`).
//
// Needs Playwright and a local Chrome, plus the local API and the local
// website. One time:
//     npm install --no-save playwright
// Then, in three terminals (all inside the frontend folder):
//     the backend API on port 8099, pointed at the local scratch database
//     npm run dev                (the website, http://127.0.0.1:5173, forwards
//                               /api to 8099)
//     node e2e/adminOrders.e2e.mjs
//
// Use BASE_URL to test another address, SHOTS_DIR to save the screenshots.
//
// The journey drives the REAL backend and the REAL local PostgreSQL database.
// The accounts come from the environment (OWNER_EMAIL, OWNER_PASSWORD,
// OWNER_TOTP_SECRET, STAFF_EMAIL, STAFF_PASSWORD, STAFF_TOTP_SECRET) or from
// the file named by JOURNEY_ENV. Nothing here touches production.
//
// Check 6 needs an account that may sign in but holds NO `orders.view`. That
// is a DIFFERENT account from the STAFF_* one, which holds `orders.view` and
// is used by the M8 tracking journey. So it comes from its own keys:
// VIEWLESS_STAFF_EMAIL, VIEWLESS_STAFF_PASSWORD and VIEWLESS_STAFF_TOTP_SECRET.
// When they are not set, check 6 is skipped and says so, rather than failing
// against an account that is supposed to see the tab.
//
// What it checks:
// * the order tab appears only for an account that holds `orders.view`;
// * the list shows the orders, with the money that was written when the order
//   was placed;
// * the search finds an order by its number;
// * the detail shows the customer, the items, the payments and the events;
// * a staff member without `orders.view` does not see the tab at all.
//
// The journey needs at least one order in the database. It does not create
// one: a real order has a real checkout behind it, and the checkout journey
// (`checkout.e2e.mjs`) is the place where that belongs.
import { chromium } from 'playwright';
import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';

const BASE = process.env.BASE_URL ?? 'http://127.0.0.1:5173';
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
// The account that may sign in but holds no `orders.view`. Optional: check 6
// is skipped when it is not there.
const VIEWLESS_ENV_KEYS = [
  'VIEWLESS_STAFF_EMAIL',
  'VIEWLESS_STAFF_PASSWORD',
  'VIEWLESS_STAFF_TOTP_SECRET',
];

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
      // A file that cannot be read is not fatal when the environment has it all.
    }
  }
  for (const key of [...ENV_KEYS, ...VIEWLESS_ENV_KEYS]) {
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
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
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
const ok = (name, cond, extra = '') => results.push([cond ? 'PASS' : 'FAIL', name, cond ? '' : String(extra)]);

const browser = await chromium.launch({ channel: 'chrome' });

async function newPage() {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort());
  const page = await context.newPage();
  page.errors = [];
  page.on('pageerror', (e) => page.errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => {
    if (m.type() === 'error' && !/Failed to load resource|ERR_|net::/.test(m.text())) {
      page.errors.push(`console: ${m.text()}`);
    }
  });
  return page;
}

const shot = async (page, name) =>
  SHOTS ? await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }) : null;

async function signIn(page, email, password, secret) {
  await page.goto(BASE + ADMIN_PATH, { waitUntil: 'load' });
  await page.waitForSelector('.admin-login');
  await page.fill('#admin-email', email);
  await page.fill('#admin-password', password);
  await page.fill('#admin-totp', await currentTotp(secret));
  await page.click('.admin-login button[type="submit"]');
  await page.waitForSelector('.admin-app', { timeout: 20000 });
}

const env = readEnv(ENV_FILE);
const missing = ENV_KEYS.filter((key) => !env[key]);
if (missing.length > 0) {
  console.error(`Missing ${missing.join(', ')}. Set them in the environment or in ${ENV_FILE}.`);
  await browser.close();
  process.exit(2);
}

try {
  const page = await newPage();
  await signIn(page, env.OWNER_EMAIL, env.OWNER_PASSWORD, env.OWNER_TOTP_SECRET);
  ok('the Owner signs in', true);

  // 1. The order tab is there for the Owner.
  const ordersTab = page.locator('.admin-tab', { hasText: 'অর্ডার' });
  ok('the Owner sees the order tab', (await ordersTab.count()) === 1, `count=${await ordersTab.count()}`);
  await ordersTab.click();
  await page.waitForSelector('.admin-orders', { timeout: 20000 });
  ok('the order manager opens', true);

  // 2. The list holds at least one order. The journey needs a real order, so
  //    a database without one is a setup problem, not a defect.
  await page.waitForSelector('.admin-order-button', { timeout: 20000 });
  const orderCount = await page.locator('.admin-order-button').count();
  ok('the order list shows the orders', orderCount > 0, `count=${orderCount}`);

  const firstNumber = (await page.locator('.admin-order-number').first().textContent())?.trim() ?? '';
  ok('the order number is shown', /^ASALA-\d{6,}$/.test(firstNumber), firstNumber);
  await shot(page, 'admin-order-list');

  // 3. The detail opens and shows the customer, the money and the events.
  await page.locator('.admin-order-button').first().click();
  await page.waitForSelector('.admin-order-full', { timeout: 20000 });
  const detailText = (await page.locator('.admin-order-detail').textContent()) ?? '';
  ok('the detail shows the order number', detailText.includes(firstNumber), firstNumber);
  ok('the detail shows the money', /৳\d/.test(detailText), detailText.slice(0, 120));
  ok('the detail shows the items', (await page.locator('.admin-order-items tbody tr').count()) > 0);
  ok('the detail shows the events', (await page.locator('.admin-order-events li').count()) > 0);
  await shot(page, 'admin-order-detail');

  // 4. The search finds the order by its number.
  await page.fill('#admin-order-search', firstNumber);
  await page.press('#admin-order-search', 'Enter');
  await page.waitForTimeout(800);
  const found = await page.locator('.admin-order-number').allTextContents();
  ok('the search finds the order by its number', found.map((t) => t.trim()).includes(firstNumber), found.join(','));

  // 5. A search that matches nothing gives an empty list, not an error.
  await page.fill('#admin-order-search', 'nothingmatchesthis');
  await page.press('#admin-order-search', 'Enter');
  await page.waitForTimeout(800);
  ok(
    'a search that matches nothing gives an empty list',
    (await page.locator('.admin-order-button').count()) === 0,
    `count=${await page.locator('.admin-order-button').count()}`,
  );

  // 6. A staff member without `orders.view` does not see the tab.
  //
  //    This needs its OWN account. The STAFF_* account holds `orders.view` on
  //    purpose (the M8 tracking journey needs it), so it must not be used
  //    here: checking that the tab is hidden on an account that is meant to
  //    see it would fail for the wrong reason.
  const viewlessMissing = VIEWLESS_ENV_KEYS.filter((key) => !env[key]);
  if (viewlessMissing.length > 0) {
    console.log(
      `SKIP  a staff member without the permission does not see the order tab  -- ${viewlessMissing.join(', ')} not set`,
    );
  } else {
    const staffPage = await newPage();
    await signIn(
      staffPage,
      env.VIEWLESS_STAFF_EMAIL,
      env.VIEWLESS_STAFF_PASSWORD,
      env.VIEWLESS_STAFF_TOTP_SECRET,
    );
    const staffOrdersTab = staffPage.locator('.admin-tab', { hasText: 'অর্ডার' });
    ok(
      'a staff member without the permission does not see the order tab',
      (await staffOrdersTab.count()) === 0,
      `count=${await staffOrdersTab.count()}`,
    );
    await shot(staffPage, 'admin-orders-no-permission');
    ok('the staff page had no errors', staffPage.errors.length === 0, staffPage.errors.join(' | '));
  }

  // 7. The page had no errors.
  ok('the page had no errors', page.errors.length === 0, page.errors.join(' | '));
} catch (error) {
  ok('the journey ran to the end', false, error?.stack ?? String(error));
} finally {
  await browser.close();
}

let failed = 0;
for (const [state, name, extra] of results) {
  if (state === 'FAIL') failed += 1;
  console.log(`${state}  ${name}${state === 'FAIL' && extra ? `  (${extra})` : ''}`);
}
console.log(`\n${results.length - failed}/${results.length} checks passed.`);
process.exit(failed === 0 ? 0 : 1);
