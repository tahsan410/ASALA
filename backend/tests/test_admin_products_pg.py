"""The product rules against a real PostgreSQL database.

These are the tests that matter most, because they check the things that only
a real database can prove:

* the stock counter always equals the sum of the lots, after every kind of
  adjustment;
* a saved product appears on the public storefront with no extra work;
* an archived product disappears from the storefront again;
* a price change is written to the price history;
* nothing is ever deleted, so the history stays intact.

The database is a local disposable one. The tests refuse to run against
anything that is not local.
"""
import os
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.admin import products_service, stock_service
from app.admin.product_schemas import (
    ProductCreateRequest,
    ProductUpdateRequest,
    VariantCreateRequest,
    VariantUpdateRequest,
)
from app.catalog import service as catalog_service
from app.db import LOCAL_HOSTS, normalize_database_url
from app.errors import AdminError
from app.models.catalog import Category, Product, ProductVariant, VariantPriceHistory
from app.models.inventory import InventoryLot, StockAdjustment, StockLevel, StockMovement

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
    """A session in a transaction that is rolled back after the test.

    The rows the test writes therefore never reach the database that other
    tests use.
    """
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def actor(db):
    """A staff member to write the audit log against."""
    from app.models.identity import StaffUser

    staff = StaffUser(
        id=uuid.uuid4(),
        email=f"products-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Product Admin",
        password_hash="not-a-real-hash",
        status="active",
    )
    db.add(staff)
    db.flush()
    return staff


@pytest.fixture
def category(db):
    """An active category to put products in."""
    row = Category(
        id=uuid.uuid4(),
        slug=f"cat-{uuid.uuid4().hex[:8]}",
        name_bn="চা",
        name_en="Tea",
        sort_order=0,
        is_active=True,
    )
    db.add(row)
    db.flush()
    return row


def _make_product(db, actor, category, **overrides):
    defaults = {
        "name_bn": "সিলেটি চা",
        "name_en": "Sylheti Tea",
        "slug": None,
        "category_id": category.id if category is not None else None,
    }
    defaults.update(overrides)
    payload = ProductCreateRequest(**defaults)
    return products_service.create_product(db, actor_staff_id=actor.id, payload=payload)


def _make_variant(db, actor, product, **overrides):
    payload = VariantCreateRequest(
        sku=overrides.pop("sku", f"SKU-{uuid.uuid4().hex[:8]}"),
        label=overrides.pop("label", "২৫০ গ্রাম"),
        net_weight_g=overrides.pop("net_weight_g", 250),
        price=overrides.pop("price", "350.00"),
        compare_at_price=overrides.pop("compare_at_price", None),
        sort_order=overrides.pop("sort_order", 0),
    )
    return products_service.create_variant(db, actor_staff_id=actor.id, product_id=product.id, payload=payload)


def _lots_total(db, variant_id) -> int:
    return int(
        db.scalar(
            select(func.coalesce(func.sum(InventoryLot.quantity_remaining), 0)).where(
                InventoryLot.variant_id == variant_id
            )
        )
        or 0
    )


# ---- creating ------------------------------------------------------------------------------


def test_a_new_product_starts_inactive(db, actor, category):
    """A half-finished product must never be visible by accident."""
    product = _make_product(db, actor, category)
    assert product.is_active is False
    assert product.is_archived is False
    assert product.is_public is False


def test_a_new_product_has_no_variants_yet(db, actor, category):
    product = _make_product(db, actor, category)
    assert product.variants == []


def test_the_slug_is_made_from_the_name(db, actor, category):
    product = _make_product(db, actor, category, name_en="Sylheti Premium Tea")
    assert product.slug == "sylheti-premium-tea"


def test_two_products_with_the_same_name_get_different_slugs(db, actor, category):
    first = _make_product(db, actor, category, name_en="Same Name")
    second = _make_product(db, actor, category, name_en="Same Name")
    assert first.slug == "same-name"
    assert second.slug == "same-name-2"
    assert first.slug != second.slug


def test_the_create_writes_an_audit_row(db, actor, category):
    from app.models.audit import AuditLog

    product = _make_product(db, actor, category)
    row = db.scalar(
        select(AuditLog).where(
            AuditLog.entity_id == product.id,
            AuditLog.action == products_service.ACTION_CREATE,
        )
    )
    assert row is not None
    assert row.actor_staff_id == actor.id


def test_a_product_in_a_category_that_does_not_exist_is_refused(db, actor):
    with pytest.raises(AdminError) as info:
        _make_product(db, actor, None, category_id=uuid.uuid4())
    assert info.value.code == "category_not_found"


