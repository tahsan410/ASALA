"""Checkout routes: validation, error answers, size limit, CORS. The service layer is replaced by fakes, so these
need no database (the real queries are covered by test_checkout_pg.py)."""
import logging
import re
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.checkout import router as checkout_router
from app.checkout import service
from app.checkout.schemas import (
    CheckoutOptions,
    ConfirmationDelivery,
    ConfirmationItem,
    ConfirmationPayment,
    OrderConfirmation,
    PaymentNumbersOut,
    ZoneOut,
)
from app.deps import get_session, get_write_session
from app.errors import CheckoutError, _safe_first_line
from app.main import app, settings

VARIANT = "6f1c2a40-5d7e-4a53-9b53-2b6f0a1d9c11"
SECRET = "01712345678"


def body(**overrides):
    data = {
        "idempotencyKey": "a1b2c3d4e5f60718a1b2c3d4e5f60718",
        "items": [{"variantId": VARIANT, "quantity": 2}],
        "customerName": "রহিম উদ্দিন",
        "phone": "01712345678",
        "deliveryZone": "dhaka_city",
        "district": "Dhaka",
        "area": "Mirpur",
        "addressLine": "House 12, Road 5, Mirpur 10",
        "deliveryNotes": None,
        "paymentMethod": "bkash",
        "advanceMethod": None,
        "trxId": "8n7a6d5e4c",
        "payerLast4": None,
        "expectedTotal": 760,
    }
    data.update(overrides)
    return data


def confirmation(replayed=False) -> OrderConfirmation:
    return OrderConfirmation(
        order_number="ASALA-000123",
        status="pending",
        placed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        replayed=replayed,
        customer_name="রহিম উদ্দিন",
        phone_masked="+88017•••••678",
        delivery=ConfirmationDelivery(zone_name="Dhaka City", district="Dhaka", area="Mirpur"),
        items=[ConfirmationItem(name="চা", variant_label="২৫০ গ্রাম", quantity=2, unit_price=350.0, line_total=700.0)],
        subtotal=700.0,
        delivery_charge=60.0,
        total=760.0,
        payment_method="bkash",
        advance_required=60.0,
        balance_due_on_delivery=700.0,
        advance_status="awaiting_verification",
        payment=ConfirmationPayment(method="bkash", amount=60.0, status="awaiting_verification", trx_id_masked="••••••5E4C"),
    )


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[get_write_session] = lambda: object()
    app.dependency_overrides[get_session] = lambda: object()
    monkeypatch.setattr(service, "place_order", lambda session, payload: pytest.fail("service must not be called"))
    yield TestClient(app)
    app.dependency_overrides.clear()


# ---- options ------------------------------------------------------------------------------------

def test_options_shape_and_no_store(client, monkeypatch):
    options = CheckoutOptions(
        zones=[ZoneOut(code="bpatc", name="BPATC", charge=0.0, min_order_amount=None, free_delivery_min_order=None)],
        payment_numbers=PaymentNumbersOut(bkash="01700000000", nagad=None),
    )
    monkeypatch.setattr(service, "get_options", lambda session, bkash, nagad: options)
    response = client.get("/api/checkout/options")
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {"zones", "paymentNumbers"}
    assert set(data["zones"][0]) == {"code", "name", "charge", "minOrderAmount", "freeDeliveryMinOrder"}
    assert set(data["paymentNumbers"]) == {"bkash", "nagad"}
    assert response.headers["cache-control"] == "no-store"


def test_options_pass_the_configured_numbers_to_the_service(client, monkeypatch):
    seen = {}
    monkeypatch.setattr(checkout_router, "get_settings", lambda: type("S", (), {"bkash_number": "01711111111", "nagad_number": "01722222222"})())

    def fake(session, bkash, nagad):
        seen.update(bkash=bkash, nagad=nagad)
        return CheckoutOptions(zones=[], payment_numbers=PaymentNumbersOut(bkash=bkash, nagad=nagad))

    monkeypatch.setattr(service, "get_options", fake)
    assert client.get("/api/checkout/options").status_code == 200
    assert seen == {"bkash": "01711111111", "nagad": "01722222222"}


def test_public_number_only_accepts_phone_like_text():
    assert service.public_number(" 01711111111 ") == "01711111111"
    assert service.public_number("+880 1711-111111") == "+880 1711-111111"
    assert service.public_number("<script>alert(1)</script>") is None
    assert service.public_number("") is None and service.public_number(None) is None


# ---- placing an order ---------------------------------------------------------------------------

def test_new_order_is_201_and_never_cached(client, monkeypatch):
    seen = {}

    def fake(session, payload):
        seen["payload"] = payload
        return confirmation(), True

    monkeypatch.setattr(service, "place_order", fake)
    response = client.post("/api/checkout/orders", json=body())
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["orderNumber"] == "ASALA-000123" and data["status"] == "pending"
    assert data["advanceStatus"] == "awaiting_verification" and data["payment"]["status"] == "awaiting_verification"
    assert data["total"] == 760.0 and data["advanceRequired"] == 60.0 and data["balanceDueOnDelivery"] == 700.0


