// Types and checks for the JSON of the public catalogue API.
// The shapes mirror backend/app/catalog/schemas.py (camelCase on the wire). Do not add fields that the
// backend does not send.
import { ApiError } from './apiError.ts';

export type SortKey = 'featured' | 'price_asc' | 'price_desc' | 'newest';

export type Category = {
  id: string;
  slug: string;
  name: string;
  nameEn: string | null;
  sortOrder: number;
  productCount: number;
  image: string | null;
};

export type Variant = {
  id: string;
  sku: string;
  label: string;
  netWeightG: number;
  price: number; // BDT
  compareAtPrice: number | null; // previous price, BDT
  discountPercent: number;
};

export type ProductSummary = {
  id: string;
  slug: string;
  name: string;
  nameEn: string | null;
  shortDescription: string | null;
  category: { slug: string; name: string };
  price: number; // cheapest sellable variant, BDT
  compareAtPrice: number | null;
  discountPercent: number;
  image: string | null;
  imageAlt: string | null;
  isFeatured: boolean;
  variants: Variant[];
};

export type ProductImage = { url: string; alt: string | null; isPrimary: boolean };

export type ProductDetail = ProductSummary & {
  description: string | null;
  ingredients: string | null;
  usageInstructions: string | null;
  specifications: Record<string, unknown>;
  images: ProductImage[];
  seoTitle: string | null;
  seoDescription: string | null;
};

export type ProductPage = { items: ProductSummary[]; total: number; limit: number; offset: number };

export type Rec = Record<string, unknown>;

export function bad(path: string, expected: string): never {
  throw new ApiError('parse', `Unexpected response: ${path} should be ${expected}`);
}

export function rec(value: unknown, path: string): Rec {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) bad(path, 'an object');
  return value as Rec;
}

export function list(value: unknown, path: string): unknown[] {
  if (!Array.isArray(value)) bad(path, 'a list');
  return value;
}

export function str(o: Rec, key: string, path: string): string {
  const v = o[key];
  if (typeof v !== 'string') bad(`${path}.${key}`, 'a string');
  return v;
}

export function strOrNull(o: Rec, key: string, path: string): string | null {
  const v = o[key];
  if (v === null || v === undefined) return null;
  if (typeof v !== 'string') bad(`${path}.${key}`, 'a string or null');
  return v;
}

export function num(o: Rec, key: string, path: string): number {
  const v = o[key];
  if (typeof v !== 'number' || !Number.isFinite(v)) bad(`${path}.${key}`, 'a number');
  return v;
}

export function numOrNull(o: Rec, key: string, path: string): number | null {
  const v = o[key];
  if (v === null || v === undefined) return null;
  if (typeof v !== 'number' || !Number.isFinite(v)) bad(`${path}.${key}`, 'a number or null');
  return v;
}

export function bool(o: Rec, key: string, path: string): boolean {
  const v = o[key];
  if (typeof v !== 'boolean') bad(`${path}.${key}`, 'true or false');
  return v;
}

function parseVariant(value: unknown, path: string): Variant {
  const o = rec(value, path);
  return {
    id: str(o, 'id', path),
    sku: str(o, 'sku', path),
    label: str(o, 'label', path),
    netWeightG: num(o, 'netWeightG', path),
    price: num(o, 'price', path),
    compareAtPrice: numOrNull(o, 'compareAtPrice', path),
    discountPercent: num(o, 'discountPercent', path),
  };
}

function parseSummary(value: unknown, path: string): ProductSummary {
  const o = rec(value, path);
  const category = rec(o.category, `${path}.category`);
  const variants = list(o.variants, `${path}.variants`).map((v, i) => parseVariant(v, `${path}.variants[${i}]`));
  if (variants.length === 0) bad(`${path}.variants`, 'a non-empty list');
  return {
    id: str(o, 'id', path),
    slug: str(o, 'slug', path),
    name: str(o, 'name', path),
    nameEn: strOrNull(o, 'nameEn', path),
    shortDescription: strOrNull(o, 'shortDescription', path),
    category: { slug: str(category, 'slug', `${path}.category`), name: str(category, 'name', `${path}.category`) },
    price: num(o, 'price', path),
    compareAtPrice: numOrNull(o, 'compareAtPrice', path),
    discountPercent: num(o, 'discountPercent', path),
    image: strOrNull(o, 'image', path),
    imageAlt: strOrNull(o, 'imageAlt', path),
    isFeatured: bool(o, 'isFeatured', path),
    variants,
  };
}

export function parseCategoryList(data: unknown): Category[] {
  const o = rec(data, 'categories');
  return list(o.items, 'categories.items').map((value, i) => {
    const path = `categories.items[${i}]`;
    const c = rec(value, path);
    return {
      id: str(c, 'id', path),
      slug: str(c, 'slug', path),
      name: str(c, 'name', path),
      nameEn: strOrNull(c, 'nameEn', path),
      sortOrder: num(c, 'sortOrder', path),
      productCount: num(c, 'productCount', path),
      image: strOrNull(c, 'image', path),
    };
  });
}

export function parseProductPage(data: unknown): ProductPage {
  const o = rec(data, 'products');
  return {
    items: list(o.items, 'products.items').map((v, i) => parseSummary(v, `products.items[${i}]`)),
    total: num(o, 'total', 'products'),
    limit: num(o, 'limit', 'products'),
    offset: num(o, 'offset', 'products'),
  };
}

export function parseProductDetail(data: unknown): ProductDetail {
  const path = 'product';
  const o = rec(data, path);
  const images = list(o.images, `${path}.images`).map((value, i) => {
    const p = `${path}.images[${i}]`;
    const image = rec(value, p);
    return { url: str(image, 'url', p), alt: strOrNull(image, 'alt', p), isPrimary: bool(image, 'isPrimary', p) };
  });
  return {
    ...parseSummary(data, path),
    description: strOrNull(o, 'description', path),
    ingredients: strOrNull(o, 'ingredients', path),
    usageInstructions: strOrNull(o, 'usageInstructions', path),
    specifications: rec(o.specifications ?? {}, `${path}.specifications`),
    images,
    seoTitle: strOrNull(o, 'seoTitle', path),
    seoDescription: strOrNull(o, 'seoDescription', path),
  };
}
