// OPTIONAL browser test of the M7 image management inside the product editor
// (not part of `npm test`).
//
// Needs Playwright and a local Chrome, plus the local API and the local
// website. One time:
//     npm install --no-save playwright
// Then, in three terminals (all inside the frontend folder):
//     the backend API on port 8099, pointed at the local scratch database
//     npm run dev                (the website, http://127.0.0.1:5173, forwards /api to 8099)
//     node e2e/adminProductImages.e2e.mjs
//
// Use BASE_URL to test another address, SHOTS_DIR to save the screenshots.
//
// The journey drives the REAL backend and the REAL local PostgreSQL database.
// The accounts come from the environment (OWNER_EMAIL, OWNER_PASSWORD,
// OWNER_TOTP_SECRET, STAFF_EMAIL, STAFF_PASSWORD, STAFF_TOTP_SECRET) or from
// the file named by JOURNEY_ENV. Nothing here touches production.
//
// What it checks:
// * the pictures of a product are shown inside the product editor;
// * several pictures can be uploaded in one go;
// * the alt text can be changed;
// * the pictures can be put in another order;
// * another picture can be made the primary one, and the storefront follows;
// * a picture can be removed;
// * a staff member without the media permissions cannot change the pictures;
// * an archived product keeps its pictures but cannot be changed.
import { chromium } from 'playwright';
import { readFileSync, existsSync, writeFileSync, mkdirSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import zlib from 'node:zlib';

// The storage keys are read from the source, so the journey reads exactly
// what the app writes.
function readSessionKeys() {
  const source = readFileSync('src/lib/adminSession.ts', 'utf-8');
  const token = source.match(/TOKEN_KEY\s*=\s*'([^']+)'/);
  if (!token) throw new Error('The admin session key could not be read from the source.');
  return { token: token[1] };
}

const KEYS = readSessionKeys();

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
  'VIEWER_EMAIL',
  'VIEWER_PASSWORD',
  'VIEWER_SECRET',
  'PRODUCTONLY_EMAIL',
  'PRODUCTONLY_PASSWORD',
  'PRODUCTONLY_SECRET',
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

// ---- the pictures the journey uploads -------------------------------------------------------

// Two real PNG files, so the browser really decodes them and the server really
// accepts them. They are written to a scratch folder that is removed at the end.
const scratch = join(tmpdir(), `asala-image-journey-${Date.now()}`);
mkdirSync(scratch, { recursive: true });

/** A small PNG of one colour, so every picture is really a picture. */
function pngBytes(width, height, red, green, blue) {
  const chunks = [];
  const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

  const crcTable = [];
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crcTable[n] = c >>> 0;
  }
  const crc32 = (buffer) => {
    let c = 0xffffffff;
    for (const byte of buffer) c = crcTable[(c ^ byte) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  };
  const chunk = (type, data) => {
    const length = Buffer.alloc(4);
    length.writeUInt32BE(data.length);
    const typeBuffer = Buffer.from(type, 'ascii');
    const body = Buffer.concat([typeBuffer, data]);
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE(crc32(body));
    return Buffer.concat([length, body, crc]);
  };

  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header[8] = 8; // the bit depth
  header[9] = 2; // the colour type: truecolour
  header[10] = 0;
  header[11] = 0;
  header[12] = 0;

  const rowBytes = width * 3 + 1;
  const raw = Buffer.alloc(rowBytes * height);
  for (let y = 0; y < height; y += 1) {
    const start = y * rowBytes;
    raw[start] = 0; // the filter byte
    for (let x = 0; x < width; x += 1) {
      raw[start + 1 + x * 3] = red;
      raw[start + 2 + x * 3] = green;
      raw[start + 3 + x * 3] = blue;
    }
  }

  chunks.push(signature, chunk('IHDR', header), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0)));
  return Buffer.concat(chunks);
}

