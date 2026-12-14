// The public order-tracking client.
//
// The tracking is **public**: there is no session and no token, so this client
// is separate from the admin one. It talks to one endpoint:
//
//     POST /api/tracking/lookup
//
// Three rules shape it:
//
// * **Nothing is cached.** The answer is `Cache-Control: no-store`, and the
//   shared request cache is not used: a guest must never see an order that was
//   looked up by somebody else in the same browser.
//
// * **A refusal is a refusal, not a crash.** The server answers 404 for "these
//   details do not match" and 429 for "too many attempts". Both are ordinary
//   answers, so they are turned into a `TrackingLookup` result instead of an
//   exception. Only a real failure (no network, no JSON, 503) throws.
//
// * **The phone is normalised in the browser too**, so a customer who types
//   "01712345678" and one who types "+8801712345678" are one person, and the
//   rate limit counts them as one identifier.

import { ApiError } from './apiError.ts';
import { API_BASE_URL } from './config.ts';
import { normalizeBdPhone } from './phone.ts';
import {
  parseTrackingFailure,
  parseTrackingOrder,
  type TrackingFailureCode,
  type TrackingOrder,
} from './trackingTypes.ts';

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

/** What the tracking endpoint may answer. */
export type TrackingLookup =
  | { ok: true; order: TrackingOrder }
  | { ok: false; code: TrackingFailureCode; message: string };

/** The order number the customer types, e.g. "ASALA-000123". */
export const MAX_ORDER_NUMBER_LENGTH = 32;
/** The phone the customer types. The server allows the same range. */
export const MAX_PHONE_LENGTH = 64;

/**
 * Reads the order number the customer typed.
 *
 * The customer may type "asala-000123", "ASALA-000123" or "ASALA-123". All of
 * them are the same order, so they are all read as the bare number with the
 * prefix in the canonical shape. Anything that is not an order number gives
 * null, so the screen can refuse it before a request is sent.
 *
 * The same rule as the server (`backend/app/tracking_rules.py`): the digits
 * after the prefix are at least six long and are read as a number, so the
 * leading zeros do not matter.
 */
export function normalizeOrderNumberInput(raw: string): string | null {
  const text = raw.trim().toUpperCase();
  if (!text.startsWith('ASALA-')) return null;
  const digits = text.slice('ASALA-'.length).replace(/[\s-]/g, '');
  if (!/^[0-9]{6,}$/.test(digits)) return null;
  return `ASALA-${String(Number(digits)).padStart(6, '0')}`;
}

/**
 * Reads the phone the customer typed.
 *
 * The same rule the checkout uses, so the phone that was typed at the checkout
 * and the phone that is typed for the tracking are the same string. A phone
 * that cannot be normalised gives null.
 */
export function normalizeTrackingPhoneInput(raw: string): string | null {
  return normalizeBdPhone(raw.trim());
}

/**
 * Checks the two fields before a request is sent.
 *
 * Returns the message to show, or null when the pair may be sent.
 */
export function validateTrackingInput(
  orderNumber: string,
  phone: string,
): { orderNumber: string; phone: string } | { error: string } {
  const trimmedOrder = orderNumber.trim();
  const trimmedPhone = phone.trim();

  if (!trimmedOrder) return { error: 'tracking_error_order_required' };
  if (trimmedOrder.length > MAX_ORDER_NUMBER_LENGTH) {
    return { error: 'tracking_error_order_invalid' };
  }
  if (!trimmedPhone) return { error: 'tracking_error_phone_required' };
  if (trimmedPhone.length > MAX_PHONE_LENGTH) {
    return { error: 'tracking_error_phone_invalid' };
  }

  const normalizedOrder = normalizeOrderNumberInput(trimmedOrder);
  if (normalizedOrder === null) return { error: 'tracking_error_order_invalid' };

  const normalizedPhone = normalizeTrackingPhoneInput(trimmedPhone);
  if (normalizedPhone === null) return { error: 'tracking_error_phone_invalid' };

  return { orderNumber: normalizedOrder, phone: normalizedPhone };
}

export function createTrackingApi(options: { baseUrl: string; fetchImpl?: FetchLike }) {
  const { baseUrl } = options;
  const doFetch: FetchLike = options.fetchImpl ?? ((input, init) => fetch(input, init));

  async function lookup(orderNumber: string, phone: string): Promise<TrackingLookup> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30_000);
    try {
      const headers: Record<string, string> = {
        Accept: 'application/json',
        'Content-Type': 'application/json',
      };
      let response: Response;
      try {
        response = await doFetch(`${baseUrl}/api/tracking/lookup`, {
          method: 'POST',
          headers,
          body: JSON.stringify({ orderNumber, phone }),
          signal: controller.signal,
        });
      } catch {
        throw controller.signal.aborted
          ? new ApiError('timeout', 'The server took too long to answer')
          : new ApiError('network', 'Could not reach the server');
      }

      let data: unknown = null;
      try {
        data = await response.json();
      } catch {
        data = null;
      }

      if (response.status === 404 || response.status === 429) {
        // The two ordinary refusals. They are answers, not failures.
        const failure = parseTrackingFailure(data);
        return { ok: false, code: failure.code, message: failure.message };
      }
      if (!response.ok) {
        const body =
          typeof data === 'object' && data !== null && !Array.isArray(data)
            ? (data as Record<string, unknown>)
            : null;
        const code = body && typeof body.code === 'string' ? body.code : null;
        throw new ApiError('http', `The server answered ${response.status}`, response.status, code, body);
      }

      const order = parseTrackingOrder(data);
      if (!order) throw new ApiError('parse', 'The server did not send a valid order');
      return { ok: true, order };
    } finally {
      clearTimeout(timer);
    }
  }

  return { lookup };
}

export type TrackingApi = ReturnType<typeof createTrackingApi>;

export const trackingApi: TrackingApi = createTrackingApi({ baseUrl: API_BASE_URL });
