// The shapes of the admin category API, as the browser sees them.
//
// These mirror `backend/app/admin/category_schemas.py`. The server owns the
// truth; the browser checks the shape of an answer before it puts anything on
// the screen, so a broken or unexpected answer gives an empty list rather
// than a blank page or a crash.
//
// Nothing here is a secret.

/** One category, in the full manager shape. */
export type AdminCategory = {
  id: string;
  slug: string;
  nameBn: string;
  nameEn: string | null;
  parentId: string | null;
  sortOrder: number;
  isActive: boolean;
  isArchived: boolean;
  /** How many products still point at this category. */
  productCount: number;
  createdAt: string | null;
  updatedAt: string | null;
};

export type AdminCategoryManagerList = { items: AdminCategory[] };

/** The answer to a lifecycle change: the category as it is now. */
export type AdminCategoryState = { category: AdminCategory };

/** The fields a new category is created with. */
export type AdminCategoryCreateInput = {
  nameBn: string;
  nameEn?: string | null;
  slug?: string | null;
  parentId?: string | null;
  sortOrder?: number;
};

/**
 * The fields a category is updated with.
 *
 * Only the fields that are present are changed. `isActive` and the archive
 * flag are NOT here: they have their own endpoints, so an ordinary edit can
 * never bring an archived category back.
 */
export type AdminCategoryUpdateInput = {
  nameBn?: string;
  nameEn?: string | null;
  slug?: string | null;
  parentId?: string | null;
  sortOrder?: number;
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function strOrNull(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

function num(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function flag(value: unknown): boolean {
  return value === true;
}

/** Reads one category. Returns null when the answer is not a category. */
export function parseAdminCategory(data: unknown): AdminCategory | null {
  const raw = asRecord(data);
  if (!raw) return null;
  const id = str(raw.id);
  if (!id) return null;
  return {
    id,
    slug: str(raw.slug),
    nameBn: str(raw.nameBn),
    nameEn: strOrNull(raw.nameEn),
    parentId: strOrNull(raw.parentId),
    sortOrder: num(raw.sortOrder),
    isActive: flag(raw.isActive),
    isArchived: flag(raw.isArchived),
    productCount: num(raw.productCount),
    createdAt: strOrNull(raw.createdAt),
    updatedAt: strOrNull(raw.updatedAt),
  };
}

/**
 * Reads a list of categories.
 *
 * A broken answer gives an empty list, never a crash.
 */
export function parseAdminCategoryManagerList(data: unknown): AdminCategoryManagerList {
  const raw = asRecord(data);
  if (!raw) return { items: [] };
  const items = Array.isArray(raw.items) ? raw.items : [];
  return {
    items: items
      .map((item) => parseAdminCategory(item))
      .filter((item): item is AdminCategory => item !== null),
  };
}

/**
 * Reads the answer to a lifecycle change.
 *
 * The answer is `{ category: {...} }`, so the category is read from inside it.
 */
export function parseAdminCategoryState(data: unknown): AdminCategoryState | null {
  const raw = asRecord(data);
  if (!raw) return null;
  const category = parseAdminCategory(raw.category);
  if (!category) return null;
  return { category };
}