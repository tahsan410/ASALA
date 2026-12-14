"""The public tracking endpoint and the retention cleanup against a REAL PostgreSQL.

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head`. Remote hosts (for example
Neon) are refused on purpose.

What this file proves that the unit tests cannot:

* the endpoint **fails closed** when the secret configuration is missing, and
  answers 503 rather than doing a lookup;
* the endpoint **fails closed** when the rotation is unsafe;
* the per-identifier limit refuses the sixth failed attempt and answers 429;
* a **successful** lookup is not counted, so a customer who tracks their
  order many times is never locked out;
* the address count **never** refuses, however high it is;
* the rows written under the old secret are still counted during a rotation,
  so a counter never resets;
* the failure log holds **no** order number, no phone and no address;
* the public answer carries **no** phone, no address, no TrxID and no payer's
  number;
* the retention cleanup deletes the rows that aged out and keeps the ones
  that did not.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.catalog import Category, Product, ProductVariant
from app.models.inventory import StockLevel
from app.models.orders import Order
from app.models.tracking import TrackingFailure

pytestmark = pytest.mark.pg


# A stand-in for the server-side secrets. The real ones never leave the
# environment; these tests only need values that behave like them.
SECRET = "test-hmac-secret-value"
OLD_SECRET = "previous-test-hmac-secret"
PEPPER = "test-pepper-value"
OLD_PEPPER = "previous-test-pepper"

# The phone the test orders are placed with.
PHONE = "01712345678"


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


def make_variant(db, *, price="350.00", stock=50):
    """A sellable variant with stock."""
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
        "phone": PHONE,
        "deliveryZone": "dhaka_city",
        "district": "Dhaka",
        "area": "Mirpur",
        "addressLine": "House 12, Road 5, Mirpur 10",
        "paymentMethod": "cod",
        "advanceMethod": "bkash",
        "trxId": "T" + uuid.uuid4().hex[:9].upper(),
    }
    data.update(overrides)
    request = CheckoutRequest.model_validate({k: v for k, v in data.items() if v is not None})
    checkout_service.place_order(db, request)
    return db.scalar(select(Order).where(Order.idempotency_key == request.idempotency_key))


def number_of(order) -> str:
    return f"ASALA-{int(order.order_number):06d}"


@pytest.fixture
def tracking_settings(monkeypatch):
    """Install a settings object with usable secrets."""
    from app.tracking import service

    class _Settings:
        tracking_hmac_secret = SECRET
        tracking_hmac_secret_previous = OLD_SECRET
        tracking_pepper = PEPPER
        tracking_pepper_previous = OLD_PEPPER
        tracking_enabled = True
        tracking_retention_hours = 24

    monkeypatch.setattr(service, "get_settings", lambda: _Settings())
    return _Settings()


@pytest.fixture
def client(db):
    """A client whose database session is the test's own session."""
    from fastapi.testclient import TestClient

    from app.deps import get_session, get_write_session
    from app.main import app

    def write_session():
        yield db

    def read_session():
        yield db

    app.dependency_overrides[get_write_session] = write_session
    app.dependency_overrides[get_session] = read_session
    client = TestClient(app)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()


# ---- the endpoint fails closed ----------------------------------------------------------------------


def test_the_endpoint_is_disabled_by_default(db, client, monkeypatch):
    """The tracking stays off until the owner turns it on."""
    from app.tracking import service

    class _Off:
        tracking_hmac_secret = SECRET
        tracking_hmac_secret_previous = OLD_SECRET
        tracking_pepper = PEPPER
        tracking_pepper_previous = OLD_PEPPER
        tracking_enabled = False
        tracking_retention_hours = 24

    monkeypatch.setattr(service, "get_settings", lambda: _Off())
    response = client.post("/api/tracking/lookup", json={"order_number": "ASALA-000001", "phone": PHONE})
    assert response.status_code == 503, response.text


def test_a_missing_secret_refuses_the_request(db, client, monkeypatch):
    """The fail-closed path: no lookup, no answer, no hash written."""
    from app.tracking import service

    class _NoSecret:
        tracking_hmac_secret = None
        tracking_hmac_secret_previous = None
        tracking_pepper = PEPPER
        tracking_pepper_previous = OLD_PEPPER
        tracking_enabled = True
        tracking_retention_hours = 24

    monkeypatch.setattr(service, "get_settings", lambda: _NoSecret())
    before = db.scalar(select(func.count()).select_from(TrackingFailure))
    response = client.post("/api/tracking/lookup", json={"order_number": "ASALA-000001", "phone": PHONE})
    assert response.status_code == 503, response.text
    after = db.scalar(select(func.count()).select_from(TrackingFailure))
    assert after == before, "a refused request must not write a failure row"


