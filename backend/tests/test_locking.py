"""Step 7B: the locking helper enforces docs/DB_SCHEMA.md section 11. No database is used."""
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError

from app import locking
from app.locking import (
    LockLevel,
    LockOrderError,
    LockScope,
    OperationClass,
    RestartRequired,
    run_locked_operation,
)

A = OperationClass.STOCK_AFFECTING
B = OperationClass.ORDER_ONLY


def sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


def ids(n: int) -> list[uuid.UUID]:
    return sorted(uuid.uuid4() for _ in range(n))


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class FakeSession:
    """Records statements and returns queued rows; each call to execute pops one queue entry."""

    def __init__(self, *queue):
        self.queue = list(queue)
        self.statements = []
        self.params = []
        self.commits = self.rollbacks = self.closes = 0

    def execute(self, stmt, params=None):
        self.statements.append(stmt)
        self.params.append(params)
        return FakeResult(self.queue.pop(0) if self.queue else [])

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closes += 1


class FakePgError(Exception):
    def __init__(self, sqlstate):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def db_error(sqlstate) -> DBAPIError:
    return DBAPIError("SELECT 1", {}, FakePgError(sqlstate))


def row(identifier=None):
    return SimpleNamespace(id=identifier or uuid.uuid4())


# ---- statements --------------------------------------------------------------------------------------


def test_statements_lock_rows_in_a_defined_order():
    v1, v2 = ids(2)
    stock = sql(locking.stock_levels_stmt([v2, v1]))
    assert "FOR UPDATE" in stock and "ORDER BY stock_levels.variant_id" in stock
    lots = sql(locking.lots_fifo_stmt([v1]))
    assert "FOR UPDATE" in lots and "quantity_remaining > " in lots
    assert "ORDER BY inventory_lots.variant_id, inventory_lots.received_at, inventory_lots.id" in lots
    assert "FOR UPDATE SKIP LOCKED" in sql(locking.order_stmt(uuid.uuid4(), skip_locked=True))
    assert "SKIP LOCKED" not in sql(locking.order_stmt(uuid.uuid4()))
    assert "FOR UPDATE SKIP LOCKED" in sql(locking.checkout_session_stmt(uuid.uuid4(), skip_locked=True))
    for builder in (locking.payments_stmt, locking.holds_by_order_stmt, locking.reservations_stmt,
                    locking.shipments_stmt, locking.holds_by_session_stmt, locking.customer_rewards_stmt):
        assert "ORDER BY" in sql(builder(uuid.uuid4())) and "FOR UPDATE" in sql(builder(uuid.uuid4()))


# ---- the hierarchy -----------------------------------------------------------------------------------


def test_levels_are_numbered_as_documented():
    assert [int(level) for level in LockLevel] == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert LockLevel.STOCK_LEVELS < LockLevel.INVENTORY_LOTS < LockLevel.CHECKOUT_SESSIONS < LockLevel.ORDERS


def test_confirm_recipe_follows_the_hierarchy():
    variant, order_id = ids(1)[0], uuid.uuid4()
    session = FakeSession([row(variant)], [row(order_id)], [], [], [])
    scope = LockScope(session, A)
    scope.lock_stock_levels([variant])
    scope.lock_order(order_id)
    scope.lock_payments(order_id)
    scope.lock_holds(order_id=order_id)
    scope.lock_reservations(order_id)
    assert scope.current_level == int(LockLevel.STOCK_RESERVATIONS)
    assert scope.holds_order(order_id)


def test_return_after_delivery_recipe_follows_the_hierarchy():
    variant, order_id = ids(1)[0], uuid.uuid4()
    session = FakeSession([row(variant)], [], [row(order_id)], [], [], [])
    scope = LockScope(session, A)
    scope.lock_stock_levels([variant])
    scope.lock_lots_fifo([variant])
    scope.lock_order(order_id)
    scope.lock_shipments(order_id)
    scope.lock_customer_rewards(uuid.uuid4())
    assert scope.current_level == int(LockLevel.CUSTOMER_PROGRAM)