def test_response_exposes_no_internal_ids_or_full_personal_data(client, monkeypatch):
    monkeypatch.setattr(service, "place_order", lambda session, payload: (confirmation(), True))
    text = client.post("/api/checkout/orders", json=body()).text
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)  # no UUIDs
    assert '"id"' not in text and "variantId" not in text
    assert SECRET not in text and "House 12" not in text  # no full phone, no address line
    assert "8N7A6D5E4C" not in text  # the TrxID is only shown masked


def test_a_retry_of_the_same_attempt_is_200(client, monkeypatch):
    monkeypatch.setattr(service, "place_order", lambda session, payload: (confirmation(replayed=True), False))
    response = client.post("/api/checkout/orders", json=body())
    assert response.status_code == 200 and response.json()["replayed"] is True


def test_the_service_receives_cleaned_and_normalised_input(client, monkeypatch):
    seen = {}

    def fake(session, payload):
        seen["p"] = payload
        return confirmation(), True

    monkeypatch.setattr(service, "place_order", fake)
    response = client.post(
        "/api/checkout/orders",
        json=body(phone="০১৭১২৩৪৫৬৭৮", customerName="  রহিম   উদ্দিন ", trxId=" 8n7a6d5e4c ", area="  ", addressLine="House 12,   Road 5,\nMirpur 10"),
    )
    assert response.status_code == 201
    p = seen["p"]
    assert p.phone == "+8801712345678"
    assert p.customer_name == "রহিম উদ্দিন"
    assert p.trx_id == "8N7A6D5E4C"
    assert p.area is None
    assert p.address_line == "House 12, Road 5, Mirpur 10"
    assert str(p.items[0].variant_id) == VARIANT and p.items[0].quantity == 2


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"phone": "123"}, "phone"),
        ({"phone": "abc"}, "phone"),
        ({"phone": "01212345678"}, "phone"),
        ({"phone": "+8801712345678 99"}, "phone"),
        ({"addressLine": "short"}, "addressLine"),
        ({"addressLine": "         "}, "addressLine"),
        ({"addressLine": "x" * 301}, "addressLine"),
        ({"customerName": "A"}, "customerName"),
        ({"customerName": "x" * 81}, "customerName"),
        ({"district": ""}, "district"),
        ({"area": "x" * 81}, "area"),
        ({"deliveryNotes": "x" * 301}, "deliveryNotes"),
        ({"idempotencyKey": "short"}, "idempotencyKey"),
        ({"idempotencyKey": "has spaces in the key 123456789"}, "idempotencyKey"),
        ({"items": []}, "items"),
        ({"items": [{"variantId": VARIANT, "quantity": 0}]}, "items.0.quantity"),
        ({"items": [{"variantId": VARIANT, "quantity": 100}]}, "items.0.quantity"),
        ({"items": [{"variantId": "not-a-uuid", "quantity": 1}]}, "items.0.variantId"),
        ({"items": [{"variantId": VARIANT, "quantity": 1}, {"variantId": VARIANT, "quantity": 2}]}, "items"),
        ({"items": [{"variantId": str(uuid.uuid4()), "quantity": 1} for _ in range(31)]}, "items"),
        ({"deliveryZone": "Dhaka City"}, "deliveryZone"),
        ({"deliveryZone": "'; DROP TABLE orders; --"}, "deliveryZone"),
        ({"paymentMethod": "card"}, "paymentMethod"),
        ({"advanceMethod": "cod"}, "advanceMethod"),
        ({"trxId": "ABC"}, "trxId"),
        ({"trxId": "ABC-123;DROP"}, "trxId"),
        ({"payerLast4": "12"}, "payerLast4"),
        ({"payerLast4": "12ab"}, "payerLast4"),
        ({"expectedTotal": -1}, "expectedTotal"),
        ({"expectedTotal": 12.345}, "expectedTotal"),
    ],
)
def test_invalid_input_is_rejected_before_the_service_runs(client, overrides, field):
    response = client.post("/api/checkout/orders", json=body(**overrides))
    assert response.status_code == 422
    data = response.json()
    assert data["detail"] == "Invalid request."
    assert any(e["field"] == field for e in data["errors"]), data
    assert '"input"' not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_missing_required_fields_are_rejected(client):
    for field in ("idempotencyKey", "items", "customerName", "phone", "deliveryZone", "district", "addressLine", "paymentMethod"):
        data = body()
        del data[field]
        assert client.post("/api/checkout/orders", json=data).status_code == 422, field


@pytest.mark.parametrize("field,value", [("unitPrice", 1), ("price", 1), ("total", 1), ("subtotal", 1), ("deliveryCharge", 0), ("advanceRequired", 0), ("status", "confirmed"), ("paymentStatus", "verified"), ("zoneCharge", 0), ("customerId", "x")])
def test_price_tampering_fields_are_refused(client, field, value):
    """The browser cannot even send a price, a charge, an advance or a status: unknown fields are errors."""
    response = client.post("/api/checkout/orders", json=body(**{field: value}))
    assert response.status_code == 422
    assert any(e["field"] == field for e in response.json()["errors"])


