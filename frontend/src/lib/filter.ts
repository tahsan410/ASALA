import type { Product } from '../data/products';

/** A category tile wins over typed text. Typed text matches the name and the keywords. */
export function filterProducts(list: Product[], query: string, categoryId: string | null): Product[] {
  if (categoryId) return list.filter((p) => p.categoryId === categoryId);
  const q = query.trim().toLowerCase();
  if (!q) return list;
  return list.filter((p) => p.name.toLowerCase().includes(q) || p.keywords.some((k) => k.toLowerCase().includes(q)));
}
