"""The admin order writes: confirming, moving, cancelling, verifying and rejecting.

This module owns every **write** to an order. The read side lives in
`orders_service.py`; the rules live in `orders_rules.py`. Nothing here
re-implements a rule: each function asks `orders_rules` and refuses with the
code the rule gave.

The rules this module follows:

* **One transaction per action.** The status change, the event, the audit row
  and the stock movement are written together or not at all. A failure half
  way through leaves nothing behind.

* **The locks follow the global hierarchy** (`app/locking.py`). A stock
  operation takes the stock-level and lot locks first and the order lock
  last; an order-only operation takes the order lock and never the stock
  locks. `run_locked_operation` retries a deadlock and restarts with the
  right operation class when the rules ask for it.

* **Every write is audited.** The audit row is written in the same
  transaction as the change, so the log and the order cannot disagree.

* **The audit payload carries no secrets.** No phone, no TrxID, no payer
  number, no address and no token ever reaches an audit row. Only the status,
  the reason and the identifiers do.

* **A successful verification does not confirm the order.** They are two
  separate actions with two separate permissions, and the database trigger
  refuses an illegal confirmation anyway.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.orders_rules import (
    ADVANCEABLE_STATUSES,
    CONFIRMED,
    DELIVERED,
    PENDING,
    can_advance,
    can_cancel,
    can_confirm,
    can_deliver,
    can_reject_payment,
    can_verify_payment,
    cancellation_blocker,
    confirmation_blocker,
    delivery_blocker,
    next_status,
    payment_rejection_blocker,
    payment_verification_blocker,
)
from app.errors import AdminError
from app.locking import LockScope, OperationClass, run_locked_operation_in_session
from app.models.checkout import StockReservation
from app.models.inventory import InventoryLot, StockLevel, StockMovement
from app.models.orders import Order, OrderEvent, OrderInternalNote, OrderItem, Payment
from app.models.sales import Sale, SaleItem

# The audit actions this module writes.
ACTION_CONFIRM = "order.confirmed"
ACTION_STATUS_CHANGED = "order.status_changed"
ACTION_CANCEL = "order.cancelled"
ACTION_PAYMENT_VERIFIED = "payment.verified"
ACTION_PAYMENT_REJECTED = "payment.rejected"
ACTION_NOTE_ADDED = "order.note_added"
ACTION_DELIVERED = "order.delivered"

# The event types the database accepts.
EVENT_CONFIRMED = "confirmed"
EVENT_STATUS_CHANGED = "status_changed"
EVENT_CANCELLED = "cancelled"
EVENT_PAYMENT_VERIFIED = "payment_verified"
EVENT_PAYMENT_REJECTED = "payment_rejected"

# The stock movement types this module uses.
MOVEMENT_SALE_OUT = "sale_out"

# The reference type of a stock movement caused by a delivery.
REFERENCE_TYPE_ORDER = "order"


@dataclass(frozen=True)
class OrderActionResult:
    """What one admin action did.

    The field names match the `OrderActionOut` schema exactly, so the router
    can hand the result straight to the response model.
    """

    id: uuid.UUID
    order_number: str
    status: str
    #: The state the order was in before the action.
    previous_status: str
    #: The stable code of the refusal, when the action was refused.
    code: str | None = None
    #: The amount of the advance that is covered by verified payments.
    verified_payment_amount: float = 0.0

    def to_schema(self):
        """The wire shape of this result.

        The conversion is explicit rather than left to Pydantic, so the two
        shapes cannot drift apart silently: a field that is renamed in one
        of them is a loud error here instead of a missing key in the answer.
        """
        from app.admin.orders_schemas import OrderActionOut

        return OrderActionOut(
            id=self.id,
            order_number=self.order_number,
            status=self.status,
            previous_status=self.previous_status,
            verified_payment_amount=self.verified_payment_amount,
        )


def _order_number(order: Order) -> str:
    return f"ASALA-{int(order.order_number):06d}"


def _money(value: Decimal | None) -> float:
    return float(value or Decimal("0.00"))


def _order_or_404(session: Session, order_id: uuid.UUID) -> Order:
    order = session.get(Order, order_id)
    if order is None:
        raise AdminError("order_not_found", "That order does not exist.", 404)
    return order


def _verified_amount(session: Session, order_id: uuid.UUID) -> Decimal:
    """The advance that is covered by verified payments, from the database view.

    The view `order_payment_summary` is the one definition of "the advance is
    met", and the trigger that refuses an illegal confirmation reads the same
    view, so the screen and the database cannot disagree.
    """
    amount = session.execute(
        text("SELECT verified_amount FROM order_payment_summary WHERE order_id = :order_id"),
        {"order_id": order_id},
    ).scalar()
    return Decimal(str(amount or 0))


def _has_active_payment(session: Session, order_id: uuid.UUID) -> bool:
    active = session.execute(
        text("SELECT has_active_payment FROM order_payment_summary WHERE order_id = :order_id"),
        {"order_id": order_id},
    ).scalar()
    return bool(active)


def _stock_consumed(session: Session, order_id: uuid.UUID) -> bool:
    """True when the order's stock has already left the ledger.

    A delivered order has a `sales` row, and `sales.order_id` is UNIQUE, so
    the second delivery could not write one anyway. This check answers the
    same question earlier, so the refusal is a clean 409 rather than an
    integrity error.
    """
    existing = session.scalar(select(Sale.id).where(Sale.order_id == order_id).limit(1))
    return existing is not None


def _snapshot(session: Session, order: Order):
    """The snapshot the rules work on."""
    from app.admin.orders_rules import OrderSnapshot

    return OrderSnapshot(
        status=order.status,
        payment_method=order.payment_method,
        advance_required=order.advance_required,
        verified_payment_amount=_verified_amount(session, order.id),
        has_active_payment=_has_active_payment(session, order.id),
        stock_consumed=_stock_consumed(session, order.id),
    )


def _payment_or_404(session: Session, payment_id: uuid.UUID) -> Payment:
    payment = session.get(Payment, payment_id)
    if payment is None:
        raise AdminError("payment_not_found", "That payment does not exist.", 404)
    return payment


def _record_event(
    session: Session,
    *,
    order: Order,
    event_type: str,
    from_status: str | None,
    to_status: str | None,
    actor_staff_id: uuid.UUID,
    note: str | None = None,
    payment_id: uuid.UUID | None = None,
) -> OrderEvent:
    """One entry in the order's history."""
    event = OrderEvent(
        order_id=order.id,
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        payment_id=payment_id,
        actor_staff_id=actor_staff_id,
        actor_system=None,
        note=note,
    )
    session.add(event)
    session.flush()
    return event


