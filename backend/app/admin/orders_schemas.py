"""JSON shapes of the admin order API (camelCase on the wire).

The requests refuse unknown fields, so a browser cannot send a price, a total,
a status or a phone of its own: the money comes from the order row and the
status only ever changes through the actions the server owns.

What the admin sees and what a guest does not are two different shapes, and
they live in two different files on purpose. The admin detail shows the full
address and the TrxID, because the person answering the phone needs them. The
public tracking answer is built in `app/tracking_rules.py` and never carries
either.
"""
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.admin.orders_rules import (
    ADMIN_CANCEL_REASONS,
    ORDER_STATUSES,
    PAYMENT_METHODS,
    PAYMENT_STATUSES,
)

OrderStatus = Literal[
    "pending",
    "confirmed",
    "processing",
    "ready_for_dispatch",
    "shipped",
    "out_for_delivery",
    "delivered",
    "cancelled",
    "returned",
    "refunded",
]

PaymentMethod = Literal["cod", "bkash", "nagad"]
PaymentStatus = Literal["awaiting_verification", "verified", "rejected", "expired"]
CancelReason = Literal[
    "customer_request",
    "payment_rejected",
    "out_of_stock",
    "fraud_suspected",
    "other",
]


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class StrictRequest(ApiModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, extra="forbid", str_strip_whitespace=True
    )


# ---------------------------------------------------------------- the list


class OrderListItemOut(ApiModel):
    """One row of the admin order list.

    The row shows what an admin needs to pick the order out of a list: who it
    is, how much, how it is paid and what state it is in. The full address is
    not here; that belongs to the detail.
    """

    id: uuid.UUID
    order_number: str
    status: OrderStatus
    placed_at: datetime
    customer_name: str | None
    customer_phone: str | None
    delivery_zone_name: str
    ship_district: str | None
    ship_area: str | None
    item_count: int
    total_quantity: int
    subtotal: float
    discount_total: float
    delivery_charge: float
    total: float
    payment_method: PaymentMethod
    advance_required: float
    balance_due_on_delivery: float
    advance_requirement_met: bool
    verified_payment_amount: float
    has_active_payment: bool
    attention_flagged_at: datetime | None


class OrderListOut(ApiModel):
    items: list[OrderListItemOut]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------- the detail


class OrderContactOut(ApiModel):
    name: str | None
    phone: str | None
    email: str | None


class OrderDeliveryOut(ApiModel):
    recipient_name: str | None
    phone: str | None
    district: str | None
    area: str | None
    address_line: str | None
    notes: str | None
    zone_name: str


class OrderItemOut(ApiModel):
    """One line of the order.

    The prices are the **snapshot** prices from the moment the order was
    placed. They never change when the product's price changes, so this
    answer is the order as it was bought.
    """

    id: uuid.UUID
    variant_id: uuid.UUID
    product_name: str
    variant_label: str
    sku: str
    net_weight_g: int
    unit_price: float
    quantity: int
    line_discount: float
    line_total: float


class PaymentOut(ApiModel):
    """One payment record.

    The TrxID is here because an admin has to read it out to the customer to
    check the money arrived. It is never written to the audit log and never
    appears in a public answer.
    """

    id: uuid.UUID
    method: PaymentMethod
    purpose: str
    kind: str
    amount: float
    status: PaymentStatus
    gateway_txn_id: str | None
    payer_number_last4: str | None
    verified_at: datetime | None
    rejected_reason: str | None
    created_at: datetime


class OrderEventOut(ApiModel):
    """One entry of the order's history."""

    id: uuid.UUID
    event_type: str
    from_status: str | None
    to_status: str | None
    actor: str
    note: str | None
    created_at: datetime


class OrderNoteOut(ApiModel):
    id: uuid.UUID
    note: str
    staff_name: str
    created_at: datetime


class OrderReservationOut(ApiModel):
    """One reservation: the stock that is held for this order."""

    id: uuid.UUID
    order_item_id: uuid.UUID
    variant_id: uuid.UUID
    quantity: int
    status: str


class OrderShipmentOut(ApiModel):
    """The shipment of the order, when there is one.

    M8 does not write shipments (that is `shipments.manage`, still reserved),
    so this is empty for now. The shape is here so that the answer does not
    have to change shape when the shipment work arrives.
    """

    id: uuid.UUID
    status: str
    courier_name: str | None
    tracking_ref: str | None
    cod_amount_to_collect: float


