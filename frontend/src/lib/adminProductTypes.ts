// The shapes of the admin product API, as the browser sees them.
//
// These mirror `backend/app/admin/product_schemas.py`. The server owns the
// truth; the browser checks the shape of an answer before it puts anything on
// the screen, so a broken or unexpected answer gives an empty list rather
// than a blank page or a crash.
//
// Nothing here is a secret.

/** One sellable variant of a product. */
export type AdminVariant = {
  id: string;
  productId: string;
  sku: string;
  label: string;
  netWeightG: number;
  price: number;
  compareAtPrice: number | null;
  isActive: boolean;
  sortOrder: number;
  isArchived: boolean;
  stock: {
    onHandQty: number;
    availableQty: number;
    lowStockThreshold: number | null;
  } | null;
};

/** One picture of a product, in the product editor. */
export type AdminProductImage = {
  id: string;
  url: string;
  altText: string | null;
  sortOrder: number;
  isPrimary: boolean;
};

/** One product, with its variants and its pictures. */
export type AdminProduct = {
  id: string;
  slug: string;
  nameBn: string;
  nameEn: string | null;
  categoryId: string;
  categoryName: string;
  shortDescription: string | null;
  description: string | null;
  ingredients: string | null;
  usageInstructions: string | null;
  specifications: Record<string, unknown>;
  isActive: boolean;
  isArchived: boolean;
  isFeatured: boolean;
  isPublic: boolean;
  seoTitle: string | null;
  seoDescription: string | null;
  variants: AdminVariant[];
  images: AdminProductImage[];
  createdAt: string;
  updatedAt: string;
};

/** One row of the admin product list. */
export type AdminProductListItem = {
  id: string;
  slug: string;
  nameBn: string;
  nameEn: string | null;
  categoryName: string;
  isActive: boolean;
  isArchived: boolean;
  isFeatured: boolean;
  isPublic: boolean;
  variantCount: number;
  activeVariantCount: number;
  totalStock: number;
  minPrice: number | null;
  primaryImageUrl: string | null;
  updatedAt: string;
};

export type AdminProductList = {
  items: AdminProductListItem[];
  total: number;
};

/** One category a product may be put in. */
export type AdminCategoryOption = {
  id: string;
  slug: string;
  nameBn: string;
  nameEn: string | null;
};

export type AdminCategoryList = { items: AdminCategoryOption[] };

/** The answer to one stock adjustment. */
export type AdminStockAdjustment = {
  adjustmentId: string;
  variantId: string;
  quantityDelta: number;
  onHandQty: number;
  reason: string;
};

/** The answer to a lifecycle change: the product as it is now. */
export type AdminProductState = { product: AdminProduct };

/** What a new product needs. */
export type AdminProductCreateInput = {
  nameBn: string;
  nameEn?: string | null;
  slug?: string | null;
  categoryId: string;
  shortDescription?: string | null;
  description?: string | null;
  ingredients?: string | null;
  usageInstructions?: string | null;
  specifications?: Record<string, unknown>;
  isFeatured?: boolean;
  seoTitle?: string | null;
  seoDescription?: string | null;
};

/** What a change to a product may carry. Only the fields that are sent change. */
export type AdminProductUpdateInput = Partial<Omit<AdminProductCreateInput, 'nameBn'>> & {
  nameBn?: string;
};

/** What a new variant needs. */
export type AdminVariantCreateInput = {
  sku: string;
  label: string;
  netWeightG: number;
  price: string;
  compareAtPrice?: string | null;
  sortOrder?: number;
};

/** What a change to a variant may carry. */
export type AdminVariantUpdateInput = Partial<AdminVariantCreateInput>;

