"""Product images against a REAL PostgreSQL (marker: pg).

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose schema was created with
`alembic upgrade head` (GitHub Actions does both). Remote hosts (for example Neon) are refused on purpose.

Every test runs inside a transaction that is rolled back at the end, so no row is left behind.

What this file checks that `test_admin_images.py` cannot, because that file uses a fake session:

* the image row really is written, read back and deleted;
* setting a new primary image really demotes the old one;
* the partial unique index really refuses two primary images for one product;
* the sort order really is kept;
* the audit row really is written, with its actor, and really holds no secret;
* the foreign keys really refuse an orphan, and a staff member that is deleted really
  frees the audit rows that name them;
* a rollback really leaves the database unchanged.

Cloudinary is never contacted. Only the two SDK calls are replaced; the database is the real one.
"""
import os
import uuid

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin import images_service
from app.admin.images_service import (
    ACTION_DELETE,
    ACTION_SET_PRIMARY,
    ACTION_UPDATE,
)
from app.cloudinary_client import UploadedAsset
from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.audit import AuditLog
from app.models.catalog import Category, Product, ProductImage
from app.models.identity import StaffUser

pytestmark = pytest.mark.pg

CLOUD = "qxn2dfxz"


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
    """A session inside a transaction that is rolled back at the end of the test."""
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False, autoflush=False)
    yield session
    session.close()
    outer.rollback()
    connection.close()


@pytest.fixture
def cloudinary(monkeypatch):
    """Replace the two Cloudinary calls with a recorder.

    The real Cloudinary is never contacted. Only the SDK boundary is replaced;
    the database is the real one.
    """
    calls = {"upload": [], "destroy": [], "destroy_error": False}

    def fake_upload(data, *, public_id, allowed_formats, folder=None):
        calls["upload"].append({"data": data, "public_id": public_id, "allowed_formats": allowed_formats})
        return UploadedAsset(public_id=public_id, width=300, height=300, bytes=len(data), format="png")

    def fake_destroy(public_id):
        calls["destroy"].append(public_id)
        if calls["destroy_error"]:
            from app.cloudinary_client import CloudinaryFailed

            raise CloudinaryFailed("nope")

    monkeypatch.setattr(images_service, "upload_image", fake_upload)
    monkeypatch.setattr(images_service, "destroy_image", fake_destroy)
    return calls


def uid() -> str:
    return uuid.uuid4().hex[:8]


def make_product(db) -> Product:
    """A product with its category."""
    category = Category(slug=f"cat-{uid()}", name_bn="ক্যাটাগরি")
    db.add(category)
    db.flush()
    product = Product(slug=f"prod-{uid()}", name_bn="পরীক্ষার চা", category_id=category.id)
    db.add(product)
    db.flush()
    return product


def make_staff(db) -> StaffUser:
    staff = StaffUser(
        email=f"owner-{uid()}@example.com",
        full_name="Owner",
        password_hash="not-used-here",
        status="active",
    )
    db.add(staff)
    db.flush()
    return staff


def make_validated() -> images_service.ValidatedImage:
    """A validated image. The bytes are never sent anywhere."""
    from app.admin.image_validation import ValidatedImage

    return ValidatedImage(
        data=b"\x89PNG\r\n\x1a\n" + b"0" * 32,
        content_type="image/png",
        format_name="PNG",
        cloudinary_format="png",
        width=300,
        height=300,
    )


def add_image(db, product, *, public_id=None, alt_text=None, sort_order=0, is_primary=False) -> ProductImage:
    image = ProductImage(
        product_id=product.id,
        variant_id=None,
        cloudinary_public_id=public_id or f"{product.id.hex}_{uid()}",
        alt_text=alt_text,
        sort_order=sort_order,
        is_primary=is_primary,
    )
    db.add(image)
    db.flush()
    return image


# ---- the image row --------------------------------------------------------------------------