# ---------------------------------------------------------------- the confirmation


def confirm_order(
    session: Session,
    *,
    order_id: uuid.UUID,
    actor_staff_id: uuid.UUID,
    note: str | None = None,
) -> OrderActionResult:
    """Confirm a pending order.

    **The confirmation is a stock-affecting operation.** It creates the
    reservations that hold the stock for the order, so it takes the stock
    locks as well as the order lock.

    The advance must already be met. Verifying a payment does **not** confirm
    the order: the admin still has to press this button.
    """
    from app.admin.orders_rules import OrderSnapshot

    def operation(scope: LockScope) -> OrderActionResult:
        # The stock locks come FIRST (levels 1 and 2), because the global
        # hierarchy says the locks ascend and the stock levels are the
        # lowest. The order lock (level 4) comes after them, and the order's
        # children (the reservations, level 7) come after that.
        #
        # The variant ids are read WITHOUT a lock first, purely to know which
        # stock rows to lock. The rows themselves are locked below, and the
        # order is locked after them, so the order's own data cannot change
        # between the read and the lock in a way that matters: the order's
        # items are immutable after submission.
        items = list(
            scope.session.scalars(
                select(OrderItem)
                .where(OrderItem.order_id == order_id)
                .order_by(OrderItem.variant_id)
            ).all()
        )
        variant_ids = sorted({item.variant_id for item in items})
        if variant_ids:
            scope.lock_stock_levels(variant_ids)

        order = scope.lock_order(order_id)
        if order is None:
            raise AdminError("order_not_found", "That order does not exist.", 404)

        snapshot = OrderSnapshot(
            status=order.status,
            payment_method=order.payment_method,
            advance_required=order.advance_required,
            verified_payment_amount=_verified_amount(scope.session, order.id),
            has_active_payment=_has_active_payment(scope.session, order.id),
            stock_consumed=_stock_consumed(scope.session, order.id),
        )

        blocker = confirmation_blocker(snapshot)
        if blocker is not None:
            raise AdminError(
                blocker,
                "This order cannot be confirmed yet."
                if blocker == "advance_not_met"
                else "This order is not waiting for a confirmation.",
                409,
            )

        for item in items:
            existing = scope.session.scalar(
                select(StockReservation.id)
                .where(StockReservation.order_item_id == item.id)
                .limit(1)
            )
            if existing is not None:
                continue
            reservation = StockReservation(
                order_id=order.id,
                order_item_id=item.id,
                variant_id=item.variant_id,
                quantity=item.quantity,
                status="active",
            )
            scope.session.add(reservation)
        scope.session.flush()

        previous_status = order.status
        order.status = CONFIRMED
        order.confirmed_at = datetime.now(timezone.utc)
        order.confirmed_by_staff_id = actor_staff_id
        order.confirmed_via = "recheck"
        scope.session.flush()

        _record_event(
            scope.session,
            order=order,
            event_type=EVENT_CONFIRMED,
            from_status=previous_status,
            to_status=CONFIRMED,
            actor_staff_id=actor_staff_id,
            note=note,
        )

        write_audit_log(
            scope.session,
            action=ACTION_CONFIRM,
            entity_type="order",
            actor_staff_id=actor_staff_id,
            entity_id=order.id,
            before={"status": previous_status},
            after={"status": CONFIRMED, "confirmed_via": "recheck"},
        )

        return OrderActionResult(
            id=order.id,
            order_number=_order_number(order),
            status=CONFIRMED,
            previous_status=previous_status,
            verified_payment_amount=_money(snapshot.verified_payment_amount),
        )

    return run_locked_operation_in_session(
        session, operation, OperationClass.STOCK_AFFECTING
    )


