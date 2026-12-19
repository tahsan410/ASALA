import assert from 'node:assert/strict';
import { test } from 'node:test';
import { acceptedImageType, checkUploadSize, createAdminApi, MAX_UPLOAD_BYTES } from './adminApi.ts';
import { ApiError } from './apiError.ts';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

type Call = { url: string; init?: RequestInit };
function client(respond: (url: string, init?: RequestInit) => Response | Promise<Response>, token: string | null = 'tok-123', calls: Call[] = []) {
  return createAdminApi({
    baseUrl: '',
    token: () => token,
    fetchImpl: async (url, init) => {
      calls.push({ url, init });
      return respond(url, init);
    },
  });
}

test('the bearer token is sent in the header, never in the url', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['admin'] }), 'tok-123', calls);
  await api.me();
  const init = calls[0].init as RequestInit & { headers: Record<string, string> };
  assert.equal(init.headers.Authorization, 'Bearer tok-123');
  assert.equal(calls[0].url, '/api/admin/auth/me');
  assert.ok(!calls[0].url.includes('tok-123'));
});

test('without a token no Authorization header is sent', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ id: 's1', email: 'o@e.com', roleCodes: [] }), null, calls);
  await api.me();
  const init = calls[0].init as RequestInit & { headers: Record<string, string> };
  assert.equal(init.headers.Authorization, undefined);
});

test('a refused sign-in carries the server code', async () => {
  const api = client(() => json({ code: 'invalid_totp', message: 'wrong code' }, 401));
  await assert.rejects(
    () => api.login('owner@example.com', 'secret', '000000'),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 401);
      assert.equal(error.code, 'invalid_totp');
      return true;
    },
  );
});

test('the sign-in answer is read from the camelCase names', async () => {
  const api = client(() =>
    json({
      token: 'abc',
      expiresInMinutes: 30,
      staff: { id: 's1', email: 'owner@example.com', fullName: 'Owner', roleCodes: ['super_admin'] },
    }),
  );
  const result = await api.login('owner@example.com', 'secret', '123456');
  assert.equal(result.token, 'abc');
  assert.equal(result.staff.email, 'owner@example.com');
  assert.deepEqual(result.staff.roleCodes, ['super_admin']);
});

test('a sign-in answer without a token is refused', async () => {
  const api = client(() => json({ staff: { id: 's1', email: 'owner@example.com' } }));
  await assert.rejects(() => api.login('owner@example.com', 'secret', '123456'));
});

test('the product list asks for a limit the catalogue accepts', async () => {
  // The catalogue refuses a limit above 100 with a 422, so the admin area must
  // never ask for more than that.
  const calls: Call[] = [];
  const api = client(() => json({ items: [], total: 0, limit: 100, offset: 0 }), 'tok-123', calls);
  await api.products();

  const requested = new URL(calls[0].url, 'http://x').searchParams.get('limit');
  assert.equal(requested, '100');
  assert.ok(Number(requested) <= 100, `the catalogue accepts a limit of 100 at most, not ${requested}`);
});

test('the products that come back are read from the catalogue names', async () => {
  const api = client(() =>
    json({
      items: [
        { id: 'p1', slug: 'tea', name: 'চা', extra: 'ignored' },
        { id: 'p2', slug: 'oil', name: 'তেল' },
      ],
      total: 2,
      limit: 100,
      offset: 0,
    }),
  );
  const products = await api.products();
  assert.deepEqual(products, [
    { id: 'p1', slug: 'tea', name: 'চা' },
    { id: 'p2', slug: 'oil', name: 'তেল' },
  ]);
});

