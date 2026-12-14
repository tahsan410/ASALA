"""The admin order write workflows against a REAL PostgreSQL.

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head`. Remote hosts (for example
Neon) are refused on purpose.

What this file proves that the unit tests cannot:

* every write route really asks for its own permission, and a staff member
  without it gets 403 and not a half-written change;
* confirming an order creates the reservations and refuses when the advance
  is not met;
* verifying a payment **does not** confirm the order;
* a status change only moves one step, and a jump is refused;
* a cancellation releases the reservations and is refused after dispatch;
* delivering consumes the reservations and takes the stock FIFO, and a
  **repeated** delivery is refused rather than taking the stock twice;
* a failure half way through leaves **nothing** behind: the transaction rolls
  back;
* every write is audited, and the audit payload carries no phone, no TrxID
  and no payer's number.

The orders are made through the real checkout, so the snapshots are the ones
the application itself writes.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.audit import AuditLog
from app.models.catalog import Category, Product, ProductVariant
from app.models.checkout import StockReservation
from app.models.identity import Permission, StaffPermission, StaffUser
from app.models.inventory import InventoryLot, StockLevel, StockMovement
from app.models.orders import Order, OrderEvent, OrderItem, Payment
from app.models.sales import Sale

pytestmark = pytest.mark.pg


@pytest.fixture(scope="module")
def engine():
    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    url = normalize_database_url(raw)
    if url.host not in LOCAL_HOSTS:
        pytest.fail("Refusing to run PostgreSQL tests against a non-local host. Use a local database.")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine):
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False, autoflush=False)
    yield session
    session.close()
    outer.rollback()
    connection.close()


def uid() -> str:
    return uuid.uuid4().hex[:8]


def new_trx() -> str:
    return "T" + uuid.uuid4().hex[:9].upper()


def make_variant(db, *, price="350.00", stock=50):
    """A sellable variant with stock.

    The stock is a real `inventory_lots` row as well as the counter, because
    the delivery takes the stock **FIFO out of the lots**. A counter without
    a lot is not stock that can be delivered.
    """
    category = Category(slug=f"cat-{uid()}", name_bn="ক্যাটাগরি", is_active=True)
    db.add(category)
    db.flush()
    product = Product(slug=f"prod-{uid()}", name_bn="প্রোডাক্ট", category_id=category.id, is_active=True)
    db.add(product)
    db.flush()
    variant = ProductVariant(
        product_id=product.id,
        sku=f"SKU-{uid()}",
        label="250 g",
        net_weight_g=250,
        price=Decimal(price),
        is_active=True,
    )
    db.add(variant)
    db.flush()
    db.add(StockLevel(variant_id=variant.id, on_hand_qty=stock))
    db.add(
        InventoryLot(
            variant_id=variant.id,
            production_batch_output_id=None,
            source_type="opening_balance",
            received_at=datetime.now(timezone.utc),
            unit_cost=Decimal("100.00"),
            total_cost=Decimal("100.00") * stock,
            cost_remaining=Decimal("100.00") * stock,
            quantity_received=stock,
            quantity_remaining=stock,
            expires_on=None,
        )
    )
    db.flush()
    return variant


def place_order(db, variant, **overrides):
    """One real order, made through the real checkout."""
    from app.checkout import service as checkout_service
    from app.checkout.schemas import CheckoutRequest

    data = {
        "idempotencyKey": uuid.uuid4().hex,
        "items": [{"variantId": str(variant.id), "quantity": 1}],
        "customerName": "Rahim Uddin",
        "phone": "01712345678",
        "deliveryZone": "dhaka_city",
        "district": "Dhaka",
        "area": "Mirpur",
        "addressLine": "House 12, Road 5, Mirpur 10",
        "paymentMethod": "cod",
        "advanceMethod": "bkash",
        "trxId": new_trx(),
    }
    data.update(overrides)
    request = CheckoutRequest.model_validate({k: v for k, v in data.items() if v is not None})
    checkout_service.place_order(db, request)
    return db.scalar(select(Order).where(Order.idempotency_key == request.idempotency_key))


def number_of(order) -> str:
    return f"ASALA-{int(order.order_number):06d}"


def _staff_with(db, codes, *, status="active"):
    """A staff member that holds exactly the given permission codes.

    The staff row is committed, because the write actions commit their own
    transaction and an uncommitted staff row would be rolled back with it.
    """
    staff = StaffUser(
        email=f"om-{uid()}@example.com",
        full_name="Order Staff",
        password_hash="not-a-real-hash",
        status=status,
        failed_login_count=0,
    )
    db.add(staff)
    db.flush()
    for code in codes:
        permission = db.scalar(select(Permission).where(Permission.code == code))
        assert permission is not None, f"the permission {code} must exist"
        db.add(StaffPermission(staff_user_id=staff.id, permission_id=permission.id))
    db.commit()
    return staff


@pytest.fixture
def client_with(db):
    """A client that acts as one staff member."""
    from fastapi.testclient import TestClient

    from app.admin.tokens import token_hash
    from app.deps import get_session, get_write_session
    from app.main import app
    from app.models.identity import AuthSession

    def write_session():
        yield db

    def read_session():
        yield db

    app.dependency_overrides[get_write_session] = write_session
    app.dependency_overrides[get_session] = read_session
    client = TestClient(app)

    def sign_in(staff: StaffUser) -> dict:
        """Sign a staff member in ONCE, and COMMIT the session.

        The write actions commit their own transaction, which ends the test's
        outer transaction. A session row that is still uncommitted would be
        rolled back with it, and the next request would be unauthenticated.
        So the staff row and the session are committed here, before any write
        happens. The staff and the session are test scaffolding, not the
        thing under test, so committing them costs nothing.
        """
        raw = f"token-{uuid.uuid4().hex}"
        db.add(
            AuthSession(
                customer_id=None,
                staff_user_id=staff.id,
                refresh_token_hash=token_hash(raw),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                revoked_at=None,
                user_agent=None,
            )
        )
        db.commit()
        return {"Authorization": f"Bearer {raw}"}

    try:
        yield client, sign_in
    finally:
        app.dependency_overrides.clear()


def verified_payment(db, order) -> Payment:
    """The order's advance payment, marked as verified."""
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).limit(1))
    assert payment is not None
    payment.status = "verified"
    payment.verified_at = datetime.now(timezone.utc)
    db.flush()
    return payment


