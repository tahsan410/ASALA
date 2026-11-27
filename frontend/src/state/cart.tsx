import { createContext, useCallback, useContext, useEffect, useMemo, useReducer, useState, type ReactNode } from 'react';
import { productById, type Product } from '../data/products';

// Only product ids and quantities are stored. Prices always come from the catalogue, never from storage.
type Lines = Record<string, number>;
type Action =
  | { type: 'add'; id: string }
  | { type: 'inc'; id: string }
  | { type: 'dec'; id: string }
  | { type: 'remove'; id: string };

const STORAGE_KEY = 'asala.cart.v1';
const MAX_QTY = 99;

function reducer(lines: Lines, action: Action): Lines {
  const qty = lines[action.id] ?? 0;
  switch (action.type) {
    case 'add':
    case 'inc':
      return { ...lines, [action.id]: Math.min(qty + 1, MAX_QTY) };
    case 'dec': {
      if (qty <= 1) return withoutKey(lines, action.id);
      return { ...lines, [action.id]: qty - 1 };
    }
    case 'remove':
      return withoutKey(lines, action.id);
  }
}

function withoutKey(lines: Lines, id: string): Lines {
  const next = { ...lines };
  delete next[id];
  return next;
}

function load(): Lines {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== 'object' || parsed === null) return {};
    const clean: Lines = {};
    for (const [id, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (productById(id) && typeof value === 'number' && Number.isInteger(value) && value > 0) {
        clean[id] = Math.min(value, MAX_QTY);
      }
    }
    return clean;
  } catch {
    return {};
  }
}

export type CartLine = { product: Product; qty: number };

type CartApi = {
  lines: CartLine[];
  count: number;
  total: number;
  isOpen: boolean;
  add: (id: string) => void;
  inc: (id: string) => void;
  dec: (id: string) => void;
  remove: (id: string) => void;
  open: () => void;
  close: () => void;
};

const CartContext = createContext<CartApi | null>(null);

export function CartProvider({ children }: { children: ReactNode }) {
  const [stored, dispatch] = useReducer(reducer, {} as Lines, load);
  const [isOpen, setOpen] = useState(false);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
    } catch {
      /* private mode or storage full: the cart still works for this visit */
    }
  }, [stored]);

  const add = useCallback((id: string) => dispatch({ type: 'add', id }), []);
  const inc = useCallback((id: string) => dispatch({ type: 'inc', id }), []);
  const dec = useCallback((id: string) => dispatch({ type: 'dec', id }), []);
  const remove = useCallback((id: string) => dispatch({ type: 'remove', id }), []);
  const open = useCallback(() => setOpen(true), []);
  const close = useCallback(() => setOpen(false), []);

  const api = useMemo<CartApi>(() => {
    const lines: CartLine[] = [];
    for (const [id, qty] of Object.entries(stored)) {
      const product = productById(id);
      if (product) lines.push({ product, qty });
    }
    const count = lines.reduce((sum, l) => sum + l.qty, 0);
    const total = lines.reduce((sum, l) => sum + l.product.price * l.qty, 0);
    return { lines, count, total, isOpen, add, inc, dec, remove, open, close };
  }, [stored, isOpen, add, inc, dec, remove, open, close]);

  return <CartContext.Provider value={api}>{children}</CartContext.Provider>;
}

export function useCart(): CartApi {
  const ctx = useContext(CartContext);
  if (!ctx) throw new Error('useCart must be used inside CartProvider');
  return ctx;
}
