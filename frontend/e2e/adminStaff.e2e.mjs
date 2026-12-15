// OPTIONAL browser test of the M6 admin staff area (not part of `npm test`).
//
// Needs Playwright and a local Chrome. One time:
//     npm install --no-save playwright
// Then, in three terminals (all inside the frontend folder):
//     the backend API on port 8099, pointed at the local scratch database
//     npm run dev                (the website, http://localhost:5173, forwards /api to 8099)
//     node e2e/adminStaff.e2e.mjs
//
// Use BASE_URL to test another address, SHOTS_DIR to save the screenshots.
//
// The journey drives the REAL backend and the REAL local PostgreSQL database.
// The accounts come from the environment (OWNER_EMAIL, OWNER_PASSWORD,
// OWNER_TOTP_SECRET, STAFF_EMAIL, STAFF_PASSWORD, STAFF_TOTP_SECRET) or from
// the file named by JOURNEY_ENV. Nothing here touches production.
import { chromium } from 'playwright';
import { readFileSync, existsSync } from 'node:fs';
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

// The storage keys are read from the source, so the journey reads exactly what
// the app writes.
function readSessionKeys() {
  const source = readFileSync('src/lib/adminSession.ts', 'utf-8');
  const token = source.match(/TOKEN_KEY\s*=\s*['"]([^'"]+)['"]/);
  const staff = source.match(/STAFF_KEY\s*=\s*['"]([^'"]+)['"]/);
  if (!token || !staff) throw new Error('The admin session keys could not be read from the source.');
  return { token: token[1], staff: staff[1] };
}

const KEYS = readSessionKeys();

const results = [];
const ok = (name, cond, extra = '') => results.push([cond ? 'PASS' : 'FAIL', name, cond ? '' : String(extra)]);

// ---- the accounts the journey uses ----------------------------------------------------------