test('a picture is sent as multipart and the file name is not in the url', async () => {
  const calls: Call[] = [];
  const api = client(
    () => json({ id: 'i1', productId: 'p1', cloudinaryPublicId: 'a', url: 'u', altText: null, sortOrder: 0, isPrimary: false }),
    'tok-123',
    calls,
  );
  const file = new File([new Uint8Array([1, 2, 3])], 'photo.png', { type: 'image/png' });
  await api.uploadImage('p1', file, 'a tin');

  const init = calls[0].init as RequestInit & { headers: Record<string, string>; body: FormData };
  assert.ok(init.body instanceof FormData);
  assert.equal(init.body.get('file'), file);
  assert.equal(init.body.get('altText'), 'a tin');
  // The browser sets the multipart boundary, so no Content-Type is set by hand.
  assert.equal(init.headers['Content-Type'], undefined);
  assert.ok(!calls[0].url.includes('photo.png'));
});

test('an upload without alt text sends no altText field', async () => {
  const calls: Call[] = [];
  const api = client(
    () => json({ id: 'i1', productId: 'p1', cloudinaryPublicId: 'a', url: 'u', altText: null, sortOrder: 0, isPrimary: false }),
    'tok-123',
    calls,
  );
  await api.uploadImage('p1', new File([new Uint8Array([1])], 'p.png', { type: 'image/png' }), null);
  const init = calls[0].init as RequestInit & { body: FormData };
  assert.equal(init.body.get('altText'), null);
});

test('a change sends only the fields that changed', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ id: 'i1', productId: 'p1', cloudinaryPublicId: 'a', url: 'u', altText: 'x', sortOrder: 0, isPrimary: true }), 'tok-123', calls);
  await api.updateImage('p1', 'i1', { isPrimary: true });
  const init = calls[0].init as RequestInit & { headers: Record<string, string> };
  assert.equal(init.method, 'PATCH');
  assert.deepEqual(JSON.parse(String(init.body)), { isPrimary: true });
});

test('deleting a picture uses the DELETE method on the picture', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ ok: true, deletedImageId: 'i1' }), 'tok-123', calls);
  await api.deleteImage('p1', 'i1');
  const init = calls[0].init as RequestInit;
  assert.equal(init.method, 'DELETE');
  assert.equal(calls[0].url, '/api/admin/products/p1/images/i1');
});

test('only JPEG, PNG and WEBP are accepted', () => {
  assert.equal(acceptedImageType({ type: 'image/jpeg', name: 'a.jpg' }), 'image/jpeg');
  assert.equal(acceptedImageType({ type: 'image/png', name: 'a.png' }), 'image/png');
  assert.equal(acceptedImageType({ type: 'image/webp', name: 'a.webp' }), 'image/webp');
  assert.equal(acceptedImageType({ type: 'image/svg+xml', name: 'a.svg' }), null);
  assert.equal(acceptedImageType({ type: 'image/gif', name: 'a.gif' }), null);
  assert.equal(acceptedImageType({ type: '', name: 'a.svg' }), null);
});

test('the file name is used when the browser sends no type', () => {
  assert.equal(acceptedImageType({ type: '', name: 'photo.JPG' }), 'image/jpeg');
  assert.equal(acceptedImageType({ type: '', name: 'photo.webp' }), 'image/webp');
  assert.equal(acceptedImageType({ type: '', name: 'photo.txt' }), null);
});

test('a file above 10 MiB is refused before it is sent', () => {
  assert.equal(checkUploadSize(1024), null);
  assert.equal(checkUploadSize(MAX_UPLOAD_BYTES), null);
  assert.ok(checkUploadSize(MAX_UPLOAD_BYTES + 1) !== null);
  assert.ok(checkUploadSize(0) !== null);
});

// ---- the staff area ---------------------------------------------------------------------

const STAFF_ROW = {
  id: 's2',
  email: 'staff@example.com',
  fullName: 'Staff',
  roleCodes: ['admin'],
  permissions: ['products.view'],
  isOwner: false,
  status: 'active',
  createdAt: '2026-01-01T00:00:00Z',
  lastLoginAt: null,
};

test('the staff list is read from the camelCase names', async () => {
  const api = client(() => json({ items: [STAFF_ROW] }));
  const list = await api.staff();
  assert.equal(list.items.length, 1);
  assert.equal(list.items[0].email, 'staff@example.com');
  assert.deepEqual(list.items[0].permissions, ['products.view']);
  assert.equal(list.items[0].isOwner, false);
  assert.equal(list.items[0].status, 'active');
});