def test_the_refusal_does_not_leak_the_secret(db, client, monkeypatch):
    from app.tracking import service

    class _NoSecret:
        tracking_hmac_secret = "the-secret-value-that-must-not-leak"
        tracking_hmac_secret_previous = None
        tracking_pepper = PEPPER
        tracking_pepper_previous = OLD_PEPPER
        tracking_enabled = True
        tracking_retention_hours = 24

    monkeypatch.setattr(service, "get_settings", lambda: _NoSecret())
    response = client.post("/api/tracking/lookup", json={"order_number": "ASALA-000001", "phone": PHONE})
    assert response.status_code == 503, response.text
    assert "the-secret-value-that-must-not-leak" not in response.text


def test_an_unsafe_rotation_refuses_the_request(db, client, monkeypatch):
    """NEW alone while OLD rows may exist: the counter-reset gap is closed."""
    from app.tracking import service

    class _Unsafe:
        tracking_hmac_secret = "the-new-secret"
        tracking_hmac_secret_previous = None
        tracking_pepper = PEPPER
        tracking_pepper_previous = OLD_PEPPER
        tracking_enabled = True
        tracking_retention_hours = 24

    monkeypatch.setattr(service, "get_settings", lambda: _Unsafe())
    response = client.post("/api/tracking/lookup", json={"order_number": "ASALA-000001", "phone": PHONE})
    assert response.status_code == 503, response.text


# ---- the rate limit ---------------------------------------------------------------------------------


def test_the_first_five_failures_are_answered_and_the_sixth_is_refused(db, client, tracking_settings):
    """Five failures per identifier per fifteen minutes."""
    variant = make_variant(db)
    order = place_order(db, variant)
    wrong_phone = "01999999999"

    for attempt in range(5):
        response = client.post(
            "/api/tracking/lookup", json={"order_number": number_of(order), "phone": wrong_phone}
        )
        assert response.status_code == 404, f"attempt {attempt}: {response.text}"

    response = client.post("/api/tracking/lookup", json={"order_number": number_of(order), "phone": wrong_phone})
    assert response.status_code == 429, response.text
    assert response.json()["detail"]["code"] == "rate_limited"


def test_a_different_identifier_has_its_own_counter(db, client, tracking_settings):
    """The limit is per identifier, not global."""
    variant = make_variant(db)
    order = place_order(db, variant)
    wrong_phone = "01999999999"

    for _ in range(5):
        client.post("/api/tracking/lookup", json={"order_number": number_of(order), "phone": wrong_phone})

    # A different order number is a different identifier, so it is not refused.
    response = client.post("/api/tracking/lookup", json={"order_number": "ASALA-999999", "phone": wrong_phone})
    assert response.status_code == 404, response.text


def test_a_successful_lookup_is_not_counted(db, client, tracking_settings):
    """A customer who tracks their order many times is never locked out."""
    variant = make_variant(db)
    order = place_order(db, variant)

    for _ in range(8):
        response = client.post(
            "/api/tracking/lookup", json={"order_number": number_of(order), "phone": PHONE}
        )
        assert response.status_code == 200, response.text

    rows = db.scalar(select(func.count()).select_from(TrackingFailure))
    assert rows == 0, "a successful lookup must never be counted as a failure"


def test_the_address_count_never_refuses(db, client, tracking_settings):
    """The address threshold is a monitoring signal only."""
    from app.tracking_rules import MAX_FAILURES_PER_ADDRESS

    variant = make_variant(db)
    order = place_order(db, variant)

    # Many different identifiers, all from the same socket peer.
    for index in range(MAX_FAILURES_PER_ADDRESS + 5):
        response = client.post(
            "/api/tracking/lookup",
            json={"order_number": f"ASALA-{800000 + index}", "phone": "01999999999"},
        )
        assert response.status_code == 404, f"{index}: {response.text}"


def test_the_rows_written_under_the_old_secret_are_still_counted(db, client, tracking_settings):
    """The counter stays continuous through the rotation."""
    variant = make_variant(db)
    order = place_order(db, variant)
    wrong_phone = "01999999999"

    # Three failures written under the OLD secret.
    from app.tracking_rules import identifier_hash, normalize_order_number, normalize_tracking_phone

    # The hash is computed over the NORMALISED order number and phone, the
    # same way the endpoint does it, so the old rows really are the rows of
    # this attempt.
    digits = normalize_order_number(number_of(order))
    old_hash = identifier_hash(digits, normalize_tracking_phone("01999999999"), OLD_SECRET)
    for _ in range(3):
        db.add(
            TrackingFailure(
                identifier_hash=old_hash,
                order_number_hash=old_hash,
                address_hash=None,
            )
        )
    db.flush()

    # Two more under the current secret, then the sixth attempt is refused.
    for _ in range(2):
        response = client.post(
            "/api/tracking/lookup", json={"order_number": number_of(order), "phone": wrong_phone}
        )
        assert response.status_code == 404, response.text

    response = client.post("/api/tracking/lookup", json={"order_number": number_of(order), "phone": wrong_phone})
    assert response.status_code == 429, "the old rows must still count towards the limit"


# ---- the privacy ------------------------------------------------------------------------------------