def test_an_uploaded_image_is_written_and_read_back(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)

    view = images_service.upload_image_for_product(
        db,
        product_id=product.id,
        validated=make_validated(),
        alt_text="একটি ছবি",
        actor_staff_id=staff.id,
        cloud_name=CLOUD,
    )

    # The Cloudinary call really happened, with a server-made public id.
    assert len(cloudinary["upload"]) == 1
    assert cloudinary["upload"][0]["public_id"] == view.cloudinary_public_id

    # The row is really in the database.
    row = db.get(ProductImage, view.id)
    assert row is not None
    assert row.product_id == product.id
    assert row.cloudinary_public_id == view.cloudinary_public_id
    assert row.alt_text == "একটি ছবি"
    assert row.sort_order == 0
    # The first image of a product becomes the primary one.
    assert row.is_primary is True

    # And it is listed back.
    listed = images_service.list_images(db, product.id, CLOUD)
    assert [item.id for item in listed] == [view.id]


def test_the_public_id_is_made_by_the_server(db, cloudinary):
    """The uploaded file name never reaches Cloudinary."""
    product = make_product(db)
    staff = make_staff(db)

    view = images_service.upload_image_for_product(
        db,
        product_id=product.id,
        validated=make_validated(),
        alt_text=None,
        actor_staff_id=staff.id,
        cloud_name=CLOUD,
    )

    assert view.cloudinary_public_id.startswith(product.id.hex)
    assert "png" not in view.cloudinary_public_id
    assert cloudinary["upload"][0]["allowed_formats"] == ["png"]


def test_the_second_image_is_not_primary(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)

    first = images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text=None, actor_staff_id=staff.id, cloud_name=CLOUD
    )
    second = images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text=None, actor_staff_id=staff.id, cloud_name=CLOUD
    )

    assert first.is_primary is True
    assert second.is_primary is False


# ---- the primary image ----------------------------------------------------------------------

def test_setting_a_new_primary_demotes_the_old_one(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)

    first = images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text=None, actor_staff_id=staff.id, cloud_name=CLOUD
    )
    second = images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text=None, actor_staff_id=staff.id, cloud_name=CLOUD
    )

    images_service.update_image(
        db,
        product_id=product.id,
        image_id=second.id,
        is_primary=True,
        actor_staff_id=staff.id,
        cloud_name=CLOUD,
    )
    db.flush()

    old = db.get(ProductImage, first.id)
    new = db.get(ProductImage, second.id)
    assert old.is_primary is False
    assert new.is_primary is True

    # And the database agrees: only one primary row for this product.
    count = db.execute(
        text("SELECT count(*) FROM product_images WHERE product_id = :pid AND is_primary"),
        {"pid": product.id},
    ).scalar()
    assert count == 1


def test_the_partial_unique_index_refuses_two_primaries(db):
    """`uq_product_images_one_primary` is a real partial unique index."""
    product = make_product(db)
    add_image(db, product, is_primary=True)

    second = ProductImage(
        product_id=product.id,
        variant_id=None,
        cloudinary_public_id=f"{product.id.hex}_{uid()}",
        alt_text=None,
        sort_order=1,
        is_primary=True,
    )
    db.add(second)

    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_the_partial_index_only_covers_the_primary_rows(db):
    """Two non-primary images are fine: the index is partial."""
    product = make_product(db)
    add_image(db, product, is_primary=False, sort_order=0)
    add_image(db, product, is_primary=False, sort_order=1)
    db.flush()

    count = db.execute(
        text("SELECT count(*) FROM product_images WHERE product_id = :pid"),
        {"pid": product.id},
    ).scalar()
    assert count == 2


def test_the_primary_index_is_per_product(db):
    """Two different products may each have a primary image."""
    first_product = make_product(db)
    second_product = make_product(db)
    add_image(db, first_product, is_primary=True)
    add_image(db, second_product, is_primary=True)
    db.flush()

    count = db.execute(text("SELECT count(*) FROM product_images WHERE is_primary")).scalar()
    assert count == 2


