import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api.ts';
import { ApiError, toApiError } from './apiError.ts';
import { cached, invalidate } from './cache.ts';
import type { Category, ProductDetail, ProductPage } from './catalogTypes.ts';
import type { CheckoutOptions } from './checkoutTypes.ts';
import { normalizeQuery } from './urlState.ts';
import type { Filters } from './urlState.ts';

export type Remote<T> = {
  data: T | undefined;
  error: ApiError | null;
  loading: boolean;
  /** true when loading has taken more than a few seconds (the free server may be waking up) */
  slow: boolean;
  reload: () => void;
};

type State<T> = { key: string | null; data: T | undefined; error: ApiError | null; loading: boolean };

const SLOW_AFTER_MS = 3500;

/**
 * Loads data for `key` (through the shared request cache, so the same request is never sent twice).
 * With keepPrevious the old data stays on screen while the next request is running.
 */
export function useRemote<T>(key: string | null, load: () => Promise<T>, keepPrevious = false): Remote<T> {
  const [state, setState] = useState<State<T>>({ key, data: undefined, error: null, loading: key !== null });
  const [attempt, setAttempt] = useState(0);
  const [slow, setSlow] = useState(false);
  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    if (key === null) return;
    let cancelled = false;
    setState((prev) =>
      prev.key === key && prev.loading && prev.error === null ? prev : { key, data: keepPrevious ? prev.data : undefined, error: null, loading: true },
    );
    cached(key, () => loadRef.current()).then(
      (data) => {
        if (!cancelled) setState({ key, data, error: null, loading: false });
      },
      (error: unknown) => {
        if (!cancelled) setState({ key, data: undefined, error: toApiError(error), loading: false });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [key, attempt, keepPrevious]);

  // Between a key change and the effect above, never show the answer of the previous key as the new one.
  const current: State<T> = state.key === key ? state : { key, data: keepPrevious ? state.data : undefined, error: null, loading: key !== null };

  const loading = current.loading;
  useEffect(() => {
    if (!loading) {
      setSlow(false);
      return;
    }
    const timer = window.setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [loading, key]);

  const reload = useCallback(() => {
    if (key !== null) invalidate(key);
    setAttempt((n) => n + 1);
  }, [key]);

  return { data: current.data, error: current.error, loading, slow, reload };
}

export function useDebounced<T>(value: T, delayMs = 300): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}

export function useCategories(): Remote<Category[]> {
  return useRemote('categories', () => api.categories());
}

// The storefront has no "next page" button yet, so it asks for the most the API allows (100).
const PRODUCT_LIMIT = 100;

export function useProducts(filters: Filters): Remote<ProductPage> {
  const q = normalizeQuery(useDebounced(filters.q, 300)); // wait until the visitor pauses typing
  const { category, sort } = filters;
  const key = `products|${category ?? ''}|${q}|${sort}`;
  return useRemote(key, () => api.products({ category, q, sort, limit: PRODUCT_LIMIT }), true);
}

export function useCheckoutOptions(): Remote<CheckoutOptions> {
  return useRemote('checkout-options', () => api.checkoutOptions());
}

export function useProduct(slug: string): Remote<ProductDetail> {
  return useRemote(`product|${slug}`, () => api.product(slug));
}

/** Sets the browser tab title and description for a page, and puts the old ones back when leaving it. */
export function usePageMeta(title: string | null, description: string | null): void {
  useEffect(() => {
    const previousTitle = document.title;
    const meta = document.querySelector<HTMLMetaElement>('meta[name="description"]');
    const previousDescription = meta ? meta.content : null;
    if (title) document.title = title;
    if (meta && description) meta.content = description;
    return () => {
      document.title = previousTitle;
      if (meta && previousDescription !== null) meta.content = previousDescription;
    };
  }, [title, description]);
}
