"""The plain rules of the order lifecycle. No database, no framework.

These are pure functions so that every rule can be proved without a database.
The service layer (Phase 2 onwards) calls them; it never re-implements them.

The rules, and why they are here:

* **The status machine is a table, not a set of ifs.** One place says which move
  is legal, so the screen, the API and the tests cannot disagree about it.

* **Payment verification and order confirmation are separate.** This module has
  no "verify" that also confirms: `next_status` only ever moves an order one
  step along the fulfilment chain, and `payment_verified` is an *event*, not a
  status. A verified payment never advances the order by itself.

* **Confirmation needs the advance.** `confirmation_blocker` says why an order
  may not be confirmed yet, so the API can answer with a stable code and the
  screen can say the same thing.

* **Delivery consumes stock.** A delivered order is not just a label: its
  reservations are consumed and its stock leaves the ledger. That is decided
  here, so the decision is testable without touching a database.

* **Cancellation is limited.** It is allowed up to `ready_for_dispatch` and
  never after the parcel has left.

* **A delivered order cannot be delivered twice.** `delivery_blocker` refuses a
  second delivery, so a repeated request can never deduct the stock twice.
"""
from dataclasses import dataclass
from decimal import Decimal

# ---------------------------------------------------------------- the states

PENDING = "pending"
CONFIRMED = "confirmed"
PROCESSING = "processing"
READY_FOR_DISPATCH = "ready_for_dispatch"
SHIPPED = "shipped"
OUT_FOR_DELIVERY = "out_for_delivery"
DELIVERED = "delivered"
CANCELLED = "cancelled"
RETURNED = "returned"
REFUNDED = "refunded"

#: The states an order can be in. The same list the database CHECK uses.
ORDER_STATUSES: tuple[str, ...] = (
    PENDING,
    CONFIRMED,
    PROCESSING,
    READY_FOR_DISPATCH,
    SHIPPED,
    OUT_FOR_DELIVERY,
    DELIVERED,
    CANCELLED,
    RETURNED,
    REFUNDED,
)

#: The fulfilment chain. Each state may only move to the one after it.
FULFILMENT_CHAIN: tuple[str, ...] = (
    PENDING,
    CONFIRMED,
    PROCESSING,
    READY_FOR_DISPATCH,
    SHIPPED,
    OUT_FOR_DELIVERY,
    DELIVERED,
)

#: The states that are finished: nothing follows them in the MVP.
TERMINAL_STATUSES: frozenset[str] = frozenset({DELIVERED, CANCELLED, RETURNED, REFUNDED})

#: The states from which an order may still be cancelled (docs MVP_SCOPE 4.4:
#: "Cancellation is allowed from `pending` up to `ready_for_dispatch`").
CANCELLABLE_STATUSES: frozenset[str] = frozenset(
    {PENDING, CONFIRMED, PROCESSING, READY_FOR_DISPATCH}
)

#: The states that mean the parcel has left the shop. After this the order can
#: only be returned or refunded, never cancelled.
DISPATCHED_STATUSES: frozenset[str] = frozenset({SHIPPED, OUT_FOR_DELIVERY, DELIVERED})

#: The states an admin moves the order through by hand, after the confirmation.
ADVANCEABLE_STATUSES: frozenset[str] = frozenset(
    {CONFIRMED, PROCESSING, READY_FOR_DISPATCH, SHIPPED, OUT_FOR_DELIVERY}
)

#: The cancel reason codes the database CHECK accepts (models/orders.py).
CANCEL_REASONS: tuple[str, ...] = (
    "review_expired",
    "customer_request",
    "payment_rejected",
    "out_of_stock",
    "fraud_suspected",
    "other",
)

#: The states a cancellation may use. `review_expired` is the sweep's reason and
#: never an admin's, so it is not offered to an admin.
ADMIN_CANCEL_REASONS: tuple[str, ...] = (
    "customer_request",
    "payment_rejected",
    "out_of_stock",
    "fraud_suspected",
    "other",
)

#: The payment statuses (models/orders.py PAYMENT_STATUSES).
PAYMENT_STATUSES: tuple[str, ...] = ("awaiting_verification", "verified", "rejected", "expired")

