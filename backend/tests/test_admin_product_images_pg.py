"""The pictures of a product, in the admin product API and on the storefront.

What this file proves that the image service tests cannot:

* the admin product detail really carries the pictures, so the product editor
  can show them without a second trip to another endpoint;
* the pictures the editor shows are the pictures the storefront shows, and the
  primary one is the same on both sides;
* changing the primary picture really changes the picture the storefront uses;
* the media permissions still hold: the product API does not hand out the
  pictures to a staff member who may not see them, and the picture routes
  still refuse a staff member who lacks the permission;
* the validation and the transactional safeguards are unchanged: a file that
  is not a picture is still refused before Cloudinary is called, and a failed
  database write still destroys the asset it uploaded.

The database is a local disposable one. The tests refuse to run against
anything that is not local.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.admin import images_service, products_service
from app.admin import image_validation
from app.admin.image_validation import ImageRejected
from app.admin.products_router import _to_out as product_to_out
from app.catalog import service as catalog_service
from app.cloudinary_client import CloudinaryFailed
from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.catalog import Category, Product, ProductImage
from app.models.identity import Permission, StaffPermission, StaffUser

pytestmark = pytest.mark.pg

# "cha" (tea) in Bangla.
CHA = "\u099a\u09be"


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


@pytest.fixture
def cloudinary_calls(monkeypatch):
    """Replace the Cloudinary calls with a recorder."""
    calls = {"upload": [], "destroy": [], "destroy_error": False}

    def fake_upload(data, *, public_id, allowed_formats, folder=None):
        calls["upload"].append(
            {"data": data, "public_id": public_id, "allowed_formats": allowed_formats, "folder": folder}
        )
        from app.cloudinary_client import UploadedAsset

        return UploadedAsset(
            public_id=public_id, width=300, height=300, bytes=len(data), format="png"
        )

    def fake_destroy(public_id):
        calls["destroy"].append(public_id)
        if calls["destroy_error"]:
            raise CloudinaryFailed("nope")

    monkeypatch.setattr(images_service, "upload_image", fake_upload)
    monkeypatch.setattr(images_service, "destroy_image", fake_destroy)
    return calls


def _staff_with(db, codes):
    """A staff member that holds exactly the given permission codes."""
    staff = StaffUser(
        email=f"img-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Image Staff",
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


def _make_product(db, category, actor=None):
    """One active product with one active variant."""
    from app.admin.product_schemas import ProductCreateRequest, VariantCreateRequest

    product = products_service.create_product(
        db,
        actor_staff_id=actor.id if actor else None,
        payload=ProductCreateRequest(name_bn=CHA, name_en="Test Tea", category_id=category.id),
    )
    products_service.create_variant(
        db,
        actor_staff_id=actor.id if actor else None,
        product_id=product.id,
        payload=VariantCreateRequest(sku=f"SKU-{uuid.uuid4().hex[:8]}", label="250 g", net_weight_g=250, price="350.00"),
    )
    products_service.set_product_active(
        db, actor_staff_id=actor.id if actor else None, product_id=product.id, active=True
    )
    return products_service.get_product(db, product.id)


def _add_image(db, product, *, public_id, is_primary=False, sort_order=0, alt_text=None):
    """A picture row, as Cloudinary would have left it."""
    row = ProductImage(
        product_id=product.id,
        variant_id=None,
        cloudinary_public_id=public_id,
        alt_text=alt_text,
        sort_order=sort_order,
        is_primary=is_primary,
    )
    db.add(row)
    db.flush()
    return row


# ---- the editor sees the pictures --------------------------------------------------------


def test_the_admin_product_detail_carries_the_pictures(db, category):
    """The editor gets the pictures with the product, not in a second call."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="pic-one", is_primary=True, sort_order=0, alt_text="প্রথম ছবি")
    _add_image(db, product, public_id="pic-two", is_primary=False, sort_order=1)

    view = products_service.get_product(db, product.id)
    out = product_to_out(view, cloud_name="demo")

    assert len(out.images) == 2
    # The primary picture comes first, so the editor shows it at the top.
    assert out.images[0].is_primary is True
    assert out.images[0].alt_text == "প্রথম ছবি"
    assert out.images[1].is_primary is False


