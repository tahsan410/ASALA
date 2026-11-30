import { ApiError } from './apiError.ts';
import { parseCategoryList, parseProductDetail, parseProductPage } from './catalogTypes.ts';
import type { Category, ProductDetail, ProductPage, SortKey } from './catalogTypes.ts';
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

  async function getJson(path: string, params?: Params): Promise<unknown> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      let response: Response;
      try {
        // Only a safelisted header is sent, so browsers never need a CORS preflight for these GET requests.
        response = await doFetch(buildUrl(baseUrl, path, params), {
          method: 'GET',
          headers: { Accept: 'application/json' },
          signal: controller.signal,
        });
      } catch {
        throw controller.signal.aborted
          ? new ApiError('timeout', 'The server took too long to answer')
          : new ApiError('network', 'Could not reach the server');
      }
      if (!response.ok) throw new ApiError('http', `The server answered ${response.status}`, response.status);
      try {
        return await response.json();
      } catch {
        throw controller.signal.aborted
          ? new ApiError('timeout', 'The server took too long to answer')
          : new ApiError('parse', 'The server did not send valid JSON');
      }
    } finally {
      clearTimeout(timer);
    }
  }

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
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;

export const api: ApiClient = createApiClient({ baseUrl: API_BASE_URL });
