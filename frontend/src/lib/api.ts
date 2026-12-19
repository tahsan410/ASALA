import { ApiError, serverDetail } from './apiError.ts';
import { parseCategoryList, parseProductDetail, parseProductPage } from './catalogTypes.ts';
import type { Category, ProductDetail, ProductPage, SortKey } from './catalogTypes.ts';
import { parseCheckoutOptions, parseOrderConfirmation } from './checkoutTypes.ts';
import type { CheckoutOptions, CheckoutPayload, OrderConfirmation } from './checkoutTypes.ts';
import { API_BASE_URL } from './config.ts';

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export type ProductQuery = {
  category?: string | null;
  q?: string | null;
  sort?: SortKey;
  limit?: number;
  offset?: number;
};

type Params = Record<string, string | number | null | undefined>;

export function buildUrl(baseUrl: string, path: string, params: Params = {}): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === '') continue;
    search.set(key, String(value));
  }
  const query = search.toString();
  return `${baseUrl}${path}${query ? `?${query}` : ''}`;
}

/** Render's free tier needs up to a minute to wake up, so the timeout is generous. */
const DEFAULT_TIMEOUT_MS = 45_000;

export function createApiClient(options: { baseUrl: string; fetchImpl?: FetchLike; timeoutMs?: number }) {
  const { baseUrl } = options;
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const doFetch: FetchLike = options.fetchImpl ?? ((input, init) => fetch(input, init));

  async function exchange(method: 'GET' | 'POST', path: string, options: { params?: Params; body?: unknown } = {}): Promise<{ status: number; data: unknown }> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const headers: Record<string, string> = { Accept: 'application/json' };
      const init: RequestInit = { method, headers, signal: controller.signal };
      if (options.body !== undefined) {
        // JSON bodies make browsers on another address send a permission check first (CORS preflight): the
        // backend allows exactly POST + Content-Type for that. GET requests still send only Accept.
        headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(options.body);
      }
      let response: Response;
      try {
        response = await doFetch(buildUrl(baseUrl, path, options.params), init);
      } catch {
        throw controller.signal.aborted
          ? new ApiError('timeout', 'The server took too long to answer')
          : new ApiError('network', 'Could not reach the server');
      }
      let data: unknown;
      try {
        data = await response.json();
      } catch {
        if (controller.signal.aborted) throw new ApiError('timeout', 'The server took too long to answer');
        if (!response.ok) throw new ApiError('http', `The server answered ${response.status}`, response.status);
        throw new ApiError('parse', 'The server did not send valid JSON');
      }
      if (!response.ok) {
        const body = typeof data === 'object' && data !== null && !Array.isArray(data) ? (data as Record<string, unknown>) : null;
        const code = body && typeof body.code === 'string' ? body.code : null;
        throw new ApiError('http', serverDetail(body, `The server answered ${response.status}`), response.status, code, body);
      }
      return { status: response.status, data };
    } finally {
      clearTimeout(timer);
    }
  }

  const getJson = async (path: string, params?: Params): Promise<unknown> => (await exchange('GET', path, { params })).data;

  return {
    async categories(): Promise<Category[]> {
      return parseCategoryList(await getJson('/api/categories'));
    },
    async products(query: ProductQuery = {}): Promise<ProductPage> {
      return parseProductPage(
        await getJson('/api/products', {
          category: query.category,
          q: query.q,
          sort: query.sort && query.sort !== 'featured' ? query.sort : undefined,
          limit: query.limit,
          offset: query.offset,
        }),
      );
    },
    async product(slug: string): Promise<ProductDetail> {
      return parseProductDetail(await getJson(`/api/products/${encodeURIComponent(slug)}`));
    },
    async checkoutOptions(): Promise<CheckoutOptions> {
      return parseCheckoutOptions(await getJson('/api/checkout/options'));
    },
    /**
     * Places a guest order. `created` is false when the server recognised the same checkout attempt (same
     * idempotency key) and sent back the order that already exists. A timeout is safe to retry for that reason.
     */
    async placeOrder(payload: CheckoutPayload): Promise<{ confirmation: OrderConfirmation; created: boolean }> {
      const { status, data } = await exchange('POST', '/api/checkout/orders', { body: payload });
      return { confirmation: parseOrderConfirmation(data), created: status === 201 };
    },
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;

export const api: ApiClient = createApiClient({ baseUrl: API_BASE_URL });