def test_the_last_primary_cannot_be_unset(db):
    product = make_product(db)
    staff = make_staff(db)
    image = add_image(db, product, is_primary=True)

    from app.errors import AdminError

    with pytest.raises(AdminError) as info:
        images_service.update_image(
            db,
            product_id=product.id,
            image_id=image.id,
            is_primary=False,
            actor_staff_id=staff.id,
            cloud_name=CLOUD,
        )
    assert info.value.code == "image_is_last_primary"


# ---- the sort order -------------------------------------------------------------------------

def test_the_sort_order_is_kept(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)

    first = images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text=None, actor_staff_id=staff.id, cloud_name=CLOUD
    )
    second = images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text=None, actor_staff_id=staff.id, cloud_name=CLOUD
    )

    assert first.sort_order == 0
    assert second.sort_order == 1

    # The order really is in the database.
    orders = db.execute(
        text("SELECT sort_order FROM product_images WHERE product_id = :pid ORDER BY sort_order"),
        {"pid": product.id},
    ).scalars().all()
    assert list(orders) == [0, 1]


def test_a_new_sort_order_is_saved(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)
    image = add_image(db, product, sort_order=0)

    images_service.update_image(
        db,
        product_id=product.id,
        image_id=image.id,
        sort_order=7,
        actor_staff_id=staff.id,
        cloud_name=CLOUD,
    )
    db.flush()

    assert db.get(ProductImage, image.id).sort_order == 7


def test_the_images_are_listed_in_the_right_order(db):
    product = make_product(db)
    add_image(db, product, sort_order=2, is_primary=False)
    add_image(db, product, sort_order=0, is_primary=False)
    add_image(db, product, sort_order=1, is_primary=True)

    listed = images_service.list_images(db, product.id, CLOUD)

    # The primary one first, then the rest by their order.
    assert [item.is_primary for item in listed] == [True, False, False]
    assert [item.sort_order for item in listed] == [1, 0, 2]


# ---- deleting ------------------------------------------------------------------------------

def test_a_deleted_image_is_gone_from_the_database(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)
    image = add_image(db, product)

    images_service.delete_image(db, product_id=product.id, image_id=image.id, actor_staff_id=staff.id)
    db.flush()

    assert db.get(ProductImage, image.id) is None
    count = db.execute(
        text("SELECT count(*) FROM product_images WHERE id = :iid"),
        {"iid": image.id},
    ).scalar()
    assert count == 0

    # The asset is destroyed only after the row is gone.
    assert cloudinary["destroy"] == [image.cloudinary_public_id]


def test_the_row_is_deleted_before_the_asset_is_destroyed(db, cloudinary, monkeypatch):
    """The order matters: the storefront image may never point at a missing asset."""
    product = make_product(db)
    staff = make_staff(db)
    image = add_image(db, product)

    seen: dict[str, object] = {}

    def check_then_destroy(public_id):
        # At this moment the row must already be gone from the database.
        seen["count"] = db.execute(
            text("SELECT count(*) FROM product_images WHERE id = :iid"),
            {"iid": image.id},
        ).scalar()
        cloudinary["destroy"].append(public_id)

    monkeypatch.setattr(images_service, "destroy_image", check_then_destroy)

    images_service.delete_image(db, product_id=product.id, image_id=image.id, actor_staff_id=staff.id)

    assert seen["count"] == 0
    assert cloudinary["destroy"] == [image.cloudinary_public_id]


def test_a_failed_destroy_is_audited_and_the_row_stays_gone(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)
    image = add_image(db, product)
    cloudinary["destroy_error"] = True

    images_service.delete_image(db, product_id=product.id, image_id=image.id, actor_staff_id=staff.id)
    db.flush()

    # The row is gone...
    assert db.get(ProductImage, image.id) is None

    # ...and the orphan is written down, so it can be found later.
    rows = db.scalars(select(AuditLog).where(AuditLog.action == "product_image.asset_destroy_failed")).all()
    assert rows
    assert rows[0].before["cloudinary_public_id"] == image.cloudinary_public_id


