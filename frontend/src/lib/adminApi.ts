// The admin API.
//
// Every call carries the bearer token in the `Authorization` header. The token
// is read from the session at the moment of the call (see `currentSessionToken`
// below), so a sign-in or a sign-out that happens while the page is open is
// picked up immediately. The token is never put into a URL, a query string or
// a log line.

import { ApiError, serverDetail } from './apiError.ts';
import { loadSession } from './adminSession.ts';
import { API_BASE_URL } from './config.ts';
import { parseImage, parseImageList, parseStaff, parseStaffList, parseStaffMember, parsePermissionUpdate, type AdminImage, type AdminImageList, type AdminStaff, type AdminStaffList, type AdminStaffMember, type AdminPermissionUpdate } from './adminTypes.ts';
import { parsePermissionCatalogue, type PermissionCatalogue } from './adminPermissions.ts';
import {
  parseAdminCategoryList,
  parseAdminProduct,
  parseAdminProductList,
  parseAdminProductState,
  parseAdminStockAdjustment,
  type AdminCategoryList,
  type AdminProduct,
  type AdminProductCreateInput,
  type AdminProductList,
  type AdminProductState,
  type AdminProductUpdateInput,
  type AdminStockAdjustment,
  type AdminStockAdjustmentInput,
  type AdminVariantCreateInput,
  type AdminVariantUpdateInput,
} from './adminProductTypes.ts';
import {
  parseAdminCategory,
  parseAdminCategoryManagerList,
  parseAdminCategoryState,
  type AdminCategory,
  type AdminCategoryCreateInput,
  type AdminCategoryManagerList,
  type AdminCategoryUpdateInput,
} from './adminCategoryTypes.ts';
import {
  parseAdminOrder,
  parseAdminOrderList,
  type AdminOrder,
  type AdminOrderFilters,
  type AdminOrderList,
  type AdminOrderStatus,
} from './adminOrderTypes.ts';
import {
  parseOrderActionResult,
  type AdminCancelReason,
  type OrderActionResult,
} from './adminOrderActionTypes.ts';

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

/** The server refuses a picture above this size; the browser refuses it too. */
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

/** The same formats the server accepts. */
export const ACCEPTED_IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/webp'] as const;

export const ACCEPTED_IMAGE_EXTENSIONS = '.jpg,.jpeg,.png,.webp';

export function acceptedImageType(file: { type?: string; name?: string }): string | null {
  const type = (file.type || '').toLowerCase();
  if ((ACCEPTED_IMAGE_TYPES as readonly string[]).includes(type)) return type;
  const name = (file.name || '').toLowerCase();
  if (name.endsWith('.jpg') || name.endsWith('.jpeg')) return 'image/jpeg';
  if (name.endsWith('.png')) return 'image/png';
  if (name.endsWith('.webp')) return 'image/webp';
  return null;
}

/** The size check the browser makes before sending anything. */
export function checkUploadSize(size: number): string | null {
  if (size <= 0) return 'ফাইলটি খালি।';
  if (size > MAX_UPLOAD_BYTES) return 'ছবিটি 10 MiB-এর বেশি হতে পারবে না।';
  return null;
}

