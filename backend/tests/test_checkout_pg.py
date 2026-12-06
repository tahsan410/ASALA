"""Guest checkout against a REAL PostgreSQL (marker: pg).

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose schema was created with
`alembic upgrade head` (GitHub Actions does both). Almost every test runs inside a transaction that is rolled
back at the end. The one concurrency test must commit real rows (orders can never be deleted), so use a
database you can throw away. Remote hosts (for example Neon) are refused on purpose.
"""
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import deps
from app.checkout import router as checkout_router
from app.checkout import service
from app.checkout.schemas import CheckoutRequest
from app.db import LOCAL_HOSTS, normalize_database_url
from app.errors import CheckoutError
from app.main import app
from app.models.catalog import Category, Product, ProductVariant
from app.models.checkout import CheckoutSession, StockHold, StockReservation
from app.models.inventory import StockLevel
from app.models.orders import DeliveryZone, DeliveryZoneArea, Order, OrderEvent, OrderItem, Payment

pytestmark = pytest.mark.pg

D = Decimal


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


def make_variant(db, *, price="350.00", stock=10, active=True, product_active=True, product_deleted=False, category_active=True, label=None):
    """A sellable variant (and its stock row). Committed to the surrounding test transaction."""
    category = Category(slug=f"cat-{uid()}", name_bn="ক্যাটাগরি", is_active=category_active)
    db.add(category)
    db.flush()
    product = Product(slug=f"prod-{uid()}", name_bn="পরীক্ষার চা", category_id=category.id, is_active=product_active, deleted_at=func.now() if product_deleted else None)
    db.add(product)
    db.flush()
    variant = ProductVariant(product_id=product.id, sku=f"SKU-{uid()}", label=label or "২৫০ গ্রাম", net_weight_g=250, price=D(price), is_active=active)
    db.add(variant)
    db.flush()
    if stock is not None:
        db.add(StockLevel(variant_id=variant.id, on_hand_qty=stock))
        db.flush()
    db.commit()
    return variant


def zone(db, code) -> DeliveryZone:
    row = db.scalar(select(DeliveryZone).where(DeliveryZone.code == code))
    assert row is not None, f"delivery zone {code} should come from migration 0003"
    return row