#: The payment methods.
PAYMENT_METHODS: tuple[str, ...] = ("cod", "bkash", "nagad")


class OrderRuleError(ValueError):
    """A rule refuses the request. `code` is stable and shown to the browser."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class OrderSnapshot:
    """What the rules need to know about one order.

    A plain snapshot rather than the ORM row, so the rules can be tested with
    no database at all, and so a rule can never accidentally write to a row.
    """

    status: str
    payment_method: str
    advance_required: Decimal
    verified_payment_amount: Decimal
    has_active_payment: bool
    #: True when the order's stock has already left the ledger (it is delivered).
    stock_consumed: bool = False

    @property
    def advance_requirement_met(self) -> bool:
        """The same rule the database view `order_payment_summary` uses.

        A zero advance is met without any payment (for example BPATC COD).
        Anything else needs verified payments that cover the advance. A payment
        that is still `awaiting_verification` does **not** count.
        """
        if self.advance_required <= 0:
            return True
        return self.verified_payment_amount >= self.advance_required


# ---------------------------------------------------------------- the status machine


def next_status(current: str) -> str | None:
    """The one state that follows `current`, or None when there is none.

    `pending` is followed by `confirmed`, but that move is **not** a plain
    status move: it is the confirmation, which needs the advance to be met and
    takes the stock locks. `can_advance` therefore refuses it, and the
    confirmation has its own action and its own permission.
    """
    if current not in FULFILMENT_CHAIN:
        return None
    index = FULFILMENT_CHAIN.index(current)
    if index + 1 >= len(FULFILMENT_CHAIN):
        return None
    return FULFILMENT_CHAIN[index + 1]


def can_advance(current: str, target: str) -> bool:
    """True when `current` may move straight to `target`.

    Only the next state in the chain is allowed. A jump is refused, and so is a
    move backwards.

    `pending` is never a legal target: the confirmation is its own action, with
    its own rules (the advance must be met) and its own permission. So the
    chain says `confirmed` follows `pending`, but a plain status move may not
    make that step.
    """
    if current == PENDING:
        return False
    return next_status(current) == target


def is_valid_status(status: str) -> bool:
    """True when the state is one the database accepts."""
    return status in ORDER_STATUSES


def is_cancellable(status: str) -> bool:
    """True when an order in this state may still be cancelled."""
    return status in CANCELLABLE_STATUSES


def is_terminal(status: str) -> bool:
    """True when nothing follows this state in the MVP."""
    return status in TERMINAL_STATUSES


# ---------------------------------------------------------------- confirmation


def confirmation_blocker(order: OrderSnapshot) -> str | None:
    """Why this order may not be confirmed yet, or None when it may.

    The codes are stable and are what the API answers with:

    * `order_not_pending` - it is not waiting for a confirmation;
    * `advance_not_met` - the advance is not covered by a verified payment.

    The order is never confirmed by the act of verifying a payment: the admin
    still has to press the other button.
    """
    if order.status != PENDING:
        return "order_not_pending"
    if not order.advance_requirement_met:
        return "advance_not_met"
    return None


def can_confirm(order: OrderSnapshot) -> bool:
    """True when the order may be confirmed right now."""
    return confirmation_blocker(order) is None


def advance_shortfall(order: OrderSnapshot) -> Decimal:
    """How much verified payment is still missing. Zero when nothing is missing."""
    if order.advance_required <= 0:
        return Decimal("0.00")
    missing = order.advance_required - order.verified_payment_amount
    return missing if missing > 0 else Decimal("0.00")


# ---------------------------------------------------------------- payment verification


@dataclass(frozen=True)
class PaymentSnapshot:
    """What the rules need to know about one payment row."""

    status: str
    method: str
    amount: Decimal
    kind: str = "payment"

    @property
    def is_awaiting_verification(self) -> bool:
        return self.status == "awaiting_verification"


def payment_verification_blocker(payment: PaymentSnapshot, order_status: str) -> str | None:
    """Why this payment may not be verified, or None when it may.

    * `payment_not_awaiting` - it was already verified, rejected or expired;
    * `order_cancelled` - the order was cancelled, so the payment is handled as
      a refund instead;
    * `not_an_advance_payment` - only the advance payment is verified by hand
      in the MVP; a refund row is not a payment to verify.

    Verifying a payment **never** changes the order status. That is a separate
    action with its own permission.
    """
    if payment.kind != "payment":
        return "not_an_advance_payment"
    if not payment.is_awaiting_verification:
        return "payment_not_awaiting"
    if order_status == CANCELLED:
        return "order_cancelled"
    return None


def can_verify_payment(payment: PaymentSnapshot, order_status: str) -> bool:
    """True when the payment may be verified right now."""
    return payment_verification_blocker(payment, order_status) is None


def payment_rejection_blocker(payment: PaymentSnapshot, order_status: str) -> str | None:
    """Why this payment may not be rejected, or None when it may.

    A payment that is already `verified` may not be rejected: it has been
    confirmed as received, so reversing that is a refund, not a rejection.
    """
    if payment.kind != "payment":
        return "not_an_advance_payment"
    if payment.status == "verified":
        return "payment_already_verified"
    if payment.status == "rejected":
        return "payment_already_rejected"
    if order_status == CANCELLED:
        return "order_cancelled"
    return None


def can_reject_payment(payment: PaymentSnapshot, order_status: str) -> bool:
    """True when the payment may be rejected right now."""
    return payment_rejection_blocker(payment, order_status) is None


# ---------------------------------------------------------------- delivery


def delivery_blocker(order: OrderSnapshot) -> str | None:
    """Why this order may not be delivered right now, or None when it may.

    * `order_not_deliverable` - it is not in the state that comes before
      `delivered`;
    * `stock_already_consumed` - the stock already left the ledger, so this is a
      repeat of a delivery that has already been done.

    The second code is the important one: it is what stops a double click, a
    retried request or a replayed API call from deducting the stock twice.
    The database backs it up as well: `sales.order_id` is UNIQUE, so a second
    sale for the same order cannot be written.
    """
    if order.stock_consumed:
        return "stock_already_consumed"
    if order.status != OUT_FOR_DELIVERY:
        return "order_not_deliverable"
    return None


def can_deliver(order: OrderSnapshot) -> bool:
    """True when the order may be delivered right now."""
    return delivery_blocker(order) is None


def delivery_consumes_reservations(order: OrderSnapshot) -> bool:
    """True when delivering this order must consume its reservations.

    Delivering is what moves the stock out of the shop: the reservations become
    `consumed` and the lots are taken in FIFO order. A repeated delivery must
    not do it again, which is why the stock that is already consumed is
    refused above.
    """
    return order.stock_consumed is False


# ---------------------------------------------------------------- cancellation


def cancellation_blocker(order: OrderSnapshot, reason_code: str) -> str | None:
    """Why this order may not be cancelled, or None when it may.

    * `order_not_cancellable` - the state is past `ready_for_dispatch`;
    * `invalid_cancel_reason` - the reason is not one the database accepts;
    * `review_expired_not_allowed` - `review_expired` belongs to the expiry
      sweep, not to an admin.
    """
    if not is_cancellable(order.status):
        return "order_not_cancellable"
    if reason_code not in CANCEL_REASONS:
        return "invalid_cancel_reason"
    if reason_code not in ADMIN_CANCEL_REASONS:
        return "review_expired_not_allowed"
    return None


def can_cancel(order: OrderSnapshot, reason_code: str) -> bool:
    """True when the order may be cancelled with this reason right now."""
    return cancellation_blocker(order, reason_code) is None


def cancellation_releases_reservations(order: OrderSnapshot) -> bool:
    """True when cancelling this order must release its reservations.

    Before delivery nothing was deducted from the stock, so a cancellation only
    frees the reserved units back up.
    """
    return order.status in CANCELLABLE_STATUSES


# ---------------------------------------------------------------- internal notes


def note_permission_required() -> str:
    """The permission that writing an internal note needs.

    A note is a write, so it needs the write permission and not the read one.
    """
    return "orders.update"


# ---------------------------------------------------------------- the public projection


#: The order fields a guest may see after a successful tracking lookup.
#:
#: The full address, the contact name, the e-mail, the TrxID and the payer's
#: last four digits are **not** in this list. A guest who proves the order
#: number and the phone sees the status, the items, the money and the zone.
PUBLIC_TRACKING_FIELDS: frozenset[str] = frozenset(
    {
        "order_number",
        "status",
        "placed_at",
        "delivery_zone_name",
        "ship_district",
        "ship_area",
        "items",
        "subtotal",
        "discount_total",
        "delivery_charge",
        "total",
        "advance_required",
        "balance_due_on_delivery",
        "advance_status",
    }
)

#: The fields that must never appear in a public answer, in any shape.
FORBIDDEN_PUBLIC_FIELDS: frozenset[str] = frozenset(
    {
        "contact_name",
        "contact_phone",
        "contact_email",
        "ship_recipient_name",
        "ship_phone",
        "ship_address_line",
        "ship_notes",
        "gateway_txn_id",
        "trx_id",
        "payer_number_last4",
        "tracking_token_hash",
        "idempotency_key",
        "request_hash",
        "ip",
        "identifier_hash",
    }
)


def is_publicly_visible_field(field: str) -> bool:
    """True when a field may be sent to a guest."""
    return field in PUBLIC_TRACKING_FIELDS and field not in FORBIDDEN_PUBLIC_FIELDS


def public_projection(fields: dict[str, object]) -> dict[str, object]:
    """Keep only the fields a guest may see.

    The filter is a deny-list on top of an allow-list: a field that is not
    named in `PUBLIC_TRACKING_FIELDS` never leaves, even if it was added to the
    answer later by mistake.
    """
    return {key: value for key, value in fields.items() if is_publicly_visible_field(key)}


# ---------------------------------------------------------------- the generic answer

#: The one answer a guest gets for a wrong order number, a wrong phone and an
#: order that does not exist. They are all the same, so an order cannot be
#: guessed by watching the difference between the answers.
GENERIC_TRACKING_MESSAGE = "We could not find an order with these details."

#: The one code that goes with it.
GENERIC_TRACKING_CODE = "order_not_found"


def tracking_not_found() -> tuple[str, str]:
    """The status and the code for a lookup that did not match."""
    return GENERIC_TRACKING_CODE, GENERIC_TRACKING_MESSAGE


__all__ = [
    "ADMIN_CANCEL_REASONS",
    "ADVANCEABLE_STATUSES",
    "CANCEL_REASONS",
    "CANCELLABLE_STATUSES",
    "CONFIRMED",
    "CANCELLED",
    "DELIVERED",
    "DISPATCHED_STATUSES",
    "FULFILMENT_CHAIN",
    "FORBIDDEN_PUBLIC_FIELDS",
    "GENERIC_TRACKING_CODE",
    "GENERIC_TRACKING_MESSAGE",
    "ORDER_STATUSES",
    "OUT_FOR_DELIVERY",
    "PAYMENT_METHODS",
    "PAYMENT_STATUSES",
    "PENDING",
    "PROCESSING",
    "PUBLIC_TRACKING_FIELDS",
    "READY_FOR_DISPATCH",
    "RETURNED",
    "REFUNDED",
    "SHIPPED",
    "TERMINAL_STATUSES",
    "OrderRuleError",
    "OrderSnapshot",
    "PaymentSnapshot",
    "advance_shortfall",
    "can_advance",
    "can_cancel",
    "can_confirm",
    "can_deliver",
    "can_reject_payment",
    "can_verify_payment",
    "cancellation_blocker",
    "cancellation_releases_reservations",
    "confirmation_blocker",
    "delivery_blocker",
    "delivery_consumes_reservations",
    "is_cancellable",
    "is_publicly_visible_field",
    "is_terminal",
    "is_valid_status",
    "next_status",
    "note_permission_required",
    "payment_rejection_blocker",
    "payment_verification_blocker",
    "public_projection",
    "tracking_not_found",
]
