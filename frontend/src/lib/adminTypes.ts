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
  return {
    id,
    email,
    fullName: asString(raw.fullName),
    roleCodes,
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