def test_cancellation_and_pre_delivery_return_recipe_never_touch_stock():
    order_id = uuid.uuid4()
    session = FakeSession([row(order_id)], [], [], [], [], [])
    scope = LockScope(session, B)
    scope.lock_order(order_id)
    scope.lock_payments(order_id)
    scope.lock_holds(order_id=order_id)
    scope.lock_reservations(order_id)
    scope.lock_shipments(order_id)
    scope.lock_customer_rewards(uuid.uuid4())  # reward release in the same transaction
    assert scope.current_level == int(LockLevel.CUSTOMER_PROGRAM)


def test_submit_recipe_with_a_new_order_and_reward():
    variant, checkout, order_id = ids(1)[0], uuid.uuid4(), uuid.uuid4()
    session = FakeSession([row(variant)], [row(checkout)], [], [])
    scope = LockScope(session, A)
    scope.lock_stock_levels([variant])
    scope.lock_checkout_session(checkout)
    scope.adopt_new_order(order_id)
    scope.lock_holds(order_id=order_id)
    scope.lock_customer_rewards(uuid.uuid4())


def test_going_down_a_level_is_rejected():
    order_id = uuid.uuid4()
    scope = LockScope(FakeSession([row(order_id)]), A)
    scope.lock_order(order_id)
    with pytest.raises(LockOrderError):
        scope.lock_stock_levels(ids(1))
    with pytest.raises(LockOrderError):
        scope.lock_lots_fifo(ids(1))
    with pytest.raises(LockOrderError):
        scope.lock_checkout_session(uuid.uuid4())


def test_customer_rows_must_come_after_the_order():
    scope = LockScope(FakeSession([]), A)
    scope.lock_customer_rewards(uuid.uuid4())
    with pytest.raises(LockOrderError):
        scope.lock_order(uuid.uuid4())


def test_order_only_operations_cannot_lock_stock_or_lots():
    scope = LockScope(FakeSession(), B)
    with pytest.raises(LockOrderError):
        scope.lock_stock_levels(ids(1))
    with pytest.raises(LockOrderError):
        scope.lock_lots_fifo(ids(1))


def test_keys_within_a_level_must_ascend():
    low, high = ids(2)
    scope = LockScope(FakeSession([row(high)], [row(low)]), A)
    scope.lock_stock_levels([high])
    with pytest.raises(LockOrderError):
        scope.lock_stock_levels([low])


def test_unsorted_input_is_sorted_before_locking():
    low, high = ids(2)
    session = FakeSession([row(low), row(high)])
    scope = LockScope(session, A)
    scope.lock_stock_levels([high, low, high])
    compiled = session.statements[0].compile(dialect=postgresql.dialect())
    assert list(compiled.params.values())[0] == [low, high]


def test_children_need_the_parent_order_lock():
    scope = LockScope(FakeSession(), B)
    other = uuid.uuid4()
    for call in (scope.lock_payments, scope.lock_reservations, scope.lock_shipments):
        with pytest.raises(LockOrderError):
            call(other)
    with pytest.raises(LockOrderError):
        scope.lock_holds(order_id=other)
    with pytest.raises(LockOrderError):
        scope.lock_holds(session_id=other)
    with pytest.raises(ValueError):
        scope.lock_holds()


def test_a_skipped_order_is_not_treated_as_locked():
    order_id = uuid.uuid4()
    scope = LockScope(FakeSession([]), B)
    assert scope.lock_order(order_id, skip_locked=True) is None
    assert not scope.holds_order(order_id)
    with pytest.raises(LockOrderError):
        scope.lock_payments(order_id)


