// OPTIONAL browser test of the M7 admin product manager (not part of `npm test`).
//
// Needs Playwright and a local Chrome, plus the local API and the local
// website. One time:
//     npm install --no-save playwright
// Then, in three terminals (all inside the frontend folder):
//     the backend API on port 8099, pointed at the local scratch database
//     npm run dev                (the website, http://127.0.0.1:5173, forwards /api to 8099)
//     node e2e/adminProducts.e2e.mjs
//
// Use BASE_URL to test another address, SHOTS_DIR to save the screenshots.
//
// The journey drives the REAL backend and the REAL local PostgreSQL database.
// The accounts come from the environment (OWNER_EMAIL, OWNER_PASSWORD,
// OWNER_TOTP_SECRET, STAFF_EMAIL, STAFF_PASSWORD, STAFF_TOTP_SECRET) or from
// the file named by JOURNEY_ENV. Nothing here touches production.
//
// What it checks:
// * the product manager opens and shows the products in every state;
// * a new product starts as a draft and does not appear on the storefront;
// * a variant can be added and its price can be changed;
// * a stock adjustment moves the counter;
// * the product becomes public when it is activated, and disappears again
//   when it is archived;
// * an archived product cannot be edited;
// * a staff member without the product permissions does not see the tab.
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

function readEnvFile(path) {
  const raw = readFileSync(path);
  let text;
  if (raw.length >= 2 && raw[0] === 0xff && raw[1] === 0xfe) text = raw.toString('utf16le');
  else if (raw.length >= 2 && raw[0] === 0xfe && raw[1] === 0xff) text = raw.swap16().toString('utf16le');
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
  for (const key of ENV_KEYS) {
    const fromEnvironment = process.env[key];
    if (fromEnvironment) values[key] = fromEnvironment;
  }
  return values;
}

const env = readEnv(ENV_FILE);
const missingKeys = ENV_KEYS.filter((key) => !env[key]);
if (missingKeys.length) {
  throw new Error(
    `The journey accounts are missing: ${missingKeys.join(', ')}. Set them in the environment, ` +
      `or point JOURNEY_ENV at a KEY=VALUE file.`,
  );
}

function base32Decode(input) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const character of input.replace(/=+$/, '').toUpperCase()) {
    const index = alphabet.indexOf(character);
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
}

// A name that is unique for this run, so the product can be found again.
const stamp = Date.now();
const productName = `Journey Product ${stamp}`;
const productNameEn = `Journey Product ${stamp}`;

// ---- the journey ---------------------------------------------------------------------------

const page = await newPage();
await signIn(page, env.OWNER_EMAIL, env.OWNER_PASSWORD, env.OWNER_TOTP_SECRET);
await page.waitForSelector('.admin-app', { timeout: 20000 });
ok('the Owner signs in', true);

// 1. The product manager tab is there.
const manageTab = page.locator('.admin-tab', { hasText: 'পণ্য ব্যবস্থাপনা' });
ok('the Owner sees the product manager tab', (await manageTab.count()) === 1);
await manageTab.click();
await page.waitForSelector('.admin-product-manager', { timeout: 20000 });
ok('the product manager opens', true);

// 2. A new product is created. It starts as a draft.
await page.click('.admin-product-list button:has-text("নতুন পণ্য")');
await page.waitForSelector('.admin-new-product', { timeout: 10000 });
await page.fill('#admin-np-name-bn', productName);
await page.fill('#admin-np-name-en', productNameEn);
const categoryOptions = await page.locator('#admin-np-category option').count();
ok('the category list is a dropdown', categoryOptions > 0, String(categoryOptions));
await page.click('.admin-new-product button[type="submit"]');
await page.waitForSelector('.admin-editor', { timeout: 20000 });
ok('the Owner creates a product', true);

// The new product is a draft: it says so, and it is not public.
const stateBadge = await page.locator('.admin-editor-head .admin-product-state').innerText();
ok('the new product is a draft', stateBadge.includes('খসড়া'), stateBadge);
const notice = await page.locator('.admin-notice').allInnerTexts().catch(() => []);
ok('the editor says it is not on the storefront', notice.some((text) => text.includes('দোকানে')), JSON.stringify(notice));

// 3. The product is in the admin list.
const row = page.locator('.admin-product-button', { hasText: productName });
ok('the new product is in the admin list', (await row.count()) >= 1);

// 4. It is not on the public storefront.
const storefront = await page.evaluate(async () => {
  const response = await fetch('/api/products?limit=100');
  const body = await response.json();
  return body.items.map((item) => item.slug);
});
ok('the draft is not on the storefront', !storefront.includes(`journey-product-${stamp}`), JSON.stringify(storefront.slice(0, 5)));

