// Page address <-> what is shown. Pure functions (no React) so they are easy to test.
import type { SortKey } from './catalogTypes.ts';

export const SORT_OPTIONS: { value: SortKey; label: string }[] = [
  { value: 'featured', label: 'নির্বাচিত পণ্য আগে' },
  { value: 'price_asc', label: 'দাম: কম থেকে বেশি' },
  { value: 'price_desc', label: 'দাম: বেশি থেকে কম' },
  { value: 'newest', label: 'নতুন পণ্য আগে' },
];

export type Filters = { category: string | null; q: string; sort: SortKey };
export const DEFAULT_FILTERS: Filters = { category: null, q: '', sort: 'featured' };

export const MAX_QUERY_CHARS = 100;
// Same rule as the backend (SLUG_PATTERN in backend/app/catalog/util.py).
const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

export function isSlug(value: string): boolean {
  return value.length > 0 && value.length <= 100 && SLUG.test(value);
}

export function isSortKey(value: string): value is SortKey {
  return SORT_OPTIONS.some((o) => o.value === value);
}

/** What is sent to the API: single spaces, no control characters, trimmed, at most 100 characters. */
export function normalizeQuery(raw: string): string {
  // eslint-disable-next-line no-control-regex
  return raw.replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, MAX_QUERY_CHARS);
}

export function parseFilters(search: string): Filters {
  const params = new URLSearchParams(search);
  const category = params.get('category');
  const sort = params.get('sort');
  return {
    category: category !== null && isSlug(category) ? category : null,
    sort: sort !== null && isSortKey(sort) ? sort : 'featured',
    // Kept as typed (a trailing space matters while typing); only the length is limited.
    q: (params.get('q') ?? '').slice(0, MAX_QUERY_CHARS),
  };
}

/** "" or "?category=tea&q=...&sort=price_asc". Default values are left out. */
export function buildSearch(filters: Partial<Filters>): string {
  const params = new URLSearchParams();
  if (filters.category && isSlug(filters.category)) params.set('category', filters.category);
  if (filters.q && filters.q.trim() !== '') params.set('q', filters.q.slice(0, MAX_QUERY_CHARS));
  if (filters.sort && filters.sort !== 'featured') params.set('sort', filters.sort);
  const text = params.toString();
  return text ? `?${text}` : '';
}

export type Route =
  | { name: 'home' }
  | { name: 'product'; slug: string }
  | { name: 'checkout' }
  | { name: 'orderConfirmation' }
  | { name: 'tracking' }
  | { name: 'admin' }
  | { name: 'notFound' };

/** The admin area. The path is not a secret; the session token is what protects it. */
export const ADMIN_PATH = '/tfo331094';

/** The public order-tracking page. */
export const TRACKING_PATH = '/track-order';

export function matchRoute(pathname: string): Route {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  if (path === '' || path === '/') return { name: 'home' };
  if (path === '/checkout') return { name: 'checkout' };
  if (path === '/order-confirmation') return { name: 'orderConfirmation' };
  if (path === TRACKING_PATH) return { name: 'tracking' };
  if (path === ADMIN_PATH) return { name: 'admin' };
  const match = /^\/products\/([^/]+)$/.exec(path);
  if (match) {
    let slug = '';
    try {
      slug = decodeURIComponent(match[1]);
    } catch {
      return { name: 'notFound' };
    }
    return isSlug(slug) ? { name: 'product', slug } : { name: 'notFound' };
  }
  return { name: 'notFound' };
}

export function productPath(slug: string): string {
  return `/products/${encodeURIComponent(slug)}`;
}