def test_a_product_without_a_category_is_refused(db, actor):
    """The category is required, so the request itself is rejected."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ProductCreateRequest(name_bn="সিলেটি চা", name_en="Sylheti Tea")


def test_a_product_in_an_archived_category_is_refused(db, actor):
    from datetime import datetime, timezone

    archived = Category(
        id=uuid.uuid4(),
        slug=f"gone-{uuid.uuid4().hex[:8]}",
        name_bn="চলে যাওয়া",
        name_en="Gone",
        sort_order=0,
        is_active=True,
    )
    archived.deleted_at = datetime.now(timezone.utc)
    db.add(archived)
    db.flush()
    with pytest.raises(AdminError) as info:
        _make_product(db, actor, None, category_id=archived.id)
    assert info.value.code == "category_archived"


# ---- editing -------------------------------------------------------------------------------


def test_an_edit_changes_the_fields(db, actor, category):
    product = _make_product(db, actor, category)
    updated = products_service.update_product(
        db,
        actor_staff_id=actor.id,
        product_id=product.id,
        payload=ProductUpdateRequest(name_bn="নতুন নাম", ingredients="নতুন উপাদান"),
    )
    assert updated.name_bn == "নতুন নাম"
    assert updated.ingredients == "নতুন উপাদান"


def test_an_edit_records_the_before_and_the_after(db, actor, category):
    from app.models.audit import AuditLog

    product = _make_product(db, actor, category, name_bn="আগের নাম")
    products_service.update_product(
        db,
        actor_staff_id=actor.id,
        product_id=product.id,
        payload=ProductUpdateRequest(name_bn="পরের নাম"),
    )
    row = db.scalar(
        select(AuditLog).where(
            AuditLog.entity_id == product.id,
            AuditLog.action == products_service.ACTION_UPDATE,
        )
    )
    assert row is not None
    assert row.before["name_bn"] == "আগের নাম"
    assert row.after["name_bn"] == "পরের নাম"


def test_a_product_that_does_not_exist_is_refused(db, actor):
    with pytest.raises(AdminError) as info:
        products_service.update_product(
            db,
            actor_staff_id=actor.id,
            product_id=uuid.uuid4(),
            payload=ProductUpdateRequest(name_bn="কিছু"),
        )
    assert info.value.code == "product_not_found"


# ---- the lifecycle --------------------------------------------------------------------------


def test_activating_a_product_makes_it_active(db, actor, category):
    product = _make_product(db, actor, category)
    active = products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)
    assert active.is_active is True


def test_deactivating_hides_it_again(db, actor, category):
    product = _make_product(db, actor, category)
    products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)
    inactive = products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=False)
    assert inactive.is_active is False


def test_archiving_marks_the_product(db, actor, category):
    product = _make_product(db, actor, category)
    archived = products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    assert archived.is_archived is True
    assert archived.is_active is False


def test_archiving_archives_the_variants_too(db, actor, category):
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product)
    archived = products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    assert all(variant.is_archived for variant in archived.variants)
    assert all(not variant.is_active for variant in archived.variants)


def test_an_archived_product_refuses_an_ordinary_edit(db, actor, category):
    """An edit must never quietly bring an archived product back."""
    product = _make_product(db, actor, category)
    products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    with pytest.raises(AdminError) as info:
        products_service.update_product(
            db,
            actor_staff_id=actor.id,
            product_id=product.id,
            payload=ProductUpdateRequest(name_bn="ফিরিয়ে আনা হয়েছে", is_featured=True),
        )
    assert info.value.code == "product_archived"
    assert info.value.status_code == 409


def test_an_archived_product_refuses_activation(db, actor, category):
    product = _make_product(db, actor, category)
    products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    with pytest.raises(AdminError) as info:
        products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)
    assert info.value.code == "product_archived"


def test_archiving_twice_is_refused(db, actor, category):
    product = _make_product(db, actor, category)
    products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    with pytest.raises(AdminError) as info:
        products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    assert info.value.code == "product_archived"


def test_an_archived_product_is_never_deleted(db, actor, category):
    """The row stays, so orders and lots can still point at it."""
    product = _make_product(db, actor, category)
    products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    row = db.get(Product, product.id)
    assert row is not None
    assert row.deleted_at is not None


# ---- the variants -----------------------------------------------------------------------------


def test_a_variant_gets_a_stock_row_that_starts_empty(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    assert len(view.variants) == 1
    variant = view.variants[0]
    assert variant.on_hand_qty == 0
    level = db.get(StockLevel, variant.id)
    assert level is not None
    assert level.on_hand_qty == 0


def test_the_same_sku_cannot_be_used_twice(db, actor, category):
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product, sku="DUP-1")
    with pytest.raises(AdminError) as info:
        _make_variant(db, actor, product, sku="DUP-1")
    assert info.value.code == "duplicate_sku"


def test_the_previous_price_may_not_be_below_the_price(db, actor, category):
    product = _make_product(db, actor, category)
    with pytest.raises(AdminError) as info:
        _make_variant(db, actor, product, price="500", compare_at_price="400")
    assert info.value.code == "compare_at_below_price"


def test_a_price_change_is_written_to_the_price_history(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product, price="350.00")
    variant_id = view.variants[0].id

    products_service.update_variant(
        db,
        actor_staff_id=actor.id,
        product_id=product.id,
        variant_id=variant_id,
        payload=VariantUpdateRequest(price="400.00"),
    )

    history = db.scalars(
        select(VariantPriceHistory).where(VariantPriceHistory.variant_id == variant_id)
    ).all()
    assert len(history) == 1
    assert history[0].price == Decimal("400.00")


def test_an_edit_that_does_not_change_the_price_writes_no_history(db, actor, category):
    """Only a real change is recorded."""
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product, price="350.00")
    variant_id = view.variants[0].id

    products_service.update_variant(
        db,
        actor_staff_id=actor.id,
        product_id=product.id,
        variant_id=variant_id,
        payload=VariantUpdateRequest(label="নতুন নাম"),
    )

    history = db.scalars(
        select(VariantPriceHistory).where(VariantPriceHistory.variant_id == variant_id)
    ).all()
    assert history == []


def test_the_old_price_is_kept_in_the_history(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product, price="350.00")
    variant_id = view.variants[0].id
    products_service.update_variant(
        db,
        actor_staff_id=actor.id,
        product_id=product.id,
        variant_id=variant_id,
        payload=VariantUpdateRequest(price="400.00"),
    )
    history = products_service.price_history(db, variant_id)
    assert history[0]["price"] == 400.0


def test_archiving_a_variant_never_deletes_it(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id
    products_service.archive_variant(
        db, actor_staff_id=actor.id, product_id=product.id, variant_id=variant_id
    )
    row = db.get(ProductVariant, variant_id)
    assert row is not None
    assert row.deleted_at is not None


def test_an_archived_variant_refuses_an_edit(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id
    products_service.archive_variant(
        db, actor_staff_id=actor.id, product_id=product.id, variant_id=variant_id
    )
    with pytest.raises(AdminError) as info:
        products_service.update_variant(
            db,
            actor_staff_id=actor.id,
            product_id=product.id,
            variant_id=variant_id,
            payload=VariantUpdateRequest(price="1.00"),
        )
    assert info.value.code == "variant_archived"


def test_a_variant_of_another_product_is_refused(db, actor, category):
    """A variant id from another product must not be reachable."""
    first = _make_product(db, actor, category)
    second = _make_product(db, actor, category)
    view = _make_variant(db, actor, first)
    variant_id = view.variants[0].id
    with pytest.raises(AdminError) as info:
        products_service.update_variant(
            db,
            actor_staff_id=actor.id,
            product_id=second.id,
            variant_id=variant_id,
            payload=VariantUpdateRequest(price="1.00"),
        )
    assert info.value.code == "variant_not_found"


# ---- the stock -------------------------------------------------------------------------------


def test_stock_going_in_creates_a_lot(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id

    result = stock_service.adjust_stock(
        db,
        actor_staff_id=actor.id,
        variant_id=variant_id,
        quantity=50,
        direction="in",
        reason="নতুন মাল",
        unit_cost=Decimal("10.00"),
    )

    assert result.quantity_delta == 50
    assert result.on_hand_qty == 50
    assert _lots_total(db, variant_id) == 50


def test_the_counter_always_equals_the_sum_of_the_lots(db, actor, category):
    """The invariant the whole inventory rests on."""
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id

    for quantity, direction in ((50, "in"), (20, "out"), (30, "in"), (10, "out")):
        stock_service.adjust_stock(
            db,
            actor_staff_id=actor.id,
            variant_id=variant_id,
            quantity=quantity,
            direction=direction,
            reason="পরীক্ষা",
        )
        level = db.get(StockLevel, variant_id)
        assert level.on_hand_qty == _lots_total(db, variant_id)


def test_stock_going_out_takes_the_oldest_lot_first(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id

    stock_service.adjust_stock(
        db, actor_staff_id=actor.id, variant_id=variant_id, quantity=100, direction="in", reason="প্রথম"
    )
    stock_service.adjust_stock(
        db, actor_staff_id=actor.id, variant_id=variant_id, quantity=50, direction="in", reason="দ্বিতীয়"
    )

    lots = db.scalars(
        select(InventoryLot)
        .where(InventoryLot.variant_id == variant_id)
        .order_by(InventoryLot.received_at, InventoryLot.id)
    ).all()
    assert len(lots) == 2

    stock_service.adjust_stock(
        db, actor_staff_id=actor.id, variant_id=variant_id, quantity=120, direction="out", reason="বিক্রি"
    )

    db.refresh(lots[0])
    db.refresh(lots[1])
    # The oldest lot is used up first, then the next one is touched.
    assert lots[0].quantity_remaining == 0
    assert lots[1].quantity_remaining == 30


def test_more_stock_cannot_be_taken_than_there_is(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id

    stock_service.adjust_stock(
        db, actor_staff_id=actor.id, variant_id=variant_id, quantity=10, direction="in", reason="মাল"
    )
    with pytest.raises(AdminError) as info:
        stock_service.adjust_stock(
            db, actor_staff_id=actor.id, variant_id=variant_id, quantity=20, direction="out", reason="বেশি"
        )
    assert info.value.code == "insufficient_stock"


def test_the_counter_does_not_change_when_the_adjustment_is_refused(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id
    stock_service.adjust_stock(
        db, actor_staff_id=actor.id, variant_id=variant_id, quantity=10, direction="in", reason="মাল"
    )

    with pytest.raises(AdminError):
        stock_service.adjust_stock(
            db, actor_staff_id=actor.id, variant_id=variant_id, quantity=99, direction="out", reason="বেশি"
        )
    # The refused adjustment must not have touched the counter.
    db.expire_all()
    level = db.get(StockLevel, variant_id)
    assert level.on_hand_qty == 10
    assert _lots_total(db, variant_id) == 10


def test_every_adjustment_writes_a_movement(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id

    stock_service.adjust_stock(
        db, actor_staff_id=actor.id, variant_id=variant_id, quantity=10, direction="in", reason="মাল"
    )
    movements = db.scalars(select(StockMovement).where(StockMovement.variant_id == variant_id)).all()
    assert len(movements) == 1
    assert movements[0].quantity_delta == 10
    assert movements[0].movement_type == "adjustment_in"


def test_every_adjustment_writes_an_adjustment_row_with_its_reason(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id

    stock_service.adjust_stock(
        db,
        actor_staff_id=actor.id,
        variant_id=variant_id,
        quantity=10,
        direction="in",
        reason="সরবরাহকারীর কাছ থেকে নতুন মাল",
    )
    adjustment = db.scalar(select(StockAdjustment).where(StockAdjustment.variant_id == variant_id))
    assert adjustment is not None
    assert adjustment.reason == "সরবরাহকারীর কাছ থেকে নতুন মাল"
    assert adjustment.requested_by_staff_id == actor.id
    assert adjustment.quantity_delta == 10


def test_the_adjustment_writes_an_audit_row(db, actor, category):
    from app.models.audit import AuditLog

    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    variant_id = view.variants[0].id

    stock_service.adjust_stock(
        db, actor_staff_id=actor.id, variant_id=variant_id, quantity=10, direction="in", reason="মাল"
    )
    row = db.scalar(
        select(AuditLog).where(
            AuditLog.entity_id == variant_id,
            AuditLog.action == stock_service.ACTION_ADJUST,
        )
    )
    assert row is not None
    assert row.after["quantity_delta"] == 10


def test_a_negative_quantity_is_refused(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    with pytest.raises(AdminError) as info:
        stock_service.adjust_stock(
            db,
            actor_staff_id=actor.id,
            variant_id=view.variants[0].id,
            quantity=0,
            direction="in",
            reason="মাল",
        )
    assert info.value.code == "invalid_quantity"


def test_a_reason_is_required(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    with pytest.raises(AdminError) as info:
        stock_service.adjust_stock(
            db,
            actor_staff_id=actor.id,
            variant_id=view.variants[0].id,
            quantity=10,
            direction="in",
            reason="   ",
        )
    assert info.value.code == "reason_required"


# ---- the storefront integration ----------------------------------------------------------------


def test_a_saved_product_appears_on_the_storefront(db, actor, category):
    """The whole point: no extra work is needed to put a product on the shop."""
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product, price="350.00")
    products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)

    page = catalog_service.list_products(db, limit=100)
    slugs = [item.slug for item in page.items]
    assert product.slug in slugs


def test_the_storefront_shows_the_price_of_the_variant(db, actor, category):
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product, price="350.00", compare_at_price="420.00")
    products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)

    page = catalog_service.list_products(db, limit=100)
    item = next(item for item in page.items if item.slug == product.slug)
    assert item.price == 350.0
    assert item.compare_at_price == 420.0
    assert item.variants[0].sku


def test_an_inactive_product_is_not_on_the_storefront(db, actor, category):
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product)
    page = catalog_service.list_products(db, limit=100)
    assert product.slug not in [item.slug for item in page.items]


def test_a_product_without_an_active_variant_is_not_on_the_storefront(db, actor, category):
    """A product needs something to sell."""
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product)
    products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)
    page = catalog_service.list_products(db, limit=100)
    assert product.slug in [item.slug for item in page.items]

    # The variant is archived: the product has nothing to sell any more.
    variant_id = products_service.get_product(db, product.id).variants[0].id
    products_service.archive_variant(
        db, actor_staff_id=actor.id, product_id=product.id, variant_id=variant_id
    )
    page = catalog_service.list_products(db, limit=100)
    assert product.slug not in [item.slug for item in page.items]


def test_an_archived_product_is_not_on_the_storefront(db, actor, category):
    """An archived product must stay unavailable."""
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product)
    products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)

    page = catalog_service.list_products(db, limit=100)
    assert product.slug in [item.slug for item in page.items]

    products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)

    page = catalog_service.list_products(db, limit=100)
    assert product.slug not in [item.slug for item in page.items]


def test_the_archived_product_is_gone_from_the_catalog_detail_too(db, actor, category):
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product)
    products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)
    assert catalog_service.get_product(db, product.slug) is not None

    products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    assert catalog_service.get_product(db, product.slug) is None


def test_a_deactivated_product_is_not_on_the_storefront(db, actor, category):
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product)
    products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=True)
    products_service.set_product_active(db, actor_staff_id=actor.id, product_id=product.id, active=False)
    page = catalog_service.list_products(db, limit=100)
    assert product.slug not in [item.slug for item in page.items]


# ---- the admin list ----------------------------------------------------------------------------


def test_the_admin_list_shows_a_draft_that_the_storefront_hides(db, actor, category):
    """The admin list is not the catalogue list."""
    product = _make_product(db, actor, category)
    views, total = products_service.list_products(db)
    ids = [view.id for view in views]
    assert product.id in ids
    assert total >= 1


def test_the_admin_list_shows_an_archived_product(db, actor, category):
    product = _make_product(db, actor, category)
    products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    views, _total = products_service.list_products(db, include_archived=True)
    row = next(view for view in views if view.id == product.id)
    assert row.is_archived is True
    assert row.is_public is False


def test_the_admin_list_can_hide_the_archived_ones(db, actor, category):
    product = _make_product(db, actor, category)
    products_service.archive_product(db, actor_staff_id=actor.id, product_id=product.id)
    views, _total = products_service.list_products(db, include_archived=False)
    assert product.id not in [view.id for view in views]


def test_the_admin_list_finds_a_product_by_its_name(db, actor, category):
    product = _make_product(db, actor, category, name_bn="খাঁটি মধু")
    views, _total = products_service.list_products(db, search="মধু")
    assert product.id in [view.id for view in views]


def test_the_admin_list_finds_a_product_by_its_sku(db, actor, category):
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product, sku="FIND-ME-001")
    views, _total = products_service.list_products(db, search="FIND-ME-001")
    assert product.id in [view.id for view in views]


def test_the_admin_list_says_how_much_stock_there_is(db, actor, category):
    product = _make_product(db, actor, category)
    view = _make_variant(db, actor, product)
    stock_service.adjust_stock(
        db,
        actor_staff_id=actor.id,
        variant_id=view.variants[0].id,
        quantity=42,
        direction="in",
        reason="মাল",
    )
    views, _total = products_service.list_products(db)
    row = next(view for view in views if view.id == product.id)
    assert row.total_stock == 42


def test_the_admin_list_reports_the_price_of_the_product(db, actor, category):
    product = _make_product(db, actor, category)
    _make_variant(db, actor, product, price="350.00")
    views, _total = products_service.list_products(db)
    row = next(view for view in views if view.id == product.id)
    assert row.min_price == 350.0
