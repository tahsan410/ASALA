"""The public order tracking: the lookup, the rate limit and the failure log.

This module is the whole of the public tracking behaviour. It has three jobs:

* **Fail closed.** Before anything else happens, the secret configuration is
  checked. If the HMAC secret or the pepper is missing, or the rotation is
  unsafe, the endpoint **refuses to answer**. It does not fall back to an
  unkeyed hash, and it does not answer "not found" either: a refusal has to
  be distinguishable from a lookup that simply missed, or a misconfigured
  server would look like a shop with no orders.

* **Rate limit.** Five failed attempts per identifier per fifteen minutes are
  refused. The address count is a monitoring signal only and never refuses
  anything, because the socket peer is a shared Render proxy address.

* **Answer safely.** A successful lookup answers with the public projection
  only, and a failed lookup answers with one generic message.
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin.orders_rules import GENERIC_TRACKING_CODE, GENERIC_TRACKING_MESSAGE
from app.config import get_settings
from app.errors import TrackingUnavailable
from app.models.orders import Order, OrderItem
from app.models.tracking import TrackingFailure
from app.tracking_rules import (
    RATE_LIMIT_WINDOW_MINUTES,
    RateLimitDecision,
    address_hashes,
    decide_rate_limit,
    effective_client_address,
    identifier_hashes,
    normalize_order_number,
    normalize_tracking_phone,
    order_number_hashes,
    rotation_readiness,
    secret_rotation_readiness,
)

logger = logging.getLogger("asala.tracking")

#: The status the order is in, when the advance has been covered.
ADVANCE_MET = "advance_met"
#: The status the order is in, when the advance is still outstanding.
ADVANCE_OUTSTANDING = "advance_outstanding"


class TrackingRateLimited(Exception):
    """The identifier has made too many failed attempts."""

    def __init__(self, decision: RateLimitDecision) -> None:
        super().__init__("the tracking limit was reached")
        self.decision = decision


class TrackingNotFound(Exception):
    """The details did not match an order.

    The message is the one generic message: a wrong order number, a wrong
    phone and an order that does not exist are indistinguishable.
    """

    def __init__(self) -> None:
        super().__init__(GENERIC_TRACKING_MESSAGE)


# ---------------------------------------------------------------- the fail-closed check


def _secret_text(value: object) -> str | None:
    """The plain text of a setting that may be a `SecretStr`."""
    if value is None:
        return None
    if hasattr(value, "get_secret_value"):
        return str(value.get_secret_value())
    return str(value)


def assert_secrets_ready(*, old_rows_may_exist: bool = True) -> tuple[str, str, str | None, str | None]:
    """Check the secret configuration, or refuse.

    Returns `(secret, previous_secret, pepper, previous_pepper)`, all as plain
    text, ready to be used for hashing.

    **This must be called before every lookup and before every rate-limit
    operation.** It is the only thing standing between a misconfigured server
    and a table full of unkeyed hashes.

    The refusals, in order:

    1. the HMAC secret is missing -> refuse (fail closed);
    2. the pepper is missing -> refuse (fail closed);
    3. the HMAC rotation is unsafe -> refuse;
    4. the pepper rotation is unsafe -> refuse.

    "Unsafe" means the new secret would be deployed on its own while rows
    hashed with the old one may still exist, which would reset every guest's
    counter. See `docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md` section 6.

    The refusal message names the variable and never the value.
    """
    settings = get_settings()

    secret = _secret_text(settings.tracking_hmac_secret)
    previous_secret = _secret_text(settings.tracking_hmac_secret_previous)
    pepper = _secret_text(settings.tracking_pepper)
    previous_pepper = _secret_text(settings.tracking_pepper_previous)

    secret_ok, secret_reason = secret_rotation_readiness(
        secret, previous_secret, old_rows_may_exist=old_rows_may_exist
    )
    if not secret_ok:
        raise TrackingUnavailable(secret_reason or "the tracking secret is not configured")

    pepper_ok, pepper_reason = rotation_readiness(
        pepper, previous_pepper, old_rows_may_exist=old_rows_may_exist
    )
    if not pepper_ok:
        raise TrackingUnavailable(pepper_reason or "the tracking pepper is not configured")

    assert secret is not None and pepper is not None  # narrowed by the checks above
    return secret, previous_secret or "", pepper, previous_pepper or ""


def secrets_are_ready(*, old_rows_may_exist: bool = True) -> bool:
    """True when the endpoint could serve. Used by the readiness check."""
    try:
        assert_secrets_ready(old_rows_may_exist=old_rows_may_exist)
    except TrackingUnavailable:
        return False
    return True


# ---------------------------------------------------------------- the counting


def _window_start(now: datetime | None = None) -> datetime:
    """The start of the sliding window."""
    moment = now or datetime.now(timezone.utc)
    return moment - timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES)


def count_identifier_failures(
    session: Session,
    *,
    identifier_hashes: list[str],
    now: datetime | None = None,
) -> int:
    """How many failures this identifier has inside the window.

    Every hash the identifier may be counted under is counted, so a rotation
    does not reset the counter: the rows written under the old secret are
    still counted while the old secret is configured.
    """
    if not identifier_hashes:
        return 0
    window = _window_start(now)
    return int(
        session.scalar(
            select(func.count())
            .select_from(TrackingFailure)
            .where(
                TrackingFailure.identifier_hash.in_(identifier_hashes),
                TrackingFailure.failed_at >= window,
            )
        )
        or 0
    )


def count_address_failures(
    session: Session,
    *,
    address_hashes: list[str],
    now: datetime | None = None,
) -> int:
    """How many failures this address has inside the window.

    A monitoring number only. It never refuses an attempt.
    """
    if not address_hashes:
        return 0
    window = _window_start(now)
    return int(
        session.scalar(
            select(func.count())
            .select_from(TrackingFailure)
            .where(
                TrackingFailure.address_hash.in_(address_hashes),
                TrackingFailure.failed_at >= window,
            )
        )
        or 0
    )


# ---------------------------------------------------------------- the failure log


def record_failure(
    session: Session,
    *,
    identifier_hash: str,
    order_number_hash: str,
    address_hash: str | None,
) -> TrackingFailure:
    """Write one failed attempt.

    Only finished hashes are written: no order number, no phone number and no
    address ever reaches the table.
    """
    row = TrackingFailure(
        identifier_hash=identifier_hash,
        order_number_hash=order_number_hash,
        address_hash=address_hash,
    )
    session.add(row)
    session.flush()
    return row


# ---------------------------------------------------------------- the lookup


def _advance_status(advance_required: float, verified_amount: float) -> str:
    """The public advance status of an order."""
    if advance_required <= 0:
        return ADVANCE_MET
    return ADVANCE_MET if verified_amount >= advance_required else ADVANCE_OUTSTANDING


def _public_order(
    session: Session,
    order: Order,
    *,
    verified_amount: float,
) -> dict[str, object]:
    """The public projection of one order.

    Only the fields a guest may see are read. The contact name, the contact
    phone, the e-mail, the shipping address, the TrxID and the payer's last
    four digits are never touched here, so they cannot be sent by accident.
    """
    items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.product_name, OrderItem.sku)
    ).all()

    return {
        "order_number": f"ASALA-{int(order.order_number):06d}",
        "status": order.status,
        "placed_at": order.placed_at.isoformat() if order.placed_at else "",
        "delivery_zone_name": order.delivery_zone_name,
        "ship_district": order.ship_district or "",
        "ship_area": order.ship_area or "",
        "items": [
            {
                "product_name": item.product_name,
                "variant_label": item.variant_label,
                "quantity": item.quantity,
                "unit_price": float(item.unit_price),
                "line_total": float(item.line_total),
            }
            for item in items
        ],
        "subtotal": float(order.subtotal),
        "discount_total": float(order.discount_total),
        "delivery_charge": float(order.delivery_charge),
        "total": float(order.total),
        "advance_required": float(order.advance_required),
        "balance_due_on_delivery": float(order.balance_due_on_delivery),
        "advance_status": _advance_status(float(order.advance_required), verified_amount),
    }


def _verified_amount(session: Session, order_id: uuid.UUID) -> float:
    """How much of the advance is covered by verified payments."""
    from sqlalchemy import text

    amount = session.execute(
        text("SELECT verified_amount FROM order_payment_summary WHERE order_id = :order_id"),
        {"order_id": order_id},
    ).scalar()
    return float(amount or 0)


def track_order(
    session: Session,
    *,
    order_number: str,
    phone: str,
    client_address: str | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Look up an order for a guest.

    **The order of the operations matters.** The secret configuration is
    checked **first**, before any lookup and before any count. A server that
    is misconfigured refuses the request outright instead of writing an
    unkeyed hash or answering from a stale configuration.

    Then the attempt is counted:

    * a lookup that **matches** is answered and **is not counted** - a
      customer who tracked their order twenty times with the right details is
      never locked out;
    * a lookup that **does not match** is counted, and the failure is written
      to the log before the generic answer is returned.

    **The rate limit refuses before the lookup**, so a locked-out guest is
    refused without the database being asked about the order at all.

    Raises `TrackingUnavailable` when the secret configuration is not usable,
    `TrackingRateLimited` when the per-identifier limit has been reached, and
    `TrackingNotFound` when the details do not match.
    """
    secret, previous_secret, pepper, previous_pepper = assert_secrets_ready()

    digits = normalize_order_number(order_number)
    normalized_phone = normalize_tracking_phone(phone)

    # A malformed order number or phone cannot match anything, but it is
    # still an attempt, so it is hashed and counted like any other failure.
    # The hashes are computed from the *normalised* values, so that a guest
    # typing the number in a different shape still counts against the same
    # identifier.
    hashed_order_number = digits or ""
    hashed_phone = normalized_phone or ""

    identifier_hash_list = identifier_hashes(hashed_order_number, hashed_phone, secret, previous_secret)
    order_hash_list = order_number_hashes(hashed_order_number, secret, previous_secret)
    address_hash_list = address_hashes(client_address, pepper, previous_pepper)

    identifier_failures = count_identifier_failures(session, identifier_hashes=identifier_hash_list, now=now)
    address_failures = count_address_failures(session, address_hashes=address_hash_list, now=now)
    decision = decide_rate_limit(identifier_failures, address_failures)

    if not decision.allowed:
        # The address count is reported for monitoring, but it is never the
        # reason for a refusal.
        if decision.address_over_threshold:
            logger.warning(
                "tracking address signal over threshold: %d failures in the last %d minutes",
                address_failures,
                RATE_LIMIT_WINDOW_MINUTES,
            )
        raise TrackingRateLimited(decision)

    order: Order | None = None
    if digits and normalized_phone:
        order = session.scalar(
            select(Order).where(Order.order_number == digits, Order.contact_phone == normalized_phone)
        )

    if order is None:
        # The failure is written with the CURRENT secret only. The previous
        # secret is used for READING the counts, never for writing: writing
        # under both would double-count the failure.
        record_failure(
            session,
            identifier_hash=identifier_hash_list[0],
            order_number_hash=order_hash_list[0],
            address_hash=address_hash_list[0] if address_hash_list else None,
        )
        session.commit()
        raise TrackingNotFound()

    verified = _verified_amount(session, order.id)
    public = _public_order(session, order, verified_amount=verified)
    session.commit()
    return public


def client_address_from_request(
    *,
    socket_host: str | None,
    forwarded_header: str | None = None,
) -> str | None:
    """The address the tracking counts against.

    **No forwarded header is trusted.** The browser calls Render directly, so
    the socket peer is a Render proxy address and a forwarded header would
    name whatever the client chose to put in it. `effective_client_address()`
    is called with `trusted_proxy=False`, so the socket peer is used.
    """
    return effective_client_address(
        socket_host=socket_host,
        forwarded_header=forwarded_header,
        trusted_proxy=False,
    )


__all__ = [
    "ADVANCE_MET",
    "ADVANCE_OUTSTANDING",
    "TrackingNotFound",
    "TrackingRateLimited",
    "TrackingUnavailable",
    "assert_secrets_ready",
    "client_address_from_request",
    "count_address_failures",
    "count_identifier_failures",
    "record_failure",
    "secrets_are_ready",
    "track_order",
]