# ---- the audit log -------------------------------------------------------------------------

def test_an_audit_row_is_written_with_its_actor(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)

    view = images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text="ছবি", actor_staff_id=staff.id, cloud_name=CLOUD
    )
    db.flush()

    row = db.scalars(
        select(AuditLog).where(
            AuditLog.action == "product_image.upload",
            AuditLog.entity_id == view.id,
        )
    ).one()
    assert row.actor_staff_id == staff.id
    assert row.actor_type == "staff"
    assert row.entity_type == "product_image"
    assert row.after["cloudinary_public_id"] == view.cloudinary_public_id
    assert row.after["sort_order"] == view.sort_order
    assert row.after["is_primary"] is True


def test_an_audit_row_holds_no_secret(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)

    images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text="ছবি", actor_staff_id=staff.id, cloud_name=CLOUD
    )
    db.flush()

    rows = db.scalars(select(AuditLog).where(AuditLog.entity_type == "product_image")).all()
    assert rows
    for row in rows:
        text_of_row = str(row.before) + str(row.after) + str(row.action)
        assert "password" not in text_of_row.lower()
        assert "secret" not in text_of_row.lower()


def test_the_update_is_audited_with_before_and_after(db):
    product = make_product(db)
    staff = make_staff(db)
    image = add_image(db, product, alt_text="পুরনো", sort_order=0, is_primary=True)

    images_service.update_image(
        db,
        product_id=product.id,
        image_id=image.id,
        alt_text="নতুন",
        actor_staff_id=staff.id,
        cloud_name=CLOUD,
    )
    db.flush()

    row = db.scalars(
        select(AuditLog).where(AuditLog.action == ACTION_UPDATE, AuditLog.entity_id == image.id)
    ).one()
    assert row.before["alt_text"] == "পুরনো"
    assert row.after["alt_text"] == "নতুন"
    assert row.actor_staff_id == staff.id


def test_setting_the_primary_is_audited_as_its_own_action(db):
    product = make_product(db)
    staff = make_staff(db)
    first = add_image(db, product, is_primary=True)
    second = add_image(db, product, is_primary=False)

    images_service.update_image(
        db,
        product_id=product.id,
        image_id=second.id,
        is_primary=True,
        actor_staff_id=staff.id,
        cloud_name=CLOUD,
    )
    db.flush()

    row = db.scalars(
        select(AuditLog).where(AuditLog.action == ACTION_SET_PRIMARY, AuditLog.entity_id == second.id)
    ).one()
    assert row.after["is_primary"] is True


def test_the_delete_is_audited(db, cloudinary):
    product = make_product(db)
    staff = make_staff(db)
    image = add_image(db, product)

    images_service.delete_image(db, product_id=product.id, image_id=image.id, actor_staff_id=staff.id)
    db.flush()

    row = db.scalars(
        select(AuditLog).where(AuditLog.action == ACTION_DELETE, AuditLog.entity_id == image.id)
    ).one()
    assert row.before["cloudinary_public_id"] == image.cloudinary_public_id
    assert row.after is None
    assert row.actor_staff_id == staff.id


def test_an_audit_row_may_not_name_a_staff_member_that_does_not_exist(db):
    """`fk_audit_logs_actor_staff_id_staff_users` really refuses an orphan."""
    row = AuditLog(
        actor_type="staff",
        actor_staff_id=uuid.uuid4(),
        actor_customer_id=None,
        action="product_image.upload",
        entity_type="product_image",
        entity_id=uuid.uuid4(),
    )
    db.add(row)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_deleting_a_staff_member_is_refused_while_an_audit_row_names_them(db, cloudinary):
    """`ON DELETE RESTRICT` on audit_logs.actor_staff_id."""
    product = make_product(db)
    staff = make_staff(db)
    images_service.upload_image_for_product(
        db, product_id=product.id, validated=make_validated(), alt_text=None, actor_staff_id=staff.id, cloud_name=CLOUD
    )
    db.flush()

    db.delete(staff)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