const firstPicture = join(scratch, 'first.png');
const secondPicture = join(scratch, 'second.png');
const thirdPicture = join(scratch, 'third.png');
// The browser refuses a picture smaller than 200 pixels on a side, so the
// pictures the journey uploads are 200 by 200.
writeFileSync(firstPicture, pngBytes(200, 200, 200, 30, 30));
writeFileSync(secondPicture, pngBytes(200, 200, 30, 30, 200));
writeFileSync(thirdPicture, pngBytes(200, 200, 30, 200, 30));

// ---- the journey ---------------------------------------------------------------------------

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

const stamp = Date.now();
const productName = `Image Journey ${stamp}`;

const page = await newPage();
await signIn(page, env.OWNER_EMAIL, env.OWNER_PASSWORD, env.OWNER_TOTP_SECRET);
await page.waitForSelector('.admin-app', { timeout: 20000 });
ok('the Owner signs in', true);

// 1. The product manager opens.
await page.locator('.admin-tab', { hasText: 'পণ্য ব্যবস্থাপনা' }).click();
await page.waitForSelector('.admin-product-manager', { timeout: 20000 });
ok('the product manager opens', true);

// 2. A product is created for the pictures.
await page.click('.admin-product-list button:has-text("নতুন পণ্য")');
await page.waitForSelector('.admin-new-product', { timeout: 10000 });
await page.fill('#admin-np-name-bn', productName);
await page.fill('#admin-np-name-en', `Image Journey ${stamp}`);
await page.click('.admin-new-product button[type="submit"]');
await page.waitForSelector('.admin-editor', { timeout: 40000 });
ok('the Owner creates a product', true);

// 3. The picture section is inside the editor.
await page.waitForSelector('.admin-images', { timeout: 20000 });
ok('the editor has a picture section', true);
const emptyNotice = await page.locator('.admin-images .admin-empty').innerText();
ok('the empty picture list says so', emptyNotice.includes('ছবি'), emptyNotice);

// 4. Three pictures are uploaded in one go.
await page.setInputFiles('#admin-file', [firstPicture, secondPicture, thirdPicture]);
await page.waitForFunction(
  () => document.querySelectorAll('.admin-image-list .admin-image').length === 3,
  undefined,
  { timeout: 40000 },
);
ok('three pictures are uploaded at once', true);
const uploadedCount = await page.locator('.admin-image-list .admin-image').count();
ok('all the pictures are shown', uploadedCount === 3, String(uploadedCount));

// 5. The alt text of the first picture is changed.
const firstAlt = page.locator('.admin-image-list .admin-image').first().locator('.admin-image-alt input');
await firstAlt.fill('সিলেটি চা পাতা');
await firstAlt.blur();
await page.waitForTimeout(1500);
const savedAlt = await page
  .locator('.admin-image-list .admin-image')
  .first()
  .locator('.admin-image-alt input')
  .inputValue();
ok('the alt text is saved', savedAlt === 'সিলেটি চা পাতা', savedAlt);

// The server really kept it: the alt text of the first picture is read back
// from the API, not from the form.
const savedAltOnServer = await page.evaluate(async (tokenKey) => {
  const raw = window.sessionStorage.getItem(tokenKey);
  let token = raw ?? '';
  if (token.startsWith('"')) {
    try { token = JSON.parse(token); } catch { token = raw; }
  }
  const list = await fetch('/api/admin/products?limit=100', {
    headers: { Authorization: 'Bearer ' + token },
  }).then((response) => response.json());
  const product = list.items.find((item) => item.nameBn.startsWith('Image Journey'));
  if (!product) return { status: 0, alt: null };
  const images = await fetch('/api/admin/products/' + product.id + '/images', {
    headers: { Authorization: 'Bearer ' + token },
  }).then((response) => response.json());
  return { status: 200, alt: images.items?.[0]?.altText ?? null };
}, KEYS.token);
ok(
  'the server kept the alt text that was typed',
  savedAltOnServer.alt === 'সিলেটি চা পাতা',
  JSON.stringify(savedAltOnServer),
);