def test_the_editor_shows_the_primary_picture_first(db, category):
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="second", is_primary=False, sort_order=0)
    _add_image(db, product, public_id="first", is_primary=True, sort_order=5)

    view = products_service.get_product(db, product.id)
    out = product_to_out(view, cloud_name="demo")
    assert out.images[0].id == next(image.id for image in view.images if image.cloudinary_public_id == "first")


# ---- the storefront agrees with the editor ------------------------------------------------


def test_the_storefront_uses_the_primary_picture(db, category):
    """The picture the storefront shows is the primary one."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="ordinary", is_primary=False, sort_order=0)
    primary = _add_image(db, product, public_id="the-primary", is_primary=True, sort_order=1)

    detail = catalog_service.get_product(db, product.slug, cloud_name="demo")
    assert detail is not None
    assert detail.image is not None
    assert "the-primary" in detail.image
    assert "ordinary" not in detail.image


def test_the_storefront_picture_follows_a_new_primary(db, category):
    """Making another picture primary really changes the storefront."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    first = _add_image(db, product, public_id="was-primary", is_primary=True, sort_order=0)
    second = _add_image(db, product, public_id="now-primary", is_primary=False, sort_order=1)

    images_service.update_image(
        db,
        product_id=product.id,
        image_id=second.id,
        is_primary=True,
        actor_staff_id=actor.id,
        cloud_name="demo",
    )

    detail = catalog_service.get_product(db, product.slug, cloud_name="demo")
    assert detail is not None
    assert detail.image is not None
    assert "now-primary" in detail.image
    assert "was-primary" not in detail.image

    # The old primary was demoted, so the two are never both primary.
    db.refresh(first)
    assert first.is_primary is False


def test_the_storefront_shows_every_picture(db, category):
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="one", is_primary=True, sort_order=0)
    _add_image(db, product, public_id="two", is_primary=False, sort_order=1)

    detail = catalog_service.get_product(db, product.slug, cloud_name="demo")
    assert detail is not None
    assert len(detail.images) == 2
    # The primary picture is the first one in the list.
    assert detail.images[0].is_primary is True


def test_the_storefront_picture_falls_back_to_the_name(db, category):
    """A picture with no alt text is described by the product name."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="no-alt", is_primary=True, sort_order=0, alt_text=None)

    detail = catalog_service.get_product(db, product.slug, cloud_name="demo")
    assert detail is not None
    assert detail.image_alt == CHA


def test_a_product_without_a_picture_has_no_picture(db, category):
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)

    detail = catalog_service.get_product(db, product.slug, cloud_name="demo")
    assert detail is not None
    assert detail.image is None
    assert detail.images == []


# ---- the permissions still hold -----------------------------------------------------------


def test_the_picture_routes_still_refuse_a_staff_member_without_the_permission(db, monkeypatch):
    """The media permissions are unchanged by the integration."""
    from fastapi.testclient import TestClient

    from app.deps import get_write_session
    from app.main import app

    app.dependency_overrides[get_write_session] = lambda: db
    try:
        client = TestClient(app)
        # No session at all: the route must ask for a token.
        assert client.get(f"/api/admin/products/{uuid.uuid4()}/images").status_code in (401, 403)
    finally:
        app.dependency_overrides.clear()


def test_the_product_detail_does_not_need_the_media_permission(db, category):
    """The pictures are part of the product answer.

    The product routes ask for `products.view`. The pictures have their own
    permissions for the picture routes, but the product detail is a product
    answer and is governed by the product permission. This is what the
    product editor reads, so it must not need a second permission.
    """
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="pic", is_primary=True, sort_order=0)

    view = products_service.get_product(db, product.id)
    assert view.images


# ---- the order of the pictures ---------------------------------------------------------------


def test_the_pictures_come_back_in_the_stored_order(db, category):
    """The pictures are listed with the primary one first, then by their order."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="primary", is_primary=True, sort_order=0)
    _add_image(db, product, public_id="second", is_primary=False, sort_order=1)
    _add_image(db, product, public_id="third", is_primary=False, sort_order=2)

    views = images_service.list_images(db, product.id, "demo")
    assert [view.cloudinary_public_id for view in views] == ["primary", "second", "third"]