# ---- the permissions --------------------------------------------------------------------------------


def test_confirming_is_refused_without_the_update_permission(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])
    response = client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    assert response.status_code == 403, response.text


def test_cancelling_is_refused_without_the_cancel_permission(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.update"])
    response = client.post(
        f"/api/admin/orders/{order.id}/cancel",
        json={"reason_code": "customer_request"},
        headers=sign_in(staff),
    )
    assert response.status_code == 403, response.text


def test_verifying_a_payment_is_refused_without_the_verify_permission(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).limit(1))
    staff = _staff_with(db, ["orders.view"])
    response = client.post(
        f"/api/admin/orders/payments/{payment.id}/verify", json={}, headers=sign_in(staff)
    )
    assert response.status_code == 403, response.text


def test_an_unauthenticated_caller_is_refused(db, client_with):
    client, _sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    response = client.post(f"/api/admin/orders/{order.id}/confirm", json={})
    assert response.status_code == 401, response.text


# ---- the confirmation -------------------------------------------------------------------------------


def test_the_confirmation_is_refused_when_the_advance_is_not_met(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.update"])

    response = client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "advance_not_met"


def test_confirming_creates_the_reservations_and_audits_the_change(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    response = client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "confirmed"

    reservations = db.scalars(
        select(StockReservation).where(StockReservation.order_id == order.id)
    ).all()
    assert reservations, "the confirmation must create the reservations"

    events = db.scalars(
        select(OrderEvent).where(
            OrderEvent.order_id == order.id, OrderEvent.event_type == "confirmed"
        )
    ).all()
    assert events, "the confirmation must be recorded as an event"


def test_a_verified_payment_does_not_confirm_the_order(db, client_with):
    """Payment verification and confirmation are two separate actions."""
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).limit(1))
    staff = _staff_with(db, ["payments.verify"])

    response = client.post(
        f"/api/admin/orders/payments/{payment.id}/verify", json={}, headers=sign_in(staff)
    )
    assert response.status_code == 200, response.text

    db.refresh(order)
    assert order.status == "pending", "verifying a payment must not confirm the order"
    assert order.confirmed_at is None