def test_price_tampering_inside_an_item_line_is_refused(client):
    items = [{"variantId": VARIANT, "quantity": 1, "unitPrice": 1, "price": 1}]
    response = client.post("/api/checkout/orders", json=body(items=items))
    assert response.status_code == 422
    assert {"items.0.unitPrice", "items.0.price"} <= {e["field"] for e in response.json()["errors"]}


@pytest.mark.parametrize(
    "error,status",
    [
        (CheckoutError("price_changed", "changed", 409, total=800.0, subtotal=740.0, deliveryCharge=60.0, items=[]), 409),
        (CheckoutError("insufficient_stock", "stock", 409, items=[{"variantId": VARIANT, "requested": 3, "available": 1}]), 409),
        (CheckoutError("variant_unavailable", "gone", 409, variantIds=[VARIANT]), 409),
        (CheckoutError("idempotency_conflict", "again", 409), 409),
        (CheckoutError("trxid_in_use", "used", 409), 409),
        (CheckoutError("payment_details_required", "need", 422), 422),
        (CheckoutError("zone_mismatch", "zone", 422), 422),
    ],
)
def test_business_refusals_have_a_code_and_are_never_cached(client, monkeypatch, error, status):
    def refuse(session, payload):
        raise error

    monkeypatch.setattr(service, "place_order", refuse)
    response = client.post("/api/checkout/orders", json=body())
    assert response.status_code == status
    data = response.json()
    assert data["code"] == error.code and data["detail"] == error.message
    for key in error.extra:
        assert key in data
    assert response.headers["cache-control"] == "no-store"


def test_database_failure_is_a_safe_503(client, monkeypatch):
    def boom(session, payload):
        raise OperationalError("INSERT INTO orders ...", {"contact_phone": SECRET}, Exception(f"could not connect: {SECRET}"))

    monkeypatch.setattr(service, "place_order", boom)
    response = client.post("/api/checkout/orders", json=body())
    assert response.status_code == 503
    assert SECRET not in response.text and "INSERT" not in response.text
    assert response.headers["retry-after"] == "5"


def test_unexpected_error_is_a_generic_500_and_logs_no_personal_data(monkeypatch, caplog):
    app.dependency_overrides[get_write_session] = lambda: object()
    monkeypatch.setattr(service, "place_order", lambda session, payload: (_ for _ in ()).throw(RuntimeError(f"failed for {SECRET} trx 8N7A6D5E4C")))
    try:
        with caplog.at_level(logging.INFO):
            response = TestClient(app, raise_server_exceptions=False).post("/api/checkout/orders", json=body())
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 500 and response.json() == {"detail": "Something went wrong."}
    assert SECRET not in response.text
    assert SECRET not in caplog.text and "8N7A6D5E4C" not in caplog.text


def test_log_scrubber_hides_phones_trx_ids_and_emails():
    line = _safe_first_line(Exception("Key (gateway_txn_id)=(8N7A6D5E4C) phone +8801712345678 mail a.b@example.com"))
    assert "8N7A6D5E4C" not in line and "01712345678" not in line and "example.com" not in line


# ---- size limit, methods, CORS --------------------------------------------------------------------

def test_oversized_body_is_refused_by_content_length(client):
    response = client.post("/api/checkout/orders", content=b"x" * 40_000, headers={"content-type": "application/json"})
    assert response.status_code == 413
    assert response.json() == {"detail": "Request body too large."}


def test_oversized_streamed_body_is_refused(client):
    def chunks():
        for _ in range(10):
            yield b"x" * 8_000  # no Content-Length header: counted while reading

    response = client.post("/api/checkout/orders", content=chunks(), headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_malformed_json_is_a_422_not_a_crash(client):
    response = client.post("/api/checkout/orders", content=b"{not json", headers={"content-type": "application/json"})
    assert response.status_code == 422


def test_only_get_options_and_post_orders_exist(client):
    assert client.post("/api/checkout/options").status_code == 405
    assert client.get("/api/checkout/orders").status_code == 405
    assert client.put("/api/checkout/orders", json=body()).status_code == 405
    assert client.delete("/api/checkout/orders").status_code == 405
    assert client.get("/api/checkout/orders/ASALA-000123").status_code == 404  # no way to read an order by its number


def test_cors_preflight_allows_the_storefront_to_post_json(client):
    origin = settings.cors_origins[0]
    response = client.options(
        "/api/checkout/orders",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "content-type" in response.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in response.headers


def test_cors_preflight_refuses_other_sites_and_other_methods(client):
    other = client.options(
        "/api/checkout/orders",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
    )
    assert other.status_code == 400 and "access-control-allow-origin" not in other.headers
    put = client.options(
        "/api/checkout/orders",
        headers={"Origin": settings.cors_origins[0], "Access-Control-Request-Method": "PUT"},
    )
    assert put.status_code == 400


def test_the_size_limit_does_not_touch_other_endpoints(client, monkeypatch):
    monkeypatch.setattr(service, "get_options", lambda session, a, b: CheckoutOptions(zones=[], payment_numbers=PaymentNumbersOut(bkash=None, nagad=None)))
    assert client.get("/api/checkout/options").status_code == 200
    assert client.get("/health").status_code == 200