# ---------------------------------------------------------------- the status change


def change_order_status(
    session: Session,
    *,
    order_id: uuid.UUID,
    target_status: str,
    actor_staff_id: uuid.UUID,
    note: str | None = None,
) -> OrderActionResult:
    """Move an order one step along the fulfilment chain.

    **Only the next state is accepted.** A jump and a move backwards are
    both refused, so the chain in `orders_rules` is the only place that
    decides what a legal move is.

    This is an order-only operation: it never touches the stock. The delivery
    has its own action, because delivering is what consumes the stock.
    """

    def operation(scope: LockScope) -> OrderActionResult:
        order = scope.lock_order(order_id)
        if order is None:
            raise AdminError("order_not_found", "That order does not exist.", 404)

        current = order.status
        if current not in ADVANCEABLE_STATUSES:
            raise AdminError(
                "status_not_advanceable",
                "This order cannot be moved from where it is.",
                409,
            )
        if not can_advance(current, target_status):
            expected = next_status(current)
            raise AdminError(
                "invalid_status_transition",
                f"This order cannot go straight to that state."
                + (f" The next state is '{expected}'." if expected else ""),
                409,
            )

        previous_status = current
        order.status = target_status
        scope.session.flush()

        _record_event(
            scope.session,
            order=order,
            event_type=EVENT_STATUS_CHANGED,
            from_status=previous_status,
            to_status=target_status,
            actor_staff_id=actor_staff_id,
            note=note,
        )

        write_audit_log(
            scope.session,
            action=ACTION_STATUS_CHANGED,
            entity_type="order",
            actor_staff_id=actor_staff_id,
            entity_id=order.id,
            before={"status": previous_status},
            after={"status": target_status},
        )

        return OrderActionResult(
            id=order.id,
            order_number=_order_number(order),
            status=target_status,
            previous_status=previous_status,
            verified_payment_amount=_money(_verified_amount(scope.session, order.id)),
        )

    return run_locked_operation_in_session(
        session, operation, OperationClass.ORDER_ONLY
    )


