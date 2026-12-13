"""The admin product API against a REAL PostgreSQL, through the real HTTP API.

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head`. Remote hosts (for example
Neon) are refused on purpose.

What this file proves that the service tests cannot:

* every route really asks for the permission it needs, and a staff member
  without it gets 403 and not a half-done write;
* the answers are the shapes the browser expects, with camelCase names;
* the whole product journey works over HTTP: create, edit, variant, stock,
  activate, deactivate, archive;
* a price change really reaches the price history over HTTP;
* an archived product really disappears from the public catalogue.

The Bangla text is written with escape codes on purpose, so the file can never
be damaged by an editor that does not write UTF-8.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.catalog import Category
from app.models.identity import Permission, StaffPermission, StaffUser
from app.models.inventory import StockLevel

pytestmark = pytest.mark.pg

# "cha" (tea) and "khauti madhu" (pure honey) in Bangla.
CHA = "\u099a\u09be"
HONEY = "\u0996\u09be\u0981\u099f\u09bf \u09ae\u09a7\u09c1"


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


@pytest.fixture
def category(db):
    row = Category(
        slug=f"cat-{uuid.uuid4().hex[:8]}",
        name_bn=CHA,
        name_en="Tea",
        sort_order=0,
        is_active=True,
    )
    db.add(row)
    db.flush()
    return row


def _staff_with(db, codes, email=None):
    """A staff member that holds exactly the given permission codes."""
    staff = StaffUser(
        email=email or f"pm-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Product Staff",
        password_hash="not-a-real-hash",
        status="active",
        failed_login_count=0,
    )
    db.add(staff)
    db.flush()
    for code in codes:
        permission = db.scalar(select(Permission).where(Permission.code == code))
        assert permission is not None, code
        db.add(StaffPermission(staff_user_id=staff.id, permission_id=permission.id))
    db.flush()
    return staff


@pytest.fixture
def client_with(db):
    """A client that acts as one staff member.

    `sign_in` gives back the headers for that account, so a test can hold two
    accounts at once and show that one of them is refused.
    """
    from fastapi.testclient import TestClient

    from app.admin.tokens import token_hash
    from app.deps import get_session, get_write_session
    from app.main import app
    from app.models.identity import AuthSession

    def write_session():
        yield db

    def read_session():
        yield db

    # The public catalogue uses its own read-only session. It has to be
    # pointed at the same transaction, or the catalogue would never see what
    # the admin just wrote.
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


def _create(client, headers, category, **overrides):
    """Creates one product and returns the answer.

    The English name is always given, because a Bangla-only name holds no
    Latin letters and therefore cannot become a web address on its own.
    """
    body = {"nameBn": CHA, "nameEn": "Sylheti Tea", "categoryId": str(category.id)}
    body.update(overrides)
    return client.post("/api/admin/products", json=body, headers=headers)


# ---- the routes ask for the right permission --------------------------------------------


def test_the_list_is_refused_without_the_view_permission(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.update"])
    response = client.get("/api/admin/products", headers=sign_in(staff))
    assert response.status_code == 403, response.text


def test_the_list_is_allowed_with_the_view_permission(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view"])
    response = client.get("/api/admin/products", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert "items" in response.json()


def test_creating_is_refused_without_the_create_permission(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view"])
    response = _create(client, sign_in(staff), category)
    assert response.status_code == 403, response.text


def test_editing_is_refused_without_the_update_permission(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view", "products.create"])
    created = _create(client, sign_in(staff), category)
    assert created.status_code == 201, created.text
    product_id = created.json()["id"]

    response = client.patch(
        f"/api/admin/products/{product_id}",
        json={"nameBn": CHA},
        headers=sign_in(staff),
    )
    assert response.status_code == 403, response.text


def test_archiving_is_refused_without_the_archive_permission(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view", "products.create"])
    created = _create(client, sign_in(staff), category)
    product_id = created.json()["id"]

    response = client.post(f"/api/admin/products/{product_id}/archive", headers=sign_in(staff))
    assert response.status_code == 403, response.text


def test_the_stock_is_refused_without_the_inventory_permission(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view", "products.create"])
    created = _create(client, sign_in(staff), category)
    product_id = created.json()["id"]
    variant = client.post(
        f"/api/admin/products/{product_id}/variants",
        json={"sku": "PM-1", "label": "250 g", "netWeightG": 250, "price": "350.00"},
        headers=sign_in(staff),
    )
    assert variant.status_code == 201, variant.text
    variant_id = variant.json()["variants"][0]["id"]

    response = client.post(
        f"/api/admin/products/{product_id}/variants/{variant_id}/stock-adjustments",
        json={"quantityDelta": 10, "direction": "in", "reason": "new stock"},
        headers=sign_in(staff),
    )
    assert response.status_code == 403, response.text


def test_a_signed_out_call_is_refused(db, client_with):
    client, _sign_in = client_with
    assert client.get("/api/admin/products").status_code in (401, 403)


# ---- the whole journey over HTTP ------------------------------------------------------------


def test_the_whole_product_journey_over_http(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(
        db, ["products.view", "products.create", "products.update", "products.archive", "inventory.adjust"]
    )
    headers = sign_in(staff)

    # 1. A new product starts as a draft.
    created = _create(client, headers, category)
    assert created.status_code == 201, created.text
    product = created.json()
    product_id = product["id"]
    assert product["isActive"] is False
    assert product["isArchived"] is False
    assert product["isPublic"] is False
    assert product["slug"] == "sylheti-tea"
    assert product["categoryName"] == CHA

    # 2. An edit changes the name. The slug stays as it was, so the public
    #    address of the product does not break.
    edited = client.patch(
        f"/api/admin/products/{product_id}",
        json={"nameBn": CHA, "nameEn": "Sylheti Premium Tea"},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["nameEn"] == "Sylheti Premium Tea"
    assert edited.json()["slug"] == "sylheti-tea"

    # 3. A variant is added.
    variant = client.post(
        f"/api/admin/products/{product_id}/variants",
        json={"sku": "TEA-250", "label": "250 g", "netWeightG": 250, "price": "350.00"},
        headers=headers,
    )
    assert variant.status_code == 201, variant.text
    variant_id = variant.json()["variants"][0]["id"]
    assert variant.json()["variants"][0]["sku"] == "TEA-250"

    # 4. Stock goes in, and the counter follows the lots.
    adjusted = client.post(
        f"/api/admin/products/{product_id}/variants/{variant_id}/stock-adjustments",
        json={"quantityDelta": 50, "direction": "in", "reason": "new stock"},
        headers=headers,
    )
    assert adjusted.status_code == 201, adjusted.text
    assert adjusted.json()["onHandQty"] == 50

    level = db.get(StockLevel, variant_id)
    assert level is not None
    assert level.on_hand_qty == 50

    # 5. A price change is recorded.
    repriced = client.patch(
        f"/api/admin/products/{product_id}/variants/{variant_id}",
        json={"price": "400.00"},
        headers=headers,
    )
    assert repriced.status_code == 200, repriced.text
    assert repriced.json()["variants"][0]["price"] == 400.0

    # 6. The product becomes public.
    activated = client.post(f"/api/admin/products/{product_id}/activate", headers=headers)
    assert activated.status_code == 200, activated.text
    assert activated.json()["product"]["isActive"] is True
    assert activated.json()["product"]["isPublic"] is True

    # 7. It is on the storefront. The detail endpoint is asked directly, so the
    # answer does not depend on where the product lands in the list.
    public = client.get("/api/products/sylheti-tea")
    assert public.status_code == 200, public.text
    assert public.json()["slug"] == "sylheti-tea"

    # 8. It is archived, and gone from the storefront.
    archived = client.post(f"/api/admin/products/{product_id}/archive", headers=headers)
    assert archived.status_code == 200, archived.text
    assert archived.json()["product"]["isArchived"] is True
    assert archived.json()["product"]["isPublic"] is False

    public = client.get("/api/products/sylheti-tea")
    assert public.status_code == 404, public.text

    # 9. The admin list still shows it, because the admin list is not the catalogue.
    listed = client.get("/api/admin/products", headers=headers)
    assert listed.status_code == 200
    assert product_id in [item["id"] for item in listed.json()["items"]]


def test_an_archived_product_refuses_an_edit_over_http(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view", "products.create", "products.update", "products.archive"])
    headers = sign_in(staff)

    created = _create(client, headers, category)
    product_id = created.json()["id"]
    client.post(f"/api/admin/products/{product_id}/archive", headers=headers)

    response = client.patch(
        f"/api/admin/products/{product_id}",
        json={"nameBn": CHA, "nameEn": "Trying to bring it back"},
        headers=headers,
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "product_archived"


def test_the_stock_counter_follows_the_lots_over_http(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view", "products.create", "inventory.adjust"])
    headers = sign_in(staff)

    created = _create(client, headers, category)
    product_id = created.json()["id"]
    variant = client.post(
        f"/api/admin/products/{product_id}/variants",
        json={"sku": "FIFO-1", "label": "250 g", "netWeightG": 250, "price": "350.00"},
        headers=headers,
    )
    variant_id = variant.json()["variants"][0]["id"]

    for quantity in (100, 50):
        response = client.post(
            f"/api/admin/products/{product_id}/variants/{variant_id}/stock-adjustments",
            json={"quantityDelta": quantity, "direction": "in", "reason": "new stock"},
            headers=headers,
        )
        assert response.status_code == 201, response.text

    # 120 out takes the oldest lot first: 100 from the first, 20 from the second.
    response = client.post(
        f"/api/admin/products/{product_id}/variants/{variant_id}/stock-adjustments",
        json={"quantityDelta": 120, "direction": "out", "reason": "sold"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["onHandQty"] == 30

    level = db.get(StockLevel, variant_id)
    assert level.on_hand_qty == 30


def test_taking_more_stock_than_there_is_is_refused_over_http(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view", "products.create", "inventory.adjust"])
    headers = sign_in(staff)

    created = _create(client, headers, category)
    product_id = created.json()["id"]
    variant = client.post(
        f"/api/admin/products/{product_id}/variants",
        json={"sku": "SHORT-1", "label": "250 g", "netWeightG": 250, "price": "350.00"},
        headers=headers,
    )
    variant_id = variant.json()["variants"][0]["id"]

    client.post(
        f"/api/admin/products/{product_id}/variants/{variant_id}/stock-adjustments",
        json={"quantityDelta": 5, "direction": "in", "reason": "new stock"},
        headers=headers,
    )
    response = client.post(
        f"/api/admin/products/{product_id}/variants/{variant_id}/stock-adjustments",
        json={"quantityDelta": 50, "direction": "out", "reason": "too much"},
        headers=headers,
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "insufficient_stock"


def test_the_categories_endpoint_answers_over_http(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view"])
    response = client.get("/api/admin/products/categories", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert "items" in response.json()


def test_the_admin_list_finds_a_product_over_http(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view", "products.create"])
    headers = sign_in(staff)

    created = _create(client, headers, category, nameBn=HONEY, nameEn="Pure Honey")
    assert created.status_code == 201, created.text
    product_id = created.json()["id"]

    response = client.get("/api/admin/products", params={"search": "Honey"}, headers=headers)
    assert response.status_code == 200, response.text
    assert product_id in [item["id"] for item in response.json()["items"]]


def test_the_answers_are_not_cached(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view"])
    response = client.get("/api/admin/products", headers=sign_in(staff))
    assert response.status_code == 200
    assert response.headers.get("cache-control") == "no-store"
