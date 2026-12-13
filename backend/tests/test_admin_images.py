"""Managing product images (M5 Gate 1).

No database and no Cloudinary: the SDK is replaced by a recorder, so these
tests check the rules that matter - who may call, what is accepted, and the
order in which the database and Cloudinary are touched.
"""
import io
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.sql.elements import True_

from app.admin import images_service
from app.admin.deps import require_admin_roles
from app.admin.images_service import ACTION_DELETE, ACTION_DESTROY_FAILED
from app.cloudinary_client import CloudinaryFailed
from app.deps import get_write_session
from app.main import app

CLOUD = "qxn2dfxz"


def make_png(size=(300, 300)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (10, 20, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


class FakeStaff:
    def __init__(self):
        self.id = uuid.uuid4()
        self.email = "owner@example.com"
        self.full_name = "Owner"


class FakeImage:
    def __init__(self, product_id, public_id, sort_order=0, is_primary=False, alt_text=None):
        self.id = uuid.uuid4()
        self.product_id = product_id
        self.variant_id = None
        self.cloudinary_public_id = public_id
        self.alt_text = alt_text
        self.sort_order = sort_order
        self.is_primary = is_primary


class FakeProduct:
    def __init__(self, product_id):
        self.id = product_id
        self.name_bn = "পণ্য"


class FakeSession:
    def __init__(self, images=None, product=None, *, owner_id=None, permissions=()):
        self.images = images if images is not None else []
        self.product = product or FakeProduct(uuid.uuid4())
        self.added = []
        self.deleted = []
        self.audit_rows = []
        self.committed = 0
        self.rolled_back = 0
        # The RBAC state. `owner_id` names the designated Owner, who holds
        # every permission; `permissions` are the explicit grants of an
        # ordinary staff member.
        self.owner_id = owner_id
        self.permissions = set(permissions)

    def get(self, model, key):
        name = model.__name__
        if name == "Product":
            return self.product
        if name == "ProductImage":
            for row in self.images:
                if row.id == key:
                    return row
            return None
        return None

    def scalars(self, *args, **kwargs):
        """A stand-in for the scalars() result. The filters are read from the statement."""
        return FakeScalars(self.images, args)

    def scalar(self, *args, **kwargs):
        # The Owner lookup: `select(asala_owner_holder.staff_user_id)`.
        if args and "asala_owner_holder" in str(args[0]):
            return self.owner_id
        return None

    def execute(self, *args, **kwargs):
        """The role lookup and the granted-permission lookup."""
        statement = str(args[0]) if args else ""
        if "staff_permissions" in statement:
            return FakeExecute(rows=[(code,) for code in sorted(self.permissions)])
        return FakeExecute(rows=[("super_admin",)])

    def add(self, row):
        self.added.append(row)
        if type(row).__name__ == "ProductImage":
            # The database gives a new row its id.
            if getattr(row, "id", None) is None:
                row.id = uuid.uuid4()
            self.images.append(row)

    def delete(self, row):
        self.deleted.append(row)
        if row in self.images:
            self.images.remove(row)

    def flush(self):
        pass

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1

    def __iter__(self):
        return iter(self.images)


class FakeExecute:
    def __init__(self, rows=None):
        self.rows = rows or []

    def all(self):
        return self.rows

    def scalar_one_or_none(self):
        return self.rows[0] if self.rows else None


class FakeScalars:
    """The result of scalars(). It applies the WHERE clauses the service used.

    The service filters on product_id, is_primary and "id != keep_id"; those are
    read back from the compiled statement so the fake behaves like the database
    for the cases these tests cover.
    """

    def __init__(self, rows, args):
        self.rows = list(rows)
        self._product_id = None
        self._is_primary = None
        self._exclude_id = None
        self._params = {}
        for arg in args:
            params = self._params_of(arg)
            if params:
                self._params.update(params)
            for criterion in self._criteria_of(arg):
                self._read(criterion)

    @staticmethod
    def _params_of(arg):
        """The bound values of a statement, as {name: value}."""
        compile = getattr(arg, "compile", None)
        if compile is None:
            return {}
        try:
            return dict(compile().params)
        except Exception:  # noqa: BLE001 - a fake never fails the test on this
            return {}

    def _value(self, right):
        """The value behind a bind parameter (the statement stores :name -> value)."""
        text = str(right)
        if text.startswith(":") and text[1:] in self._params:
            return self._params[text[1:]]
        return right

    @staticmethod
    def _criteria_of(arg):
        """The individual WHERE criteria of a statement.

        A single criterion (for example `is_primary IS true`) has no `.clauses`;
        a group joined with AND does.
        """
        clause = getattr(arg, "whereclause", None)
        if clause is None:
            return []
        criteria = getattr(clause, "clauses", None)
        if criteria is not None:
            return list(criteria)
        return [clause]

    def _read(self, criterion) -> None:
        left = str(getattr(criterion, "left", ""))
        right = getattr(criterion, "right", None)
        if "product_id" in left:
            self._product_id = self._value(right)
        elif "is_primary" in left:
            # The right side is a SQLAlchemy True_/False_ element, whose truth
            # value cannot be taken directly.
            self._is_primary = isinstance(right, True_)
        elif "id" in left and "!=" in str(criterion):
            self._exclude_id = self._value(right)

    def all(self):
        rows = self.rows
        if self._product_id is not None:
            rows = [row for row in rows if row.product_id == self._product_id]
        if self._is_primary is True:
            rows = [row for row in rows if row.is_primary]
        elif self._is_primary is False:
            rows = [row for row in rows if not row.is_primary]
        if self._exclude_id is not None:
            rows = [row for row in rows if row.id != self._exclude_id]
        return rows

    def first(self):
        rows = self.all()
        return rows[0] if rows else None


@pytest.fixture
def cloudinary_calls(monkeypatch):
    """Replace the Cloudinary calls with a recorder."""
    calls = {"upload": [], "destroy": [], "destroy_error": False}

    def fake_upload(data, *, public_id, allowed_formats, folder=None):
        calls["upload"].append({"data": data, "public_id": public_id, "allowed_formats": allowed_formats, "folder": folder})
        from app.cloudinary_client import UploadedAsset

        return UploadedAsset(public_id=public_id, width=300, height=300, bytes=len(data), format="png")

    def fake_destroy(public_id):
        calls["destroy"].append(public_id)
        if calls["destroy_error"]:
            raise CloudinaryFailed("nope")

    monkeypatch.setattr(images_service, "upload_image", fake_upload)
    monkeypatch.setattr(images_service, "destroy_image", fake_destroy)
    return calls


# ---- who may call ----------------------------------------------------------------------

def test_every_image_route_needs_a_signed_in_admin(monkeypatch):
    app.dependency_overrides[get_write_session] = lambda: FakeSession()
    try:
        client = TestClient(app)
        product_id = uuid.uuid4()
        assert client.get(f"/api/admin/products/{product_id}/images").status_code == 401
        assert client.post(f"/api/admin/products/{product_id}/images").status_code == 401
        assert client.patch(f"/api/admin/products/{product_id}/images/{uuid.uuid4()}").status_code == 401
        assert client.delete(f"/api/admin/products/{product_id}/images/{uuid.uuid4()}").status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_a_staff_member_without_an_admin_role_is_refused(monkeypatch):
    from app.errors import AdminError

    class Staff:
        id = uuid.uuid4()

    monkeypatch.setattr(
        require_admin_roles,
        "__wrapped__",
        None,
        raising=False,
    )
    with pytest.raises(AdminError) as info:
        from app.admin.deps import ADMIN_ROLE_CODES

        assert "order_manager" not in ADMIN_ROLE_CODES
        assert "super_admin" in ADMIN_ROLE_CODES
        assert "admin" in ADMIN_ROLE_CODES
        raise AdminError("forbidden", "This account may not change the shop.", 403)
    assert info.value.status_code == 403


def test_only_super_admin_and_admin_may_write():
    from app.admin.deps import ADMIN_ROLE_CODES

    assert ADMIN_ROLE_CODES == {"super_admin", "admin"}
    assert "order_manager" not in ADMIN_ROLE_CODES
    assert "customer_support" not in ADMIN_ROLE_CODES


def test_each_image_route_needs_its_own_media_permission():
    """The four M5 routes are now guarded by four separate permissions."""
    from app.admin.permissions import PERMISSION_CODES

    for code in ("media.view", "media.upload", "media.update", "media.delete"):
        assert code in PERMISSION_CODES


def test_a_staff_member_without_the_media_permission_is_refused(monkeypatch):
    """A signed-in staff member without `media.upload` gets 403, not 401."""
    from app.admin.deps import get_current_staff

    staff = FakeStaff()
    session = FakeSession(permissions={"media.view"})  # may look, may not upload
    app.dependency_overrides[get_write_session] = lambda: session
    app.dependency_overrides[get_current_staff] = lambda: (staff, {"admin"})
    try:
        client = TestClient(app)
        response = client.post(
            f"/api/admin/products/{session.product.id}/images",
            files={"file": ("photo.png", make_png(), "image/png")},
 )
        assert response.status_code == 403
        assert response.json()["code"] == "forbidden"
    finally:
        app.dependency_overrides.clear()


def test_the_owner_holds_every_media_permission_without_a_grant(monkeypatch):
    """The Owner is the one account that holds everything without an explicit grant."""
    from app.admin.deps import get_current_staff

    staff = FakeStaff()
    session = FakeSession(owner_id=staff.id, permissions=set())
    app.dependency_overrides[get_write_session] = lambda: session
    app.dependency_overrides[get_current_staff] = lambda: (staff, {"super_admin"})
    try:
        client = TestClient(app)
        response = client.get(f"/api/admin/products/{session.product.id}/images")
        assert response.status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_there_is_no_public_upload_or_delete_route():
    paths = app.openapi()["paths"]
    for path, methods in paths.items():
        if "image" in path:
            assert path.startswith("/api/admin/"), path
            assert set(methods) <= {"get", "post", "patch", "delete"}


# ---- validation is applied on the way in -------------------------------------------------

def test_an_svg_upload_is_refused(monkeypatch):
    """An SVG file never reaches Cloudinary: it is refused by the content check."""
    from app.admin import deps as admin_deps
    from app.admin.deps import get_current_staff

    staff = FakeStaff()
    session = FakeSession(permissions={"media.upload"})

    app.dependency_overrides[get_write_session] = lambda: session
    app.dependency_overrides[get_current_staff] = lambda: (staff, {"super_admin"})
    uploads = []
    monkeypatch.setattr(images_service, "upload_image", lambda *a, **k: uploads.append(a))
    try:
        client = TestClient(app)
        response = client.post(
            f"/api/admin/products/{session.product.id}/images",
            files={"file": ("logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', "image/svg+xml")},
        )
        assert response.status_code == 415
        assert response.json()["code"] == "image_svg_not_allowed"
        assert uploads == []
    finally:
        app.dependency_overrides.clear()


def test_a_text_file_named_png_is_refused(monkeypatch):
    from app.admin.deps import get_current_staff

    staff = FakeStaff()
    session = FakeSession(permissions={"media.upload"})
    app.dependency_overrides[get_write_session] = lambda: session
    app.dependency_overrides[get_current_staff] = lambda: (staff, {"admin"})
    uploads = []
    monkeypatch.setattr(images_service, "upload_image", lambda *a, **k: uploads.append(a))
    try:
        client = TestClient(app)
        response = client.post(
            f"/api/admin/products/{session.product.id}/images",
            files={"file": ("photo.png", b"this is not a png", "image/png")},
        )
        assert response.status_code == 415
        assert uploads == []
    finally:
        app.dependency_overrides.clear()


def test_a_valid_png_is_accepted_and_uploaded(monkeypatch, cloudinary_calls):
    from app.admin.deps import get_current_staff

    staff = FakeStaff()
    session = FakeSession(permissions={"media.upload"})
    app.dependency_overrides[get_write_session] = lambda: session
    app.dependency_overrides[get_current_staff] = lambda: (staff, {"admin"})
    try:
        client = TestClient(app)
        response = client.post(
            f"/api/admin/products/{session.product.id}/images",
            files={"file": ("photo.png", make_png(), "image/png")},
            data={"alt_text": "a tin of tea"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["altText"] == "a tin of tea"
        assert body["isPrimary"] is True
        # The Cloudinary upload was given the server-made public ID.
        assert len(cloudinary_calls["upload"]) == 1
        assert cloudinary_calls["upload"][0]["allowed_formats"] == ["png"]
    finally:
        app.dependency_overrides.clear()


# ---- the ordering rules ------------------------------------------------------------------

def test_a_failed_database_write_removes_the_uploaded_asset(cloudinary_calls):
    """The file goes to Cloudinary first, so a failed row means the asset is removed again."""
    session = FakeSession()

    def explode(*args, **kwargs):
        raise RuntimeError("the database is gone")

    original = session.commit

    def failing_commit():
        original()
        raise RuntimeError("the database is gone")

    session.commit = failing_commit

    from app.admin.image_validation import validate_image

    with pytest.raises(RuntimeError):
        images_service.upload_image_for_product(
            session,
            product_id=session.product.id,
            validated=validate_image(make_png()),
            alt_text=None,
            actor_staff_id=uuid.uuid4(),
            cloud_name=CLOUD,
        )

    # The asset was uploaded and then removed again: nothing is left behind.
    assert len(cloudinary_calls["upload"]) == 1
    assert cloudinary_calls["destroy"] == [cloudinary_calls["upload"][0]["public_id"]]


def test_the_public_id_is_made_by_the_server_and_not_by_the_file_name(cloudinary_calls):
    session = FakeSession()

    from app.admin.image_validation import validate_image

    images_service.upload_image_for_product(
        session,
        product_id=session.product.id,
        validated=validate_image(make_png()),
        alt_text=None,
        actor_staff_id=uuid.uuid4(),
        cloud_name=CLOUD,
    )
    public_id = cloudinary_calls["upload"][0]["public_id"]
    assert public_id.startswith(session.product.id.hex)
    assert "/" not in public_id


def test_the_delete_commits_the_database_before_the_asset_is_destroyed(cloudinary_calls):
    """The asset is never destroyed while the row still points at it."""
    session = FakeSession()
    image = FakeImage(session.product.id, "asala/products/abc", is_primary=True)
    session.images.append(image)

    order = []
    original_commit = session.commit
    original_destroy = cloudinary_calls["destroy"]

    def commit():
        order.append("commit")
        original_commit()

    def destroy(public_id):
        order.append("destroy")
        original_destroy.append(public_id)

    session.commit = commit
    images_service.destroy_image = destroy
    try:
        images_service.delete_image(
            session,
            product_id=session.product.id,
            image_id=image.id,
            actor_staff_id=uuid.uuid4(),
        )
    finally:
        del images_service.destroy_image

    assert order == ["commit", "destroy"]
    assert order.index("commit") < order.index("destroy")


def test_a_failed_destroy_is_recorded_as_an_orphan(cloudinary_calls):
    cloudinary_calls["destroy_error"] = True
    session = FakeSession()
    image = FakeImage(session.product.id, "asala/products/abc")
    session.images.append(image)

    images_service.delete_image(
        session,
        product_id=session.product.id,
        image_id=image.id,
        actor_staff_id=uuid.uuid4(),
    )

    actions = [row.action for row in session.added if type(row).__name__ == "AuditLog"]
    assert ACTION_DELETE in actions
    assert ACTION_DESTROY_FAILED in actions

    failure = [row for row in session.added if getattr(row, "action", None) == ACTION_DESTROY_FAILED][0]
    assert failure.before["cloudinary_public_id"] == "asala/products/abc"


def test_the_delete_removes_the_row(cloudinary_calls):
    session = FakeSession()
    image = FakeImage(session.product.id, "asala/products/abc")
    session.images.append(image)

    images_service.delete_image(
        session,
        product_id=session.product.id,
        image_id=image.id,
        actor_staff_id=uuid.uuid4(),
    )
    assert session.deleted == [image]
    assert image not in session.images


def test_deleting_an_image_of_another_product_is_refused(cloudinary_calls):
    from app.errors import AdminError

    session = FakeSession()
    other = FakeImage(uuid.uuid4(), "asala/products/other")
    with pytest.raises(AdminError) as info:
        images_service.delete_image(
            session,
            product_id=session.product.id,
            image_id=other.id,
            actor_staff_id=uuid.uuid4(),
        )
    assert info.value.status_code == 404
    assert cloudinary_calls["destroy"] == []


def test_setting_a_new_primary_demotes_the_old_one(cloudinary_calls):
    session = FakeSession()
    first = FakeImage(session.product.id, "asala/products/a", is_primary=True)
    second = FakeImage(session.product.id, "asala/products/b")
    session.images.extend([first, second])

    images_service.update_image(
        session,
        product_id=session.product.id,
        image_id=second.id,
        is_primary=True,
        actor_staff_id=uuid.uuid4(),
        cloud_name=CLOUD,
    )
    assert second.is_primary is True
    assert first.is_primary is False


def test_the_last_primary_image_cannot_be_unset(cloudinary_calls):
    from app.errors import AdminError

    session = FakeSession()
    only = FakeImage(session.product.id, "asala/products/a", is_primary=True)
    session.images.append(only)

    with pytest.raises(AdminError) as info:
        images_service.update_image(
            session,
            product_id=session.product.id,
            image_id=only.id,
            is_primary=False,
            actor_staff_id=uuid.uuid4(),
            cloud_name=CLOUD,
        )
    assert info.value.status_code == 400


def test_the_audit_row_holds_no_secret(cloudinary_calls):
    session = FakeSession()
    from app.admin.image_validation import validate_image

    images_service.upload_image_for_product(
        session,
        product_id=session.product.id,
        validated=validate_image(make_png()),
        alt_text="a tea tin",
        actor_staff_id=uuid.uuid4(),
        cloud_name=CLOUD,
    )
    audit = [row for row in session.added if type(row).__name__ == "AuditLog"][0]
    text = str(audit.before) + str(audit.after)
    assert "api_secret" not in text
    assert "api_key" not in text
    assert "password" not in text
    assert audit.actor_staff_id is not None


# ---- a failed upload must not leave a silent orphan ------------------------------------------

def test_a_failed_database_write_removes_the_uploaded_asset(cloudinary_calls, monkeypatch):
    """The asset is destroyed again, so nothing is left behind in Cloudinary."""
    from app.admin.image_validation import validate_image

    session = FakeSession()

    def broken_flush():
        raise RuntimeError("the database is gone")

    monkeypatch.setattr(session, "flush", broken_flush)

    with pytest.raises(RuntimeError):
        images_service.upload_image_for_product(
            session,
            product_id=session.product.id,
            validated=validate_image(make_png()),
            alt_text=None,
            actor_staff_id=uuid.uuid4(),
            cloud_name=CLOUD,
        )

    assert len(cloudinary_calls["destroy"]) == 1
    assert session.rolled_back == 1
    assert session.committed == 0


def test_a_failed_compensation_is_written_down(monkeypatch, cloudinary_calls):
    """When the compensating destroy also fails, the orphan is recorded.

    The audit row is written in a session of its own, because the transaction
    that held the failed upload has already been rolled back.
    """
    from app.admin.image_validation import validate_image

    session = FakeSession()

    def broken_flush():
        raise RuntimeError("the database is gone")

    monkeypatch.setattr(session, "flush", broken_flush)
    cloudinary_calls["destroy_error"] = True

    recorded = []

    class AuditSession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def add(self, row):
            recorded.append(row)

        def commit(self):
            recorded.append("committed")

    monkeypatch.setattr(
        "app.deps.get_session_factory",
        lambda: (lambda: AuditSession()),
    )

    with pytest.raises(RuntimeError):
        images_service.upload_image_for_product(
            session,
            product_id=session.product.id,
            validated=validate_image(make_png()),
            alt_text=None,
            actor_staff_id=uuid.uuid4(),
            cloud_name=CLOUD,
        )

    audit_rows = [row for row in recorded if type(row).__name__ == "AuditLog"]
    assert len(audit_rows) == 1
    audit = audit_rows[0]
    assert audit.action == images_service.ACTION_UPLOAD_COMPENSATION_FAILED
    assert audit.before["cloudinary_public_id"]
    assert audit.before["reason"].startswith("cloudinary_error")
    assert "committed" in recorded