# ---------------------------------------------------------------- the cancellation


def cancel_order(
    session: Session,
    *,
    order_id: uuid.UUID,
    reason_code: str,
    actor_staff_id: uuid.UUID,
    note: str | None = None,
) -> OrderActionResult:
    """Cancel an order and release its reservations.

    A cancellation is allowed up to `ready_for_dispatch` and never after the
    parcel has left. The reservations are released, because nothing was
    deducted from the stock before the delivery.
    """

    def operation(scope: LockScope) -> OrderActionResult:
        order = scope.lock_order(order_id)
        if order is None:
            raise AdminError("order_not_found", "That order does not exist.", 404)

        snapshot = _snapshot(scope.session, order)
        blocker = cancellation_blocker(snapshot, reason_code)
        if blocker is not None:
            raise AdminError(
                blocker,
                "This order cannot be cancelled."
                if blocker == "order_not_cancellable"
                else "That cancellation reason is not allowed.",
                409,
            )

        previous_status = order.status
        order.status = "cancelled"
        order.cancelled_at = datetime.now(timezone.utc)
        order.cancel_reason_code = reason_code
        order.cancel_note = note
        scope.session.flush()

        # The reservations are released, so the units go back to being
        # available. The rows stay, as history.
        released = 0
        for reservation in scope.lock_reservations(order.id):
            if reservation.status == "active":
                reservation.status = "released"
                reservation.ended_at = datetime.now(timezone.utc)
                reservation.release_reason = reason_code
                released += 1
        scope.session.flush()

        _record_event(
            scope.session,
            order=order,
            event_type=EVENT_CANCELLED,
            from_status=previous_status,
            to_status="cancelled",
            actor_staff_id=actor_staff_id,
            note=note,
        )

        write_audit_log(
            scope.session,
            action=ACTION_CANCEL,
            entity_type="order",
            actor_staff_id=actor_staff_id,
            entity_id=order.id,
            before={"status": previous_status},
            after={"status": "cancelled", "reason_code": reason_code, "reservations_released": released},
        )

        return OrderActionResult(
            id=order.id,
            order_number=_order_number(order),
            status="cancelled",
            previous_status=previous_status,
            verified_payment_amount=_money(snapshot.verified_payment_amount),
        )

    return run_locked_operation_in_session(
        session, operation, OperationClass.ORDER_ONLY
    )


# ---------------------------------------------------------------- the payment