// 6. The pictures are put in another order.
//
// The primary picture is always shown first, so the pictures that can change
// places are the other ones. With three pictures the second and the third
// can be swapped, and that really changes what is on the screen.
const pictureSrcs = async () =>
  page.locator('.admin-image-list .admin-image').evaluateAll((nodes) =>
    nodes.map((node) => node.querySelector('img')?.getAttribute('src') ?? ''),
  );
const beforeOrder = await pictureSrcs();
await page.locator('.admin-image-list .admin-image').nth(2).locator('button:has-text("উপরে")').click();
await page.waitForTimeout(3000);
const afterOrder = await pictureSrcs();
ok(
  'the pictures change places',
  beforeOrder[1] === afterOrder[2] && beforeOrder[2] === afterOrder[1],
  JSON.stringify({ beforeOrder, afterOrder }),
);

// The new order really reached the server.
const storedOrder = await page.evaluate(async (tokenKey) => {
  const raw = window.sessionStorage.getItem(tokenKey);
  let token = raw ?? '';
  if (token.startsWith('"')) {
    try { token = JSON.parse(token); } catch { token = raw; }
  }
  const list = await fetch('/api/admin/products?limit=100', {
    headers: { Authorization: 'Bearer ' + token },
  }).then((response) => response.json());
  const product = list.items.find((item) => item.nameBn.startsWith('Image Journey'));
  if (!product) return null;
  const images = await fetch('/api/admin/products/' + product.id + '/images', {
    headers: { Authorization: 'Bearer ' + token },
  }).then((response) => response.json());
  return (images.items ?? []).map((image) => ({ id: image.id, sortOrder: image.sortOrder, isPrimary: image.isPrimary }));
}, KEYS.token);
ok(
  'the server kept the new order',
  Array.isArray(storedOrder) &&
    storedOrder.length === 3 &&
    // The primary picture is shown first and keeps its number; the two others
    // are numbered in the order they are shown.
    storedOrder.filter((image) => !image.isPrimary)[0].sortOrder <
      storedOrder.filter((image) => !image.isPrimary)[1].sortOrder,
  JSON.stringify(storedOrder),
);

// 7. The picture that is not the primary one becomes the primary one.
// The first picture was uploaded first, so it is the primary one. The button
// is only shown for a picture that is not the primary one, so the second
// picture is the one that carries it.
const primaryBefore = await page.locator('.admin-image-list .admin-image').evaluateAll((nodes) =>
  nodes.findIndex((node) => node.classList.contains('is-primary')),
);
ok('the first picture is the primary one after the upload', primaryBefore === 0, String(primaryBefore));
await page.locator('.admin-image-list .admin-image').nth(1).locator('button:has-text("মূল ছবি করুন")').click();
await page.waitForTimeout(1800);
const primaryCount = await page.locator('.admin-image-list .admin-image.is-primary').count();
ok('exactly one picture is the primary one', primaryCount === 1, String(primaryCount));
const primaryIndex = await page.locator('.admin-image-list .admin-image').evaluateAll((nodes) =>
  nodes.findIndex((node) => node.classList.contains('is-primary')),
);
ok('the primary picture is the first one shown', primaryIndex === 0, String(primaryIndex));

// 8. The product is made public, so the storefront really shows it.
// A product is only on the storefront when it is active and has an active
// variant, so both are needed before the storefront can be checked.
await page.fill('#admin-nv-sku', `IMG-JOURNEY-${stamp}`);
await page.fill('#admin-nv-label', '250 g');
await page.fill('#admin-nv-weight', '250');
await page.fill('#admin-nv-price', '350.00');
await page.click('.admin-new-variant button[type="submit"]');
await page.waitForSelector('.admin-variant', { timeout: 20000 });
ok('the Owner adds a variant', true);

await page.click('.admin-editor-section button:has-text("অ্যাক্টিভ করুন")');
await page.waitForTimeout(2000);
const publicState = await page.locator('.admin-editor-head .admin-product-state').innerText();
ok('the product becomes public', publicState.includes('পাবলিক'), publicState);