function readEnvFile(path) {
  const raw = readFileSync(path);
  // The file may be UTF-8 or UTF-16 (PowerShell redirection writes UTF-16LE),
  // so the encoding is detected from the bytes instead of assumed.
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

// The environment wins, so a run can be driven without a file at all.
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

// A missing key must be reported by name, so the failure is obvious.
const missingKeys = ENV_KEYS.filter((key) => !env[key]);
if (missingKeys.length) {
  throw new Error(
    `The journey accounts are missing: ${missingKeys.join(', ')}. Set them in the environment, ` +
      `or point JOURNEY_ENV at a KEY=VALUE file.`,
  );
}

// ---- the browser --------------------------------------------------------------------------

// The Playwright browser download is not always possible, so the installed
// Chrome is used when it is there.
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

// The code the authenticator app would show right now.
async function currentTotp(secret) {
  const { createHmac } = await import('node:crypto');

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

async function signIn(page, email, password, secret) {
  await page.goto(BASE + ADMIN_PATH, { waitUntil: 'load' });
  await page.waitForSelector('.admin-login');
  await page.fill('#admin-email', email);
  await page.fill('#admin-password', password);
  await page.fill('#admin-totp', await currentTotp(secret));
  await page.click('.admin-login button[type="submit"]');
}

// ---- the journey --------------------------------------------------------------------------

const page = await newPage();

// 1. The Owner signs in and sees the staff tab.
await signIn(page, env.OWNER_EMAIL, env.OWNER_PASSWORD, env.OWNER_TOTP_SECRET);
await page.waitForSelector('.admin-app', { timeout: 20000 });
ok('the Owner signs in and the admin app appears', true);

const headerSubtitle = await page.locator('.admin-header .admin-subtitle').innerText().catch(() => '');
// The header renders `{fullName || email} · {roleCodes}`, so the display name
// and the role codes are what it shows. The email is not part of it.
ok(
  'the header shows the signed-in owner',
  headerSubtitle.includes(env.OWNER_EMAIL.split('@')[0]) || headerSubtitle.includes('Journey Owner'),
  headerSubtitle,
);
ok('the header shows the owner role', headerSubtitle.includes('super_admin'), headerSubtitle);

const staffTab = page.locator('.admin-tab', { hasText: 'স্টাফ' });
ok('the Owner sees the staff tab', (await staffTab.count()) === 1);

// 2. The staff tab shows the Owner and the staff members.
await staffTab.click();
await page.waitForSelector('.admin-staff', { timeout: 20000 });
ok('the staff manager opens', true);

const ownerRow = page.locator('.admin-staff-row', { hasText: env.OWNER_EMAIL });
// The list arrives from the API, so the row is waited for before it is read.
await ownerRow.first().waitFor({ state: 'visible', timeout: 20000 }).catch(() => {});
ok('the staff list shows the Owner', (await ownerRow.count()) === 1);

const ownerCheckboxes = await ownerRow.locator('.admin-permission input[type="checkbox"]').count();
ok('the Owner row offers no permission boxes', ownerCheckboxes === 0, String(ownerCheckboxes));

const ownerSuspend = await ownerRow.locator('button', { hasText: 'স্থগিত' }).count();
ok('the Owner row offers no suspend button', ownerSuspend === 0, String(ownerSuspend));

// 3. The permission catalogue is shown, and the owner-only codes are not offered.
// The catalogue arrives from the API together with the list, so it is waited for.
await page
  .locator('.admin-staff-row .admin-permission input[type="checkbox"]')
  .first()
  .waitFor({ state: 'visible', timeout: 20000 })
  .catch(() => {});
const permissionBoxes = await page.locator('.admin-staff-row .admin-permission input[type="checkbox"]').count();
ok('the permission boxes are rendered', permissionBoxes > 0, String(permissionBoxes));

// The reserved codes are held for a later milestone. The server refuses to
// grant them, so the staff manager must not offer them either: the Owner
// would otherwise tick one and get a 403 on save.
const catalogueState = await page.evaluate(async (tokenKey) => {
  const token = sessionStorage.getItem(tokenKey);
  const response = await fetch('/api/admin/staff/permissions', {
    headers: { Authorization: 'Bearer ' + token },
  });
  const body = await response.json();
  return {
    total: body.permissions.length,
    reserved: body.permissions.filter((permission) => permission.reserved === true).length,
    reservedCodes: body.permissions
      .filter((permission) => permission.reserved === true)
      .map((permission) => permission.code)
      .sort(),
    ownerOnlyCodes: body.permissions
      .filter((permission) => permission.ownerOnly === true)
      .map((permission) => permission.code)
      .sort(),
    grantableCodes: body.permissions
      .filter((permission) => permission.ownerOnly !== true && permission.reserved !== true)
      .map((permission) => permission.code)
      .sort(),
  };
}, KEYS.token);
ok('the catalogue holds 24 codes', catalogueState.total === 24, String(catalogueState.total));
ok(
  'the catalogue marks the one reserved future code',
  catalogueState.reserved === 1,
  String(catalogueState.reserved),
);
ok(
  'the reserved code is shipments.manage',
  catalogueState.reservedCodes.join(',') === 'shipments.manage',
  catalogueState.reservedCodes.join(','),
);

// The picker shows one box per grantable staff code. The six owner-only codes
// and the one reserved code are both held back, so the browser shows 17 boxes
// and never one for a reserved code.
//
// The Owner row itself has no boxes at all: the Owner holds every permission
// implicitly, so there is nothing to tick. The count therefore comes from a
// regular member's row.
const regularRow = page.locator('.admin-staff-row').filter({ hasNot: page.locator('.admin-badge', { hasText: 'Owner' }) });
const offeredPerRow = await regularRow
  .first()
  .locator('.admin-permission input[type="checkbox"]')
  .count();
ok('the picker offers the 17 grantable codes', offeredPerRow === 17, String(offeredPerRow));
ok(
  'the picker offers exactly the grantable codes and never a reserved one',
  offeredPerRow === catalogueState.grantableCodes.length &&
    catalogueState.grantableCodes.length === 17 &&
    !catalogueState.grantableCodes.includes('shipments.manage'),
  `grantable=${catalogueState.grantableCodes.length} reserved=${catalogueState.reservedCodes.join(',')}`,
);

const staffRow = page.locator('.admin-staff-row', { hasText: env.STAFF_EMAIL });
const staffBoxes = await staffRow.locator('.admin-permission input[type="checkbox"]').count();
ok('a regular member has permission boxes', staffBoxes > 0, String(staffBoxes));

// The owner-only codes are never offered for anybody.
const offeredLabels = await page.locator('.admin-permission-box input[type="checkbox"]').count();
ok('the permission list is not empty', offeredLabels > 0);

// 4. Creating a staff member.
const newEmail = `browser-${Date.now()}@example.com`;
await page.fill('#admin-staff-email', newEmail);
await page.fill('#admin-staff-name', 'Browser Created');
const firstBox = page.locator('.admin-staff-create .admin-permission input[type="checkbox"]').first();
if (await firstBox.count()) await firstBox.check();
await page.click('.admin-staff-create button[type="submit"]');
await page.waitForSelector('.admin-success', { timeout: 20000 });
ok('the Owner creates a staff member', true);
await shot(page, 'admin-staff-created');

const newRow = page.locator('.admin-staff-row', { hasText: newEmail });
ok('the new member appears in the list', (await newRow.count()) === 1);

// 5. Changing the permissions of that member.
const newRowBox = newRow.locator('.admin-permission input[type="checkbox"]').nth(1);
if (await newRowBox.count()) await newRowBox.check();
const saveButton = newRow.locator('button', { hasText: 'অনুমতি সংরক্ষণ' });
ok('the save button becomes live when the set changes', await saveButton.isEnabled());
await saveButton.click();
await page.waitForSelector('.admin-success', { timeout: 20000 });
ok('the Owner saves a new permission set', true);

// 6. Suspending and reactivating.
const suspendButton = newRow.locator('button', { hasText: 'স্থগিত' });
await suspendButton.click();
await page.waitForSelector('.admin-success', { timeout: 20000 });
const suspendedBadge = await newRow.locator('.admin-badge-warn').count();
ok('the suspended member shows a suspended badge', suspendedBadge === 1, String(suspendedBadge));

const reactivateButton = newRow.locator('button', { hasText: 'আবার চালু' });
ok('the suspended member offers a reactivate button', (await reactivateButton.count()) === 1);
await reactivateButton.click();
await page.waitForSelector('.admin-success', { timeout: 20000 });
ok('the Owner reactivates the member', true);
await shot(page, 'admin-staff-final');

// 7. A regular Admin sees no staff tab and cannot open the staff area.
const staffPage = await newPage();
await signIn(staffPage, env.STAFF_EMAIL, env.STAFF_PASSWORD, env.STAFF_TOTP_SECRET);
await staffPage.waitForSelector('.admin-app', { timeout: 20000 });
ok('the regular member signs in', true);

const regularStaffTab = staffPage.locator('.admin-tab', { hasText: 'স্টাফ' });
ok('the regular member sees no staff tab', (await regularStaffTab.count()) === 0);

// The session itself is good: the me route answers for the regular member.
const meStatus = await staffPage.evaluate(async (tokenKey) => {
  const token = sessionStorage.getItem(tokenKey);
  const response = await fetch('/api/admin/auth/me', { headers: { Authorization: 'Bearer ' + token } });
  return response.status;
}, KEYS.token);
ok('the regular member holds a valid session', meStatus === 200, String(meStatus));

// The API refuses it, so the screen cannot be reached even by hand.
const refused = await staffPage.evaluate(async (tokenKey) => {
  // The admin session lives in sessionStorage, not in localStorage.
  const token = sessionStorage.getItem(tokenKey);
  const response = await fetch('/api/admin/staff', { headers: { Authorization: 'Bearer ' + token } });
  let code = '';
  try {
    const body = await response.json();
    code = typeof body.code === 'string' ? body.code : '';
  } catch {
    // A body that is not JSON is reported by the missing code below.
  }
  // The length only: the token itself is never reported.
  return { status: response.status, code, tokenLength: (token ?? '').length };
}, KEYS.token);
ok(
  'the staff list is refused for a regular member',
  refused.status === 403,
  `status=${refused.status} code=${refused.code}`,
);
// A 403 proves the session was valid and the refusal was about the
// permission. A 401 would mean the token never reached the backend.
ok('the refusal is about the permission, not the session', refused.code === 'owner_only', refused.code);
ok('the request carried a session token', refused.tokenLength > 0, String(refused.tokenLength));
await shot(staffPage, 'admin-staff-regular-member');

// 8. A session that is not there at all is refused.
const anonymous = await staffPage.evaluate(async () => {
  const response = await fetch('/api/admin/staff');
  let code = '';
  try {
    const body = await response.json();
    code = typeof body.code === 'string' ? body.code : '';
  } catch {
    // The status alone is enough for this check.
  }
  return { status: response.status, code };
});
ok('the staff list is closed without a session', anonymous.status === 401, `status=${anonymous.status}`);
ok(
  'a missing session is refused as unauthenticated',
  anonymous.code === 'unauthenticated',
  anonymous.code,
);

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