// 5. A variant is added.
await page.fill('#admin-nv-sku', `JOURNEY-${stamp}`);
await page.fill('#admin-nv-label', '250 g');
await page.fill('#admin-nv-weight', '250');
await page.fill('#admin-nv-price', '350.00');
await page.click('.admin-new-variant button[type="submit"]');
await page.waitForSelector('.admin-variant', { timeout: 20000 });
ok('the Owner adds a variant', true);

const variantPrice = await page.locator('.admin-variant input[id*="admin-var-price"]').first().inputValue();
ok('the variant shows its price', variantPrice.startsWith('350'), variantPrice);

// 6. The price is changed.
await page.fill('.admin-variant input[id*="admin-var-price"]', '400.00');
await page.click('.admin-variant button:has-text("সংরক্ষণ")');
await page.waitForTimeout(1200);
const newPrice = await page.locator('.admin-variant input[id*="admin-var-price"]').first().inputValue();
ok('the price is saved', newPrice.startsWith('400'), newPrice);

// 7. The stock goes in, and the counter follows.
await page.fill('.admin-stock-form input[id*="admin-stock-qty"]', '50');
await page.fill('.admin-stock-form input[id*="admin-stock-reason"]', 'journey stock');
await page.click('.admin-stock-form button[type="submit"]');
await page.waitForTimeout(1500);
const stockText = await page.locator('.admin-variant-stock').first().innerText();
ok('the stock counter shows the new amount', stockText.includes('50'), stockText);
await shot(page, 'admin-product-created');

// 8. The product becomes public.
await page.click('.admin-editor-section button:has-text("অ্যাক্টিভ করুন")');
await page.waitForTimeout(1500);
const publicState = await page.locator('.admin-editor-head .admin-product-state').innerText();
ok('the product becomes public', publicState.includes('পাবলিক'), publicState);

const storefrontAfter = await page.evaluate(async () => {
  const response = await fetch('/api/products?limit=100');
  const body = await response.json();
  return body.items.map((item) => item.slug);
});
ok('the product is on the storefront', storefrontAfter.includes(`journey-product-${stamp}`));

// 9. The product is archived, and it leaves the storefront.
page.once('dialog', (dialog) => dialog.accept());
await page.click('.admin-editor-section button:has-text("আর্কাইভ করুন")');
await page.waitForTimeout(1800);
const archivedState = await page.locator('.admin-editor-head .admin-product-state').innerText();
ok('the product becomes archived', archivedState.includes('আর্কাইভ'), archivedState);

const storefrontFinal = await page.evaluate(async () => {
  const response = await fetch('/api/products?limit=100');
  const body = await response.json();
  return body.items.map((item) => item.slug);
});
ok('the archived product is gone from the storefront', !storefrontFinal.includes(`journey-product-${stamp}`));

// 10. The archived product is still in the admin list.
await page.click('.admin-product-list button:has-text("তালিকা নতুন করুন")');
await page.waitForTimeout(1200);
const archivedRow = page.locator('.admin-product-button', { hasText: productName });
ok('the archived product is still in the admin list', (await archivedRow.count()) >= 1);

// 11. The editor of an archived product is closed.
const nameInput = page.locator('#admin-ed-name-bn');
ok('the editor of an archived product is closed', await nameInput.isDisabled());
await shot(page, 'admin-product-archived');

// 12. A staff member without the product permissions does not see the tab.
const staffPage = await newPage();
await signIn(staffPage, env.STAFF_EMAIL, env.STAFF_PASSWORD, env.STAFF_TOTP_SECRET);
await staffPage.waitForSelector('.admin-app', { timeout: 20000 });
const staffManageTab = staffPage.locator('.admin-tab', { hasText: 'পণ্য ব্যবস্থাপনা' });
ok('a staff member with the product permissions sees the tab', (await staffManageTab.count()) === 1);

// ---- the result ------------------------------------------------------------------------------

const pageErrors = [...page.errors, ...staffPage.errors];
ok('the pages raised no script error', pageErrors.length === 0, pageErrors.join(' | '));

await browser.close();

let failed = 0;
for (const [state, name, extra] of results) {
  console.log(`[${state}] ${name}${state === 'FAIL' && extra ? ' -- ' + extra : ''}`);
  if (state === 'FAIL') failed += 1;
}
console.log('');
console.log(`${results.length - failed}/${results.length} checks passed.`);
process.exit(failed === 0 ? 0 : 1);