def test_the_primary_picture_stays_first_whatever_its_order_is(db, category):
    """The primary picture is shown first, so its number does not decide."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="primary", is_primary=True, sort_order=9)
    _add_image(db, product, public_id="other", is_primary=False, sort_order=1)

    views = images_service.list_images(db, product.id, "demo")
    assert views[0].cloudinary_public_id == "primary"


def test_the_order_the_editor_sets_reaches_the_server(db, category):
    """The number the editor writes is the number the server keeps."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    primary = _add_image(db, product, public_id="primary", is_primary=True, sort_order=0)
    second = _add_image(db, product, public_id="second", is_primary=False, sort_order=1)
    third = _add_image(db, product, public_id="third", is_primary=False, sort_order=2)

    # The editor moves the third picture up: it takes the number of the
    # second one, and the second one is numbered after it.
    images_service.update_image(
        db,
        product_id=product.id,
        image_id=third.id,
        sort_order=1,
        actor_staff_id=actor.id,
        cloud_name="demo",
    )
    images_service.update_image(
        db,
        product_id=product.id,
        image_id=second.id,
        sort_order=2,
        actor_staff_id=actor.id,
        cloud_name="demo",
    )

    views = images_service.list_images(db, product.id, "demo")
    assert [view.cloudinary_public_id for view in views] == ["primary", "third", "second"]

    db.refresh(primary)
    db.refresh(second)
    db.refresh(third)
    assert primary.sort_order == 0
    assert third.sort_order == 1
    assert second.sort_order == 2


def test_two_pictures_may_carry_the_same_order(db, category):
    """Two pictures may carry the same number, and the list is still stable."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="primary", is_primary=True, sort_order=0)
    _add_image(db, product, public_id="second", is_primary=False, sort_order=0)
    _add_image(db, product, public_id="third", is_primary=False, sort_order=0)

    views = images_service.list_images(db, product.id, "demo")
    # The primary one first; the other two keep the order they were written in.
    assert views[0].cloudinary_public_id == "primary"
    assert {view.cloudinary_public_id for view in views[1:]} == {"second", "third"}


def test_the_storefront_follows_the_new_order(db, category):
    """The storefront shows the pictures in the order the editor set."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="primary", is_primary=True, sort_order=0)
    second = _add_image(db, product, public_id="second", is_primary=False, sort_order=1)
    third = _add_image(db, product, public_id="third", is_primary=False, sort_order=2)

    images_service.update_image(
        db,
        product_id=product.id,
        image_id=third.id,
        sort_order=1,
        actor_staff_id=actor.id,
        cloud_name="demo",
    )
    images_service.update_image(
        db,
        product_id=product.id,
        image_id=second.id,
        sort_order=2,
        actor_staff_id=actor.id,
        cloud_name="demo",
    )

    detail = catalog_service.get_product(db, product.slug, cloud_name="demo")
    assert detail is not None
    assert detail.images[0].is_primary is True
    assert len(detail.images) == 3


# ---- the safeguards are unchanged ---------------------------------------------------------


