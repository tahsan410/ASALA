// The cart as plain data (no React). A cart line is one product VARIANT, because that is what is sold.
// The saved price is only for showing the cart: the server must recalculate every price at checkout.

export type CartItem = {
  variantId: string;
  productId: string;
  slug: string;
  name: string;
  variantLabel: string;
  price: number; // BDT, for display only
  image: string;
  qty: number;
};

export type CartItemInput = Omit<CartItem, 'qty'>;

export type CartAction =
  | { type: 'add'; item: CartItemInput }
  | { type: 'inc'; variantId: string }
  | { type: 'dec'; variantId: string }
  | { type: 'remove'; variantId: string }
  | { type: 'set'; variantId: string; qty: number }
  | { type: 'refresh'; prices: { variantId: string; unitPrice: number }[] } // the server's current prices
  | { type: 'clear' };

// v1 held ids of the static sample products and is intentionally not read any more.
export const STORAGE_KEY = 'asala.cart.v2';
export const MAX_QTY = 99;
const MAX_LINES = 50;

export function cartReducer(items: CartItem[], action: CartAction): CartItem[] {
  switch (action.type) {
    case 'add': {
      const existing = items.find((i) => i.variantId === action.item.variantId);
      if (!existing) return items.length >= MAX_LINES ? items : [...items, { ...action.item, qty: 1 }];
      // Adding again also refreshes the saved name, price and picture.
      return items.map((i) => (i === existing ? { ...action.item, qty: Math.min(i.qty + 1, MAX_QTY) } : i));
    }
    case 'inc':
      return items.map((i) => (i.variantId === action.variantId ? { ...i, qty: Math.min(i.qty + 1, MAX_QTY) } : i));
    case 'dec':
      return items.flatMap((i) => (i.variantId !== action.variantId ? [i] : i.qty <= 1 ? [] : [{ ...i, qty: i.qty - 1 }]));
    case 'remove':
      return items.filter((i) => i.variantId !== action.variantId);
    case 'set':
      return Number.isInteger(action.qty) && action.qty >= 1
        ? items.map((i) => (i.variantId === action.variantId ? { ...i, qty: Math.min(action.qty, MAX_QTY) } : i))
        : items.filter((i) => i.variantId !== action.variantId);
    case 'refresh': {
      const current = new Map(action.prices.map((p) => [p.variantId, p.unitPrice]));
      return items.map((i) => {
        const price = current.get(i.variantId);
        return price !== undefined && Number.isFinite(price) && price >= 0 ? { ...i, price } : i;
      });
    }
    case 'clear':
      return [];
  }
}

export function cartTotals(items: CartItem[]): { count: number; total: number } {
  return {
    count: items.reduce((sum, i) => sum + i.qty, 0),
    total: items.reduce((sum, i) => sum + i.price * i.qty, 0),
  };
}

const text = (v: unknown, max: number): v is string => typeof v === 'string' && v.length > 0 && v.length <= max;

/** Reads the saved cart defensively: anything that does not look right is dropped. */
export function parseStoredCart(raw: string | null): CartItem[] {
  if (!raw) return [];
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(data)) return [];
  const seen = new Set<string>();
  const items: CartItem[] = [];
  for (const row of data.slice(0, MAX_LINES)) {
    if (typeof row !== 'object' || row === null) continue;
    const r = row as Record<string, unknown>;
    const { variantId, productId, slug, name, variantLabel, image, price, qty } = r;
    if (
      !text(variantId, 64) ||
      !text(productId, 64) ||
      !text(slug, 100) ||
      !text(name, 200) ||
      !text(variantLabel, 100) ||
      !text(image, 500) ||
      !(image.startsWith('/') || image.startsWith('https://') || image.startsWith('http://')) ||
      typeof price !== 'number' ||
      !Number.isFinite(price) ||
      price < 0 ||
      price > 10_000_000 ||
      typeof qty !== 'number' ||
      !Number.isInteger(qty) ||
      qty < 1
    ) {
      continue;
    }
    if (seen.has(variantId)) continue;
    seen.add(variantId);
    items.push({ variantId, productId, slug, name, variantLabel, price, image, qty: Math.min(qty, MAX_QTY) });
  }
  return items;
}

export function serializeCart(items: CartItem[]): string {
  return JSON.stringify(items);
}