/** What a stock adjustment needs. */
export type AdminStockAdjustmentInput = {
  quantityDelta: number;
  direction: 'in' | 'out';
  reason: string;
  unitCost?: string | null;
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function strOrNull(value: unknown): string | null {
  return typeof value === 'string' ? value : null;
}

function num(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function numOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function bool(value: unknown): boolean {
  return value === true;
}

function freeForm(value: unknown): Record<string, unknown> {
  const raw = asRecord(value);
  return raw ?? {};
}

export function parseAdminVariant(data: unknown): AdminVariant | null {
  const raw = asRecord(data);
  if (!raw) return null;
  const id = str(raw.id);
  if (!id) return null;
  const stockRaw = asRecord(raw.stock);
  return {
    id,
    productId: str(raw.productId),
    sku: str(raw.sku),
    label: str(raw.label),
    netWeightG: num(raw.netWeightG),
    price: num(raw.price),
    compareAtPrice: numOrNull(raw.compareAtPrice),
    isActive: bool(raw.isActive),
    sortOrder: num(raw.sortOrder),
    isArchived: bool(raw.isArchived),
    stock: stockRaw
      ? {
          onHandQty: num(stockRaw.onHandQty),
          availableQty: num(stockRaw.availableQty),
          lowStockThreshold: numOrNull(stockRaw.lowStockThreshold),
        }
      : null,
  };
}

export function parseAdminProductImage(data: unknown): AdminProductImage | null {
  const raw = asRecord(data);
  if (!raw) return null;
  const id = str(raw.id);
  if (!id) return null;
  return {
    id,
    url: str(raw.url),
    altText: strOrNull(raw.altText),
    sortOrder: num(raw.sortOrder),
    isPrimary: bool(raw.isPrimary),
  };
}

export function parseAdminProduct(data: unknown): AdminProduct | null {
  const raw = asRecord(data);
  if (!raw) return null;
  const id = str(raw.id);
  if (!id) return null;
  const variants = Array.isArray(raw.variants) ? raw.variants : [];
  const images = Array.isArray(raw.images) ? raw.images : [];
  return {
    id,
    slug: str(raw.slug),
    nameBn: str(raw.nameBn),
    nameEn: strOrNull(raw.nameEn),
    categoryId: str(raw.categoryId),
    categoryName: str(raw.categoryName),
    shortDescription: strOrNull(raw.shortDescription),
    description: strOrNull(raw.description),
    ingredients: strOrNull(raw.ingredients),
    usageInstructions: strOrNull(raw.usageInstructions),
    specifications: freeForm(raw.specifications),
    isActive: bool(raw.isActive),
    isArchived: bool(raw.isArchived),
    isFeatured: bool(raw.isFeatured),
    isPublic: bool(raw.isPublic),
    seoTitle: strOrNull(raw.seoTitle),
    seoDescription: strOrNull(raw.seoDescription),
    variants: variants.map(parseAdminVariant).filter((item): item is AdminVariant => item !== null),
    images: images.map(parseAdminProductImage).filter((item): item is AdminProductImage => item !== null),
    createdAt: str(raw.createdAt),
    updatedAt: str(raw.updatedAt),
  };
}

export function parseAdminProductListItem(data: unknown): AdminProductListItem | null {
  const raw = asRecord(data);
  if (!raw) return null;
  const id = str(raw.id);
  if (!id) return null;
  return {
    id,
    slug: str(raw.slug),
    nameBn: str(raw.nameBn),
    nameEn: strOrNull(raw.nameEn),
    categoryName: str(raw.categoryName),
    isActive: bool(raw.isActive),
    isArchived: bool(raw.isArchived),
    isFeatured: bool(raw.isFeatured),
    isPublic: bool(raw.isPublic),
    variantCount: num(raw.variantCount),
    activeVariantCount: num(raw.activeVariantCount),
    totalStock: num(raw.totalStock),
    minPrice: numOrNull(raw.minPrice),
    primaryImageUrl: strOrNull(raw.primaryImageUrl),
    updatedAt: str(raw.updatedAt),
  };
}

export function parseAdminProductList(data: unknown): AdminProductList {
  const raw = asRecord(data);
  if (!raw) return { items: [], total: 0 };
  const items = Array.isArray(raw.items) ? raw.items : [];
  return {
    items: items.map(parseAdminProductListItem).filter((item): item is AdminProductListItem => item !== null),
    total: typeof raw.total === 'number' && Number.isFinite(raw.total) ? raw.total : items.length,
  };
}

export function parseAdminCategoryList(data: unknown): AdminCategoryList {
  const raw = asRecord(data);
  if (!raw) return { items: [] };
  const items = Array.isArray(raw.items) ? raw.items : [];
  return {
    items: items
      .map((item) => {
        const row = asRecord(item);
        if (!row) return null;
        const id = str(row.id);
        if (!id) return null;
        return {
          id,
          slug: str(row.slug),
          nameBn: str(row.nameBn),
          nameEn: strOrNull(row.nameEn),
        } satisfies AdminCategoryOption;
      })
      .filter((item): item is AdminCategoryOption => item !== null),
  };
}

export function parseAdminStockAdjustment(data: unknown): AdminStockAdjustment | null {
  const raw = asRecord(data);
  if (!raw) return null;
  const variantId = str(raw.variantId);
  if (!variantId) return null;
  return {
    adjustmentId: str(raw.adjustmentId),
    variantId,
    quantityDelta: num(raw.quantityDelta),
    onHandQty: num(raw.onHandQty),
    reason: str(raw.reason),
  };
}

export function parseAdminProductState(data: unknown): AdminProductState | null {
  const raw = asRecord(data);
  if (!raw) return null;
  const product = parseAdminProduct(raw.product);
  return product ? { product } : null;
}

/**
 * The label to show for a product in the admin.
 *
 * The Bangla name is the one the shop uses. The English name is only a
 * fallback, so a product that has no English name still reads properly.
 */
export function productLabel(product: { nameBn: string; nameEn: string | null }): string {
  return product.nameBn.trim() || product.nameEn?.trim() || '';
}

/**
 * The state of a product, in one word.
 *
 * An archived product is archived first: it is the state that cannot be
 * undone by an ordinary edit, so it must not be reported as a plain draft.
 */
export function productStateLabel(product: {
  isArchived: boolean;
  isActive: boolean;
  isPublic: boolean;
}): 'archived' | 'public' | 'draft' {
  if (product.isArchived) return 'archived';
  if (product.isActive && product.isPublic) return 'public';
  return 'draft';
}