def verify_payment(
    session: Session,
    *,
    payment_id: uuid.UUID,
    actor_staff_id: uuid.UUID,
    note: str | None = None,
) -> OrderActionResult:
    """Verify a payment that is awaiting verification.

    **This never confirms the order.** A verified payment is an event, not a
    status: the advance being covered does not move the order on its own.
    The admin still has to press the confirmation button.

    This is an order-only operation: no stock is touched.
    """

    def operation(scope: LockScope) -> OrderActionResult:
        payment = scope.session.get(Payment, payment_id)
        if payment is None:
            raise AdminError("payment_not_found", "That payment does not exist.", 404)

        order = scope.lock_order(payment.order_id)
        if order is None:
            raise AdminError("order_not_found", "That order does not exist.", 404)

        from app.admin.orders_rules import PaymentSnapshot

        snapshot = PaymentSnapshot(
            status=payment.status,
            method=payment.method,
            amount=payment.amount,
            kind=payment.kind,
        )
        blocker = payment_verification_blocker(snapshot, order.status)
        if blocker is not None:
            raise AdminError(
                blocker,
                "This payment cannot be verified."
                if blocker == "payment_not_awaiting"
                else "This payment is not one that can be verified.",
                409,
            )

        payment.status = "verified"
        payment.verified_at = datetime.now(timezone.utc)
        payment.verified_by_staff_id = actor_staff_id
        scope.session.flush()

        _record_event(
            scope.session,
            order=order,
            event_type=EVENT_PAYMENT_VERIFIED,
            from_status=order.status,
            to_status=order.status,
            actor_staff_id=actor_staff_id,
            note=note,
            payment_id=payment.id,
        )

        # The audit payload carries the amount and the method, never the
        # TrxID and never the payer's number.
        write_audit_log(
            scope.session,
            action=ACTION_PAYMENT_VERIFIED,
            entity_type="payment",
            actor_staff_id=actor_staff_id,
            entity_id=payment.id,
            before={"status": snapshot.status},
            after={
                "status": "verified",
                "order_id": str(order.id),
                "amount": _money(payment.amount),
                "method": payment.method,
            },
        )

        return OrderActionResult(
            id=order.id,
            order_number=_order_number(order),
            status=order.status,
            previous_status=order.status,
            verified_payment_amount=_money(_verified_amount(scope.session, order.id)),
        )

    return run_locked_operation_in_session(
        session, operation, OperationClass.ORDER_ONLY
    )


def reject_payment(
    session: Session,
    *,
    payment_id: uuid.UUID,
    actor_staff_id: uuid.UUID,
    reason: str,
) -> OrderActionResult:
    """Reject a payment that has not been verified.

    A payment that is already `verified` may not be rejected: it has been
    confirmed as received, so reversing that is a refund, not a rejection.
    """

    def operation(scope: LockScope) -> OrderActionResult:
        payment = scope.session.get(Payment, payment_id)
        if payment is None:
            raise AdminError("payment_not_found", "That payment does not exist.", 404)

        order = scope.lock_order(payment.order_id)
        if order is None:
            raise AdminError("order_not_found", "That order does not exist.", 404)

        from app.admin.orders_rules import PaymentSnapshot

        snapshot = PaymentSnapshot(
            status=payment.status,
            method=payment.method,
            amount=payment.amount,
            kind=payment.kind,
        )
        blocker = payment_rejection_blocker(snapshot, order.status)
        if blocker is not None:
            raise AdminError(
                blocker,
                "This payment cannot be rejected."
                if blocker == "payment_already_verified"
                else "This payment is not one that can be rejected.",
                409,
            )

        payment.status = "rejected"
        payment.rejected_reason = reason
        scope.session.flush()

        _record_event(
            scope.session,
            order=order,
            event_type=EVENT_PAYMENT_REJECTED,
            from_status=order.status,
            to_status=order.status,
            actor_staff_id=actor_staff_id,
            note=reason,
            payment_id=payment.id,
        )

        write_audit_log(
            scope.session,
            action=ACTION_PAYMENT_REJECTED,
            entity_type="payment",
            actor_staff_id=actor_staff_id,
            entity_id=payment.id,
            before={"status": snapshot.status},
            after={"status": "rejected", "order_id": str(order.id), "reason": reason},
        )

        return OrderActionResult(
            id=order.id,
            order_number=_order_number(order),
            status=order.status,
            previous_status=order.status,
            verified_payment_amount=_money(_verified_amount(scope.session, order.id)),
        )

    return run_locked_operation_in_session(
        session, operation, OperationClass.ORDER_ONLY
    )


# ---------------------------------------------------------------- the delivery