test('the staff list asks for the staff route', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ items: [] }), 'tok-123', calls);
  await api.staff();
  assert.equal(calls[0].url, '/api/admin/staff');
});

test('the permission catalogue is read from the camelCase names', async () => {
  const api = client(() =>
    json({
      permissions: [{ code: 'products.view', description: 'Products', ownerOnly: false }],
      groups: [{ code: 'media_manager', name: 'Media', permissions: ['media.view'] }],
    }),
  );
  const catalogue = await api.permissions();
  assert.equal(catalogue.permissions[0].code, 'products.view');
  assert.equal(catalogue.permissions[0].ownerOnly, false);
  assert.deepEqual(catalogue.groups[0].permissions, ['media.view']);
});

test('creating a staff member posts the camelCase body', async () => {
  const calls: Call[] = [];
  const api = client(() => json(STAFF_ROW, 201), 'tok-123', calls);
  const created = await api.createStaff({ email: 'staff@example.com', fullName: 'Staff', permissions: ['products.view'] });
  assert.equal(created.email, 'staff@example.com');
  const init = calls[0].init as RequestInit & { body: string };
  assert.equal(init.method, 'POST');
  assert.deepEqual(JSON.parse(init.body), {
    email: 'staff@example.com',
    fullName: 'Staff',
    permissions: ['products.view'],
  });
});

test('the permission replacement replaces the whole set', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ staffId: 's2', permissions: ['media.view'], added: ['media.view'], removed: ['products.view'] }), 'tok-123', calls);
  const result = await api.setStaffPermissions('s2', ['media.view']);
  assert.deepEqual(result.added, ['media.view']);
  assert.deepEqual(result.removed, ['products.view']);
  const init = calls[0].init as RequestInit & { body: string };
  assert.equal(init.method, 'PUT');
  assert.deepEqual(JSON.parse(init.body), { permissions: ['media.view'] });
});

test('an empty permission set is sent as an empty list, never left out', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ staffId: 's2', permissions: [], added: [], removed: ['products.view'] }), 'tok-123', calls);
  await api.setStaffPermissions('s2', []);
  const init = calls[0].init as RequestInit & { body: string };
  assert.deepEqual(JSON.parse(init.body), { permissions: [] });
});

test('suspending and reactivating post the reason', async () => {
  const calls: Call[] = [];
  const api = client(() => json({ ...STAFF_ROW, status: 'suspended' }), 'tok-123', calls);
  await api.suspendStaff('s2', 'away');
  assert.equal(calls[0].url, '/api/admin/staff/s2/suspend');
  assert.equal((calls[0].init as RequestInit).method, 'POST');
  assert.deepEqual(JSON.parse(String((calls[0].init as RequestInit & { body: string }).body)), { reason: 'away' });

  await api.reactivateStaff('s2', 'back');
  assert.equal(calls[1].url, '/api/admin/staff/s2/reactivate');
});

test('a refused staff call carries the server code', async () => {
  const api = client(() => json({ code: 'owner_only', message: 'Only the Owner may do this.' }, 403));
  await assert.rejects(
    () => api.staff(),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 403);
      assert.equal(error.code, 'owner_only');
      return true;
    },
  );
});

test("a refusal shows the server's own message, not a bare status", async () => {
  const api = client(() =>
    json(
      {
        detail: 'This category still holds products. Move them to another category first.',
        code: 'category_in_use',
      },
      409,
    ),
  );
  await assert.rejects(
    () => api.archiveCategory('cat-1'),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 409);
      assert.equal(error.code, 'category_in_use');
      assert.equal(
        error.message,
        'This category still holds products. Move them to another category first.',
      );
      return true;
    },
  );
});

test('a refusal with no message falls back to the generic text', async () => {
  const api = client(() => json({ code: 'category_in_use' }, 409));
  await assert.rejects(
    () => api.archiveCategory('cat-1'),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.message, 'The server answered 409');
      return true;
    },
  );
});
