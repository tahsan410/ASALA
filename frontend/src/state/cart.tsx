import { createContext, useCallback, useContext, useEffect, useMemo, useReducer, useState, type ReactNode } from 'react';
import { STORAGE_KEY, cartReducer, cartTotals, parseStoredCart, serializeCart, type CartItem, type CartItemInput } from '../lib/cartModel.ts';

// The cart lives in this browser only (localStorage). Prices shown here are a snapshot for display:
// the server must recalculate everything at checkout.
function load(): CartItem[] {
  try {
    return parseStoredCart(window.localStorage.getItem(STORAGE_KEY));
  } catch {
    return [];
  }
}

type CartApi = {
  lines: CartItem[];
  count: number;
  total: number;
  isOpen: boolean;
  add: (item: CartItemInput) => void;
  inc: (variantId: string) => void;
  dec: (variantId: string) => void;
  remove: (variantId: string) => void;
  setQty: (variantId: string, qty: number) => void;
  refreshPrices: (prices: { variantId: string; unitPrice: number }[]) => void;
  clear: () => void;
  open: () => void;
  close: () => void;
};

const CartContext = createContext<CartApi | null>(null);

export function CartProvider({ children }: { children: ReactNode }) {
  const [lines, dispatch] = useReducer(cartReducer, [] as CartItem[], load);
  const [isOpen, setOpen] = useState(false);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, serializeCart(lines));
    } catch {
      /* private mode or storage full: the cart still works for this visit */
    }
  }, [lines]);

  const add = useCallback((item: CartItemInput) => dispatch({ type: 'add', item }), []);
  const inc = useCallback((variantId: string) => dispatch({ type: 'inc', variantId }), []);
  const dec = useCallback((variantId: string) => dispatch({ type: 'dec', variantId }), []);
  const remove = useCallback((variantId: string) => dispatch({ type: 'remove', variantId }), []);
  const setQty = useCallback((variantId: string, qty: number) => dispatch({ type: 'set', variantId, qty }), []);
  const refreshPrices = useCallback((prices: { variantId: string; unitPrice: number }[]) => dispatch({ type: 'refresh', prices }), []);
  const clear = useCallback(() => dispatch({ type: 'clear' }), []);
  const open = useCallback(() => setOpen(true), []);
  const close = useCallback(() => setOpen(false), []);

  const api = useMemo<CartApi>(() => {
    const { count, total } = cartTotals(lines);
    return { lines, count, total, isOpen, add, inc, dec, remove, setQty, refreshPrices, clear, open, close };
  }, [lines, isOpen, add, inc, dec, remove, setQty, refreshPrices, clear, open, close]);

  return <CartContext.Provider value={api}>{children}</CartContext.Provider>;
}

export function useCart(): CartApi {
  const ctx = useContext(CartContext);
  if (!ctx) throw new Error('useCart must be used inside CartProvider');
  return ctx;
}
