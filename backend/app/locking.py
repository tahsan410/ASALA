"""Database locking helper (docs/DB_SCHEMA.md section 11, the global lock hierarchy).

Locks are taken only in ascending level, and ascending key order within a level. Child rows may be
locked only while the parent order (or, for checkout holds, the checkout session) is locked.
A transaction that holds an order lock never asks for stock or lot locks: operations are either
stock-affecting (class A, start at level 1) or order-only (class B, never touch levels 1 and 2).
If the state changes so the other class is needed, the operation rolls back and restarts.
"""
import enum
import re
import uuid
from collections.abc import Callable, Iterable
from typing import Any, TypeVar

from sqlalchemy import Select, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.checkout import CheckoutSession, StockHold, StockReservation
from app.models.inventory import InventoryLot, StockLevel
from app.models.orders import Order, Payment, Shipment
from app.models.rewards import CustomerReward

T = TypeVar("T")


class LockLevel(enum.IntEnum):
    STOCK_LEVELS = 1
    INVENTORY_LOTS = 2
    CHECKOUT_SESSIONS = 3
    ORDERS = 4
    PAYMENTS = 5
    STOCK_HOLDS = 6
    STOCK_RESERVATIONS = 7
    ORDER_CHILDREN = 8  # shipments, sales returns and other order child rows
    CUSTOMER_PROGRAM = 9  # customer rewards and referrals, always after the order lock


class OperationClass(enum.Enum):
    STOCK_AFFECTING = "A"  # submit, confirm re-check, deliver, return after delivery, adjustments, production approval
    ORDER_ONLY = "B"  # verify payment, cancel, return before delivery, refund, reward review, sweep, purge


STOCK_AND_LOT_LEVELS = frozenset({LockLevel.STOCK_LEVELS, LockLevel.INVENTORY_LOTS})
RETRYABLE_SQLSTATES = frozenset({"40P01", "40001"})  # deadlock detected, serialization failure
LOCK_TIMEOUT_PATTERN = re.compile(r"^\d+(ms|s|min)$")


class LockOrderError(RuntimeError):
    """A code path tried to take locks against the global hierarchy."""


class RestartRequired(Exception):
    """The state changed so a different operation class is needed: roll back and restart."""

    def __init__(self, next_class: OperationClass, reason: str = "") -> None:
        super().__init__(reason or f"restart as class {next_class.value}")
        self.next_class = next_class
        self.reason = reason


# ---- Statement builders (pure; tested without a database) ---------------------------------------


def stock_levels_stmt(variant_ids: Iterable[uuid.UUID]) -> Select[Any]:
    return (
        select(StockLevel)
        .where(StockLevel.variant_id.in_(list(variant_ids)))
        .order_by(StockLevel.variant_id)
        .with_for_update()
    )


def lots_fifo_stmt(variant_ids: Iterable[uuid.UUID]) -> Select[Any]:
    return (
        select(InventoryLot)
        .where(InventoryLot.variant_id.in_(list(variant_ids)), InventoryLot.quantity_remaining > 0)
        .order_by(InventoryLot.variant_id, InventoryLot.received_at, InventoryLot.id)
        .with_for_update()
    )


def checkout_session_stmt(session_id: uuid.UUID, *, skip_locked: bool = False) -> Select[Any]:
    return select(CheckoutSession).where(CheckoutSession.id == session_id).with_for_update(skip_locked=skip_locked)


def order_stmt(order_id: uuid.UUID, *, skip_locked: bool = False) -> Select[Any]:
    return select(Order).where(Order.id == order_id).with_for_update(skip_locked=skip_locked)


def payments_stmt(order_id: uuid.UUID) -> Select[Any]:
    return select(Payment).where(Payment.order_id == order_id).order_by(Payment.id).with_for_update()


def holds_by_order_stmt(order_id: uuid.UUID) -> Select[Any]:
    return select(StockHold).where(StockHold.order_id == order_id).order_by(StockHold.id).with_for_update()


def holds_by_session_stmt(session_id: uuid.UUID) -> Select[Any]:
    return (
        select(StockHold)
        .where(StockHold.checkout_session_id == session_id)
        .order_by(StockHold.id)
        .with_for_update()
    )


def reservations_stmt(order_id: uuid.UUID) -> Select[Any]:
    return (
        select(StockReservation)
        .where(StockReservation.order_id == order_id)
        .order_by(StockReservation.id)
        .with_for_update()
    )


def shipments_stmt(order_id: uuid.UUID) -> Select[Any]:
    return select(Shipment).where(Shipment.order_id == order_id).order_by(Shipment.id).with_for_update()