def deliver_order(
    session: Session,
    *,
    order_id: uuid.UUID,
    actor_staff_id: uuid.UUID,
    note: str | None = None,
) -> OrderActionResult:
    """Deliver an order: consume its reservations and take the stock.

    This is the operation that moves the stock out of the shop. It is
    **stock-affecting**, so it takes the stock-level and lot locks before the
    order lock.

    **A repeated delivery is refused.** The stock that is already consumed
    cannot be consumed again, and `sales.order_id` is UNIQUE, so the second
    delivery could not write a second sale row either. The refusal is a
    clean 409 instead of an integrity error.
    """

    def operation(scope: LockScope) -> OrderActionResult:
        # The stock locks come FIRST (the levels are 1 and 2, the order lock
        # is 4), because the global hierarchy says the locks ascend.
        # The variant ids are read without a lock purely to know which stock
        # rows to lock; the rows themselves are locked below.
        reservation_rows = list(
            scope.session.scalars(
                select(StockReservation)
                .where(StockReservation.order_id == order_id)
                .order_by(StockReservation.id)
            ).all()
        )
        variant_ids = sorted({reservation.variant_id for reservation in reservation_rows})
        lots_by_variant: dict[uuid.UUID, list] = {}
        if variant_ids:
            scope.lock_stock_levels(variant_ids)
            # The lots are locked ONCE, here, while the lock level is still
            # the lot level. Locking them again further down would break the
            # ascending rule, because the reservation lock is a later level.
            for variant_id in variant_ids:
                lots_by_variant[variant_id] = scope.lock_lots_fifo([variant_id])

        order = scope.lock_order(order_id)
        if order is None:
            raise AdminError("order_not_found", "That order does not exist.", 404)

        snapshot = _snapshot(scope.session, order)
        blocker = delivery_blocker(snapshot)
        if blocker is not None:
            raise AdminError(
                blocker,
                "This order has already been delivered."
                if blocker == "stock_already_consumed"
                else "This order cannot be delivered yet.",
                409,
            )

        reservations = scope.lock_reservations(order.id)

        # The reservations are consumed and the stock is taken FIFO.
        for reservation in reservations:
            if reservation.status != "active":
                continue
            remaining = reservation.quantity
            for lot in lots_by_variant.get(reservation.variant_id, []):
                if remaining <= 0:
                    break
                taken = min(lot.quantity_remaining, remaining)
                lot.quantity_remaining -= taken
                lot.cost_remaining = max(
                    Decimal("0.00"), (lot.cost_remaining - (lot.unit_cost * taken)).quantize(Decimal("0.01"))
                )
                remaining -= taken

                scope.session.add(
                    StockMovement(
                        variant_id=lot.variant_id,
                        lot_id=lot.id,
                        movement_type=MOVEMENT_SALE_OUT,
                        quantity_delta=-taken,
                        unit_cost=lot.unit_cost,
                        reference_type=REFERENCE_TYPE_ORDER,
                        reference_id=order.id,
                        reason="order delivered",
                        actor_staff_id=actor_staff_id,
                        actor_system=None,
                    )
                )
            if remaining > 0:  # pragma: no cover - the availability check prevents this
                raise AdminError("insufficient_stock", "There is not enough stock to deliver this order.", 409)
            reservation.status = "consumed"
            reservation.ended_at = datetime.now(timezone.utc)
        scope.session.flush()

        # The counter follows the lots. It is never set to a number that came
        # in from the browser.
        for variant_id in variant_ids:
            level = scope.session.scalar(
                select(StockLevel).where(StockLevel.variant_id == variant_id).with_for_update()
            )
            if level is None:
                continue
            total = scope.session.scalar(
                select(func.coalesce(func.sum(InventoryLot.quantity_remaining), 0)).where(
                    InventoryLot.variant_id == variant_id
                )
            )
            level.on_hand_qty = int(total or 0)
        scope.session.flush()

        previous_status = order.status
        order.status = DELIVERED
        scope.session.flush()

        # The sale is what marks the order as delivered. `sales.order_id` is
        # UNIQUE, so there can only ever be one.
        _write_sale(scope.session, order=order, actor_staff_id=actor_staff_id)

        _record_event(
            scope.session,
            order=order,
            event_type=EVENT_STATUS_CHANGED,
            from_status=previous_status,
            to_status=DELIVERED,
            actor_staff_id=actor_staff_id,
            note=note,
        )

        write_audit_log(
            scope.session,
            action=ACTION_DELIVERED,
            entity_type="order",
            actor_staff_id=actor_staff_id,
            entity_id=order.id,
            before={"status": previous_status},
            after={"status": DELIVERED, "variants": len(variant_ids)},
        )

        return OrderActionResult(
            id=order.id,
            order_number=_order_number(order),
            status=DELIVERED,
            previous_status=previous_status,
            verified_payment_amount=_money(snapshot.verified_payment_amount),
        )

    return run_locked_operation_in_session(
        session, operation, OperationClass.STOCK_AFFECTING
    )