def request(items, **overrides) -> CheckoutRequest:
    """items: list of (variant, quantity). Defaults: COD to Dhaka City with a bKash advance."""
    data = {
        "idempotencyKey": uuid.uuid4().hex,
        "items": [{"variantId": str(v.id), "quantity": q} for v, q in items],
        "customerName": "রহিম উদ্দিন",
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
    return CheckoutRequest.model_validate({k: v for k, v in data.items() if v is not None})


def place(db, req):
    return service.place_order(db, req)


def rows(db, model, **where):
    return db.scalars(select(model).filter_by(**where)).all()


def order_of(db, req) -> Order | None:
    return db.scalar(select(Order).where(Order.idempotency_key == req.idempotency_key))


# ---- happy path ---------------------------------------------------------------------------------

def test_guest_checkout_happy_path_cod_dhaka(db):
    variant = make_variant(db, price="350.00", stock=10)
    req = request([(variant, 2)])
    confirmation, created = place(db, req)
    assert created is True and confirmation.replayed is False

    order = order_of(db, req)
    assert order is not None
    # money is calculated here, not by the browser
    assert (order.subtotal, order.delivery_charge, order.total) == (D("700.00"), D("60.00"), D("760.00"))
    assert (order.advance_required, order.balance_due_on_delivery) == (D("60.00"), D("700.00"))
    assert order.payment_method == "cod" and order.delivery_zone_name == "Dhaka City"
    # snapshots
    assert (order.contact_name, order.contact_phone, order.ship_district, order.ship_area) == ("রহিম উদ্দিন", "+8801712345678", "Dhaka", "Mirpur")
    item = rows(db, OrderItem, order_id=order.id)[0]
    assert (item.variant_id, item.unit_price, item.quantity, item.line_total, item.sku) == (variant.id, D("350.00"), 2, D("700.00"), variant.sku)
    assert (item.product_name, item.variant_label, item.net_weight_g) == ("পরীক্ষার চা", "২৫০ গ্রাম", 250)
    # a checkout session exists and is submitted; no discount anywhere
    checkout = db.get(CheckoutSession, order.checkout_session_id)
    assert checkout.status == "submitted" and checkout.submitted_at is not None
    assert order.discount_total == 0 and item.line_discount == 0 and item.discount_source is None
    # response
    assert re.fullmatch(r"ASALA-\d{6,}", confirmation.order_number)
    assert confirmation.order_number == f"ASALA-{int(order.order_number):06d}"
    assert (confirmation.subtotal, confirmation.delivery_charge, confirmation.total) == (700.0, 60.0, 760.0)
    assert (confirmation.advance_required, confirmation.balance_due_on_delivery) == (60.0, 700.0)
    assert confirmation.phone_masked == "+88017•••••678" and confirmation.status == "pending"


def test_order_stays_pending_and_checkout_never_confirms_anything(db):
    variant = make_variant(db)
    req = request([(variant, 1)])
    place(db, req)
    order = order_of(db, req)
    assert order.status == "pending"
    assert order.confirmed_at is None and order.confirmed_by_staff_id is None and order.confirmed_via is None
    assert order.cancelled_at is None and order.attention_flagged_at is None
    events = rows(db, OrderEvent, order_id=order.id)
    assert sorted(e.event_type for e in events) == ["payment_submitted", "placed"]
    assert all(e.actor_system == "checkout" and e.actor_staff_id is None for e in events)
    assert not any(e.event_type in ("confirmed", "payment_verified") for e in events)


def test_the_advance_payment_is_recorded_but_stays_unverified(db):
    variant = make_variant(db)
    trx = new_trx()
    req = request([(variant, 1)], trxId=trx.lower(), payerLast4="5678")
    confirmation, _ = place(db, req)
    order = order_of(db, req)
    payment = rows(db, Payment, order_id=order.id)[0]
    assert (payment.kind, payment.purpose, payment.method, payment.amount) == ("payment", "delivery_charge_advance", "bkash", D("60.00"))
    assert payment.status == "awaiting_verification"
    assert payment.verified_at is None and payment.verified_by_staff_id is None and payment.rejected_reason is None
    assert (payment.gateway_txn_id, payment.payer_number_last4) == (trx, "5678")  # upper-cased
    assert confirmation.advance_status == "awaiting_verification"
    assert confirmation.payment.status == "awaiting_verification" and confirmation.payment.trx_id_masked.endswith(trx[-4:])
    assert trx not in confirmation.model_dump_json()
    # the database itself does not count it as paid
    summary = db.execute(text("SELECT has_active_payment, verified_amount, advance_requirement_met FROM order_payment_summary WHERE order_id = :i"), {"i": order.id}).one()
    assert tuple(summary) == (True, D("0.00"), False)


def test_phone_is_stored_normalised_whatever_the_input_looked_like(db):
    variant = make_variant(db)
    req = request([(variant, 1)], phone="০১৭১২৩৪৫৬৭৮")
    place(db, req)
    assert order_of(db, req).contact_phone == "+8801712345678" == order_of(db, req).ship_phone


def test_order_numbers_come_from_the_sequence_and_increase(db):
    variant = make_variant(db)
    first, second = request([(variant, 1)]), request([(variant, 1)])
    a, _ = place(db, first)
    b, _ = place(db, second)
    assert int(b.order_number.split("-")[1]) > int(a.order_number.split("-")[1])
    assert a.order_number != b.order_number


# ---- delivery charges and advance rules ------------------------------------------------------------

def test_seeded_zone_charges_are_the_single_source_of_truth(db):
    assert {z: zone(db, z).charge for z in ("bpatc", "dhaka_city", "outside_dhaka")} == {"bpatc": D("0.00"), "dhaka_city": D("60.00"), "outside_dhaka": D("110.00")}


@pytest.mark.parametrize("zone_code,charge", [("bpatc", "0.00"), ("dhaka_city", "60.00"), ("outside_dhaka", "110.00")])
def test_delivery_charge_for_every_zone(db, zone_code, charge):
    variant = make_variant(db, price="200.00")
    needs_advance = D(charge) > 0
    req = request([(variant, 1)], deliveryZone=zone_code, paymentMethod="bkash", advanceMethod=None, trxId=new_trx() if needs_advance else None)
    confirmation, _ = place(db, req)
    assert confirmation.delivery_charge == float(charge) and confirmation.total == float(D("200.00") + D(charge))
    assert confirmation.advance_required == float(charge)
    assert order_of(db, req).delivery_zone_name == zone(db, zone_code).name


def test_bpatc_cod_needs_no_advance_and_creates_no_payment_record(db):
    variant = make_variant(db, price="500.00")
    req = request([(variant, 2)], deliveryZone="bpatc", district="Gazipur", area="Savar", paymentMethod="cod", advanceMethod=None, trxId=None)
    confirmation, _ = place(db, req)
    order = order_of(db, req)
    assert (order.delivery_charge, order.advance_required, order.total, order.balance_due_on_delivery) == (D("0.00"), D("0.00"), D("1000.00"), D("1000.00"))
    assert rows(db, Payment, order_id=order.id) == []
    assert [e.event_type for e in rows(db, OrderEvent, order_id=order.id)] == ["placed"]
    assert confirmation.advance_status == "not_required" and confirmation.payment is None
    # the database agrees that nothing is missing before an admin can confirm
    met = db.scalar(text("SELECT advance_requirement_met FROM order_payment_summary WHERE order_id = :i"), {"i": order.id})
    assert met is True


@pytest.mark.parametrize("zone_code,charge", [("dhaka_city", "60.00"), ("outside_dhaka", "110.00")])
@pytest.mark.parametrize("advance_method", ["bkash", "nagad"])
def test_cod_outside_bpatc_requires_the_delivery_charge_in_advance(db, zone_code, charge, advance_method):
    variant = make_variant(db)
    req = request([(variant, 1)], deliveryZone=zone_code, paymentMethod="cod", advanceMethod=advance_method)
    confirmation, _ = place(db, req)
    order = order_of(db, req)
    payment = rows(db, Payment, order_id=order.id)[0]
    assert (order.advance_required, payment.amount, payment.method, payment.status) == (D(charge), D(charge), advance_method, "awaiting_verification")
    assert order.balance_due_on_delivery == order.total - D(charge)
    assert confirmation.payment_method == "cod"
    assert db.scalar(text("SELECT advance_requirement_met FROM order_payment_summary WHERE order_id = :i"), {"i": order.id}) is False


@pytest.mark.parametrize("method", ["bkash", "nagad"])
def test_bkash_and_nagad_require_the_delivery_charge_in_advance(db, method):
    variant = make_variant(db)
    req = request([(variant, 1)], deliveryZone="outside_dhaka", paymentMethod=method, advanceMethod=None)
    confirmation, _ = place(db, req)
    order = order_of(db, req)
    payment = rows(db, Payment, order_id=order.id)[0]
    assert (order.payment_method, payment.method, payment.amount) == (method, method, D("110.00"))
    assert order.balance_due_on_delivery == order.total - D("110.00")  # the product amount is paid on delivery
    assert confirmation.payment.method == method


@pytest.mark.parametrize(
    "overrides",
    [
        {"paymentMethod": "bkash", "advanceMethod": None, "trxId": None},
        {"paymentMethod": "nagad", "advanceMethod": None, "trxId": None},
        {"paymentMethod": "cod", "advanceMethod": "bkash", "trxId": None},
        {"paymentMethod": "cod", "advanceMethod": None},  # advance method missing
    ],
)
def test_missing_payment_details_are_refused_when_an_advance_is_required(db, overrides):
    variant = make_variant(db)
    req = request([(variant, 1)], **overrides)
    with pytest.raises(CheckoutError) as caught:
        place(db, req)
    assert caught.value.code == "payment_details_required"
    assert order_of(db, req) is None


def test_payment_details_are_refused_when_no_advance_is_needed(db):
    variant = make_variant(db)
    req = request([(variant, 1)], deliveryZone="bpatc", paymentMethod="cod", advanceMethod="bkash", trxId=new_trx())
    with pytest.raises(CheckoutError) as caught:
        place(db, req)
    assert caught.value.code == "payment_not_required" and order_of(db, req) is None


def test_advance_method_must_match_the_chosen_online_method(db):
    variant = make_variant(db)
    req = request([(variant, 1)], paymentMethod="bkash", advanceMethod="nagad")
    with pytest.raises(CheckoutError) as caught:
        place(db, req)
    assert caught.value.code == "payment_details_invalid"


def test_zone_free_delivery_threshold_and_minimum_order_use_the_zone_table(db):
    dhaka = zone(db, "dhaka_city")
    dhaka.free_delivery_min_order = D("1000.00")
    dhaka.min_order_amount = D("300.00")
    db.commit()
    cheap = make_variant(db, price="250.00")
    with pytest.raises(CheckoutError) as caught:
        place(db, request([(cheap, 1)]))
    assert caught.value.code == "below_minimum_order" and caught.value.extra["minimumAmount"] == 300.0

    big = make_variant(db, price="1000.00")
    req = request([(big, 1)], paymentMethod="cod", advanceMethod=None, trxId=None)  # free delivery: no advance
    confirmation, _ = place(db, req)
    assert (confirmation.delivery_charge, confirmation.advance_required, confirmation.payment) == (0.0, 0.0, None)

    mid = make_variant(db, price="400.00")  # above the minimum, below the free-delivery threshold
    confirmation, _ = place(db, request([(mid, 1)]))
    assert confirmation.delivery_charge == 60.0


def test_inactive_or_unknown_zone_is_refused(db):
    variant = make_variant(db)
    zone(db, "dhaka_city").is_active = False
    db.commit()
    for code in ("dhaka_city", "no_such_zone"):
        with pytest.raises(CheckoutError) as caught:
            place(db, request([(variant, 1)], deliveryZone=code))
        assert caught.value.code == "zone_unavailable"


def test_the_backend_never_picks_a_cheaper_zone_when_the_address_belongs_to_another(db):
    variant = make_variant(db)
    district = f"Dist{uid()}"
    db.add(DeliveryZoneArea(zone_id=zone(db, "outside_dhaka").id, district=district, area=None))
    db.add(DeliveryZoneArea(zone_id=zone(db, "bpatc").id, district=district, area="CampusArea"))
    db.commit()
    # district is mapped to "outside"; choosing the cheaper "Dhaka City" is refused
    req = request([(variant, 1)], district=district, area="Other", deliveryZone="dhaka_city")
    with pytest.raises(CheckoutError) as caught:
        place(db, req)
    assert caught.value.code == "zone_mismatch" and order_of(db, req) is None
    # the matching zone is accepted; an exact area row wins over the district row
    place(db, request([(variant, 1)], district=district, area="Other", deliveryZone="outside_dhaka"))
    place(db, request([(variant, 1)], district=district.upper(), area="campusarea", deliveryZone="bpatc", paymentMethod="cod", advanceMethod=None, trxId=None))
    with pytest.raises(CheckoutError):
        place(db, request([(variant, 1)], district=district, area="CampusArea", deliveryZone="outside_dhaka"))
    # an unmapped address is accepted as the customer chose it (the mapping is still an open decision)
    place(db, request([(variant, 1)], district=f"Unmapped{uid()}", deliveryZone="outside_dhaka"))


# ---- variants and prices ---------------------------------------------------------------------------

def test_unknown_inactive_archived_variants_are_refused(db):
    good = make_variant(db)
    unknown = request([(good, 1)])
    bad_ids = {
        "random": str(uuid.uuid4()),
        "inactive variant": str(make_variant(db, active=False).id),
        "inactive product": str(make_variant(db, product_active=False).id),
        "archived product": str(make_variant(db, product_deleted=True).id),
        "inactive category": str(make_variant(db, category_active=False).id),
    }
    for name, variant_id in bad_ids.items():
        req = CheckoutRequest.model_validate({**unknown.model_dump(by_alias=True, mode="json"), "idempotencyKey": uuid.uuid4().hex, "items": [{"variantId": variant_id, "quantity": 1}]})
        with pytest.raises(CheckoutError) as caught:
            place(db, req)
        assert caught.value.code == "variant_unavailable" and caught.value.extra["variantIds"] == [variant_id], name
        assert order_of(db, req) is None, name


def test_one_unavailable_item_refuses_the_whole_order(db):
    good, bad = make_variant(db), make_variant(db, active=False)
    req = request([(good, 1), (bad, 1)])
    with pytest.raises(CheckoutError):
        place(db, req)
    assert order_of(db, req) is None


def test_price_tampering_is_caught_the_browser_total_is_never_used(db):
    variant = make_variant(db, price="350.00")
    cheap = request([(variant, 2)], expectedTotal="1.00")  # a manipulated total
    with pytest.raises(CheckoutError) as caught:
        place(db, cheap)
    assert caught.value.code == "price_changed" and caught.value.status_code == 409
    assert caught.value.extra["total"] == 760.0 and caught.value.extra["items"] == [{"variantId": str(variant.id), "unitPrice": 350.0}]
    assert order_of(db, cheap) is None  # nothing was created
    honest = request([(variant, 2)], expectedTotal="760.00")
    confirmation, _ = place(db, honest)
    assert confirmation.total == 760.0


def test_a_price_change_after_the_customer_looked_is_reported_not_silently_applied(db):
    variant = make_variant(db, price="350.00")
    req = request([(variant, 1)], expectedTotal="410.00")  # what the customer saw: 350 + 60
    variant.price = D("400.00")  # the shop changed the price meanwhile
    db.commit()
    with pytest.raises(CheckoutError) as caught:
        place(db, req)
    assert caught.value.code == "price_changed" and caught.value.extra["total"] == 460.0
    assert order_of(db, req) is None


def test_the_order_uses_the_database_price_even_without_an_expected_total(db):
    variant = make_variant(db, price="399.50")
    confirmation, _ = place(db, request([(variant, 3)]))
    assert confirmation.subtotal == 1198.5 and confirmation.items[0].unit_price == 399.5 and confirmation.items[0].line_total == 1198.5


# ---- stock: checked, never reserved or deducted ---------------------------------------------------

def test_insufficient_stock_is_refused_with_the_available_quantity(db):
    variant = make_variant(db, stock=2)
    req = request([(variant, 3)])
    with pytest.raises(CheckoutError) as caught:
        place(db, req)
    assert caught.value.code == "insufficient_stock" and caught.value.status_code == 409
    assert caught.value.extra["items"] == [{"variantId": str(variant.id), "name": "পরীক্ষার চা", "variantLabel": "২৫০ গ্রাম", "requested": 3, "available": 2}]
    assert order_of(db, req) is None


def test_exactly_the_available_quantity_is_accepted(db):
    variant = make_variant(db, stock=3)
    confirmation, _ = place(db, request([(variant, 3)]))
    assert confirmation.items[0].quantity == 3


def test_a_variant_without_a_stock_row_or_with_zero_stock_cannot_be_ordered(db):
    for stock in (None, 0):
        variant = make_variant(db, stock=stock)
        with pytest.raises(CheckoutError) as caught:
            place(db, request([(variant, 1)]))
        assert caught.value.code == "insufficient_stock" and caught.value.extra["items"][0]["available"] == 0


def test_available_stock_is_on_hand_minus_active_reservations_and_holds(db):
    variant = make_variant(db, stock=5)
    other = place(db, request([(make_variant(db), 1)]))[0]  # a real order to hang a reservation on
    order_id = db.scalar(select(Order.id).where(Order.order_number == str(int(other.order_number.split("-")[1]))))
    item_id = db.scalar(select(OrderItem.id).where(OrderItem.order_id == order_id))
    db.add(StockReservation(order_id=order_id, order_item_id=item_id, variant_id=variant.id, quantity=4, status="active"))
    db.commit()
    with pytest.raises(CheckoutError) as caught:
        place(db, request([(variant, 2)]))
    assert caught.value.extra["items"][0]["available"] == 1
    place(db, request([(variant, 1)]))  # one unit is still free

    held = make_variant(db, stock=5)
    session_row = CheckoutSession(session_token_hash=uid() * 8, status="open")
    db.add(session_row)
    db.flush()
    db.add(StockHold(checkout_session_id=session_row.id, variant_id=held.id, quantity=5, phase="checkout", status="active", expires_at=datetime.now(timezone.utc) + timedelta(minutes=30)))
    db.commit()
    with pytest.raises(CheckoutError):
        place(db, request([(held, 1)]))  # an active hold counts
    db.execute(text("UPDATE stock_holds SET expires_at = now() - interval '1 minute' WHERE variant_id = :v"), {"v": held.id})
    db.commit()
    place(db, request([(held, 1)]))  # an expired hold does not


def test_released_or_consumed_reservations_do_not_reduce_availability(db):
    variant = make_variant(db, stock=3)
    seed = place(db, request([(make_variant(db), 1)]))[0]
    order_id = db.scalar(select(Order.id).where(Order.order_number == str(int(seed.order_number.split("-")[1]))))
    item_id = db.scalar(select(OrderItem.id).where(OrderItem.order_id == order_id))
    db.add(StockReservation(order_id=order_id, order_item_id=item_id, variant_id=variant.id, quantity=3, status="released"))
    db.commit()
    place(db, request([(variant, 3)]))


def test_checkout_neither_reserves_nor_deducts_stock(db):
    variant = make_variant(db, stock=5)
    before_reservations = db.scalar(select(func.count()).select_from(StockReservation))
    before_holds = db.scalar(select(func.count()).select_from(StockHold))
    place(db, request([(variant, 5)]))
    place(db, request([(variant, 5)]))  # both fit: stock is only re-checked and locked at admin confirmation
    assert db.scalar(select(StockLevel.on_hand_qty).where(StockLevel.variant_id == variant.id)) == 5
    assert db.scalar(select(func.count()).select_from(StockReservation)) == before_reservations
    assert db.scalar(select(func.count()).select_from(StockHold)) == before_holds
    assert db.scalar(text("SELECT count(*) FROM stock_movements WHERE variant_id = :v"), {"v": variant.id}) == 0  # no stock movement either


# ---- duplicates, idempotency, rollback --------------------------------------------------------------

def test_the_same_checkout_attempt_twice_creates_one_order(db):
    variant = make_variant(db)
    req = request([(variant, 1)])
    first, created_first = place(db, req)
    second, created_second = place(db, req)
    assert (created_first, created_second) == (True, False)
    assert second.replayed is True and first.replayed is False
    assert second.order_number == first.order_number and second.total == first.total
    key = req.idempotency_key
    assert db.scalar(select(func.count()).select_from(Order).where(Order.idempotency_key == key)) == 1
    order = order_of(db, req)
    assert len(rows(db, Payment, order_id=order.id)) == 1 and len(rows(db, OrderItem, order_id=order.id)) == 1
    assert len(rows(db, OrderEvent, order_id=order.id)) == 2


def test_the_same_key_with_different_details_is_refused(db):
    variant = make_variant(db)
    req = request([(variant, 1)])
    first, _ = place(db, req)
    for change in ({"addressLine": "A completely different address 99"}, {"phone": "01812345678"}, {"expectedTotal": "410.00"}):
        other = CheckoutRequest.model_validate({**req.model_dump(by_alias=True, mode="json"), **change})
        with pytest.raises(CheckoutError) as caught:
            place(db, other)
        assert caught.value.code == "idempotency_conflict" and caught.value.status_code == 409
    assert db.scalar(select(func.count()).select_from(Order).where(Order.idempotency_key == req.idempotency_key)) == 1


def test_a_trx_id_can_pay_only_one_order_and_the_failed_checkout_leaves_nothing(db):
    variant = make_variant(db)
    trx = new_trx()
    place(db, request([(variant, 1)], trxId=trx))
    sessions_before = db.scalar(select(func.count()).select_from(CheckoutSession))
    second = request([(variant, 2)], trxId=trx)
    with pytest.raises(CheckoutError) as caught:
        place(db, second)
    assert caught.value.code == "trxid_in_use" and caught.value.status_code == 409
    assert order_of(db, second) is None
    assert db.scalar(select(func.count()).select_from(CheckoutSession)) == sessions_before  # session rolled back too
    assert db.scalar(select(func.count()).select_from(Payment).where(Payment.gateway_txn_id == trx)) == 1
    # the same TrxID text with the OTHER provider is a different transaction
    place(db, request([(variant, 1)], paymentMethod="nagad", advanceMethod=None, trxId=trx))


def test_a_failure_halfway_rolls_back_the_whole_checkout(db, monkeypatch):
    variant = make_variant(db)
    counts_before = {m: db.scalar(select(func.count()).select_from(m)) for m in (Order, OrderItem, Payment, OrderEvent, CheckoutSession)}

    def explode(session, order, payment):
        raise RuntimeError("simulated failure after the order, items and payment were written")

    monkeypatch.setattr(service, "_insert_events", explode)
    req = request([(variant, 1)])
    with pytest.raises(RuntimeError):
        place(db, req)
    monkeypatch.undo()
    assert {m: db.scalar(select(func.count()).select_from(m)) for m in counts_before} == counts_before
    assert order_of(db, req) is None
    # and the same attempt can be made again afterwards
    assert place(db, req)[1] is True


def test_a_database_error_during_checkout_leaves_no_partial_order(db, monkeypatch):
    variant = make_variant(db)
    original = service._write_order

    def break_after_items(session, request_, zone_, lines, subtotal, charge, plan, fingerprint):
        original(session, request_, zone_, lines, subtotal, charge, plan, fingerprint)
        session.execute(text("INSERT INTO order_items (order_id) VALUES (NULL)"))  # violates NOT NULL

    monkeypatch.setattr(service, "_write_order", break_after_items)
    req = request([(variant, 1)])
    with pytest.raises(Exception):
        place(db, req)
    monkeypatch.undo()
    assert order_of(db, req) is None


def test_concurrent_submissions_of_one_attempt_create_exactly_one_order(engine):
    """Real parallel requests, each with its own connection. The rows are committed (and stay in the disposable database)."""
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with factory() as setup:
        variant = make_variant(setup, price="350.00", stock=50)
        variant_id = variant.id
    key = uuid.uuid4().hex
    trx = new_trx()
    payload = {
        "idempotencyKey": key,
        "items": [{"variantId": str(variant_id), "quantity": 1}],
        "customerName": "রহিম উদ্দিন",
        "phone": "01712345678",
        "deliveryZone": "dhaka_city",
        "district": "Dhaka",
        "addressLine": "House 12, Road 5, Mirpur 10",
        "paymentMethod": "bkash",
        "trxId": trx,
    }
    start = threading.Barrier(8)

    def submit(_):
        req = CheckoutRequest.model_validate(payload)
        with factory() as session:
            start.wait()
            return service.place_order(session, req)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(submit, range(8)))

    assert sum(1 for _c, created in results if created) == 1
    assert len({c.order_number for c, _ in results}) == 1
    with factory() as check:
        assert check.scalar(select(func.count()).select_from(Order).where(Order.idempotency_key == key)) == 1
        order = check.scalar(select(Order).where(Order.idempotency_key == key))
        assert len(rows(check, Payment, order_id=order.id)) == 1
        assert check.scalar(select(func.count()).select_from(Payment).where(Payment.gateway_txn_id == trx)) == 1
        assert check.scalar(select(func.count()).select_from(CheckoutSession).where(CheckoutSession.id == order.checkout_session_id)) == 1