export function createAdminApi(options: { baseUrl: string; fetchImpl?: FetchLike; token?: () => string | null }) {
  const { baseUrl } = options;
  const doFetch: FetchLike = options.fetchImpl ?? ((input, init) => fetch(input, init));
  const readToken = options.token ?? (() => null);

  async function exchange(method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, options: { body?: unknown; form?: FormData } = {}): Promise<unknown> {
    const headers: Record<string, string> = { Accept: 'application/json' };
    const token = readToken();
    if (token) headers.Authorization = `Bearer ${token}`;

    const init: RequestInit = { method, headers };
    if (options.form !== undefined) {
      // The browser sets the multipart boundary itself; Content-Type must stay unset.
      init.body = options.form;
    } else if (options.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(options.body);
    }

    let response: Response;
    try {
      response = await doFetch(`${baseUrl}${path}`, init);
    } catch {
      throw new ApiError('network', 'Could not reach the server');
    }

    let data: unknown = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const body = typeof data === 'object' && data !== null && !Array.isArray(data) ? (data as Record<string, unknown>) : null;
      const code = body && typeof body.code === 'string' ? body.code : null;
      throw new ApiError('http', serverDetail(body, `The server answered ${response.status}`), response.status, code, body);
    }
    return data;
  }

  /**
   * The answer to an order write.
   *
   * The server answers with the order's id, its number and its new state. A
   * broken answer is refused, so the screen never shows a half-read state.
   */
  function orderAction(data: unknown): OrderActionResult {
    const result = parseOrderActionResult(data);
    if (!result) throw new ApiError('parse', 'The server did not send a valid order');
    return result;
  }

  /**
   * The answer to a lifecycle change: the product as it is now.
   *
   * The server answers with the whole product, so the editor never has to
   * guess what the state is after a change.
   */
  async function productState(
    productId: string,
    action: 'activate' | 'deactivate' | 'archive',
  ): Promise<AdminProduct> {
    const state = parseAdminProductState(
      await exchange('POST', `/api/admin/products/${encodeURIComponent(productId)}/${action}`),
    );
    if (!state) throw new ApiError('parse', 'The server did not send a valid product');
    return state.product;
  }

  return {
    /** Signs in with e-mail, password and the code from the authenticator app. */
    async login(email: string, password: string, totpCode: string): Promise<{ token: string; staff: AdminStaff }> {
      const data = await exchange('POST', '/api/admin/auth/login', { body: { email, password, totpCode } });
      const raw = (typeof data === 'object' && data !== null ? data : {}) as Record<string, unknown>;
      const token = typeof raw.token === 'string' ? raw.token : '';
      const staff = parseStaff(raw.staff);
      if (!token || !staff) throw new ApiError('parse', 'The server did not send a valid session');
      return { token, staff };
    },

    /** Ends the session on the server and drops the token from the browser. */
    async logout(): Promise<void> {
      try {
        await exchange('POST', '/api/admin/auth/logout');
      } catch {
        // The token is dropped from the browser anyway.
      }
    },

    /** The signed-in staff member. Throws when the token is no longer valid. */
    async me(): Promise<AdminStaff> {
      const data = await exchange('GET', '/api/admin/auth/me');
      const staff = parseStaff(data);
      if (!staff) throw new ApiError('parse', 'The server did not send a valid staff member');
      return staff;
    },

    /**
     * The products that may get a picture.
     *
     * This is the public catalogue list: it is read-only and it holds the
     * product id that the admin image routes need. The admin API itself has no
     * product list, and none is added: the catalogue already answers it.
     */
    async products(): Promise<{ id: string; slug: string; name: string }[]> {
      const data = await exchange('GET', '/api/products?limit=100');
      if (typeof data !== 'object' || data === null) return [];
      const raw = data as Record<string, unknown>;
      const items = Array.isArray(raw.items) ? raw.items : [];
      return items
        .map((item) => {
          if (typeof item !== 'object' || item === null) return null;
          const row = item as Record<string, unknown>;
          const id = typeof row.id === 'string' ? row.id : '';
          const slug = typeof row.slug === 'string' ? row.slug : '';
          const name = typeof row.name === 'string' ? row.name : '';
          return id && slug ? { id, slug, name } : null;
        })
        .filter((product): product is { id: string; slug: string; name: string } => product !== null);
    },

    async images(productId: string): Promise<AdminImageList> {
      const data = await exchange('GET', `/api/admin/products/${encodeURIComponent(productId)}/images`);
      return { items: parseImageList(data) };
    },

    /** Uploads one picture. The server checks the file again. */
    async uploadImage(productId: string, file: File, altText: string | null): Promise<AdminImage> {
      const form = new FormData();
      form.append('file', file);
      if (altText && altText.trim() !== '') form.append('altText', altText.trim());
      const data = await exchange('POST', `/api/admin/products/${encodeURIComponent(productId)}/images`, { form });
      const image = parseImage(data);
      if (!image) throw new ApiError('parse', 'The server did not send a valid picture');
      return image;
    },

    async updateImage(productId: string, imageId: string, change: { altText?: string | null; sortOrder?: number; isPrimary?: boolean }): Promise<AdminImage> {
      const body: Record<string, unknown> = {};
      if (change.altText !== undefined) body.altText = change.altText;
      if (change.sortOrder !== undefined) body.sortOrder = change.sortOrder;
      if (change.isPrimary !== undefined) body.isPrimary = change.isPrimary;
      const data = await exchange('PATCH', `/api/admin/products/${encodeURIComponent(productId)}/images/${encodeURIComponent(imageId)}`, { body });
      const image = parseImage(data);
      if (!image) throw new ApiError('parse', 'The server did not send a valid picture');
      return image;
    },

    async deleteImage(productId: string, imageId: string): Promise<void> {
      await exchange('DELETE', `/api/admin/products/${encodeURIComponent(productId)}/images/${encodeURIComponent(imageId)}`);
    },

    // ---- the product manager -----------------------------------------------------------------

    /**
     * Every product, in every state.
     *
     * This is the admin list, not the catalogue: it shows drafts and archived
     * products too, so an admin can always find a product again.
     */
    async adminProducts(params: {
      search?: string;
      categoryId?: string;
      includeArchived?: boolean;
      onlyActive?: boolean;
      limit?: number;
      offset?: number;
    } = {}): Promise<AdminProductList> {
      const query = new URLSearchParams();
      if (params.search) query.set('search', params.search);
      if (params.categoryId) query.set('category_id', params.categoryId);
      if (params.includeArchived !== undefined) query.set('include_archived', String(params.includeArchived));
      if (params.onlyActive !== undefined) query.set('only_active', String(params.onlyActive));
      if (params.limit !== undefined) query.set('limit', String(params.limit));
      if (params.offset !== undefined) query.set('offset', String(params.offset));
      const suffix = query.toString();
      return parseAdminProductList(await exchange('GET', `/api/admin/products${suffix ? `?${suffix}` : ''}`));
    },
    /**
     * The categories a product may be put in.
     *
     * This is the DROPDOWN list: the active, unarchived categories only. The
     * manager list is categoryManagerList, and the two are never the same
     * thing: the dropdown is what a product may be put into, the manager list
     * is what an admin must always be able to find.
     */
    async categories(): Promise<AdminCategoryList> {
      return parseAdminCategoryList(await exchange('GET', '/api/admin/products/categories'));
    },

    // ---- the category manager -----------------------------------------------

    /**
     * Every category, including the archived ones.
     *
     * An admin must always be able to find a category again, so the archived
     * ones stay in this list, marked as archived.
     */
    async categoryManagerList(): Promise<AdminCategoryManagerList> {
      return parseAdminCategoryManagerList(
        await exchange('GET', '/api/admin/products/categories/all'),
      );
    },

    /** Creates one category. It starts active and unarchived. */
    async createCategory(input: AdminCategoryCreateInput): Promise<AdminCategory> {
      const category = parseAdminCategory(
        await exchange('POST', '/api/admin/products/categories', { body: input }),
      );
      if (!category) throw new ApiError('parse', 'The server did not send a valid category');
      return category;
    },

    /**
     * Changes one category.
     *
     * Only the fields that are present are changed. The lifecycle is not part
     * of this: an archived category refuses an ordinary edit, and only the
     * lifecycle endpoints can change isActive.
     */
    async updateCategory(
      categoryId: string,
      input: AdminCategoryUpdateInput,
    ): Promise<AdminCategory> {
      const category = parseAdminCategory(
        await exchange('PATCH', `/api/admin/products/categories/${encodeURIComponent(categoryId)}`, {
          body: input,
        }),
      );
      if (!category) throw new ApiError('parse', 'The server did not send a valid category');
      return category;
    },

    /** Shows a category on the storefront. */
    async activateCategory(categoryId: string): Promise<AdminCategory> {
      const state = parseAdminCategoryState(
        await exchange('POST', `/api/admin/products/categories/${encodeURIComponent(categoryId)}/activate`, {
          body: {},
        }),
      );
      if (!state) throw new ApiError('parse', 'The server did not send a valid category');
      return state.category;
    },

    /** Hides a category from the storefront, without archiving it. */
    async deactivateCategory(categoryId: string): Promise<AdminCategory> {
      const state = parseAdminCategoryState(
        await exchange('POST', `/api/admin/products/categories/${encodeURIComponent(categoryId)}/deactivate`, {
          body: {},
        }),
      );
      if (!state) throw new ApiError('parse', 'The server did not send a valid category');
      return state.category;
    },

    /**
     * Archives a category.
     *
     * The server refuses this with a 409 when the category still holds
     * products: they have to be moved to another category first. The row is
     * never deleted, so an archived category stays findable.
     */
    async archiveCategory(categoryId: string): Promise<AdminCategory> {
      const state = parseAdminCategoryState(
        await exchange('POST', `/api/admin/products/categories/${encodeURIComponent(categoryId)}/archive`, {
          body: {},
        }),
      );
      if (!state) throw new ApiError('parse', 'The server did not send a valid category');
      return state.category;
    },

    // ---- the order manager -------------------------------------------------------------------

    /**
     * Every order, newest first, with the search and the filters.
     *
     * This is the admin list: it shows every state, because a cancelled order
     * and a delivered order are as interesting as a pending one.
     */
    async adminOrders(params: AdminOrderFilters = {}): Promise<AdminOrderList> {
      const query = new URLSearchParams();
      if (params.search) query.set('search', params.search);
      if (params.status) query.set('status', params.status);
      if (params.zoneId) query.set('zone_id', params.zoneId);
      if (params.paymentMethod) query.set('payment_method', params.paymentMethod);
      if (params.placedFrom) query.set('placed_from', params.placedFrom);
      if (params.placedTo) query.set('placed_to', params.placedTo);
      if (params.attentionOnly !== undefined) query.set('attention_only', String(params.attentionOnly));
      if (params.limit !== undefined) query.set('limit', String(params.limit));
      if (params.offset !== undefined) query.set('offset', String(params.offset));
      const suffix = query.toString();
      return parseAdminOrderList(await exchange('GET', `/api/admin/orders${suffix ? `?${suffix}` : ''}`));
    },

    /** One order in full: the customer, the items, the payments and the events. */
    async adminOrder(orderId: string): Promise<AdminOrder> {
      const order = parseAdminOrder(await exchange('GET', `/api/admin/orders/${encodeURIComponent(orderId)}`));
      if (!order) throw new ApiError('parse', 'The server did not send a valid order');
      return order;
    },

    // ---- the order writes ---------------------------------------------------

    /**
     * Confirms one order.
     *
     * The confirmation is its own action: it needs the advance to be covered
     * by a verified payment, and it takes the stock locks. It is **not** the
     * same as verifying a payment.
     */
    async confirmOrder(orderId: string, note?: string): Promise<OrderActionResult> {
      return orderAction(
        await exchange('POST', `/api/admin/orders/${encodeURIComponent(orderId)}/confirm`, {
          body: note ? { note } : {},
        }),
      );
    },

    /** Moves one order one step along the fulfilment chain. */
    async changeOrderStatus(
      orderId: string,
      status: AdminOrderStatus,
      note?: string,
    ): Promise<OrderActionResult> {
      return orderAction(
        await exchange('POST', `/api/admin/orders/${encodeURIComponent(orderId)}/status`, {
          body: note ? { status, note } : { status },
        }),
      );
    },

    /** Cancels one order. The reason is one of the codes the server accepts. */
    async cancelOrder(
      orderId: string,
      reasonCode: AdminCancelReason,
      note?: string,
    ): Promise<OrderActionResult> {
      return orderAction(
        await exchange('POST', `/api/admin/orders/${encodeURIComponent(orderId)}/cancel`, {
          body: note ? { reasonCode, note } : { reasonCode },
        }),
      );
    },

    /** Writes an internal note. Only the staff can read it. */
    async addOrderNote(orderId: string, note: string): Promise<OrderActionResult> {
      return orderAction(
        await exchange('POST', `/api/admin/orders/${encodeURIComponent(orderId)}/notes`, {
          body: { note },
        }),
      );
    },

    /**
     * Delivers one order.
     *
     * This is what moves the stock out of the shop: the reservations are
     * consumed and the lots are taken in FIFO order. A second delivery is
     * refused by the server with `stock_already_consumed`.
     */
    async deliverOrder(orderId: string, note?: string): Promise<OrderActionResult> {
      return orderAction(
        await exchange('POST', `/api/admin/orders/${encodeURIComponent(orderId)}/deliver`, {
          body: note ? { note } : {},
        }),
      );
    },

    /** Verifies one payment. This never changes the order status by itself. */
    async verifyPayment(paymentId: string, note?: string): Promise<OrderActionResult> {
      return orderAction(
        await exchange('POST', `/api/admin/orders/payments/${encodeURIComponent(paymentId)}/verify`, {
          body: note ? { note } : {},
        }),
      );
    },

    /** Rejects one payment. The reason is what the customer is told. */
    async rejectPayment(paymentId: string, reason: string): Promise<OrderActionResult> {
      return orderAction(
        await exchange('POST', `/api/admin/orders/payments/${encodeURIComponent(paymentId)}/reject`, {
          body: { reason },
        }),
      );
    },
    /** One product, with its variants and its pictures. */
    async product(productId: string): Promise<AdminProduct> {
      const product = parseAdminProduct(await exchange('GET', `/api/admin/products/${encodeURIComponent(productId)}`));
      if (!product) throw new ApiError('parse', 'The server did not send a valid product');
      return product;
    },

    /** Create one product. It starts inactive. */
    async createProduct(input: AdminProductCreateInput): Promise<AdminProduct> {
      const product = parseAdminProduct(await exchange('POST', '/api/admin/products', { body: input }));
      if (!product) throw new ApiError('parse', 'The server did not send a valid product');
      return product;
    },

    /**
     * Change the editable fields of one product.
     *
     * The lifecycle is not part of this: an archived product refuses an
     * ordinary edit, so an edit can never bring it back.
     */
    async updateProduct(productId: string, input: AdminProductUpdateInput): Promise<AdminProduct> {
      const product = parseAdminProduct(
        await exchange('PATCH', `/api/admin/products/${encodeURIComponent(productId)}`, { body: input }),
      );
      if (!product) throw new ApiError('parse', 'The server did not send a valid product');
      return product;
    },

    /** Make one product visible on the storefront. */
    async activateProduct(productId: string): Promise<AdminProduct> {
      return productState(productId, 'activate');
    },

    /** Hide one product from the storefront. It stays in the admin. */
    async deactivateProduct(productId: string): Promise<AdminProduct> {
      return productState(productId, 'deactivate');
    },

    /** Archive one product and all of its variants. Nothing is deleted. */
    async archiveProduct(productId: string): Promise<AdminProduct> {
      return productState(productId, 'archive');
    },

    /** Add one sellable variant to a product. */
    async createVariant(productId: string, input: AdminVariantCreateInput): Promise<AdminProduct> {
      const product = parseAdminProduct(
        await exchange('POST', `/api/admin/products/${encodeURIComponent(productId)}/variants`, { body: input }),
      );
      if (!product) throw new ApiError('parse', 'The server did not send a valid product');
      return product;
    },

    /** Change one variant. A price change is written to the price history. */
    async updateVariant(productId: string, variantId: string, input: AdminVariantUpdateInput): Promise<AdminProduct> {
      const product = parseAdminProduct(
        await exchange('PATCH', `/api/admin/products/${encodeURIComponent(productId)}/variants/${encodeURIComponent(variantId)}`, {
          body: input,
        }),
      );
      if (!product) throw new ApiError('parse', 'The server did not send a valid product');
      return product;
    },

    /**
     * Archive one variant. The row is never deleted.
     *
     * The answer is the product as it is now, so the editor stays in step with
     * the server.
     */
    async archiveVariant(productId: string, variantId: string): Promise<AdminProduct> {
      const state = parseAdminProductState(
        await exchange('DELETE', `/api/admin/products/${encodeURIComponent(productId)}/variants/${encodeURIComponent(variantId)}`),
      );
      if (!state) throw new ApiError('parse', 'The server did not send a valid product');
      return state.product;
    },

    /**
     * Change the stock of one variant.
     *
     * The stock is a FIFO ledger: the browser says how much moves and which
     * way, and the server works out which lots are used.
     */
    async adjustStock(
      productId: string,
      variantId: string,
      input: AdminStockAdjustmentInput,
    ): Promise<AdminStockAdjustment> {
      const adjustment = parseAdminStockAdjustment(
        await exchange('POST', `/api/admin/products/${encodeURIComponent(productId)}/variants/${encodeURIComponent(variantId)}/stock-adjustments`, {
          body: input,
        }),
      );
      if (!adjustment) throw new ApiError('parse', 'The server did not send a valid adjustment');
      return adjustment;
    },

    // ---- the staff area (Owner only) ------------------------------------------------------

    /** Every staff member and the permissions they hold. */
    async staff(): Promise<AdminStaffList> {
      const data = await exchange('GET', '/api/admin/staff');
      return parseStaffList(data);
    },

    /** The permission catalogue and the convenience groups. */
    async permissions(): Promise<PermissionCatalogue> {
      const data = await exchange('GET', '/api/admin/staff/permissions');
      return parsePermissionCatalogue(data);
    },

    /** Creates one Admin or Staff account. The password is not set here. */
    async createStaff(input: { email: string; fullName: string; permissions: string[] }): Promise<AdminStaffMember> {
      const data = await exchange('POST', '/api/admin/staff', { body: input });
      const member = parseStaffMember(data);
      if (!member) throw new ApiError('parse', 'The server did not send a valid staff member');
      return member;
    },

    /** Replaces the whole permission set of one account. */
    async setStaffPermissions(staffId: string, permissions: string[]): Promise<AdminPermissionUpdate> {
      const data = await exchange('PUT', `/api/admin/staff/${encodeURIComponent(staffId)}/permissions`, {
        body: { permissions },
      });
      return parsePermissionUpdate(data);
    },

    /** Suspends one account. It cannot sign in while it is suspended. */
    async suspendStaff(staffId: string, reason: string): Promise<AdminStaffMember> {
      const data = await exchange('POST', `/api/admin/staff/${encodeURIComponent(staffId)}/suspend`, {
        body: { reason },
      });
      const member = parseStaffMember(data);
      if (!member) throw new ApiError('parse', 'The server did not send a valid staff member');
      return member;
    },

    /** Lifts the suspension of one account. */
    async reactivateStaff(staffId: string, reason: string): Promise<AdminStaffMember> {
      const data = await exchange('POST', `/api/admin/staff/${encodeURIComponent(staffId)}/reactivate`, {
        body: { reason },
      });
      const member = parseStaffMember(data);
      if (!member) throw new ApiError('parse', 'The server did not send a valid staff member');
      return member;
    },
  };
}

/**
 * The token of the session that is open right now.
 *
 * This is read on every call, not once at load time: the admin signs in and
 * out while the page is open, and a token that was captured at import time
 * would be missing or stale.
 */
export function currentSessionToken(): string | null {
  try {
    return loadSession()?.token ?? null;
  } catch {
    // A browser that blocks sessionStorage simply has no session.
    return null;
  }
}

export type AdminApi = ReturnType<typeof createAdminApi>;

export const adminApi: AdminApi = createAdminApi({ baseUrl: API_BASE_URL, token: currentSessionToken });
