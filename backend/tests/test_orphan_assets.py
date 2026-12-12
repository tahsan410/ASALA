"""Finding and removing orphaned Cloudinary assets (M5 Gate 1).

No database and no Cloudinary: both are replaced by a recorder, so these tests
check the rules that matter - the discovery is read-only, the cleanup only
touches the assets it was told about, and the database is checked again right
before every delete.
"""
import uuid

import pytest

from app.admin import orphan_assets
from app.admin.images_service import ACTION_DESTROY_FAILED, ACTION_DESTROY_RECOVERED
from app.cloudinary_client import CloudinaryFailed


class FakeImage:
    def __init__(self, public_id):
        self.id = uuid.uuid4()
        self.cloudinary_public_id = public_id


class FakeAudit:
    """The `before` payload of one audit row.

    The discovery query selects `audit_logs.before`, so the database hands back
    the payload itself, not the whole row.
    """

    def __init__(self, action, before=None):
        self.action = action
        self.before = before
        self.after = None
        self.entity_id = None
        self.actor_type = "system"

    @property
    def payload(self):
        return self.before


class FakeSession:
    """The stand-in for the database session.

    `scalars()` is used for two different queries: the audit rows of the failed
    destroys, and the public IDs that the product images use. The fake tells
    them apart by the column the statement selects.
    """

    def __init__(self, referenced=None, audits=None):
        self.images = list(referenced or [])
        self.audits = list(audits or [])
        self.added = []
        self.committed = 0

    @staticmethod
    def _selected_column(statement) -> str:
        """The column the statement selects, as text."""
        try:
            columns = statement.selected_columns
        except AttributeError:
            return ""
        return " ".join(str(column) for column in columns)

    def scalars(self, *args, **kwargs):
        statement = args[0] if args else None
        selected = self._selected_column(statement)
        if "audit_logs" in selected:
            # The query selects the `before` payload of each audit row.
            return _Rows([row.before for row in self.audits])
        return _Rows([image.cloudinary_public_id for image in self.images])

    def scalar(self, *args, **kwargs):
        """The check "does a product image still use this asset?"."""
        statement = args[0] if args else None
        selected = self._selected_column(statement)
        if "product_images" not in selected:
            return None
        # The bound value of the WHERE clause.
        try:
            params = dict(statement.compile().params)
        except Exception:  # noqa: BLE001
            params = {}
        wanted = next((value for value in params.values() if isinstance(value, str)), None)
        for image in self.images:
            if image.cloudinary_public_id == wanted:
                return image.id
        return None

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.committed += 1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Rows:
    def __init__(self, values):
        self.values = list(values)

    def all(self):
        return self.values


class FakeUrl:
    """Just enough of a SQLAlchemy URL for describe_target."""

    host = "localhost"
    database = "asala_scratch"


class FakeEngine:
    """The engine the guard would have returned."""

    def dispose(self):
        pass


@pytest.fixture
def cloudinary(monkeypatch):
    """Replace the Cloudinary destroy with a recorder."""
    calls = {"destroy": [], "destroy_error": False}

    def fake_destroy(public_id):
        calls["destroy"].append(public_id)
        if calls["destroy_error"]:
            raise CloudinaryFailed("nope")

    monkeypatch.setattr(orphan_assets, "destroy_image", fake_destroy)
    return calls


@pytest.fixture
def folder(monkeypatch):
    """A known upload folder, so the tests do not depend on the settings."""
    monkeypatch.setattr(
        orphan_assets,
        "_is_in_upload_folder",
        lambda public_id: public_id.startswith("asala/products/"),
    )
    return "asala/products/"


# ---- the discovery is read-only ----------------------------------------------------------------

def test_the_discovery_never_calls_cloudinary(cloudinary, folder):
    session = FakeSession(audits=[FakeAudit(ACTION_DESTROY_FAILED, {"cloudinary_public_id": "asala/products/a1"})])
    orphans = orphan_assets.find_orphans(session)
    assert orphans == ["asala/products/a1"]
    assert cloudinary["destroy"] == []
    assert session.committed == 0


def test_an_asset_that_a_product_uses_is_not_an_orphan(cloudinary, folder):
    session = FakeSession(
        referenced=[FakeImage("asala/products/a1")],
        audits=[FakeAudit(ACTION_DESTROY_FAILED, {"cloudinary_public_id": "asala/products/a1"})],
    )
    assert orphan_assets.find_orphans(session) == []


def test_the_same_orphan_is_only_listed_once(cloudinary, folder):
    session = FakeSession(
        audits=[
            FakeAudit(ACTION_DESTROY_FAILED, {"cloudinary_public_id": "asala/products/a1"}),
            FakeAudit(ACTION_DESTROY_FAILED, {"cloudinary_public_id": "asala/products/a1"}),
        ]
    )
    assert orphan_assets.find_orphans(session) == ["asala/products/a1"]


# ---- the cleanup only touches what it was told ----------------------------------------------------

def test_only_the_named_assets_are_removed(cloudinary, folder):
    session = FakeSession(
        audits=[
            FakeAudit(ACTION_DESTROY_FAILED, {"cloudinary_public_id": "asala/products/a1"}),
            FakeAudit(ACTION_DESTROY_FAILED, {"cloudinary_public_id": "asala/products/a2"}),
        ]
    )
    deleted, skipped, failed = orphan_assets.cleanup(session, ["asala/products/a1"])
    assert deleted == ["asala/products/a1"]
    assert skipped == []
    assert failed == []
    assert cloudinary["destroy"] == ["asala/products/a1"]