# ---- the HTTP API on top of the real queries ----------------------------------------------------------

def test_options_endpoint_lists_the_real_zones(db, monkeypatch):
    app.dependency_overrides[deps.get_session] = lambda: db
    monkeypatch.setattr(checkout_router, "get_settings", lambda: type("S", (), {"bkash_number": "01711111111", "nagad_number": None})())
    try:
        data = TestClient(app).get("/api/checkout/options").json()
    finally:
        app.dependency_overrides.clear()
    by_code = {z["code"]: z for z in data["zones"]}
    assert (by_code["bpatc"]["charge"], by_code["dhaka_city"]["charge"], by_code["outside_dhaka"]["charge"]) == (0.0, 60.0, 110.0)
    assert [z["code"] for z in data["zones"]][:3] == ["bpatc", "dhaka_city", "outside_dhaka"]
    assert data["paymentNumbers"] == {"bkash": "01711111111", "nagad": None}


def test_http_checkout_end_to_end_and_retry(db):
    variant = make_variant(db, price="350.00")
    app.dependency_overrides[deps.get_write_session] = lambda: db
    payload = {
        "idempotencyKey": uuid.uuid4().hex,
        "items": [{"variantId": str(variant.id), "quantity": 2}],
        "customerName": "রহিম উদ্দিন",
        "phone": "+880 1712-345678",
        "deliveryZone": "outside_dhaka",
        "district": "Sylhet",
        "area": "Zindabazar",
        "addressLine": "Flat 4B, Zindabazar Road, Sylhet",
        "paymentMethod": "nagad",
        "trxId": new_trx().lower(),
        "expectedTotal": 810,
    }
    try:
        client = TestClient(app)
        first = client.post("/api/checkout/orders", json=payload)
        again = client.post("/api/checkout/orders", json=payload)
        tampered = client.post("/api/checkout/orders", json={**payload, "idempotencyKey": uuid.uuid4().hex, "total": 1})
        changed = client.post("/api/checkout/orders", json={**payload, "idempotencyKey": uuid.uuid4().hex, "trxId": new_trx(), "expectedTotal": 1})
    finally:
        app.dependency_overrides.clear()
    assert first.status_code == 201 and first.headers["cache-control"] == "no-store"
    data = first.json()
    assert data["status"] == "pending" and data["total"] == 810.0 and data["advanceRequired"] == 110.0 and data["balanceDueOnDelivery"] == 700.0
    assert data["advanceStatus"] == "awaiting_verification" and data["payment"]["method"] == "nagad"
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", first.text)
    assert again.status_code == 200 and again.json()["orderNumber"] == data["orderNumber"] and again.json()["replayed"] is True
    assert tampered.status_code == 422
    assert changed.status_code == 409 and changed.json()["code"] == "price_changed" and changed.json()["total"] == 810.0