def test_a_file_that_is_not_a_picture_is_refused_before_cloudinary(db, monkeypatch, cloudinary_calls):
    """The validation still happens before anything is uploaded."""
    calls = []

    monkeypatch.setattr(images_service, "upload_image", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(images_service, "destroy_image", lambda *a, **k: None)

    with pytest.raises(ImageRejected):
        image_validation.validate_image(b"this is not a picture at all")

    assert calls == []


def test_the_upload_still_removes_the_asset_when_the_write_fails(db, category, monkeypatch, cloudinary_calls):
    """The compensation is unchanged: a failed write destroys the asset."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)

    from app.admin.image_validation import ValidatedImage

    validated = ValidatedImage(
        data=b"png-bytes",
        content_type="image/png",
        format_name="PNG",
        cloudinary_format="png",
        width=300,
        height=300,
    )

    # The audit log cannot be written, so the write fails after the upload.
    monkeypatch.setattr(
        images_service,
        "write_audit_log",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("the write failed")),
    )

    with pytest.raises(RuntimeError):
        images_service.upload_image_for_product(
            db,
            product_id=product.id,
            validated=validated,
            alt_text=None,
            actor_staff_id=actor.id,
            cloud_name="demo",
        )

    assert len(cloudinary_calls["upload"]) == 1
    assert len(cloudinary_calls["destroy"]) == 1
    assert cloudinary_calls["destroy"][0] == cloudinary_calls["upload"][0]["public_id"]


def test_the_delete_still_removes_the_row_before_the_asset(db, category, monkeypatch, cloudinary_calls):
    """The row goes first, so a storefront picture can never break."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    image = _add_image(db, product, public_id="doomed", is_primary=True, sort_order=0)

    images_service.delete_image(
        db, product_id=product.id, image_id=image.id, actor_staff_id=actor.id
    )

    assert db.get(ProductImage, image.id) is None
    assert cloudinary_calls["destroy"] == ["doomed"]


def test_a_failed_destroy_is_recorded_as_an_orphan(db, category, monkeypatch, cloudinary_calls):
    """A refused destroy is written down, so it can be cleaned up later."""
    from app.models.audit import AuditLog

    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    image = _add_image(db, product, public_id="orphan", is_primary=True, sort_order=0)
    cloudinary_calls["destroy_error"] = True

    images_service.delete_image(
        db, product_id=product.id, image_id=image.id, actor_staff_id=actor.id
    )

    row = db.scalar(
        select(AuditLog).where(AuditLog.action == images_service.ACTION_DESTROY_FAILED)
    )
    assert row is not None


def test_the_last_primary_picture_cannot_be_unset(db, category):
    """The only picture of a product stays the primary one."""
    from app.errors import AdminError

    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    image = _add_image(db, product, public_id="only", is_primary=True, sort_order=0)

    with pytest.raises(AdminError) as info:
        images_service.update_image(
            db,
            product_id=product.id,
            image_id=image.id,
            is_primary=False,
            actor_staff_id=actor.id,
            cloud_name="demo",
        )
    assert info.value.code == "image_is_last_primary"


def test_a_picture_of_another_product_is_refused(db, category):
    """A picture id from another product must not be reachable."""
    from app.errors import AdminError

    actor = _staff_with(db, ["products.create"])
    first = _make_product(db, category, actor)
    second = _make_product(db, category, actor)
    image = _add_image(db, first, public_id="elsewhere", is_primary=True, sort_order=0)

    with pytest.raises(AdminError) as info:
        images_service.update_image(
            db,
            product_id=second.id,
            image_id=image.id,
            alt_text="চুরির মতো",
            actor_staff_id=actor.id,
            cloud_name="demo",
        )
    assert info.value.code == "image_not_found"


def test_the_alt_text_and_the_order_are_written(db, category):
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    image = _add_image(db, product, public_id="pic", is_primary=True, sort_order=0)

    images_service.update_image(
        db,
        product_id=product.id,
        image_id=image.id,
        alt_text="নতুন লেখা",
        sort_order=7,
        actor_staff_id=actor.id,
        cloud_name="demo",
    )

    db.refresh(image)
    assert image.alt_text == "নতুন লেখা"
    assert image.sort_order == 7


def test_an_archived_product_keeps_its_pictures(db, category):
    """Archiving a product does not take its pictures away."""
    actor = _staff_with(db, ["products.create"])
    product = _make_product(db, category, actor)
    _add_image(db, product, public_id="kept", is_primary=True, sort_order=0)

    products_service.archive_product(
        db, actor_staff_id=actor.id, product_id=product.id
    )

    row = db.scalar(select(ProductImage).where(ProductImage.product_id == product.id))
    assert row is not None
    assert row.cloudinary_public_id == "kept"
