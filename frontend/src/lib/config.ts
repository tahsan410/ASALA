/**
 * Where the API lives.
 *  - Empty (default in development): requests go to the same address as the page ("/api/..."), and the
 *    Vite dev server forwards them to the backend (see vite.config.ts). No CORS involved.
 *  - Set VITE_API_BASE_URL (for example in Cloudflare Pages) to the public API address for production.
 * The value is public by design: never put secrets in VITE_ variables.
 */
export function normalizeBaseUrl(raw: string | null | undefined): string {
  const value = (raw ?? '').trim();
  if (!value) return '';
  try {
    const url = new URL(value);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return '';
    return url.origin + url.pathname.replace(/\/+$/, '');
  } catch {
    return '';
  }
}

export const API_BASE_URL: string = normalizeBaseUrl(import.meta.env?.VITE_API_BASE_URL);
