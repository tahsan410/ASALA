"""The admin order read API against a REAL PostgreSQL, through the real HTTP API.

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head`. Remote hosts (for example
Neon) are refused on purpose.

What this file proves that the unit tests cannot:

* every route really asks for `orders.view`, and a staff member without it
  gets 403 and not a half-read;
* the answers are the shapes the browser expects, with camelCase names;
* the money in the answer is the snapshot that was written when the order was
  placed, and a later price change does not rewrite it;
* the pagination really pages, and the filters really narrow;
* the sensitive parts of an order (the phone, the address, the TrxID) are in
  the admin answer, and the public tracking answer still does not carry them.

The orders are made through the real checkout, so the snapshots are the ones
the application itself writes.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.catalog import Category, Product, ProductVariant
from app.models.identity import Permission, StaffPermission, StaffUser
from app.models.inventory import StockLevel
from app.models.orders import Order, OrderItem, Payment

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
    """A sellable variant with stock."""
    category = Category(slug=f"cat-{uid()}", name_bn="\u0995\u09cd\u09af\u09be\u099f\u09be\u0997\u09b0\u09bf", is_active=True)
    db.add(category)
    db.flush()
    product = Product(slug=f"prod-{uid()}", name_bn="\u09aa\u09b0\u09c0\u0995\u09cd\u09b7\u09be\u09b0 \u099a\u09be", category_id=category.id, is_active=True)
    db.add(product)
    db.flush()
    variant = ProductVariant(product_id=product.id, sku=f"SKU-{uid()}", label="250 g", net_weight_g=250, price=Decimal(price), is_active=True)
    db.add(variant)
    db.flush()
    db.add(StockLevel(variant_id=variant.id, on_hand_qty=stock))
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
    """The customer-facing order number of an order."""
    return f"ASALA-{int(order.order_number):06d}"


def ids_in(response, *orders) -> list[str]:
    """The ids of the rows of one list answer that are one of the given orders.

    The checkout commits its own transaction, so the orders a test makes stay
    in the database after the test rolls back. A test must therefore never
    count the whole list: it counts the rows of its own orders, which are
    found by their unique order numbers.
    """
    wanted = {number_of(order) for order in orders}
    return [item["id"] for item in response.json()["items"] if item["orderNumber"] in wanted]


def _staff_with(db, codes, *, status="active"):
    """A staff member that holds exactly the given permission codes."""
    staff = StaffUser(
        email=f"om-{uid()}@example.com",
        full_name="Order Staff",
        password_hash="[REDACTED]",
        status=status,
        failed_login_count=0,
    )
    db.add(staff)
    db.flush()
    for code in codes:
        permission = db.scalar(select(Permission).where(Permission.code == code))
        assert permission is not None, f"the permission {code} must exist"
        db.add(StaffPermission(staff_user_id=staff.id, permission_id=permission.id))
    db.flush()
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
        db.flush()
        return {"Authorization": f"Bearer {raw}"}

    try:
        yield client, sign_in
    finally:
        app.dependency_overrides.clear()


# ---- the routes ask for the right permission --------------------------------------------


def test_the_list_is_refused_without_the_view_permission(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["orders.update"])
    response = client.get("/api/admin/orders", headers=sign_in(staff))
    assert response.status_code == 403, response.text


def test_the_list_is_allowed_with_the_view_permission(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["orders.view"])
    response = client.get("/api/admin/orders", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert "items" in response.json()


def test_the_detail_is_refused_without_the_view_permission(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["payments.view"])
    response = client.get(f"/api/admin/orders/{order.id}", headers=sign_in(staff))
    assert response.status_code == 403, response.text


def test_the_detail_is_allowed_with_the_view_permission(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])
    response = client.get(f"/api/admin/orders/{order.id}", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(order.id)


def test_a_suspended_staff_member_is_refused(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["orders.view"], status="suspended")
    response = client.get("/api/admin/orders", headers=sign_in(staff))
    assert response.status_code in (401, 403), response.text


def test_an_unauthenticated_caller_is_refused(db, client_with):
    client, _sign_in = client_with
    response = client.get("/api/admin/orders")
    assert response.status_code == 401, response.text


def test_the_detail_of_an_unknown_order_is_a_404(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["orders.view"])
    response = client.get(f"/api/admin/orders/{uuid.uuid4()}", headers=sign_in(staff))
    assert response.status_code == 404, response.text


# ---- the list shows what the customer paid --------------------------------------------


def test_the_list_carries_the_snapshot_prices(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db, price="350.00")
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    response = client.get("/api/admin/orders", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    body = response.json()
    # the row of this order, found by its unique number
    mine = [item for item in body["items"] if item["orderNumber"] == number_of(order)]
    assert len(mine) == 1, body["items"]
    item = mine[0]
    assert item["id"] == str(order.id)
    assert item["subtotal"] == 350.0
    assert item["deliveryCharge"] == 60.0
    assert item["total"] == 410.0
    assert item["advanceRequired"] == 60.0
    assert item["balanceDueOnDelivery"] == 350.0
    assert item["itemCount"] == 1
    assert item["totalQuantity"] == 1
    # the advance was submitted but not verified, so the database does not count it
    assert item["advanceRequirementMet"] is False
    assert item["verifiedPaymentAmount"] == 0.0
    assert item["hasActivePayment"] is True


def test_a_later_price_change_does_not_rewrite_the_order(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db, price="350.00")
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    # the shop raises the price after the order was placed
    variant.price = Decimal("500.00")
    db.flush()

    response = client.get(f"/api/admin/orders/{order.id}", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["subtotal"] == 350.0
    assert body["total"] == 410.0
    assert body["items"][0]["unitPrice"] == 350.0
    assert body["items"][0]["lineTotal"] == 350.0


def test_the_detail_carries_the_customer_the_items_and_the_events(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    response = client.get(f"/api/admin/orders/{order.id}", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["contact"]["name"] == "Rahim Uddin"
    assert body["contact"]["phone"] == "+8801712345678"
    assert body["delivery"]["district"] == "Dhaka"
    assert body["delivery"]["area"] == "Mirpur"
    assert body["delivery"]["addressLine"] == "House 12, Road 5, Mirpur 10"
    assert body["delivery"]["zoneName"] == "Dhaka City"

    assert len(body["items"]) == 1
    assert body["items"][0]["quantity"] == 1
    assert body["items"][0]["sku"] == variant.sku

    assert sorted(e["eventType"] for e in body["events"]) == ["payment_submitted", "placed"]

    assert len(body["payments"]) == 1
    payment = body["payments"][0]
    assert payment["status"] == "awaiting_verification"
    assert payment["method"] == "bkash"
    assert payment["amount"] == 60.0
    assert payment["purpose"] == "delivery_charge_advance"


def test_the_admin_answer_carries_the_trxid_but_the_public_one_does_not(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    trx = new_trx()
    order = place_order(db, variant, trxId=trx)
    staff = _staff_with(db, ["orders.view"])

    admin = client.get(f"/api/admin/orders/{order.id}", headers=sign_in(staff))
    assert admin.status_code == 200, admin.text
    assert admin.json()["payments"][0]["gatewayTxnId"] == trx

    # the public tracking answer is built from its own allow-list
    from app.admin.orders_rules import public_projection

    public = public_projection(
        {
            "order_number": order.order_number,
            "status": order.status,
            "placed_at": order.placed_at,
            "delivery_zone_name": order.delivery_zone_name,
            "ship_district": order.ship_district,
            "ship_area": order.ship_area,
            "subtotal": float(order.subtotal),
            "delivery_charge": float(order.delivery_charge),
            "total": float(order.total),
            "advance_required": float(order.advance_required),
            "balance_due_on_delivery": float(order.balance_due_on_delivery),
            "advance_status": "awaiting_verification",
            # the fields that must never leave
            "contact_name": order.contact_name,
            "contact_phone": order.contact_phone,
            "ship_address_line": order.ship_address_line,
            "gateway_txn_id": trx,
            "payer_number_last4": "5678",
        }
    )
    dumped = str(public)
    assert trx not in dumped
    assert "+8801712345678" not in dumped
    assert order.ship_address_line not in dumped
    assert "contact_phone" not in public
    assert "gateway_txn_id" not in public
    assert public["total"] == 410.0


# ---- the pagination and the filters --------------------------------------------


def test_the_list_pages(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    # The five orders of this test share a name that no other order has, so
    # the search isolates them and the count does not depend on what else the
    # database holds.
    marker = f"PageMarker{uuid.uuid4().hex[:8]}"
    made = [place_order(db, variant, customerName=marker) for _ in range(5)]
    staff = _staff_with(db, ["orders.view"])

    numbers = [number_of(order) for order in made]

    first = client.get(f"/api/admin/orders?search={marker}&limit=2&offset=0", headers=sign_in(staff))
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["total"] == 5
    assert len(body["items"]) == 2
    assert all(item["orderNumber"] in numbers for item in body["items"])

    second = client.get(f"/api/admin/orders?search={marker}&limit=2&offset=2", headers=sign_in(staff))
    assert second.status_code == 200, second.text
    # the pages do not overlap
    first_ids = {i["id"] for i in body["items"]}
    second_ids = {i["id"] for i in second.json()["items"]}
    assert first_ids.isdisjoint(second_ids)

    # the last page holds the rest
    third = client.get(f"/api/admin/orders?search={marker}&limit=2&offset=4", headers=sign_in(staff))
    assert third.status_code == 200, third.text
    assert len(third.json()["items"]) == 1
    assert first_ids.isdisjoint({i["id"] for i in third.json()["items"]})


def test_the_list_is_newest_first(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    first_order = place_order(db, variant)
    second_order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    response = client.get("/api/admin/orders", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    ids = [i["id"] for i in response.json()["items"]]
    assert ids.index(str(second_order.id)) < ids.index(str(first_order.id))

def test_the_search_finds_the_order_by_its_number(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    number = number_of(order)
    response = client.get(f"/api/admin/orders?search={number}", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    body = response.json()
    # the order number is unique, so exactly one row matches
    assert body["total"] == 1
    assert body["items"][0]["id"] == str(order.id)


def test_the_search_finds_the_order_by_the_phone(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    response = client.get("/api/admin/orders?search=01712345678", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    # the order of this test is in the answer. Other rows may be there too:
    # the phone is the same in every order this file makes.
    assert str(order.id) in ids_in(response, order)


def test_the_search_finds_the_order_by_the_district(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    response = client.get("/api/admin/orders?search=Mirpur", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert str(order.id) in ids_in(response, order)


def test_the_search_that_finds_nothing_is_an_empty_list(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    response = client.get("/api/admin/orders?search=nothingmatches", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 0
    assert body["items"] == []

def test_the_status_filter_narrows_the_list(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    pending = client.get("/api/admin/orders?status=pending", headers=sign_in(staff))
    assert pending.status_code == 200, pending.text
    assert str(order.id) in ids_in(pending, order)

    shipped = client.get("/api/admin/orders?status=shipped", headers=sign_in(staff))
    assert shipped.status_code == 200, shipped.text
    # no order of this test is shipped
    assert ids_in(shipped, order) == []


def test_an_unknown_status_is_refused(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["orders.view"])
    response = client.get("/api/admin/orders?status=teleported", headers=sign_in(staff))
    assert response.status_code == 422, response.text


def test_the_payment_method_filter_narrows_the_list(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    # every seeded zone has a delivery charge, so a COD order still carries an
    # advance. The order's own payment_method stays "cod" either way.
    order = place_order(db, variant, advanceMethod="nagad")
    staff = _staff_with(db, ["orders.view"])

    response = client.get("/api/admin/orders?payment_method=cod", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert str(order.id) in ids_in(response, order)

    bkash = client.get("/api/admin/orders?payment_method=bkash", headers=sign_in(staff))
    assert bkash.status_code == 200, bkash.text
    # the order of this test is not a bKash order
    assert ids_in(bkash, order) == []


def test_a_page_size_that_is_too_big_is_refused(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["orders.view"])
    response = client.get("/api/admin/orders?limit=100000", headers=sign_in(staff))
    assert response.status_code == 422, response.text


def test_a_search_that_is_too_long_is_refused(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["orders.view"])
    response = client.get(f"/api/admin/orders?search={'x' * 500}", headers=sign_in(staff))
    assert response.status_code == 422, response.text


# ---- the answers are marked as private --------------------------------------------


def test_the_answers_are_not_cached(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["orders.view"])

    listing = client.get("/api/admin/orders", headers=sign_in(staff))
    assert listing.status_code == 200, listing.text
    assert listing.headers.get("cache-control") == "no-store"


def test_the_names_are_camel_case_on_the_wire(db, client_with):
    client, sign_in = client_with
    variant = make_variant(db)
    order = place_order(db, variant)
    staff = _staff_with(db, ["orders.view"])

    response = client.get(f"/api/admin/orders/{order.id}", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    body = response.json()
    assert "orderNumber" in body
    assert "advanceRequired" in body
    assert "balanceDueOnDelivery" in body
    assert "advanceRequirementMet" in body
    assert "order_number" not in body
