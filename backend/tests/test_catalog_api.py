"""Route tests: validation, error handling, JSON shape. The service layer is replaced by fakes,
so these need no database (the real queries are covered by test_catalog_pg.py)."""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.catalog import router as catalog_router
from app.catalog import service
from app.catalog.schemas import (
    CategoryList,
    CategoryOut,
    CategoryRef,
    ProductDetail,
    ProductListItem,
    ProductPage,
    VariantOut,
)
from app.deps import get_session
from app.main import app

SECRET = "super-secret-password@db-host.example"


def _variant() -> VariantOut:
    return VariantOut(id=uuid.uuid4(), sku="SMP-1", label="250 g", net_weight_g=250, price=350.0, compare_at_price=420.0, discount_percent=17)


def _item(slug: str = "tea") -> ProductListItem:
    return ProductListItem(
        id=uuid.uuid4(),
        slug=slug,
        name="Tea",
        name_en=None,
        short_description=None,
        category=CategoryRef(slug="tea", name="Tea"),
        price=350.0,
        compare_at_price=420.0,
        discount_percent=17,
        image=None,
        image_alt=None,
        is_featured=False,
        variants=[_variant()],
    )


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[get_session] = lambda: object()  # the fakes below never use the session
    monkeypatch.setattr(catalog_router, "get_settings", lambda: type("S", (), {"cloudinary_cloud_name": "qxn2dfxz"})())
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_categories_are_camel_case_and_cacheable(client, monkeypatch):
    out = CategoryOut(id=uuid.uuid4(), slug="tea", name="Tea", name_en="Tea", sort_order=1, product_count=2, image=None)
    monkeypatch.setattr(service, "list_categories", lambda session, cloud_name=None: CategoryList(items=[out]))
    response = client.get("/api/categories")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert {"id", "slug", "name", "nameEn", "sortOrder", "productCount", "image"} <= set(item)
    assert "max-age" in response.headers["cache-control"]


def test_products_use_defaults_and_camel_case(client, monkeypatch):
    seen = {}

    def fake(session, **kwargs):
        seen.update(kwargs)
        return ProductPage(items=[_item()], total=1, limit=kwargs["limit"], offset=kwargs["offset"])

    monkeypatch.setattr(service, "list_products", fake)
    response = client.get("/api/products")
    assert response.status_code == 200
    assert seen == {"category_slug": None, "search": None, "sort": "featured", "limit": 24, "offset": 0, "cloud_name": "qxn2dfxz"}
    body = response.json()
    assert set(body) == {"items", "total", "limit", "offset"}
    item = body["items"][0]
    assert {"compareAtPrice", "discountPercent", "imageAlt", "isFeatured", "variants", "category"} <= set(item)
    assert {"netWeightG", "compareAtPrice", "sku"} <= set(item["variants"][0])
    assert item["price"] == 350.0


def test_products_pass_cleaned_filters_to_the_service(client, monkeypatch):
    seen = {}

    def fake(session, **kwargs):
        seen.update(kwargs)
        return ProductPage(items=[], total=0, limit=kwargs["limit"], offset=kwargs["offset"])

    monkeypatch.setattr(service, "list_products", fake)
    response = client.get("/api/products", params={"category": "honey-nuts", "q": "  সিলেটি   চা ", "sort": "price_asc", "limit": 5, "offset": 10})
    assert response.status_code == 200
    assert seen["category_slug"] == "honey-nuts"
    assert seen["search"] == "সিলেটি চা"
    assert (seen["sort"], seen["limit"], seen["offset"]) == ("price_asc", 5, 10)


def test_blank_search_means_no_search(client, monkeypatch):
    seen = {}
    monkeypatch.setattr(service, "list_products", lambda session, **kw: seen.update(kw) or ProductPage(items=[], total=0, limit=24, offset=0))
    assert client.get("/api/products", params={"q": "   "}).status_code == 200
    assert seen["search"] is None


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": "abc"},
        {"offset": -1},
        {"offset": 10001},
        {"sort": "bogus"},
        {"category": "Bad_Slug"},
        {"category": "has space"},
        {"category": "a" * 101},
        {"q": "x" * 201},
    ],
)
def test_bad_query_parameters_are_rejected_without_echoing_input(client, monkeypatch, params):
    monkeypatch.setattr(service, "list_products", lambda *a, **k: pytest.fail("service must not be called"))
    response = client.get("/api/products", params=params)
    assert response.status_code == 422
    body = response.json()
    assert body["detail"] == "Invalid request."
    assert body["errors"] and all(set(e) == {"field", "message"} for e in body["errors"])
    assert '"input"' not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_product_detail_ok(client, monkeypatch):
    detail = ProductDetail(
        **_item("tea").model_dump(),
        description="d",
        ingredients=None,
        usage_instructions=None,
        specifications={"origin": "Sylhet"},
        images=[],
        seo_title=None,
        seo_description=None,
    )
    monkeypatch.setattr(service, "get_product", lambda session, slug, cloud_name=None: detail)
    response = client.get("/api/products/tea")
    assert response.status_code == 200
    body = response.json()
    assert body["slug"] == "tea" and body["specifications"] == {"origin": "Sylhet"}
    assert {"usageInstructions", "seoTitle", "seoDescription", "images"} <= set(body)


def test_unknown_product_is_404_and_not_cached(client, monkeypatch):
    monkeypatch.setattr(service, "get_product", lambda session, slug, cloud_name=None: None)
    response = client.get("/api/products/nope")
    assert response.status_code == 404
    assert response.json() == {"detail": "Product not found"}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("slug", ["Bad_Slug", "UPPER", "a--b-", "-x"])
def test_malformed_product_slug_is_rejected(client, monkeypatch, slug):
    monkeypatch.setattr(service, "get_product", lambda *a, **k: pytest.fail("service must not be called"))
    assert client.get(f"/api/products/{slug}").status_code == 422


def test_database_failure_is_a_safe_503(client, monkeypatch):
    def boom(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception(f"could not connect to {SECRET}"))

    monkeypatch.setattr(service, "list_products", boom)
    response = client.get("/api/products")
    assert response.status_code == 503
    assert SECRET not in response.text and "SELECT" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["retry-after"] == "5"


def test_unexpected_error_is_a_generic_500(monkeypatch):
    app.dependency_overrides[get_session] = lambda: object()
    monkeypatch.setattr(service, "list_categories", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(SECRET)))
    try:
        response = TestClient(app, raise_server_exceptions=False).get("/api/categories")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 500
    assert response.json() == {"detail": "Something went wrong."}
    assert SECRET not in response.text


def test_missing_database_configuration_is_a_503(monkeypatch):
    from app import deps

    def no_factory():
        raise RuntimeError("ASALA_DATABASE_URL is not set")

    monkeypatch.setattr(deps, "get_session_factory", no_factory)
    response = TestClient(app).get("/api/products")
    assert response.status_code == 503
    assert "ASALA_DATABASE_URL" not in response.text


def test_public_api_is_read_only(client):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/products").status_code == 405
    assert client.post("/api/categories").status_code == 405


def test_health_still_works_without_a_database():
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