def customer_rewards_stmt(customer_id: uuid.UUID) -> Select[Any]:
    return (
        select(CustomerReward)
        .where(CustomerReward.customer_id == customer_id)
        .order_by(CustomerReward.id)
        .with_for_update()
    )


# ---- The scope that enforces the hierarchy --------------------------------------------------------


class LockScope:
    """One scope per transaction. Every lock goes through it, so the hierarchy cannot be bypassed."""

    def __init__(self, session: Session, operation_class: OperationClass) -> None:
        self.session = session
        self.operation_class = operation_class
        self._level = 0
        self._last_key: dict[LockLevel, Any] = {}
        self._held_orders: set[uuid.UUID] = set()
        self._held_sessions: set[uuid.UUID] = set()

    @property
    def current_level(self) -> int:
        return self._level

    def holds_order(self, order_id: uuid.UUID) -> bool:
        return order_id in self._held_orders

    def holds_session(self, session_id: uuid.UUID) -> bool:
        return session_id in self._held_sessions

    def restart_as(self, next_class: OperationClass, reason: str = "") -> None:
        """Rule 6: never upgrade while holding the order lock. Roll back and restart instead."""
        if next_class is self.operation_class:
            raise LockOrderError("restarting as the same operation class would not change anything")
        raise RestartRequired(next_class, reason)

    # -- internals
    def _enter(self, level: LockLevel, keys: list[Any]) -> None:
        if self.operation_class is OperationClass.ORDER_ONLY and level in STOCK_AND_LOT_LEVELS:
            raise LockOrderError(f"order-only operations may not lock {level.name}; restart as class A")
        if level < self._level:
            raise LockOrderError(
                f"cannot lock {level.name} (level {int(level)}) after level {self._level}: locks must ascend"
            )
        previous = self._last_key.get(level)
        if previous is not None and keys and keys[0] <= previous:
            raise LockOrderError(f"{level.name} rows must be locked in ascending key order")
        self._level = int(level)
        if keys:
            self._last_key[level] = keys[-1]

    def _all(self, stmt: Select[Any]) -> list[Any]:
        return list(self.session.execute(stmt).scalars().all())

    def _record_last(self, level: LockLevel, rows: list[Any]) -> None:
        if rows:
            self._last_key[level] = rows[-1].id

    def _require_order(self, order_id: uuid.UUID, what: str) -> None:
        if order_id not in self._held_orders:
            raise LockOrderError(f"{what} may only be locked while holding the parent order lock")

    # -- level 1 and 2: stock-affecting operations only
    def lock_stock_levels(self, variant_ids: Iterable[uuid.UUID]) -> list[Any]:
        ids = sorted(set(variant_ids))
        if not ids:
            return []
        self._enter(LockLevel.STOCK_LEVELS, ids)
        return self._all(stock_levels_stmt(ids))

    def lock_lots_fifo(self, variant_ids: Iterable[uuid.UUID]) -> list[Any]:
        ids = sorted(set(variant_ids))
        if not ids:
            return []
        self._enter(LockLevel.INVENTORY_LOTS, ids)
        return self._all(lots_fifo_stmt(ids))

    # -- level 3 and 4
    def lock_checkout_session(self, session_id: uuid.UUID, *, skip_locked: bool = False) -> Any | None:
        self._enter(LockLevel.CHECKOUT_SESSIONS, [session_id])
        rows = self._all(checkout_session_stmt(session_id, skip_locked=skip_locked))
        if not rows:
            return None
        self._held_sessions.add(session_id)
        return rows[0]

    def lock_order(self, order_id: uuid.UUID, *, skip_locked: bool = False) -> Any | None:
        self._enter(LockLevel.ORDERS, [order_id])
        rows = self._all(order_stmt(order_id, skip_locked=skip_locked))
        if not rows:
            return None
        self._held_orders.add(order_id)
        return rows[0]

    def adopt_new_order(self, order_id: uuid.UUID) -> None:
        """An order inserted by this transaction is implicitly locked by it."""
        self._enter(LockLevel.ORDERS, [order_id])
        self._held_orders.add(order_id)

    # -- level 5 to 8: children, only under the parent lock
    def lock_payments(self, order_id: uuid.UUID) -> list[Any]:
        self._require_order(order_id, "payments")
        self._enter(LockLevel.PAYMENTS, [])
        rows = self._all(payments_stmt(order_id))
        self._record_last(LockLevel.PAYMENTS, rows)
        return rows

    def lock_holds(self, *, order_id: uuid.UUID | None = None, session_id: uuid.UUID | None = None) -> list[Any]:
        if order_id is not None:
            self._require_order(order_id, "holds")
            stmt = holds_by_order_stmt(order_id)
        elif session_id is not None:
            if session_id not in self._held_sessions:
                raise LockOrderError("holds may only be locked while holding the checkout session or order lock")
            stmt = holds_by_session_stmt(session_id)
        else:
            raise ValueError("lock_holds needs an order_id or a session_id")
        self._enter(LockLevel.STOCK_HOLDS, [])
        rows = self._all(stmt)
        self._record_last(LockLevel.STOCK_HOLDS, rows)
        return rows

    def lock_reservations(self, order_id: uuid.UUID) -> list[Any]:
        self._require_order(order_id, "reservations")
        self._enter(LockLevel.STOCK_RESERVATIONS, [])
        rows = self._all(reservations_stmt(order_id))
        self._record_last(LockLevel.STOCK_RESERVATIONS, rows)
        return rows

    def lock_shipments(self, order_id: uuid.UUID) -> list[Any]:
        self._require_order(order_id, "shipments")
        self._enter(LockLevel.ORDER_CHILDREN, [])
        rows = self._all(shipments_stmt(order_id))
        self._record_last(LockLevel.ORDER_CHILDREN, rows)
        return rows

    # -- level 9: customer-level program rows, always after the order lock
    def lock_customer_rewards(self, customer_id: uuid.UUID) -> list[Any]:
        self._enter(LockLevel.CUSTOMER_PROGRAM, [])
        rows = self._all(customer_rewards_stmt(customer_id))
        self._record_last(LockLevel.CUSTOMER_PROGRAM, rows)
        return rows


