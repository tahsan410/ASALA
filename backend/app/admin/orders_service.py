"""Reading the orders: the admin list and the admin detail.

This module only **reads**. Every write to an order (the confirmation, the
status change, the cancellation) arrives in a later phase and comes with its
own permission.

The rules this module follows:

* **The money comes from the order row.** The subtotal, the delivery charge,
  the discount and the total are the snapshot that was written when the order
  was placed. They are never recomputed from today's product prices, so the
  list and the detail always show what the customer actually paid.

* **The advance summary comes from the database view.** `order_payment_summary`
  is the one place that decides whether the advance is met, and the trigger
  uses the same view. Reading it here means the screen and the database can
  never disagree.

* **The search is bounded.** The search text is limited in length, the page
  size is limited, and the result is ordered by `placed_at DESC` so the order
  is stable between two pages.

* **Nothing is written.** A read never touches an order, an event or the
  audit log.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import String, and_, func, or_, select, text
from sqlalchemy.orm import Session

from app.admin.orders_rules import (
    OrderSnapshot,
    PaymentSnapshot,
)
from app.admin.orders_schemas import (
    OrderContactOut,
    OrderDeliveryOut,
    OrderDetailOut,
    OrderEventOut,
    OrderItemOut,
    OrderListItemOut,
    OrderListOut,
    OrderNoteOut,
    OrderReservationOut,
    OrderShipmentOut,
    PaymentOut,
)
from app.errors import AdminError
from app.models.checkout import StockReservation
from app.models.identity import StaffUser
from app.models.orders import Order, OrderEvent, OrderItem, OrderInternalNote, Payment, Shipment

# The longest search text. A longer one is refused rather than sent to the
# database as an unbounded pattern.
MAX_SEARCH_LENGTH = 100

# The page size the server allows.
MAX_LIMIT = 200
DEFAULT_LIMIT = 50

# The widest page the server allows.
MAX_OFFSET = 1_000_000


@dataclass(frozen=True)
class PaymentSummary:
    """What the database says about the advance of one order."""

    has_active_payment: bool
    verified_amount: Decimal
    advance_requirement_met: bool


def _order_or_404(session: Session, order_id: uuid.UUID) -> Order:
    order = session.get(Order, order_id)
    if order is None:
        raise AdminError("order_not_found", "That order does not exist.", 404)
    return order


def _money(value: Decimal | None) -> float:
    return float(value or Decimal("0.00"))


def _order_number(order: Order) -> str:
    """The customer-facing order number: "ASALA-000123".

    The database stores only the sequence digits, so the format is added here.
    """
    return f"ASALA-{int(order.order_number):06d}"


# ---------------------------------------------------------------- the advance summary


def _payment_summaries(session: Session, order_ids: list[uuid.UUID]) -> dict[uuid.UUID, PaymentSummary]:
    """The advance summary of every order, read from the database view.

    The view `order_payment_summary` is the one definition of "the advance is
    met": `advance_required = 0 OR verified_amount >= advance_required`. The
    trigger that refuses an illegal confirmation reads the same view, so the
    admin screen and the database cannot disagree.
    """
    if not order_ids:
        return {}
    rows = session.execute(
        text(
            "SELECT order_id, has_active_payment, verified_amount, advance_requirement_met "
            "FROM order_payment_summary WHERE order_id = ANY(:ids)"
        ),
        {"ids": list(order_ids)},
    ).all()
    return {
        row[0]: PaymentSummary(
            has_active_payment=bool(row[1]),
            verified_amount=Decimal(str(row[2] or 0)),
            advance_requirement_met=bool(row[3]),
        )
        for row in rows
    }


# ---------------------------------------------------------------- the list


def _filters(
    *,
    search: str | None,
    status: str | None,
    zone_id: uuid.UUID | None,
    payment_method: str | None,
    placed_from: datetime | None,
    placed_to: datetime | None,
    attention_only: bool,
) -> list:
    """The WHERE clauses of the admin order list."""
    conditions = []

    if status:
        conditions.append(Order.status == status)

    if zone_id is not None:
        conditions.append(Order.delivery_zone_id == zone_id)

    if payment_method:
        conditions.append(Order.payment_method == payment_method)

    if placed_from is not None:
        conditions.append(Order.placed_at >= placed_from)

    if placed_to is not None:
        conditions.append(Order.placed_at <= placed_to)

    if attention_only:
        conditions.append(Order.attention_flagged_at.is_not(None))

    if search:
        needle = f"%{search.strip()}%"
        # The order number is stored as digits, so the customer's "ASALA-000123"
        # is searched as "123". The name, the phone and the address are matched
        # too, so an admin can find an order by any of them.
        order_number_digits = search.strip().upper().removeprefix("ASALA-").lstrip("0")
        conditions.append(
            or_(
                Order.order_number.ilike(needle),
                Order.contact_name.ilike(needle),
                Order.contact_phone.ilike(needle),
                Order.ship_phone.ilike(needle),
                Order.ship_district.ilike(needle),
                Order.ship_area.ilike(needle),
                Order.order_number == order_number_digits,
            )
        )

    return conditions


def list_orders(
    session: Session,
    *,
    search: str | None = None,
    status: str | None = None,
    zone_id: uuid.UUID | None = None,
    payment_method: str | None = None,
    placed_from: datetime | None = None,
    placed_to: datetime | None = None,
    attention_only: bool = False,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> OrderListOut:
    """Every order, newest first.

    This is the admin list, not the public one. It shows every state, because
    a cancelled order and a delivered order are just as interesting to an
    admin as a pending one.
    """
    if search is not None and len(search) > MAX_SEARCH_LENGTH:
        raise AdminError("search_too_long", "The search text is too long.", 422)
    if limit < 1 or limit > MAX_LIMIT:
        raise AdminError("invalid_limit", "The page size is not allowed.", 422)
    if offset < 0 or offset > MAX_OFFSET:
        raise AdminError("invalid_offset", "The page number is not allowed.", 422)

    conditions = _filters(
        search=search,
        status=status,
        zone_id=zone_id,
        payment_method=payment_method,
        placed_from=placed_from,
        placed_to=placed_to,
        attention_only=attention_only,
    )

    base = select(Order)
    if conditions:
        base = base.where(*conditions)

    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0

    orders = list(
        session.scalars(
            base.order_by(Order.placed_at.desc(), Order.order_number.desc()).limit(limit).offset(offset)
        ).all()
    )

    if not orders:
        return OrderListOut(items=[], total=int(total), limit=limit, offset=offset)

    order_ids = [order.id for order in orders]
    summaries = _payment_summaries(session, order_ids)

    # The item counts and the quantities, read in one go for the whole page.
    item_rows = session.execute(
        select(OrderItem.order_id, func.count(OrderItem.id), func.coalesce(func.sum(OrderItem.quantity), 0))
        .where(OrderItem.order_id.in_(order_ids))
        .group_by(OrderItem.order_id)
    ).all()
    counts = {row[0]: (int(row[1]), int(row[2])) for row in item_rows}

    items = []
    for order in orders:
        summary = summaries.get(
            order.id,
            PaymentSummary(
                has_active_payment=False,
                verified_amount=Decimal("0.00"),
                advance_requirement_met=order.advance_required <= 0,
            ),
        )
        item_count, total_quantity = counts.get(order.id, (0, 0))
        items.append(
            OrderListItemOut(
                id=order.id,
                order_number=_order_number(order),
                status=order.status,  # type: ignore[arg-type]
                placed_at=order.placed_at,
                customer_name=order.contact_name,
                customer_phone=order.contact_phone,
                delivery_zone_name=order.delivery_zone_name,
                ship_district=order.ship_district,
                ship_area=order.ship_area,
                item_count=item_count,
                total_quantity=total_quantity,
                subtotal=_money(order.subtotal),
                discount_total=_money(order.discount_total),
                delivery_charge=_money(order.delivery_charge),
                total=_money(order.total),
                payment_method=order.payment_method,  # type: ignore[arg-type]
                advance_required=_money(order.advance_required),
                balance_due_on_delivery=_money(order.balance_due_on_delivery),
                advance_requirement_met=summary.advance_requirement_met,
                verified_payment_amount=_money(summary.verified_amount),
                has_active_payment=summary.has_active_payment,
                attention_flagged_at=order.attention_flagged_at,
            )
        )

    return OrderListOut(items=items, total=int(total), limit=limit, offset=offset)


# ---------------------------------------------------------------- the detail


def get_order(session: Session, order_id: uuid.UUID) -> OrderDetailOut:
    """One order, in full.

    Everything an admin needs to answer the phone: who the customer is, where
    the parcel goes, what was bought, what was paid and what happened.
    """
    order = _order_or_404(session, order_id)

    items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.product_name, OrderItem.sku)
    ).all()

    payments = session.scalars(
        select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at, Payment.id)
    ).all()

    events = session.scalars(
        select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.created_at, OrderEvent.id)
    ).all()

    notes = session.scalars(
        select(OrderInternalNote)
        .where(OrderInternalNote.order_id == order.id)
        .order_by(OrderInternalNote.created_at, OrderInternalNote.id)
    ).all()

    reservations = session.scalars(
        select(StockReservation)
        .where(StockReservation.order_id == order.id)
        .order_by(StockReservation.id)
    ).all()

    shipment = session.scalar(select(Shipment).where(Shipment.order_id == order.id).order_by(Shipment.id).limit(1))

    summary = _payment_summaries(session, [order.id]).get(
        order.id,
        PaymentSummary(
            has_active_payment=False,
            verified_amount=Decimal("0.00"),
            advance_requirement_met=order.advance_required <= 0,
        ),
    )

    staff_names = _staff_names(session, {event.actor_staff_id for event in events} | {note.staff_user_id for note in notes})

    return OrderDetailOut(
        id=order.id,
        order_number=_order_number(order),
        status=order.status,  # type: ignore[arg-type]
        placed_at=order.placed_at,
        payment_method=order.payment_method,  # type: ignore[arg-type]
        contact=OrderContactOut(
            name=order.contact_name,
            phone=order.contact_phone,
            email=order.contact_email,
        ),
        delivery=OrderDeliveryOut(
            recipient_name=order.ship_recipient_name,
            phone=order.ship_phone,
            district=order.ship_district,
            area=order.ship_area,
            address_line=order.ship_address_line,
            notes=order.ship_notes,
            zone_name=order.delivery_zone_name,
        ),
        items=[
            OrderItemOut(
                id=item.id,
                variant_id=item.variant_id,
                product_name=item.product_name,
                variant_label=item.variant_label,
                sku=item.sku,
                net_weight_g=item.net_weight_g,
                unit_price=_money(item.unit_price),
                quantity=item.quantity,
                line_discount=_money(item.line_discount),
                line_total=_money(item.line_total),
            )
            for item in items
        ],
        subtotal=_money(order.subtotal),
        discount_total=_money(order.discount_total),
        delivery_charge=_money(order.delivery_charge),
        total=_money(order.total),
        advance_required=_money(order.advance_required),
        balance_due_on_delivery=_money(order.balance_due_on_delivery),
        advance_requirement_met=summary.advance_requirement_met,
        verified_payment_amount=_money(summary.verified_amount),
        has_active_payment=summary.has_active_payment,
        confirmed_at=order.confirmed_at,
        confirmed_by_staff_id=order.confirmed_by_staff_id,
        confirmed_via=order.confirmed_via,
        attention_flagged_at=order.attention_flagged_at,
        attention_reason=order.attention_reason,
        cancelled_at=order.cancelled_at,
        cancel_reason_code=order.cancel_reason_code,
        cancel_note=order.cancel_note,
        payments=[
            PaymentOut(
                id=payment.id,
                method=payment.method,  # type: ignore[arg-type]
                purpose=payment.purpose,
                kind=payment.kind,
                amount=_money(payment.amount),
                status=payment.status,  # type: ignore[arg-type]
                gateway_txn_id=payment.gateway_txn_id,
                payer_number_last4=payment.payer_number_last4,
                verified_at=payment.verified_at,
                rejected_reason=payment.rejected_reason,
                created_at=payment.created_at,
            )
            for payment in payments
        ],
        events=[
            OrderEventOut(
                id=event.id,
                event_type=event.event_type,
                from_status=event.from_status,
                to_status=event.to_status,
                actor=(
                    staff_names.get(event.actor_staff_id)
                    or ("system" if event.actor_system else "unknown")
                ),
                note=event.note,
                created_at=event.created_at,
            )
            for event in events
        ],
        notes=[
            OrderNoteOut(
                id=note.id,
                note=note.note,
                staff_name=staff_names.get(note.staff_user_id, "unknown"),
                created_at=note.created_at,
            )
            for note in notes
        ],
        reservations=[
            OrderReservationOut(
                id=reservation.id,
                order_item_id=reservation.order_item_id,
                variant_id=reservation.variant_id,
                quantity=reservation.quantity,
                status=reservation.status,
            )
            for reservation in reservations
        ],
        shipment=(
            OrderShipmentOut(
                id=shipment.id,
                status=shipment.status,
                courier_name=shipment.courier_name,
                tracking_ref=shipment.tracking_ref,
                cod_amount_to_collect=_money(shipment.cod_amount_to_collect),
            )
            if shipment is not None
            else None
        ),
    )


def _staff_names(session: Session, staff_ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    """The display names of the staff members behind the events and notes.

    Only the name is read. Nothing secret about the account is exposed.
    """
    wanted = {staff_id for staff_id in staff_ids if staff_id is not None}
    if not wanted:
        return {}
    rows = session.execute(
        select(StaffUser.id, StaffUser.full_name, StaffUser.email).where(StaffUser.id.in_(wanted))
    ).all()
    return {row[0]: (row[1] or row[2]) for row in rows}


# ---------------------------------------------------------------- the lookup


def find_order_by_number(session: Session, order_number: str) -> OrderDetailOut | None:
    """One order, found by its customer-facing number.

    Returns None when there is no such order. The caller turns that into the
    same answer a wrong id gets, so an order cannot be guessed.
    """
    from app.tracking_rules import normalize_order_number

    digits = normalize_order_number(order_number)
    if digits is None:
        return None
    order = session.scalar(select(Order).where(Order.order_number == digits))
    if order is None:
        return None
    return get_order(session, order.id)


# ---- the rules, used by the write phases that come later --------------------------------------------


def order_snapshot(
    order: Order,
    *,
    verified_payment_amount: Decimal,
    has_active_payment: bool,
    stock_consumed: bool,
) -> OrderSnapshot:
    """The snapshot the rules work on."""
    return OrderSnapshot(
        status=order.status,
        payment_method=order.payment_method,
        advance_required=order.advance_required,
        verified_payment_amount=verified_payment_amount,
        has_active_payment=has_active_payment,
        stock_consumed=stock_consumed,
    )


def payment_snapshot(payment: Payment) -> PaymentSnapshot:
    """The snapshot the payment rules work on."""
    return PaymentSnapshot(
        status=payment.status,
        method=payment.method,
        amount=payment.amount,
        kind=payment.kind,
    )