def _write_sale(session: Session, *, order: Order, actor_staff_id: uuid.UUID) -> Sale:
    """The sale row of a delivered order.

    One sale per order. The rows are written from the order's own snapshot,
    so the sale and the order can never disagree about the money.
    """
    existing = session.scalar(select(Sale.id).where(Sale.order_id == order.id).limit(1))
    if existing is not None:
        raise AdminError("stock_already_consumed", "This order has already been delivered.", 409)

    sale = Sale(
        sale_number=f"SALE-{order.order_number}",
        source="online",
        order_id=order.id,
        customer_id=order.customer_id,
        product_gross_amount=order.subtotal,
        product_discount_amount=order.discount_total,
        product_net_amount=order.subtotal - order.discount_total,
        delivery_charge_collected=order.delivery_charge,
        status="completed",
        recorded_by_staff_id=actor_staff_id,
        payment_method=order.payment_method,
        notes=None,
    )
    session.add(sale)
    session.flush()

    items = session.scalars(
        select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id)
    ).all()
    for item in items:
        session.add(
            SaleItem(
                sale_id=sale.id,
                variant_id=item.variant_id,
                quantity=item.quantity,
                unit_price=item.unit_price,
                discount=item.line_discount,
                net_amount=item.line_total,
                cogs_amount=Decimal("0.00"),
            )
        )
    session.flush()
    return sale


# ---------------------------------------------------------------- the internal note


def add_internal_note(
    session: Session,
    *,
    order_id: uuid.UUID,
    staff_user_id: uuid.UUID,
    note: str,
) -> OrderActionResult:
    """Add an internal note to an order.

    The note is only visible to the staff. It is never shown to a guest and
    it never reaches the public tracking answer.
    """
    order = _order_or_404(session, order_id)
    session.add(OrderInternalNote(order_id=order.id, staff_user_id=staff_user_id, note=note))
    session.flush()

    write_audit_log(
        session,
        action=ACTION_NOTE_ADDED,
        entity_type="order",
        actor_staff_id=staff_user_id,
        entity_id=order.id,
        after={"note_length": len(note)},
    )
    session.commit()

    return OrderActionResult(
        id=order.id,
        order_number=_order_number(order),
        status=order.status,
        previous_status=order.status,
    )


__all__ = [
    "ACTION_CANCEL",
    "ACTION_CONFIRM",
    "ACTION_DELIVERED",
    "ACTION_NOTE_ADDED",
    "ACTION_PAYMENT_REJECTED",
    "ACTION_PAYMENT_VERIFIED",
    "ACTION_STATUS_CHANGED",
    "OrderActionResult",
    "add_internal_note",
    "cancel_order",
    "change_order_status",
    "confirm_order",
    "deliver_order",
    "reject_payment",
    "verify_payment",
]
