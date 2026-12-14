// The shapes of the admin order API. camelCase on the wire, like the catalogue API.
//
// The admin order answer holds the customer's name, phone, address and the
// payment details. That is exactly what the person answering the phone needs,
// and exactly what must never reach the public tracking answer. The two
// shapes live in two different files on purpose: this one is the admin view.
//
// Nothing here is a secret: the bearer token lives in `adminSession.ts` and is
// never written into these types, a log or a URL.

export type AdminOrderStatus =
  | 'pending'
  | 'confirmed'
  | 'processing'
  | 'ready_for_dispatch'
  | 'shipped'
  | 'out_for_delivery'
  | 'delivered'
  | 'cancelled'
  | 'returned'
  | 'refunded';

export type AdminPaymentStatus = 'awaiting_verification' | 'verified' | 'rejected' | 'expired';

/** One row of the admin order list. */
export type AdminOrderListItem = {
  id: string;
  orderNumber: string;
  status: AdminOrderStatus;
  placedAt: string;
  customerName: string | null;
  customerPhone: string | null;
  deliveryZoneName: string;
  shipDistrict: string | null;
  shipArea: string | null;
  itemCount: number;
  totalQuantity: number;
  subtotal: number;
  discountTotal: number;
  deliveryCharge: number;
  total: number;
  paymentMethod: string;
  advanceRequired: number;
  balanceDueOnDelivery: number;
  /** True when the verified payment already covers the advance. */
  advanceRequirementMet: boolean;
  verifiedPaymentAmount: number;
  hasActivePayment: boolean;
  attentionFlaggedAt: string | null;
};

export type AdminOrderList = {
  items: AdminOrderListItem[];
  total: number;
  limit: number;
  offset: number;
};

export type AdminOrderContact = {
  name: string | null;
  phone: string | null;
  email: string | null;
};

export type AdminOrderDelivery = {
  recipientName: string | null;
  phone: string | null;
  district: string | null;
  area: string | null;
  addressLine: string | null;
  notes: string | null;
  zoneName: string;
};

export type AdminOrderItem = {
  id: string;
  variantId: string;
  productName: string;
  variantLabel: string;
  sku: string;
  netWeightG: number;
  unitPrice: number;
  quantity: number;
  lineDiscount: number;
  lineTotal: number;
};

export type AdminOrderPayment = {
  id: string;
  method: string;
  purpose: string;
  kind: string;
  amount: number;
  status: AdminPaymentStatus;
  /** The public TrxID. Only the admin answer carries it. */
  gatewayTxnId: string | null;
  payerNumberLast4: string | null;
  verifiedAt: string | null;
  rejectedReason: string | null;
  createdAt: string;
};

export type AdminOrderEvent = {
  id: string;
  eventType: string;
  fromStatus: string | null;
  toStatus: string | null;
  actor: string;
  note: string | null;
  createdAt: string;
};

export type AdminOrderNote = {
  id: string;
  note: string;
  staffName: string;
  createdAt: string;
};

export type AdminOrderReservation = {
  id: string;
  orderItemId: string;
  variantId: string;
  quantity: number;
  status: string;
};

export type AdminOrderShipment = {
  id: string;
  status: string;
  courierName: string | null;
  trackingRef: string | null;
  codAmountToCollect: number;
};

/** One order in full. */
export type AdminOrder = {
  id: string;
  orderNumber: string;
  status: AdminOrderStatus;
  placedAt: string;
  paymentMethod: string;
  contact: AdminOrderContact;
  delivery: AdminOrderDelivery;
  items: AdminOrderItem[];
  subtotal: number;
  discountTotal: number;
  deliveryCharge: number;
  total: number;
  advanceRequired: number;
  balanceDueOnDelivery: number;
  advanceRequirementMet: boolean;
  verifiedPaymentAmount: number;
  hasActivePayment: boolean;
  confirmedAt: string | null;
  confirmedByStaffId: string | null;
  confirmedVia: string | null;
  attentionFlaggedAt: string | null;
  attentionReason: string | null;
  cancelledAt: string | null;
  cancelReasonCode: string | null;
  cancelNote: string | null;
  payments: AdminOrderPayment[];
  events: AdminOrderEvent[];
  notes: AdminOrderNote[];
  reservations: AdminOrderReservation[];
  shipment: AdminOrderShipment | null;
};