def test_an_asset_outside_the_upload_folder_is_skipped(cloudinary, folder):
    session = FakeSession()
    deleted, skipped, failed = orphan_assets.cleanup(session, ["someone-elses-folder/a1"])
    assert deleted == []
    assert len(skipped) == 1
    assert "outside the upload folder" in skipped[0]
    assert cloudinary["destroy"] == []


def test_a_public_id_that_is_not_usable_is_skipped(cloudinary, folder):
    session = FakeSession()
    deleted, skipped, failed = orphan_assets.cleanup(session, ["../../etc/passwd"])
    assert deleted == []
    assert len(skipped) == 1
    assert cloudinary["destroy"] == []


def test_an_asset_that_a_product_uses_is_never_removed(cloudinary, folder):
    session = FakeSession(referenced=[FakeImage("asala/products/a1")])
    deleted, skipped, failed = orphan_assets.cleanup(session, ["asala/products/a1"])
    assert deleted == []
    assert len(skipped) == 1
    assert "still uses it" in skipped[0]
    assert cloudinary["destroy"] == []


def test_the_database_is_checked_right_before_the_delete(cloudinary, folder, monkeypatch):
    """The check is made again at the last moment, not only at the start."""
    session = FakeSession(referenced=[FakeImage("asala/products/a1")])
    checked = []

    def fake_is_referenced(session, public_id):
        checked.append(public_id)
        return False

    monkeypatch.setattr(orphan_assets, "is_referenced", fake_is_referenced)
    deleted, skipped, failed = orphan_assets.cleanup(session, ["asala/products/a1"])
    assert checked == ["asala/products/a1"]
    assert deleted == ["asala/products/a1"]
    assert cloudinary["destroy"] == ["asala/products/a1"]


# ---- what the cleanup writes down ----------------------------------------------------------------

def test_a_successful_cleanup_is_written_down(cloudinary, folder):
    session = FakeSession()
    orphan_assets.cleanup(session, ["asala/products/a1"])
    audit = [row for row in session.added if type(row).__name__ == "AuditLog"]
    assert len(audit) == 1
    assert audit[0].action == ACTION_DESTROY_RECOVERED
    assert audit[0].before["cloudinary_public_id"] == "asala/products/a1"
    assert session.committed == 1


def test_a_failed_cleanup_is_written_down_and_stays_an_orphan(cloudinary, folder):
    cloudinary["destroy_error"] = True
    session = FakeSession()
    deleted, skipped, failed = orphan_assets.cleanup(session, ["asala/products/a1"])
    assert deleted == []
    assert failed == ["asala/products/a1"]
    audit = [row for row in session.added if type(row).__name__ == "AuditLog"]
    assert len(audit) == 1
    assert audit[0].action == ACTION_DESTROY_FAILED
    assert session.committed == 1


def test_the_audit_row_holds_no_secret(cloudinary, folder):
    session = FakeSession()
    orphan_assets.cleanup(session, ["asala/products/a1"])
    audit = [row for row in session.added if type(row).__name__ == "AuditLog"][0]
    text = str(audit.before) + str(audit.after)
    assert "api_secret" not in text
    assert "api_key" not in text
    assert "password" not in text


# ---- the command needs both confirmations ----------------------------------------------------------

def test_the_cleanup_command_refuses_without_confirm(monkeypatch, capsys, cloudinary):
    """Without --confirm nothing is changed, not even a Cloudinary call."""
    calls = {"destroy": []}

    def fake_destroy(public_id):
        calls["destroy"].append(public_id)

    monkeypatch.setattr(orphan_assets, "destroy_image", fake_destroy)
    monkeypatch.setattr(
        orphan_assets,
        "assert_safe_target",
        lambda: (FakeUrl(), FakeEngine()),
    )
    monkeypatch.setattr(orphan_assets, "Session", lambda engine: FakeSession())
    code = orphan_assets.main_cleanup(["asala/products/a1"])
    assert code == 1
    assert "--confirm" in capsys.readouterr().out
    assert calls["destroy"] == []


def test_the_cleanup_command_refuses_without_public_ids(monkeypatch, capsys):
    code = orphan_assets.main_cleanup(["--confirm"])
    assert code == 1
    assert "Usage" in capsys.readouterr().out


def test_the_cleanup_command_refuses_the_wrong_confirmation_text(monkeypatch, capsys, cloudinary):
    monkeypatch.setattr(
        orphan_assets,
        "assert_safe_target",
        lambda: (FakeUrl(), FakeEngine()),
    )
    monkeypatch.setattr("builtins.input", lambda *a: "delete orphans")
    code = orphan_assets.main_cleanup(["--confirm", "asala/products/a1"])
    assert code == 1
    assert "Cancelled" in capsys.readouterr().out


def test_the_cleanup_command_prints_the_target_without_the_password(monkeypatch, capsys, cloudinary):
    monkeypatch.setattr(
        orphan_assets,
        "assert_safe_target",
        lambda: (FakeUrl(), FakeEngine()),
    )
    monkeypatch.setattr("builtins.input", lambda *a: orphan_assets.CONFIRMATION)
    monkeypatch.setattr(orphan_assets, "Session", lambda engine: FakeSession())
    orphan_assets.main_cleanup(["--confirm", "asala/products/a1"])
    out = capsys.readouterr().out
    assert "asala/products/a1" in out
    assert "password" not in out.lower()