class OrderDetailOut(ApiModel):
    """The whole order, as the admin sees it."""

    id: uuid.UUID
    order_number: str
    status: OrderStatus
    placed_at: datetime
    payment_method: PaymentMethod
    contact: OrderContactOut
    delivery: OrderDeliveryOut
    items: list[OrderItemOut]
    subtotal: float
    discount_total: float
    delivery_charge: float
    total: float
    advance_required: float
    balance_due_on_delivery: float
    advance_requirement_met: bool
    verified_payment_amount: float
    has_active_payment: bool
    confirmed_at: datetime | None
    confirmed_by_staff_id: uuid.UUID | None
    confirmed_via: str | None
    attention_flagged_at: datetime | None
    attention_reason: str | None
    cancelled_at: datetime | None
    cancel_reason_code: str | None
    cancel_note: str | None
    payments: list[PaymentOut]
    events: list[OrderEventOut]
    notes: list[OrderNoteOut]
    reservations: list[OrderReservationOut]
    shipment: OrderShipmentOut | None


# ---------------------------------------------------------------- the lookup


class OrderLookupOut(ApiModel):
    """One order, found by its public number.

    A thin answer: the id and the number, so the browser can open the detail.
    """

    id: uuid.UUID
    order_number: str
    status: OrderStatus


# ---------------------------------------------------------------- the filters


class OrderFilters(ApiModel):
    """The filters of the admin order list, already validated.

    The search text is limited so a request cannot ask the database for
    everything with an unbounded pattern.
    """

    search: str | None = None
    status: str | None = None
    zone_id: uuid.UUID | None = None
    payment_method: str | None = None
    placed_from: datetime | None = None
    placed_to: datetime | None = None
    attention_only: bool = False
    limit: int = 50
    offset: int = 0


class OrderSearchRequest(StrictRequest):
    """The search text of the order list, as it arrives."""

    search: str | None = Field(default=None, max_length=100)


# ---------------------------------------------------------------- the requests


class ConfirmOrderRequest(StrictRequest):
    """A confirmation. It carries no amount and no status."""

    note: str | None = Field(default=None, max_length=500)


class ChangeOrderStatusRequest(StrictRequest):
    """A status change. Only the next state in the chain is accepted."""

    status: OrderStatus
    note: str | None = Field(default=None, max_length=500)


class CancelOrderRequest(StrictRequest):
    """A cancellation. The reason is one of the codes the database accepts."""

    reason_code: CancelReason
    note: str | None = Field(default=None, max_length=500)


class AddOrderNoteRequest(StrictRequest):
    """An internal note. Only the staff can read it."""

    note: str = Field(min_length=1, max_length=2000)

    @field_validator("note", mode="after")
    @classmethod
    def _tidy_note(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("must have some text")
        return cleaned


class VerifyPaymentRequest(StrictRequest):
    """A verification. It carries no amount: the payment row already has one."""

    note: str | None = Field(default=None, max_length=500)


class RejectPaymentRequest(StrictRequest):
    """A rejection. The reason is required, because it is what the customer is told."""

    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason", mode="after")
    @classmethod
    def _tidy_reason(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 3:
            raise ValueError("must have at least 3 characters")
        return cleaned


# ---------------------------------------------------------------- the writes


class OrderActionOut(ApiModel):
    """What one admin action did.

    A thin answer: the order, its number and its new state. The full order
    is read again by the browser from the detail route, so this answer does
    not have to carry the customer's details a second time.
    """

    id: uuid.UUID
    order_number: str
    status: OrderStatus
    previous_status: OrderStatus
    verified_payment_amount: float = 0.0


# ---- the values the rules know about ---------------------------------------------------------------

#: The cancel reasons an admin may use. `review_expired` belongs to the expiry
#: sweep and is deliberately not here.
ADMIN_CANCEL_REASONS = (
    "customer_request",
    "payment_rejected",
    "out_of_stock",
    "fraud_suspected",
    "other",
)


class ConfirmOrderRequest(ApiModel):
    """Confirming an order. The advance must already be met."""

    note: str | None = None


class ChangeOrderStatusRequest(ApiModel):
    """Moving an order one step along the fulfilment chain."""

    status: OrderStatus
    note: str | None = None


class CancelOrderRequest(ApiModel):
    """Cancelling an order."""

    reason_code: Literal[
        "customer_request",
        "payment_rejected",
        "out_of_stock",
        "fraud_suspected",
        "other",
    ]
    note: str | None = None


class AddOrderNoteRequest(ApiModel):
    """An internal note. Only the staff can read it."""

    note: str = Field(min_length=1, max_length=2_000)


class VerifyPaymentRequest(ApiModel):
    """Verifying a payment that is awaiting verification."""

    note: str | None = None


class RejectPaymentRequest(ApiModel):
    """Rejecting a payment that has not been verified."""

    reason: str = Field(min_length=1, max_length=500)


VALID_ORDER_STATUSES = frozenset(ORDER_STATUSES)
VALID_PAYMENT_METHODS = frozenset(PAYMENT_METHODS)
VALID_PAYMENT_STATUSES = frozenset(PAYMENT_STATUSES)
VALID_ADMIN_CANCEL_REASONS = frozenset(ADMIN_CANCEL_REASONS)