/** The filters of the admin order list. */
export type AdminOrderFilters = {
  search?: string;
  status?: AdminOrderStatus;
  zoneId?: string;
  paymentMethod?: string;
  placedFrom?: string;
  placedTo?: string;
  attentionOnly?: boolean;
  limit?: number;
  offset?: number;
};

const ORDER_STATUSES: readonly string[] = [
  'pending',
  'confirmed',
  'processing',
  'ready_for_dispatch',
  'shipped',
  'out_for_delivery',
  'delivered',
  'cancelled',
  'returned',
  'refunded',
];

const PAYMENT_STATUSES: readonly string[] = ['awaiting_verification', 'verified', 'rejected', 'expired'];

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function asNullableString(value: unknown): string | null {
  return typeof value === 'string' ? value : null;
}

function asNumber(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

function asBoolean(value: unknown): boolean {
  return value === true;
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === 'string');
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function asObject(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

/** True when the server named an order status this browser does not know. */
export function isKnownOrderStatus(value: unknown): value is AdminOrderStatus {
  return typeof value === 'string' && ORDER_STATUSES.includes(value);
}

/** Reads one list row. An odd row gives null, so the caller can skip it. */
export function parseAdminOrderListItem(data: unknown): AdminOrderListItem | null {
  const raw = asObject(data);
  const id = asString(raw.id);
  const orderNumber = asString(raw.orderNumber);
  if (!id || !orderNumber) return null;
  return {
    id,
    orderNumber,
    status: isKnownOrderStatus(raw.status) ? raw.status : 'pending',
    placedAt: asString(raw.placedAt),
    customerName: asNullableString(raw.customerName),
    customerPhone: asNullableString(raw.customerPhone),
    deliveryZoneName: asString(raw.deliveryZoneName),
    shipDistrict: asNullableString(raw.shipDistrict),
    shipArea: asNullableString(raw.shipArea),
    itemCount: asNumber(raw.itemCount),
    totalQuantity: asNumber(raw.totalQuantity),
    subtotal: asNumber(raw.subtotal),
    discountTotal: asNumber(raw.discountTotal),
    deliveryCharge: asNumber(raw.deliveryCharge),
    total: asNumber(raw.total),
    paymentMethod: asString(raw.paymentMethod),
    advanceRequired: asNumber(raw.advanceRequired),
    balanceDueOnDelivery: asNumber(raw.balanceDueOnDelivery),
    advanceRequirementMet: asBoolean(raw.advanceRequirementMet),
    verifiedPaymentAmount: asNumber(raw.verifiedPaymentAmount),
    hasActivePayment: asBoolean(raw.hasActivePayment),
    attentionFlaggedAt: asNullableString(raw.attentionFlaggedAt),
  };
}

/** Reads the answer of the admin order list. */
export function parseAdminOrderList(data: unknown): AdminOrderList {
  const raw = asObject(data);
  return {
    items: asArray(raw.items)
      .map(parseAdminOrderListItem)
      .filter((item): item is AdminOrderListItem => item !== null),
    total: asNumber(raw.total),
    limit: asNumber(raw.limit),
    offset: asNumber(raw.offset),
  };
}

/** Reads one order in full. */
export function parseAdminOrder(data: unknown): AdminOrder | null {
  const raw = asObject(data);
  const id = asString(raw.id);
  const orderNumber = asString(raw.orderNumber);
  if (!id || !orderNumber) return null;

  const contact = asObject(raw.contact);
  const delivery = asObject(raw.delivery);

  return {
    id,
    orderNumber,
    status: isKnownOrderStatus(raw.status) ? raw.status : 'pending',
    placedAt: asString(raw.placedAt),
    paymentMethod: asString(raw.paymentMethod),
    contact: {
      name: asNullableString(contact.name),
      phone: asNullableString(contact.phone),
      email: asNullableString(contact.email),
    },
    delivery: {
      recipientName: asNullableString(delivery.recipientName),
      phone: asNullableString(delivery.phone),
      district: asNullableString(delivery.district),
      area: asNullableString(delivery.area),
      addressLine: asNullableString(delivery.addressLine),
      notes: asNullableString(delivery.notes),
      zoneName: asString(delivery.zoneName),
    },
    items: asArray(raw.items).map((item) => {
      const row = asObject(item);
      return {
        id: asString(row.id),
        variantId: asString(row.variantId),
        productName: asString(row.productName),
        variantLabel: asString(row.variantLabel),
        sku: asString(row.sku),
        netWeightG: asNumber(row.netWeightG),
        unitPrice: asNumber(row.unitPrice),
        quantity: asNumber(row.quantity),
        lineDiscount: asNumber(row.lineDiscount),
        lineTotal: asNumber(row.lineTotal),
      };
    }),
    subtotal: asNumber(raw.subtotal),
    discountTotal: asNumber(raw.discountTotal),
    deliveryCharge: asNumber(raw.deliveryCharge),
    total: asNumber(raw.total),
    advanceRequired: asNumber(raw.advanceRequired),
    balanceDueOnDelivery: asNumber(raw.balanceDueOnDelivery),
    advanceRequirementMet: asBoolean(raw.advanceRequirementMet),
    verifiedPaymentAmount: asNumber(raw.verifiedPaymentAmount),
    hasActivePayment: asBoolean(raw.hasActivePayment),
    confirmedAt: asNullableString(raw.confirmedAt),
    confirmedByStaffId: asNullableString(raw.confirmedByStaffId),
    confirmedVia: asNullableString(raw.confirmedVia),
    attentionFlaggedAt: asNullableString(raw.attentionFlaggedAt),
    attentionReason: asNullableString(raw.attentionReason),
    cancelledAt: asNullableString(raw.cancelledAt),
    cancelReasonCode: asNullableString(raw.cancelReasonCode),
    cancelNote: asNullableString(raw.cancelNote),
    payments: asArray(raw.payments).map((item) => {
      const row = asObject(item);
      const status = asString(row.status);
      return {
        id: asString(row.id),
        method: asString(row.method),
        purpose: asString(row.purpose),
        kind: asString(row.kind),
        amount: asNumber(row.amount),
        status: (PAYMENT_STATUSES.includes(status) ? status : 'awaiting_verification') as AdminPaymentStatus,
        gatewayTxnId: asNullableString(row.gatewayTxnId),
        payerNumberLast4: asNullableString(row.payerNumberLast4),
        verifiedAt: asNullableString(row.verifiedAt),
        rejectedReason: asNullableString(row.rejectedReason),
        createdAt: asString(row.createdAt),
      };
    }),
    events: asArray(raw.events).map((item) => {
      const row = asObject(item);
      return {
        id: asString(row.id),
        eventType: asString(row.eventType),
        fromStatus: asNullableString(row.fromStatus),
        toStatus: asNullableString(row.toStatus),
        actor: asString(row.actor),
        note: asNullableString(row.note),
        createdAt: asString(row.createdAt),
      };
    }),
    notes: asArray(raw.notes).map((item) => {
      const row = asObject(item);
      return {
        id: asString(row.id),
        note: asString(row.note),
        staffName: asString(row.staffName),
        createdAt: asString(row.createdAt),
      };
    }),
    reservations: asArray(raw.reservations).map((item) => {
      const row = asObject(item);
      return {
        id: asString(row.id),
        orderItemId: asString(row.orderItemId),
        variantId: asString(row.variantId),
        quantity: asNumber(row.quantity),
        status: asString(row.status),
      };
    }),
    shipment: raw.shipment
      ? (() => {
          const row = asObject(raw.shipment);
          return {
            id: asString(row.id),
            status: asString(row.status),
            courierName: asNullableString(row.courierName),
            trackingRef: asNullableString(row.trackingRef),
            codAmountToCollect: asNumber(row.codAmountToCollect),
          };
        })()
      : null,
  };
}
