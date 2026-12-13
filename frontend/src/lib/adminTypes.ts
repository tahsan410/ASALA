// The shapes of the admin API. camelCase on the wire, like the catalogue API.
//
// Nothing here is a secret: the bearer token lives in `adminSession.ts` and is
// never written into these types, a log or a URL.

export type AdminRoleCode = 'super_admin' | 'admin';

export type AdminStaff = {
  id: string;
  email: string;
  fullName: string;
  roleCodes: string[];
  /** The permission codes this account may use. The Owner has all of them. */
  permissions: string[];
  /** True for the one designated Owner. */
  isOwner: boolean;
};

/** One staff member as the Owner sees them in the staff manager. */
export type AdminStaffMember = AdminStaff & {
  status: string;
  createdAt: string | null;
  lastLoginAt: string | null;
};

export type AdminStaffList = { items: AdminStaffMember[] };

/** The answer of the permission replacement. */
export type AdminPermissionUpdate = {
  staffId: string;
  permissions: string[];
  added: string[];
  removed: string[];
};

export type AdminImage = {
  id: string;
  productId: string;
  cloudinaryPublicId: string;
  url: string;
  altText: string | null;
  sortOrder: number;
  isPrimary: boolean;
};

export type AdminProduct = {
  id: string;
  slug: string;
  name: string;
};

export type AdminImageList = { items: AdminImage[] };

/** A staff member may only work on the shop when one of these roles is held. */
export const ADMIN_ROLE_CODES: readonly string[] = ['super_admin', 'admin'];

export function hasAdminRole(staff: AdminStaff | null): boolean {
  if (!staff) return false;
  return staff.roleCodes.some((code) => ADMIN_ROLE_CODES.includes(code));
}

/**
 * Reads one value out of an unknown answer. The admin API is trusted, but the
 * browser still checks the shape before it puts anything on the screen.
 */
export function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

export function asNumber(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

export function asBoolean(value: unknown): boolean {
  return value === true;
}

export function parseStaff(data: unknown): AdminStaff | null {
  if (typeof data !== 'object' || data === null) return null;
  const raw = data as Record<string, unknown>;
  const id = asString(raw.id);
  const email = asString(raw.email);
  if (!id || !email) return null;
  const roleCodes = Array.isArray(raw.roleCodes) ? raw.roleCodes.filter((code): code is string => typeof code === 'string') : [];
  const permissions = Array.isArray(raw.permissions) ? raw.permissions.filter((code): code is string => typeof code === 'string') : [];
  return {
    id,
    email,
    fullName: asString(raw.fullName),
    roleCodes,
    permissions,
    isOwner: asBoolean(raw.isOwner),
  };
}

export function parseStaffMember(data: unknown): AdminStaffMember | null {
  const staff = parseStaff(data);
  if (!staff) return null;
  if (typeof data !== 'object' || data === null) return null;
  const raw = data as Record<string, unknown>;
  return {
    ...staff,
    status: asString(raw.status, 'active'),
    createdAt: typeof raw.createdAt === 'string' ? raw.createdAt : null,
    lastLoginAt: typeof raw.lastLoginAt === 'string' ? raw.lastLoginAt : null,
  };
}

export function parseStaffList(data: unknown): AdminStaffList {
  if (typeof data !== 'object' || data === null) return { items: [] };
  const raw = data as Record<string, unknown>;
  if (!Array.isArray(raw.items)) return { items: [] };
  return { items: raw.items.map(parseStaffMember).filter((item): item is AdminStaffMember => item !== null) };
}

export function parsePermissionUpdate(data: unknown): AdminPermissionUpdate {
  const empty: AdminPermissionUpdate = { staffId: '', permissions: [], added: [], removed: [] };
  if (typeof data !== 'object' || data === null) return empty;
  const raw = data as Record<string, unknown>;
  const list = (value: unknown): string[] =>
    Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
  return {
    staffId: asString(raw.staffId),
    permissions: list(raw.permissions),
    added: list(raw.added),
    removed: list(raw.removed),
  };
}

export function parseImage(data: unknown): AdminImage | null {
  if (typeof data !== 'object' || data === null) return null;
  const raw = data as Record<string, unknown>;
  const id = asString(raw.id);
  const productId = asString(raw.productId);
  if (!id || !productId) return null;
  const altText = typeof raw.altText === 'string' ? raw.altText : null;
  return {
    id,
    productId,
    cloudinaryPublicId: asString(raw.cloudinaryPublicId),
    url: asString(raw.url),
    altText,
    sortOrder: asNumber(raw.sortOrder, 0),
    isPrimary: asBoolean(raw.isPrimary),
  };
}

export function parseImageList(data: unknown): AdminImage[] {
  if (typeof data !== 'object' || data === null) return [];
  const raw = data as Record<string, unknown>;
  if (!Array.isArray(raw.items)) return [];
  return raw.items.map(parseImage).filter((image): image is AdminImage => image !== null);
}