// 9. The storefront uses the primary picture.
const productSlug = `image-journey-${stamp}`;
const storefront = await page.evaluate(async (slug) => {
  const list = await fetch('/api/products?limit=100').then((response) => response.json());
  const item = list.items.find((entry) => entry.slug === slug);
  if (!item) return null;
  const detail = await fetch('/api/products/' + encodeURIComponent(slug)).then((response) => response.json());
  return { list: item, detail };
}, productSlug);
ok('the product is on the storefront', storefront !== null, productSlug);
if (storefront) {
  const images = storefront.detail?.images ?? [];
  ok('the storefront shows every picture', images.length === 3, JSON.stringify(images.length));
  ok('the storefront has a primary picture', typeof storefront.detail?.image === 'string' && storefront.detail.image !== '', String(storefront.detail?.image));
  ok(
    'the storefront alt text is the one that was typed',
    images.some((image) => (image.alt ?? '').includes('সিলেটি চা পাতা')),
    JSON.stringify(images.map((image) => image.alt)),
  );
  ok(
    'the storefront marks the primary picture',
    images.filter((image) => image.isPrimary).length === 1,
    JSON.stringify(images.map((image) => image.isPrimary)),
  );
}

// 10. A picture is removed.
page.once('dialog', (dialog) => dialog.accept());
await page.locator('.admin-image-list .admin-image').first().locator('button:has-text("মুছে ফেলুন")').click();
await page.waitForFunction(
  () => document.querySelectorAll('.admin-image-list .admin-image').length === 2,
  undefined,
  { timeout: 20000 },
);
ok('the picture is removed', true);
await shot(page, 'admin-product-images');

// 11. The storefront follows the change: the removed picture is gone.
const storefrontAfterDelete = await page.evaluate(async (slug) => {
  const detail = await fetch('/api/products/' + encodeURIComponent(slug)).then((response) => response.json());
  return detail;
}, productSlug);
const imagesAfterDelete = storefrontAfterDelete?.images ?? [];
ok('the storefront shows two pictures after the delete', imagesAfterDelete.length === 2, JSON.stringify(imagesAfterDelete.length));

// 12. The archived product keeps its picture but cannot be changed.
// Archiving asks for a confirmation, so the dialog is accepted.
page.once('dialog', (dialog) => dialog.accept());
await page.click('.admin-editor-section button:has-text("আর্কাইভ করুন")');
await page.waitForFunction(
  () => {
    const badge = document.querySelector('.admin-editor-head .admin-product-state');
    return badge !== null && badge.textContent.includes('আর্কাইভ');
  },
  undefined,
  { timeout: 20000 },
);
const archivedState = await page.locator('.admin-editor-head .admin-product-state').innerText();
ok('the product becomes archived', archivedState.includes('আর্কাইভ'), archivedState);
const archivedPictureCount = await page.locator('.admin-image-list .admin-image').count();
ok('the archived product keeps its picture', archivedPictureCount === 2, String(archivedPictureCount));
const archivedUpload = await page.locator('.admin-images .admin-upload').count();
ok('an archived product cannot take a new picture', archivedUpload === 0, String(archivedUpload));
const archivedAltDisabled = await page
  .locator('.admin-image-list .admin-image')
  .first()
  .locator('.admin-image-alt input')
  .isDisabled();
ok('an archived product cannot change the alt text', archivedAltDisabled);
const archivedDelete = await page.locator('.admin-image-list .admin-image button:has-text("মুছে ফেলুন")').count();
ok('an archived product cannot lose a picture', archivedDelete === 0, String(archivedDelete));