def test_checkout_holds_can_be_locked_under_the_session_lock():
    checkout = uuid.uuid4()
    scope = LockScope(FakeSession([row(checkout)], []), B)
    scope.lock_checkout_session(checkout, skip_locked=True)
    assert scope.holds_session(checkout)
    scope.lock_holds(session_id=checkout)


def test_empty_stock_requests_lock_nothing():
    session = FakeSession()
    scope = LockScope(session, A)
    assert scope.lock_stock_levels([]) == [] and scope.lock_lots_fifo([]) == []
    assert session.statements == []


# ---- rule 6: restart instead of upgrading -------------------------------------------------------------


def test_restart_as_a_different_class_is_requested_not_performed():
    scope = LockScope(FakeSession(), B)
    with pytest.raises(RestartRequired) as caught:
        scope.restart_as(A, "order is already delivered")
    assert caught.value.next_class is A
    with pytest.raises(LockOrderError):
        scope.restart_as(B)


def test_operation_restarts_as_class_a_with_a_fresh_transaction():
    sessions, classes = [], []

    def factory():
        sessions.append(FakeSession())
        return sessions[-1]

    def operation(scope):
        classes.append(scope.operation_class)
        if scope.operation_class is B:
            scope.restart_as(A, "return prepared as 'before delivery' found the order delivered")
        return "done"

    assert run_locked_operation(factory, operation, B) == "done"
    assert classes == [B, A]
    assert [s.rollbacks for s in sessions] == [1, 0]
    assert [s.commits for s in sessions] == [0, 1]
    assert all(s.closes == 1 for s in sessions)


def test_restarts_are_bounded():
    def operation(scope):
        scope.restart_as(A if scope.operation_class is B else B)

    with pytest.raises(RestartRequired):
        run_locked_operation(FakeSession, operation, B, max_attempts=2)


# ---- retries ------------------------------------------------------------------------------------------


def test_deadlock_is_rolled_back_and_retried():
    calls, sessions = [], []

    def factory():
        sessions.append(FakeSession())
        return sessions[-1]

    def operation(scope):
        calls.append(1)
        if len(calls) == 1:
            raise db_error("40P01")
        return "ok"

    assert run_locked_operation(factory, operation, A) == "ok"
    assert len(calls) == 2 and sessions[0].rollbacks == 1 and sessions[1].commits == 1


def test_serialization_failure_is_retryable_but_other_errors_are_not():
    assert locking.is_retryable(db_error("40001"))
    assert not locking.is_retryable(db_error("23505"))
    assert not locking.is_retryable(db_error("55P03"))  # lock timeout is surfaced, not retried
    legacy = DBAPIError("SELECT 1", {}, SimpleNamespace(pgcode="40P01"))
    assert locking.is_retryable(legacy)

    def operation(scope):
        raise db_error("23505")

    session = FakeSession()
    with pytest.raises(DBAPIError):
        run_locked_operation(lambda: session, operation, A)
    assert session.rollbacks == 1 and session.closes == 1


def test_retries_stop_after_max_attempts():
    def operation(scope):
        raise db_error("40P01")

    with pytest.raises(DBAPIError):
        run_locked_operation(FakeSession, operation, A, max_attempts=2)


def test_any_other_exception_rolls_back_and_closes():
    session = FakeSession()

    def operation(scope):
        raise LockOrderError("boom")

    with pytest.raises(LockOrderError):
        run_locked_operation(lambda: session, operation, A)
    assert session.rollbacks == 1 and session.closes == 1 and session.commits == 0


def test_lock_timeout_is_set_locally_and_validated():
    session = FakeSession()
    assert run_locked_operation(lambda: session, lambda scope: 7, A, lock_timeout="2s") == 7
    assert session.params[0] == {"value": "2s"}
    assert "set_config('lock_timeout'" in str(session.statements[0])
    assert session.commits == 1
    for bad in ("5; DROP TABLE orders", "five", ""):
        with pytest.raises(ValueError):
            run_locked_operation(FakeSession, lambda scope: None, A, lock_timeout=bad)
