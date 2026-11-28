"""Catalogue queries against a REAL PostgreSQL (marker: pg).

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL database whose schema was created with
`alembic upgrade head` (GitHub Actions does both). Everything runs inside a transaction that is rolled
back at the end, so no data is left behind. Remote hosts (for example Neon) are refused on purpose.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app import deps
from app.catalog import router as catalog_router
from app.catalog import service
from app.db import LOCAL_HOSTS, normalize_database_url
from app.main import app
from app.models.catalog import Category, Product, ProductImage, ProductVariant

pytestmark = pytest.mark.pg

CLOUD = "qxn2dfxz"
BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)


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


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def make_category(db, slug=None, **kwargs) -> Category:
    row = Category(slug=slug or f"cat-{_uid()}", name_bn=kwargs.pop("name_bn", "ক্যাটাগরি"), **kwargs)
    db.add(row)
    db.flush()
    return row


def make_product(db, category, slug=None, minutes=0, variants=((250, "350.00", "420.00"),), images=(), **kwargs) -> Product:
    product = Product(
        slug=slug or f"prod-{_uid()}",
        name_bn=kwargs.pop("name_bn", "পণ্য"),
        category_id=category.id,
        created_at=BASE_TIME + timedelta(minutes=minutes),
        **kwargs,
    )
    db.add(product)
    db.flush()
    for grams, price, compare in variants:
        db.add(
            ProductVariant(
                product_id=product.id,
                sku=f"SKU-{_uid()}",
                label=f"{grams} g",
                net_weight_g=grams,
                price=Decimal(price),
                compare_at_price=Decimal(compare) if compare else None,
            )
        )
    for index, public_id in enumerate(images):
        db.add(ProductImage(product_id=product.id, cloudinary_public_id=public_id, sort_order=index, is_primary=index == 0))
    db.flush()
    return product


def slugs(page) -> list[str]:
    return [item.slug for item in page.items]


# ---- visibility rules -------------------------------------------------------------------------

def test_active_product_is_listed_with_variant_and_price(db):
    cat = make_category(db)
    product = make_product(db, cat, name_bn="চা", variants=((250, "350.00", "420.00"), (500, "650.00", None)))
    page = service.list_products(db, category_slug=cat.slug)
    assert slugs(page) == [product.slug] and page.total == 1
    item = page.items[0]
    assert item.price == 350.0 and item.compare_at_price == 420.0 and item.discount_percent == 17
    assert [v.net_weight_g for v in item.variants] == [250, 500]
    assert item.category.slug == cat.slug


def test_inactive_and_archived_products_are_hidden(db):
    cat = make_category(db)
    visible = make_product(db, cat)
    make_product(db, cat, is_active=False)
    make_product(db, cat, deleted_at=BASE_TIME)
    assert slugs(service.list_products(db, category_slug=cat.slug)) == [visible.slug]


def test_inactive_or_archived_category_hides_its_products(db):
    off = make_category(db, is_active=False)
    gone = make_category(db, deleted_at=BASE_TIME)
    make_product(db, off)
    make_product(db, gone)
    assert service.list_products(db, category_slug=off.slug).total == 0
    assert service.list_products(db, category_slug=gone.slug).total == 0


def test_product_without_a_sellable_variant_is_hidden(db):
    cat = make_category(db)
    no_variants = make_product(db, cat, variants=())
    only_inactive = make_product(db, cat, variants=())
    db.add(ProductVariant(product_id=only_inactive.id, sku=f"SKU-{_uid()}", label="x", net_weight_g=100, price=Decimal("10"), is_active=False))
    db.flush()
    assert service.list_products(db, category_slug=cat.slug).total == 0
    assert service.get_product(db, no_variants.slug) is None
    assert service.get_product(db, only_inactive.slug) is None


def test_inactive_variant_is_not_shown_on_an_active_product(db):
    cat = make_category(db)
    product = make_product(db, cat, variants=((250, "350.00", None),))
    db.add(ProductVariant(product_id=product.id, sku=f"SKU-{_uid()}", label="old", net_weight_g=100, price=Decimal("1.00"), is_active=False))
    db.flush()
    detail = service.get_product(db, product.slug)
    assert [v.price for v in detail.variants] == [350.0] and detail.price == 350.0


# ---- categories -------------------------------------------------------------------------------

def test_categories_list_only_non_empty_active_categories_in_order(db):
    first = make_category(db, sort_order=-2, name_bn="প্রথম")
    second = make_category(db, sort_order=-1, name_bn="দ্বিতীয়")
    empty = make_category(db, sort_order=-3)
    inactive = make_category(db, sort_order=-4, is_active=False)
    make_product(db, first)
    make_product(db, first)
    make_product(db, second)
    make_product(db, inactive)
    result = service.list_categories(db)
    mine = [c for c in result.items if c.slug in {first.slug, second.slug, empty.slug, inactive.slug}]
    assert [c.slug for c in mine] == [first.slug, second.slug]
    assert [c.product_count for c in mine] == [2, 1]


def test_category_image_comes_from_its_first_featured_product(db):
    cat = make_category(db)
    make_product(db, cat, minutes=1, images=("asala/a",))
    make_product(db, cat, minutes=2, is_featured=True, images=("asala/b",))
    item = next(c for c in service.list_categories(db, cloud_name=CLOUD).items if c.slug == cat.slug)
    assert item.image == f"https://res.cloudinary.com/{CLOUD}/image/upload/f_auto,q_auto,w_800/asala/b"
    item_no_cloud = next(c for c in service.list_categories(db).items if c.slug == cat.slug)
    assert item_no_cloud.image is None


# ---- search, sort, paging ---------------------------------------------------------------------

def test_category_filter_and_unknown_category(db):
    a, b = make_category(db), make_category(db)
    pa, _ = make_product(db, a), make_product(db, b)
    assert slugs(service.list_products(db, category_slug=a.slug)) == [pa.slug]
    assert service.list_products(db, category_slug="no-such-category").total == 0


def test_search_matches_bangla_english_slug_and_category_name(db):
    cat = make_category(db, name_bn="মসলাজাতীয়", name_en="Spices")
    tea = make_product(db, cat, slug=f"darjeeling-{_uid()}", name_bn="সিলেটি চা", name_en="Sylheti Tea")
    other = make_product(db, cat, name_bn="ঘি", name_en="Ghee")
    in_cat = lambda term: slugs(service.list_products(db, category_slug=cat.slug, search=term))  # noqa: E731
    assert in_cat("চা") == [tea.slug]
    assert in_cat("sylheti") == [tea.slug]
    assert in_cat("DARJEELING") == [tea.slug]
    assert set(in_cat("spices")) == {tea.slug, other.slug}  # matches the category name
    assert in_cat("সিলেটি চা") == [tea.slug]  # all words must match
    assert in_cat("সিলেটি ঘি") == []


def test_search_treats_wildcards_literally(db):
    cat = make_category(db)
    make_product(db, cat, name_bn="plain name")
    literal = make_product(db, cat, name_bn="100% pure_tea")
    assert slugs(service.list_products(db, category_slug=cat.slug, search="%")) == [literal.slug]
    assert slugs(service.list_products(db, category_slug=cat.slug, search="pure_tea")) == [literal.slug]
    assert service.list_products(db, category_slug=cat.slug, search="_").total == 1


def test_sorting_and_paging(db):
    cat = make_category(db)
    cheap = make_product(db, cat, minutes=3, name_bn="a", variants=((100, "10.00", None),))
    mid = make_product(db, cat, minutes=1, name_bn="b", variants=((100, "50.00", None), (200, "5.00", None)))  # cheapest = 5
    dear = make_product(db, cat, minutes=2, name_bn="c", variants=((100, "90.00", None),), is_featured=True)
    q = lambda **kw: slugs(service.list_products(db, category_slug=cat.slug, **kw))  # noqa: E731
    assert q(sort="price_asc") == [mid.slug, cheap.slug, dear.slug]
    assert q(sort="price_desc") == [dear.slug, cheap.slug, mid.slug]
    assert q(sort="newest") == [cheap.slug, dear.slug, mid.slug]
    assert q(sort="featured") == [dear.slug, mid.slug, cheap.slug]
    page = service.list_products(db, category_slug=cat.slug, sort="price_asc", limit=2, offset=1)
    assert page.total == 3 and (page.limit, page.offset) == (2, 1) and slugs(page) == [cheap.slug, dear.slug]
    assert service.list_products(db, category_slug=cat.slug, limit=2, offset=50).items == []


# ---- detail -----------------------------------------------------------------------------------

def test_product_detail_has_images_and_extra_fields(db):
    cat = make_category(db)
    product = make_product(
        db,
        cat,
        description="বিবরণ",
        ingredients="চা পাতা",
        specifications={"origin": "Sylhet"},
        images=("asala/main", "asala/second"),
    )
    detail = service.get_product(db, product.slug, cloud_name=CLOUD)
    assert detail.description == "বিবরণ" and detail.ingredients == "চা পাতা"
    assert detail.specifications == {"origin": "Sylhet"}
    assert [i.is_primary for i in detail.images] == [True, False]
    assert detail.images[0].url == f"https://res.cloudinary.com/{CLOUD}/image/upload/f_auto,q_auto,w_1200/asala/main"
    assert detail.image == detail.images[0].url


def test_unknown_inactive_and_archived_products_are_not_found(db):
    cat = make_category(db)
    off = make_product(db, cat, is_active=False)
    old = make_product(db, cat, deleted_at=BASE_TIME)
    assert service.get_product(db, "no-such-product") is None
    assert service.get_product(db, off.slug) is None
    assert service.get_product(db, old.slug) is None


# ---- API on top of the real queries, and the read-only guarantee --------------------------------

def test_api_returns_json_from_the_real_database(db, monkeypatch):
    cat = make_category(db)
    product = make_product(db, cat, name_bn="চা", images=("asala/x",))
    app.dependency_overrides[deps.get_session] = lambda: db
    monkeypatch.setattr(catalog_router, "get_settings", lambda: type("S", (), {"cloudinary_cloud_name": CLOUD})())
    try:
        client = TestClient(app)
        listing = client.get("/api/products", params={"category": cat.slug})
        assert listing.status_code == 200 and listing.json()["total"] == 1
        item = listing.json()["items"][0]
        assert item["price"] == 350.0 and item["compareAtPrice"] == 420.0 and item["discountPercent"] == 17
        assert item["image"].startswith(f"https://res.cloudinary.com/{CLOUD}/")
        assert client.get(f"/api/products/{product.slug}").status_code == 200
        assert client.get("/api/products/missing-product").status_code == 404
        assert any(c["slug"] == cat.slug for c in client.get("/api/categories").json()["items"])
    finally:
        app.dependency_overrides.clear()


def test_public_session_is_read_only(engine, monkeypatch):
    monkeypatch.setattr(deps, "get_session_factory", lambda: sessionmaker(bind=engine, expire_on_commit=False))
    generator = deps.get_session()
    session = next(generator)
    try:
        assert session.execute(text("SELECT 1")).scalar_one() == 1
        with pytest.raises(DBAPIError):
            session.execute(text("INSERT INTO categories (slug, name_bn) VALUES ('should-not-exist', 'x')"))
    finally:
        generator.close()
    with engine.connect() as check:
        assert check.execute(text("SELECT count(*) FROM categories WHERE slug = 'should-not-exist'")).scalar_one() == 0
