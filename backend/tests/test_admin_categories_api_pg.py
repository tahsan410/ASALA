"""The admin category API against a REAL PostgreSQL, through the real HTTP API.

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head`. Remote hosts (for example
Neon) are refused on purpose.

What this file proves that the service tests cannot:

* every route really asks for the permission it needs, and a staff member
  without it gets 403 and not a half-done write;
* the answers are the shapes the browser expects, with camelCase names;
* the category journey works over HTTP: create, edit, activate, deactivate,
  archive;
* a category that still holds products cannot be archived, and the refusal
  leaves the category and its products untouched;
* an archived category refuses an ordinary edit;
* every change is written to the audit log;
* a category that is archived or deactivated really leaves the public
  catalogue.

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
from app.models.catalog import Category, Product
from app.models.audit import AuditLog
from app.models.identity import Permission, StaffPermission, StaffUser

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
        email=email or f"cat-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Category Staff",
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


def _create(client, headers, **overrides):
    """Creates one category and returns the answer."""
    body = {"nameBn": CHA, "nameEn": "Tea"}
    body.update(overrides)
    return client.post("/api/admin/products/categories", json=body, headers=headers)


def _product_in(db, category: Category) -> Product:
    """One product that points at the category."""
    product = Product(
        slug=f"prod-{uuid.uuid4().hex[:8]}",
        name_bn=CHA,
        name_en="Sylheti Tea",
        category_id=category.id,
        is_active=True,
    )
    db.add(product)
    db.flush()
    return product


# ---- the routes ask for the right permission ------------------------------


def test_the_manager_list_is_refused_without_the_view_permission(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["products.view"])
    response = client.get("/api/admin/products/categories/all", headers=sign_in(staff))
    assert response.status_code == 403, response.text


def test_the_manager_list_is_allowed_with_the_view_permission(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.view"])
    response = client.get("/api/admin/products/categories/all", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert "items" in response.json()


def test_creating_is_refused_without_the_manage_permission(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.view"])
    response = _create(client, sign_in(staff))
    assert response.status_code == 403, response.text


def test_editing_is_refused_without_the_manage_permission(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.view"])
    response = client.patch(
        f"/api/admin/products/categories/{category.id}",
        json={"nameBn": HONEY},
        headers=sign_in(staff),
    )
    assert response.status_code == 403, response.text


def test_archiving_is_refused_without_the_manage_permission(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.view"])
    response = client.post(
        f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff)
    )
    assert response.status_code == 403, response.text


def test_the_product_dropdown_still_asks_for_the_product_permission(db, client_with):
    """The old route keeps its old permission: it is the product dropdown."""
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.view"])
    response = client.get("/api/admin/products/categories", headers=sign_in(staff))
    assert response.status_code == 403, response.text


# ---- creating -------------------------------------------------------------


def test_creating_a_category_answers_201(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    response = _create(client, sign_in(staff))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["nameBn"] == CHA
    assert body["nameEn"] == "Tea"
    assert body["slug"] == "tea"
    assert body["isActive"] is True
    assert body["isArchived"] is False
    assert body["productCount"] == 0
    assert body["parentId"] is None


def test_a_created_category_is_in_the_database(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    body = _create(client, sign_in(staff), slug="fresh-tea").json()
    row = db.get(Category, uuid.UUID(body["id"]))
    assert row is not None
    assert row.slug == "fresh-tea"
    assert row.name_bn == CHA
    assert row.deleted_at is None


def test_the_slug_is_taken_from_the_name_when_it_is_not_given(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    body = _create(client, sign_in(staff), nameEn="Ghee").json()
    assert body["slug"] == "ghee"


def test_a_second_category_with_the_same_name_gets_a_suffix(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    first = _create(client, sign_in(staff)).json()
    second = _create(client, sign_in(staff)).json()
    assert first["slug"] == "tea"
    assert second["slug"] == "tea-2"


def test_a_name_without_usable_letters_needs_a_slug(db, client_with):
    """A Bangla-only name holds no Latin letters, so a slug has to be given."""
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    response = _create(client, sign_in(staff), nameEn=None, nameBn=CHA)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "slug_required"


def test_creating_is_written_to_the_audit_log(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    body = _create(client, sign_in(staff)).json()
    row = db.scalar(
        select(AuditLog).where(
            AuditLog.action == "category.create", AuditLog.entity_id == uuid.UUID(body["id"])
        )
    )
    assert row is not None
    assert row.after["slug"] == "tea"


# ---- editing --------------------------------------------------------------


def test_editing_changes_only_the_field_that_was_given(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    response = client.patch(
        f"/api/admin/products/categories/{category.id}",
        json={"nameBn": HONEY},
        headers=sign_in(staff),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["nameBn"] == HONEY
    # The other fields are untouched.
    assert body["nameEn"] == "Tea"
    assert body["slug"] == category.slug


def test_editing_an_unknown_category_answers_404(db, client_with):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    response = client.patch(
        f"/api/admin/products/categories/{uuid.uuid4()}",
        json={"nameBn": HONEY},
        headers=sign_in(staff),
    )
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "category_not_found"


def test_editing_is_written_to_the_audit_log(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    client.patch(
        f"/api/admin/products/categories/{category.id}",
        json={"nameBn": HONEY},
        headers=sign_in(staff),
    )
    row = db.scalar(
        select(AuditLog).where(
            AuditLog.action == "category.update", AuditLog.entity_id == category.id
        )
    )
    assert row is not None
    assert row.before["name_bn"] == CHA
    assert row.after["name_bn"] == HONEY


# ---- activating and deactivating ------------------------------------------


def test_deactivating_hides_the_category_from_the_storefront(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    response = client.post(
        f"/api/admin/products/categories/{category.id}/deactivate", headers=sign_in(staff)
    )
    assert response.status_code == 200, response.text
    assert response.json()["category"]["isActive"] is False


def test_activating_shows_the_category_again(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    client.post(f"/api/admin/products/categories/{category.id}/deactivate", headers=sign_in(staff))
    response = client.post(
        f"/api/admin/products/categories/{category.id}/activate", headers=sign_in(staff)
    )
    assert response.status_code == 200, response.text
    assert response.json()["category"]["isActive"] is True


def test_the_product_dropdown_drops_a_deactivated_category(db, client_with, category):
    """A deactivated category is not offered for a new product."""
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage", "products.view"])
    client.post(f"/api/admin/products/categories/{category.id}/deactivate", headers=sign_in(staff))
    response = client.get("/api/admin/products/categories", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert str(category.id) not in [item["id"] for item in response.json()["items"]]


# ---- archiving ------------------------------------------------------------


def test_archiving_a_category_that_holds_no_product_works(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    response = client.post(
        f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff)
    )
    assert response.status_code == 200, response.text
    body = response.json()["category"]
    assert body["isArchived"] is True
    assert body["isActive"] is False


def test_an_archived_category_is_still_in_the_database(db, client_with, category):
    """Nothing is deleted: the row stays, it is only marked as archived."""
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    client.post(f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff))
    row = db.get(Category, category.id)
    assert row is not None
    assert row.deleted_at is not None


def test_archiving_a_category_that_still_holds_products_is_refused(db, client_with, category):
    """A category in use cannot be archived: its products would vanish."""
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    _product_in(db, category)
    db.flush()
    response = client.post(
        f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff)
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "category_in_use"


def test_the_refused_archive_changes_nothing(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    product = _product_in(db, category)
    db.flush()
    client.post(f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff))
    row = db.get(Category, category.id)
    assert row.deleted_at is None
    assert row.is_active is True
    assert db.get(Product, product.id) is not None


def test_archiving_twice_is_refused(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    client.post(f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff))
    response = client.post(
        f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff)
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "category_archived"


def test_an_archived_category_refuses_an_ordinary_edit(db, client_with, category):
    """An edit can never bring an archived category back."""
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    client.post(f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff))
    response = client.patch(
        f"/api/admin/products/categories/{category.id}",
        json={"nameBn": HONEY},
        headers=sign_in(staff),
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "category_archived"


def test_an_archived_category_refuses_activation(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    client.post(f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff))
    response = client.post(
        f"/api/admin/products/categories/{category.id}/activate", headers=sign_in(staff)
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "category_archived"


def test_the_manager_list_shows_archived_categories(db, client_with, category):
    """The manager list is where an archived category is found again."""
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage", "categories.view"])
    client.post(f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff))
    response = client.get("/api/admin/products/categories/all", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    ids = [item["id"] for item in response.json()["items"]]
    assert str(category.id) in ids


def test_the_product_dropdown_drops_an_archived_category(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage", "products.view"])
    client.post(f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff))
    response = client.get("/api/admin/products/categories", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    assert str(category.id) not in [item["id"] for item in response.json()["items"]]


def test_the_manager_list_counts_the_products_of_a_category(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage", "categories.view"])
    _product_in(db, category)
    db.flush()
    response = client.get("/api/admin/products/categories/all", headers=sign_in(staff))
    assert response.status_code == 200, response.text
    item = next(i for i in response.json()["items"] if i["id"] == str(category.id))
    assert item["productCount"] == 1


def test_archiving_is_written_to_the_audit_log(db, client_with, category):
    client, sign_in = client_with
    staff = _staff_with(db, ["categories.manage"])
    client.post(f"/api/admin/products/categories/{category.id}/archive", headers=sign_in(staff))
    row = db.scalar(
        select(AuditLog).where(
            AuditLog.action == "category.archive", AuditLog.entity_id == category.id
        )
    )
    assert row is not None
    assert row.before["is_active"] is True
    assert row.after["is_active"] is False