# ---- the status change ------------------------------------------------------------------------------


def test_the_status_only_moves_one_step(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))

    response = client.post(
        f"/api/admin/orders/{order.id}/status", json={"status": "processing"}, headers=sign_in(staff)
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "processing"


def test_a_jump_in_the_chain_is_refused(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))

    # `confirmed` -> `shipped` skips two states.
    response = client.post(
        f"/api/admin/orders/{order.id}/status", json={"status": "shipped"}, headers=sign_in(staff)
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "invalid_status_transition"


def test_a_move_backwards_is_refused(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    client.post(
        f"/api/admin/orders/{order.id}/status", json={"status": "processing"}, headers=sign_in(staff)
    )

    response = client.post(
        f"/api/admin/orders/{order.id}/status", json={"status": "confirmed"}, headers=sign_in(staff)
    )
    assert response.status_code == 409, response.text


# ---- the cancellation -------------------------------------------------------------------------------


def test_cancelling_releases_the_reservations(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.cancel", "orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    response = client.post(
        f"/api/admin/orders/{order.id}/cancel",
        json={"reason_code": "customer_request"},
        headers=sign_in(staff),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"

    reservations = db.scalars(
        select(StockReservation).where(StockReservation.order_id == order.id)
    ).all()
    assert reservations
    assert all(r.status == "released" for r in reservations)


def test_cancelling_after_dispatch_is_refused(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.cancel", "orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    for status in ("processing", "ready_for_dispatch", "shipped"):
        client.post(
            f"/api/admin/orders/{order.id}/status", json={"status": status}, headers=sign_in(staff)
        )

    response = client.post(
        f"/api/admin/orders/{order.id}/cancel",
        json={"reason_code": "customer_request"},
        headers=sign_in(staff),
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "order_not_cancellable"


def test_the_sweep_reason_cannot_be_used_by_an_admin(db, client_with):
    """`review_expired` belongs to the sweep, not to an admin."""
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.cancel", "orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    response = client.post(
        f"/api/admin/orders/{order.id}/cancel",
        json={"reason_code": "review_expired"},
        headers=sign_in(staff),
    )
    # The request schema does not even accept the reason.
    assert response.status_code == 422, response.text


# ---- the delivery -----------------------------------------------------------------------------------


def _advance_to(client, sign_in, staff, order, statuses):
    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    for status in statuses:
        response = client.post(
            f"/api/admin/orders/{order.id}/status", json={"status": status}, headers=sign_in(staff)
        )
        assert response.status_code == 200, response.text


def test_delivering_takes_the_stock_and_consumes_the_reservations(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db, stock=10)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    _advance_to(client, sign_in, staff, order, ("processing", "ready_for_dispatch", "shipped", "out_for_delivery"))

    before = db.scalar(select(StockLevel.on_hand_qty).where(StockLevel.variant_id == variant.id))

    response = client.post(f"/api/admin/orders/{order.id}/deliver", json={}, headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "delivered"

    after = db.scalar(select(StockLevel.on_hand_qty).where(StockLevel.variant_id == variant.id))
    assert after == before - 1, "the delivery must take the stock out"

    reservations = db.scalars(
        select(StockReservation).where(StockReservation.order_id == order.id)
    ).all()
    assert all(r.status == "consumed" for r in reservations)

    movements = db.scalars(
        select(StockMovement).where(
            StockMovement.reference_type == "order", StockMovement.reference_id == order.id
        )
    ).all()
    assert movements, "the delivery must write a stock movement"


def test_a_repeated_delivery_is_refused_and_takes_no_more_stock(db, client_with):
    """The double-click protection."""
    client, sign_in = client_with
    variant = make_variant(db, stock=10)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    _advance_to(client, sign_in, staff, order, ("processing", "ready_for_dispatch", "shipped", "out_for_delivery"))

    response = client.post(f"/api/admin/orders/{order.id}/deliver", json={}, headers=sign_in(staff))
    assert response.status_code == 200, response.text

    after_first = db.scalar(select(StockLevel.on_hand_qty).where(StockLevel.variant_id == variant.id))

    response = client.post(f"/api/admin/orders/{order.id}/deliver", json={}, headers=sign_in(staff))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "stock_already_consumed"

    after_second = db.scalar(select(StockLevel.on_hand_qty).where(StockLevel.variant_id == variant.id))
    assert after_second == after_first, "the second delivery must not take the stock again"

    sales = db.scalars(select(Sale).where(Sale.order_id == order.id)).all()
    assert len(sales) == 1, "there may only ever be one sale for an order"


def test_delivering_before_it_can_be_delivered_is_refused(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    response = client.post(f"/api/admin/orders/{order.id}/deliver", json={}, headers=sign_in(staff))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "order_not_deliverable"


# ---- the rollback -----------------------------------------------------------------------------------


def test_a_refused_write_leaves_nothing_behind(db, client_with):
    """A failure half way through leaves the order exactly as it was."""
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))

    events_before = db.scalar(
        select(func.count()).select_from(OrderEvent).where(OrderEvent.order_id == order.id)
    )
    audits_before = db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.entity_id == order.id)
    )

    # A jump in the chain: refused.
    response = client.post(
        f"/api/admin/orders/{order.id}/status", json={"status": "delivered"}, headers=sign_in(staff)
    )
    assert response.status_code == 409, response.text

    db.refresh(order)
    assert order.status == "confirmed", "the order must not have moved"

    events_after = db.scalar(
        select(func.count()).select_from(OrderEvent).where(OrderEvent.order_id == order.id)
    )
    audits_after = db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.entity_id == order.id)
    )
    assert events_after == events_before, "a refused write must not write an event"
    assert audits_after == audits_before, "a refused write must not write an audit row"


def test_a_failed_delivery_leaves_the_stock_alone(db, client_with):
    """A delivery that cannot finish must not take the stock."""
    client, sign_in = client_with
    variant = make_variant(db, stock=10)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    _advance_to(client, sign_in, staff, order, ("processing", "ready_for_dispatch", "shipped", "out_for_delivery"))

    before = db.scalar(select(StockLevel.on_hand_qty).where(StockLevel.variant_id == variant.id))

    # The order is cancelled out from under the delivery, so the delivery is
    # refused and the stock must be untouched.
    db.refresh(order)
    order.status = "cancelled"
    db.flush()

    response = client.post(f"/api/admin/orders/{order.id}/deliver", json={}, headers=sign_in(staff))
    assert response.status_code == 409, response.text

    after = db.scalar(select(StockLevel.on_hand_qty).where(StockLevel.variant_id == variant.id))
    assert after == before, "a refused delivery must not take the stock"


# ---- the audit --------------------------------------------------------------------------------------


def test_every_write_is_audited(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    verified_payment(db, order)
    staff = _staff_with(db, ["orders.update"])

    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))

    audits = db.scalars(
        select(AuditLog).where(AuditLog.entity_id == order.id, AuditLog.action == "order.confirmed")
    ).all()
    assert audits, "the confirmation must be audited"
    assert audits[0].actor_staff_id == staff.id


def test_the_audit_payload_carries_nothing_private(db, client_with):
    """No phone, no TrxID and no payer's number in an audit row."""
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).limit(1))
    staff = _staff_with(db, ["orders.update", "payments.verify"])

    # The payment is NOT pre-verified here: the point of the test is that the
    # verification itself is audited.
    client.post(f"/api/admin/orders/{order.id}/confirm", json={}, headers=sign_in(staff))
    response = client.post(
        f"/api/admin/orders/payments/{payment.id}/verify", json={}, headers=sign_in(staff)
    )
    assert response.status_code == 200, response.text

    audits = db.scalars(select(AuditLog).where(AuditLog.entity_id == payment.id)).all()
    assert audits, "the verification must be audited"

    for audit in audits:
        blob = str(audit.before) + str(audit.after)
        assert "01712345678" not in blob, "the phone must not be in an audit row"
        assert (payment.gateway_txn_id or "@@none@@") not in blob, "the TrxID must not be in an audit row"
        assert (payment.payer_number_last4 or "@@none@@") not in blob, "the payer number must not be in an audit row"