def test_the_failure_log_holds_no_phone_no_order_and_no_address(db, client, tracking_settings):
    variant = make_variant(db)
    order = place_order(db, variant)
    client.post("/api/tracking/lookup", json={"order_number": number_of(order), "phone": "01999999999"})

    rows = db.execute(select(TrackingFailure)).scalars().all()
    assert rows, "the failure must have been recorded"
    for row in rows:
        assert PHONE not in row.identifier_hash
        assert "01999999999" not in row.identifier_hash
        assert order.order_number not in row.identifier_hash
        assert row.address_hash is None or "203.0.113" not in row.address_hash


def test_the_public_answer_carries_nothing_private(db, client, tracking_settings):
    """The guest's answer has no phone, no address, no TrxID and no payer number."""
    variant = make_variant(db)
    order = place_order(db, variant)
    response = client.post("/api/tracking/lookup", json={"order_number": number_of(order), "phone": PHONE})
    assert response.status_code == 200, response.text
    body = response.text

    assert PHONE not in body, "the phone must not be in the answer"
    assert "Rahim Uddin" not in body, "the contact name must not be in the answer"
    assert "House 12" not in body, "the address line must not be in the answer"
    assert "payerNumberLast4" not in body
    assert "gatewayTxnId" not in body
    assert "trxId" not in body
    # The district and the area are in the approved public projection: they
    # say where the parcel is going, which a guest may know.
    assert "shipDistrict" in response.json()


def test_the_public_answer_has_the_expected_shape(db, client, tracking_settings):
    variant = make_variant(db)
    order = place_order(db, variant)
    response = client.post("/api/tracking/lookup", json={"order_number": number_of(order), "phone": PHONE})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["orderNumber"] == number_of(order)
    assert body["status"] == "pending"
    assert body["items"], "the items must be in the answer"
    assert "total" in body


def test_a_wrong_order_and_a_wrong_phone_answer_the_same(db, client, tracking_settings):
    """The two failures must be indistinguishable."""
    variant = make_variant(db)
    order = place_order(db, variant)

    wrong_order = client.post("/api/tracking/lookup", json={"order_number": "ASALA-999999", "phone": PHONE})
    wrong_phone = client.post(
        "/api/tracking/lookup", json={"order_number": number_of(order), "phone": "01999999999"}
    )
    assert wrong_order.status_code == wrong_phone.status_code == 404
    assert wrong_order.json() == wrong_phone.json()


def test_a_phone_in_another_shape_still_matches(db, client, tracking_settings):
    """The phone is normalised the way the checkout normalises it."""
    variant = make_variant(db)
    order = place_order(db, variant)
    response = client.post("/api/tracking/lookup", json={"order_number": number_of(order), "phone": "+8801712345678"})
    assert response.status_code == 200, response.text


# ---- the retention cleanup --------------------------------------------------------------------------


def test_the_cleanup_deletes_the_rows_that_aged_out(db):
    """The sweep removes the old rows and keeps the recent ones."""
    from app.tracking_retention import purge_expired_failures

    now = datetime.now(timezone.utc)
    old = TrackingFailure(
        identifier_hash="a" * 64,
        order_number_hash="b" * 64,
        address_hash=None,
        failed_at=now - timedelta(hours=5),
    )
    recent = TrackingFailure(
        identifier_hash="c" * 64,
        order_number_hash="d" * 64,
        address_hash=None,
        failed_at=now - timedelta(minutes=5),
    )
    db.add_all([old, recent])
    db.flush()

    result = purge_expired_failures(db, retention_hours=1, now=now)
    assert result.deleted == 1, "only the old row may be deleted"

    remaining = db.execute(select(TrackingFailure)).scalars().all()
    assert len(remaining) == 1
    assert remaining[0].id == recent.id


def test_the_cleanup_keeps_everything_when_nothing_aged_out(db):
    from app.tracking_retention import purge_expired_failures

    now = datetime.now(timezone.utc)
    db.add(
        TrackingFailure(
            identifier_hash="e" * 64,
            order_number_hash="f" * 64,
            address_hash=None,
            failed_at=now - timedelta(minutes=1),
        )
    )
    db.flush()
    result = purge_expired_failures(db, retention_hours=24, now=now)
    assert result.deleted == 0


def test_the_cleanup_is_bounded(db):
    """One sweep never deletes more than the bound."""
    from app.tracking_retention import purge_expired_failures

    now = datetime.now(timezone.utc)
    for index in range(12):
        db.add(
            TrackingFailure(
                identifier_hash=f"{index:064d}",
                order_number_hash=f"{index:064d}",
                address_hash=None,
                failed_at=now - timedelta(hours=5),
            )
        )
    db.flush()

    result = purge_expired_failures(db, retention_hours=1, now=now, max_rows=5)
    assert result.deleted == 5
    remaining = db.scalar(select(func.count()).select_from(TrackingFailure))
    assert remaining == 7


def test_a_retention_shorter_than_the_window_is_refused(db):
    """The sweep itself refuses an unsafe retention."""
    from app.tracking_retention import RetentionError, purge_expired_failures

    with pytest.raises(RetentionError):
        purge_expired_failures(db, retention_hours=0)
