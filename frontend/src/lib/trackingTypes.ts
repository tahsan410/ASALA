// The shapes of the public order-tracking API.
//
// This is the **public** view of an order, and it is deliberately a different
// shape from the admin one (`adminOrderTypes.ts`). The admin answer carries the
// customer's name, phone, full address and the TrxID, because the person
// answering the phone needs them. The public answer carries none of that: a
// guest who proves the order number and the phone sees the status, the items,
// the money and the zone.
//
// The parser is an **allow-list**: it copies the named fields out of the answer
// and never carries the rest. A field the server did not name cannot reach the
// screen, so a new private field on the server cannot leak by accident.

/** The advance state of a tracked order. */
export type TrackingAdvanceStatus = 'advance_met' | 'advance_outstanding';

export type TrackingItem = {
  productName: string;
  variantLabel: string;
  quantity: number;
  unitPrice: number;
  lineTotal: number;
};

/** What a guest sees after a successful lookup. */
export type TrackingOrder = {
  orderNumber: string;
  status: string;
  placedAt: string;
  deliveryZoneName: string;
  shipDistrict: string;
  shipArea: string;
  items: TrackingItem[];
  subtotal: number;
  discountTotal: number;
  deliveryCharge: number;
  total: number;
  advanceRequired: number;
  balanceDueOnDelivery: number;
  advanceStatus: TrackingAdvanceStatus;
};

/**
 * The codes the server may answer with when a lookup does not succeed.
 *
 * - `order_not_found` - the details did not match. The server never says
 *   *which* part was wrong, so the two cases are the same answer.
 * - `rate_limited` - too many failed attempts for this identifier.
 */
export type TrackingFailureCode = 'order_not_found' | 'rate_limited';

function asObject(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function asNumber(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

/**
 * The fields the public answer may carry.
 *
 * Anything not in this list is dropped by the parser, whatever the server
 * sends. The list mirrors `PUBLIC_TRACKING_FIELDS` in
 * `backend/app/admin/orders_rules.py`.
 */
export const PUBLIC_TRACKING_FIELDS: readonly string[] = [
  'orderNumber',
  'status',
  'placedAt',
  'deliveryZoneName',
  'shipDistrict',
  'shipArea',
  'items',
  'subtotal',
  'discountTotal',
  'deliveryCharge',
  'total',
  'advanceRequired',
  'balanceDueOnDelivery',
  'advanceStatus',
];

/**
 * The fields a public answer must never carry.
 *
 * The server already refuses to send them. This list is the browser's own
 * belt-and-braces check: if one of these names ever shows up in the answer, the
 * whole answer is refused rather than shown.
 */
export const FORBIDDEN_PUBLIC_FIELDS: readonly string[] = [
  'contactName',
  'contactPhone',
  'contactEmail',
  'shipRecipientName',
  'shipPhone',
  'shipAddressLine',
  'shipNotes',
  'gatewayTxnId',
  'trxId',
  'payerNumberLast4',
  'trackingTokenHash',
  'idempotencyKey',
  'requestHash',
  'ip',
  'identifierHash',
  'addressHash',
];

/** True when the answer holds a field that must never be shown to a guest. */
export function holdsForbiddenField(data: unknown): boolean {
  const raw = asObject(data);
  return FORBIDDEN_PUBLIC_FIELDS.some((field) => field in raw);
}

/** Reads one tracked order. An odd answer gives null, so nothing is shown. */
export function parseTrackingOrder(data: unknown): TrackingOrder | null {
  if (holdsForbiddenField(data)) return null;
  const raw = asObject(data);
  const orderNumber = asString(raw.orderNumber);
  if (!orderNumber) return null;

  const advanceStatus = asString(raw.advanceStatus);

  return {
    orderNumber,
    status: asString(raw.status),
    placedAt: asString(raw.placedAt),
    deliveryZoneName: asString(raw.deliveryZoneName),
    shipDistrict: asString(raw.shipDistrict),
    shipArea: asString(raw.shipArea),
    items: Array.isArray(raw.items)
      ? raw.items.map((entry) => {
          const item = asObject(entry);
          return {
            productName: asString(item.productName),
            variantLabel: asString(item.variantLabel),
            quantity: asNumber(item.quantity),
            unitPrice: asNumber(item.unitPrice),
            lineTotal: asNumber(item.lineTotal),
          };
        })
      : [],
    subtotal: asNumber(raw.subtotal),
    discountTotal: asNumber(raw.discountTotal),
    deliveryCharge: asNumber(raw.deliveryCharge),
    total: asNumber(raw.total),
    advanceRequired: asNumber(raw.advanceRequired),
    balanceDueOnDelivery: asNumber(raw.balanceDueOnDelivery),
    advanceStatus: advanceStatus === 'advance_met' ? 'advance_met' : 'advance_outstanding',
  };
}

/**
 * Reads the refusal of a lookup.
 *
 * The server sends the code inside the `detail` object of its error answer.
 * An answer without a code is read as `order_not_found`, because that is the
 * generic answer and the safe one to show.
 */
export function parseTrackingFailure(data: unknown): { code: TrackingFailureCode; message: string } {
  const raw = asObject(data);
  const detail = asObject(raw.detail ?? raw);
  const code = asString(detail.code);
  const message = asString(detail.message);
  return {
    code: code === 'rate_limited' ? 'rate_limited' : 'order_not_found',
    message,
  };
}