# ---- Running an operation with bounded retries ---------------------------------------------------


def is_retryable(exc: DBAPIError) -> bool:
    """Deadlock (40P01) or serialization failure (40001). Lock timeouts are not retried."""
    code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    return code in RETRYABLE_SQLSTATES


def run_locked_operation(
    session_factory: Callable[[], Session],
    operation: Callable[[LockScope], T],
    initial_class: OperationClass,
    *,
    max_attempts: int = 3,
    lock_timeout: str = "5s",
) -> T:
    """Run one transaction. Retries on deadlock or serialization failure, and restarts with the right
    operation class when the operation asks for it (rule 6). Operations must be idempotent."""
    if not LOCK_TIMEOUT_PATTERN.match(lock_timeout):
        raise ValueError("lock_timeout must look like 500ms, 5s or 1min")
    operation_class = initial_class
    attempt = 0
    while True:
        attempt += 1
        session = session_factory()
        try:
            session.execute(
                text("SELECT set_config('lock_timeout', :value, true)"), {"value": lock_timeout}
            )
            result = operation(LockScope(session, operation_class))
            session.commit()
            return result
        except RestartRequired as restart:
            session.rollback()
            if attempt >= max_attempts:
                raise
            operation_class = restart.next_class
        except DBAPIError as exc:
            session.rollback()
            if attempt >= max_attempts or not is_retryable(exc):
                raise
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()


def run_locked_operation_in_session(
    session: Session,
    operation: Callable[[LockScope], T],
    initial_class: OperationClass,
    *,
    max_attempts: int = 3,
    lock_timeout: str = "5s",
) -> T:
    """Run one transaction on the caller's OWN session, and leave the session open.

    This is the variant a request handler uses. `run_locked_operation` opens
    and closes its own session, which is right for a background job but wrong
    for a request: the request's session owns the transaction, so the change
    and the audit row commit together with everything else the request did.

    The differences from `run_locked_operation`:

    * the caller's session is used and is **not** closed afterwards;
    * the transaction is committed here, so the caller must not commit again.
    """
    if not LOCK_TIMEOUT_PATTERN.match(lock_timeout):
        raise ValueError("lock_timeout must look like 500ms, 5s or 1min")
    operation_class = initial_class
    attempt = 0
    while True:
        attempt += 1
        try:
            session.execute(
                text("SELECT set_config('lock_timeout', :value, true)"), {"value": lock_timeout}
            )
            result = operation(LockScope(session, operation_class))
            session.commit()
            return result
        except RestartRequired as restart:
            session.rollback()
            if attempt >= max_attempts:
                raise
            operation_class = restart.next_class
        except DBAPIError as exc:
            session.rollback()
            if attempt >= max_attempts or not is_retryable(exc):
                raise
        except BaseException:
            session.rollback()
            raise