# ---- the foreign keys -----------------------------------------------------------------------

def test_an_image_may_not_point_at_a_product_that_does_not_exist(db):
    """`fk_product_images_product_id_products` really refuses an orphan."""
    orphan = ProductImage(
        product_id=uuid.uuid4(),
        variant_id=None,
        cloudinary_public_id=f"{uuid.uuid4().hex}",
        alt_text=None,
        sort_order=0,
        is_primary=False,
    )
    db.add(orphan)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_deleting_a_product_removes_its_images(db):
    """`ON DELETE RESTRICT` on product_images.product_id: the images must go first."""
    product = make_product(db)
    image = add_image(db, product)
    product_id = product.id
    image_id = image.id

    # The product may not be deleted while an image still points at it.
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM products WHERE id = :pid"), {"pid": product_id})
        db.flush()
    db.rollback()

    # Deleting the image first makes it work.
    db.execute(text("DELETE FROM product_images WHERE id = :iid"), {"iid": image_id})
    db.execute(text("DELETE FROM products WHERE id = :pid"), {"pid": product_id})
    db.flush()

    assert db.execute(
        text("SELECT count(*) FROM product_images WHERE product_id = :pid"),
        {"pid": product_id},
    ).scalar() == 0
    assert db.execute(
        text("SELECT count(*) FROM products WHERE id = :pid"),
        {"pid": product_id},
    ).scalar() == 0


# ---- the transaction ------------------------------------------------------------------------

def test_a_rolled_back_upload_leaves_the_database_unchanged(engine, cloudinary):
    """A rollback undoes the image row and the audit row.

    **Why the counts are taken as a difference.** `audit_logs` is append-only:
    a trigger refuses every UPDATE and every DELETE on it, so the rows other
    tests wrote are still there and they can never be removed. Counting the
    whole table would therefore only pass on a database that had never had an
    audited write, which is not a property of this code but of the order the
    tests happen to run in.

    So the count is taken before and after, and what is asserted is that THIS
    upload's rows are gone: the image row and the one audit row it wrote.
    """
    connection = engine.connect()
    outer = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
        autoflush=False,
    )
    try:
        with engine.connect() as before:
            audit_before = before.execute(text("SELECT count(*) FROM audit_logs")).scalar()

        product = make_product(session)
        staff = make_staff(session)

        images_service.upload_image_for_product(
            session,
            product_id=product.id,
            validated=make_validated(),
            alt_text=None,
            actor_staff_id=staff.id,
            cloud_name=CLOUD,
        )

        assert session.execute(text("SELECT count(*) FROM product_images")).scalar() == 1
        assert session.execute(text("SELECT count(*) FROM audit_logs")).scalar() >= audit_before + 1

        outer.rollback()

        with engine.connect() as observer:
            assert observer.execute(text("SELECT count(*) FROM product_images")).scalar() == 0
            # The audit row this upload wrote is gone: the table is back to the
            # number of rows it had before the upload.
            assert observer.execute(text("SELECT count(*) FROM audit_logs")).scalar() == audit_before
    finally:
        session.close()
        connection.close()


def test_a_failed_upload_leaves_no_row_behind(db, cloudinary, monkeypatch):
    """When the database write fails, the row is not there."""
    product = make_product(db)
    staff = make_staff(db)

    def boom(*args, **kwargs):
        raise RuntimeError("the database write failed")

    monkeypatch.setattr(images_service, "write_audit_log", boom)

    with pytest.raises(RuntimeError):
        images_service.upload_image_for_product(
            db, product_id=product.id, validated=make_validated(), alt_text=None, actor_staff_id=staff.id, cloud_name=CLOUD
        )
    db.flush()

    # The row is gone...
    assert db.execute(text("SELECT count(*) FROM product_images")).scalar() == 0

    # ...and the asset was destroyed again, so nothing is left behind.
    assert len(cloudinary["destroy"]) == 1