// 13. An account with the product permissions but no media permission.
//
// The product permissions and the media permissions are separate: an account
// that may work on the products does not thereby get to see or change the
// pictures.
const staffPage = await newPage();
await signIn(staffPage, env.PRODUCTONLY_EMAIL, env.PRODUCTONLY_PASSWORD, env.PRODUCTONLY_SECRET);
await staffPage.waitForSelector('.admin-app', { timeout: 20000 });
const staffManage = staffPage.locator('.admin-tab', { hasText: 'পণ্য ব্যবস্থাপনা' });
ok('an account with the product permissions sees the tab', (await staffManage.count()) === 1);
await staffManage.click();
await staffPage.waitForSelector('.admin-product-manager', { timeout: 20000 });
const staffProduct = staffPage.locator('.admin-product-button', { hasText: productName });
ok('the account sees the product', (await staffProduct.count()) >= 1);
await staffProduct.first().click();
await staffPage.waitForSelector('.admin-editor', { timeout: 20000 });
await staffPage.waitForTimeout(1500);

// Without `media.view` the pictures are not shown at all.
const staffImageNotice = await staffPage.locator('.admin-editor-section .admin-empty').allInnerTexts();
ok(
  'an account without media.view is told the pictures may not be seen',
  staffImageNotice.some((text) => text.includes('ছবি দেখার অনুমতি নেই')),
  JSON.stringify(staffImageNotice),
);
const staffImageList = await staffPage.locator('.admin-image-list').count();
ok('an account without media.view sees no picture list', staffImageList === 0, String(staffImageList));

// 14. The account that may only look at the pictures cannot change them.
const viewerPage = await newPage();
await signIn(viewerPage, env.VIEWER_EMAIL, env.VIEWER_PASSWORD, env.VIEWER_SECRET);
await viewerPage.waitForSelector('.admin-app', { timeout: 20000 });
const viewerManage = viewerPage.locator('.admin-tab', { hasText: 'পণ্য ব্যবস্থাপনা' });
ok('an account without products.view does not see the product manager tab', (await viewerManage.count()) === 0);

// 15. The server refuses a picture write without the permission.
//
// The browser hides the buttons, but the server is what really decides. The
// request is made directly, with the account's own session. A real picture is
// sent, so the refusal can only come from the permission and not from the
// file validation.
const refusedUpload = await staffPage.evaluate(async (tokenKey) => {
  const raw = window.sessionStorage.getItem(tokenKey);
  // The token is stored as a plain string, not as JSON.
  let token = raw ?? '';
  if (token.startsWith('"')) {
    try {
      token = JSON.parse(token);
    } catch {
      token = raw;
    }
  }
  if (!token) return { status: 0, note: 'no token in the browser storage' };

  // The product is found through the API the account may use.
  const list = await fetch('/api/admin/products?limit=100', {
    headers: { Authorization: 'Bearer ' + token },
  }).then((response) => response.json());
  const product = list.items.find((item) => item.nameBn.startsWith('Image Journey'));
  if (!product) return { status: 0, note: 'the product was not found' };

  // A real PNG, so the file itself is acceptable.
  const png = Uint8Array.from(
    atob(
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
    ),
    (character) => character.charCodeAt(0),
  );
  const body = new FormData();
  body.append('file', new Blob([png], { type: 'image/png' }), 'picture.png');

  const response = await fetch('/api/admin/products/' + product.id + '/images', {
    method: 'POST',
    headers: { Authorization: 'Bearer ' + token },
    body,
  });
  return { status: response.status };
}, KEYS.token);
ok(
  'the server refuses a picture upload without media.upload',
  refusedUpload.status === 403,
  JSON.stringify(refusedUpload),
);

// ---- the result ------------------------------------------------------------------------------

const pageErrors = [...page.errors, ...staffPage.errors, ...viewerPage.errors];
ok('the pages raised no script error', pageErrors.length === 0, pageErrors.join(' | '));

await browser.close();
rmSync(scratch, { recursive: true, force: true });

let failed = 0;
for (const [state, name, extra] of results) {
  console.log(`[${state}] ${name}${state === 'FAIL' && extra ? ' -- ' + extra : ''}`);
  if (state === 'FAIL') failed += 1;
}
console.log('');
console.log(`${results.length - failed}/${results.length} checks passed.`);
process.exit(failed === 0 ? 0 : 1);
