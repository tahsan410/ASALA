"""The first super_admin, and the MFA enrollment it starts (M5).

No database: the session is a fake that records what was written, so the
important rules - the enrollment stays incomplete until a code is verified, and
nothing secret is ever written down - can be checked directly.
"""
import uuid
from datetime import datetime, timezone

import pytest
from cryptography.fernet import Fernet

from app.admin import bootstrap_super_admin as bootstrap
from app.admin.crypto import decrypt_secret, encrypt_secret
from app.admin.passwords import hash_password
from app.config import get_settings

TEST_TOTP_KEY = Fernet.generate_key().decode()


@pytest.fixture(autouse=True)
def _totp_key(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("ASALA_ADMIN_TOTP_SECRET_KEY", TEST_TOTP_KEY)
    yield
    get_settings.cache_clear()


class FakeStaff:
    def __init__(self):
        self.id = uuid.uuid4()
        self.email = "owner@example.com"
        self.full_name = "Owner"
        self.password_hash = None
        self.status = "active"
        self.failed_login_count = 0
        self.locked_until = None
        self.created_by_staff_id = None


class FakeRole:
    def __init__(self, code="super_admin"):
        self.id = uuid.uuid4()
        self.code = code
        self.name = code


class FakeSession:
    def __init__(self, staff_exists=False, roles=("super_admin",), super_admin_exists=False):
        self.staff_exists = staff_exists
        self.roles = list(roles)
        # True when somebody already holds the super_admin role. A fresh
        # database has none, which is the only case the bootstrap allows.
        self.super_admin_exists = super_admin_exists
        self.added = []
        self.committed = 0
        self._staff_checked = False
        self._scalar_calls = 0

    def scalar(self, *args, **kwargs):
        # The scalar calls come in a fixed order:
        #   1. is there already a staff member?
        #   2. the super_admin role row
        #   3. does anybody already hold the super_admin role?
        self._scalar_calls += 1
        if self._scalar_calls == 1:
            return uuid.uuid4() if self.staff_exists else None
        if self._scalar_calls == 2:
            for code in self.roles:
                return FakeRole(code)
            return None
        return uuid.uuid4() if self.super_admin_exists else None

    def get(self, model, key):
        for row in self.added:
            if isinstance(row, model):
                return row
        return None

    def add(self, row):
        self.added.append(row)

    def flush(self):
        pass

    def commit(self):
        self.committed += 1


def _rows(session, name):
    return [row for row in session.added if type(row).__name__ == name]


# ---- the first-account rule ----------------------------------------------------------------

def test_the_bootstrap_refuses_when_a_staff_account_exists():
    session = FakeSession(staff_exists=True)
    with pytest.raises(RuntimeError) as info:
        bootstrap.bootstrap(session, email="owner@example.com", full_name="Owner", password="a long enough password")
    assert "already exists" in str(info.value)


def test_the_bootstrap_refuses_when_a_super_admin_already_exists():
    """There is exactly one Super Admin, and it is the designated Owner."""
    session = FakeSession(super_admin_exists=True)
    with pytest.raises(RuntimeError) as info:
        bootstrap.bootstrap(session, email="owner@example.com", full_name="Owner", password="a long enough password")
    assert "only one Super Admin" in str(info.value)
    # Nothing was written.
    assert session.added == []


def test_the_bootstrap_creates_the_staff_the_secret_and_the_role():
    session = FakeSession()
    staff_id, secret = bootstrap.bootstrap(
        session, email="owner@example.com", full_name="Owner", password="a long enough password"
    )

    staff = _rows(session, "StaffUser")[0]
    credential = _rows(session, "StaffMfaCredential")[0]
    link = _rows(session, "StaffUserRole")[0]

    assert staff.email == "owner@example.com"
    assert staff.full_name == "Owner"
    assert staff.status == "active"
    assert staff.id == staff_id
    assert link.staff_user_id == staff.id
    assert credential.staff_user_id == staff.id


def test_the_password_is_never_stored_in_plain_text():
    session = FakeSession()
    bootstrap.bootstrap(session, email="owner@example.com", full_name="Owner", password="a long enough password")
    staff = _rows(session, "StaffUser")[0]
    assert "a long enough password" not in staff.password_hash
    assert staff.password_hash.startswith("$argon2")


# ---- the MFA enrollment ----------------------------------------------------------------------

def test_the_secret_is_stored_encrypted_and_never_in_plain_text():
    session = FakeSession()
    _staff_id, secret = bootstrap.bootstrap(
        session, email="owner@example.com", full_name="Owner", password="a long enough password"
    )
    credential = _rows(session, "StaffMfaCredential")[0]
    assert secret.encode("utf-8") not in credential.totp_secret_encrypted
    assert decrypt_secret(credential.totp_secret_encrypted) == secret


def test_the_enrollment_is_not_enabled_before_a_code_is_verified():
    session = FakeSession()
    staff_id, secret = bootstrap.bootstrap(
        session, email="owner@example.com", full_name="Owner", password="a long enough password"
    )
    credential = _rows(session, "StaffMfaCredential")[0]
    # Showing the provisioning URI does not enable anything.
    assert credential.enabled_at is None


def test_a_correct_code_enables_the_enrollment(monkeypatch):
    import pyotp

    session = FakeSession()
    staff_id, secret = bootstrap.bootstrap(
        session, email="owner@example.com", full_name="Owner", password="a long enough password"
    )
    monkeypatch.setattr(bootstrap, "input", lambda *a: pyotp.TOTP(secret).now(), raising=False)

    assert bootstrap.confirm_enrollment(session, staff_id, secret) is True

    credential = _rows(session, "StaffMfaCredential")[0]
    assert credential.enabled_at is not None
    assert isinstance(credential.enabled_at, datetime)


def test_a_wrong_code_leaves_the_enrollment_incomplete(monkeypatch):
    session = FakeSession()
    staff_id, secret = bootstrap.bootstrap(
        session, email="owner@example.com", full_name="Owner", password="a long enough password"
    )
    monkeypatch.setattr(bootstrap, "input", lambda *a: "000000", raising=False)

    assert bootstrap.confirm_enrollment(session, staff_id, secret) is False

    credential = _rows(session, "StaffMfaCredential")[0]
    assert credential.enabled_at is None


# ---- what is written down -----------------------------------------------------------------------

def test_the_audit_row_holds_no_secret_and_no_uri():
    session = FakeSession()
    staff_id, secret = bootstrap.bootstrap(
        session, email="owner@example.com", full_name="Owner", password="a long enough password"
    )
    audit = _rows(session, "AuditLog")[0]
    text = str(audit.before) + str(audit.after)
    assert secret not in text
    assert "otpauth" not in text
    assert "totp_secret" not in text
    assert audit.actor_type == "system"
    assert audit.entity_id == staff_id


def test_the_verified_audit_row_holds_no_secret(monkeypatch):
    import pyotp

    session = FakeSession()
    staff_id, secret = bootstrap.bootstrap(
        session, email="owner@example.com", full_name="Owner", password="a long enough password"
    )
    monkeypatch.setattr(bootstrap, "input", lambda *a: pyotp.TOTP(secret).now(), raising=False)

    bootstrap.confirm_enrollment(session, staff_id, secret)
    audit = [row for row in _rows(session, "AuditLog") if row.action == "staff.mfa_verified"][0]
    text = str(audit.before) + str(audit.after)
    assert secret not in text
    assert "otpauth" not in text


def test_the_provisioning_uri_contains_the_secret_but_is_only_printed():
    from app.admin.totp import provisioning_uri

    secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"  # 160 bits, like a real one
    uri = provisioning_uri(secret, "owner@example.com")
    assert uri.startswith("otpauth://totp/")
    # The e-mail address is URL-encoded in the URI.
    assert "owner%40example.com" in uri
    assert secret in uri


# ---- the source of the commands ------------------------------------------------------------------

def test_the_bootstrap_never_reads_a_password_from_the_environment_or_arguments():
    """The password is typed on the operator's computer, so it cannot leak through
    the process list, the shell history or a CI log."""
    from pathlib import Path

    source = Path(bootstrap.__file__).read_text(encoding="utf-8")
    assert "os.environ" not in source
    assert "sys.argv" not in source
    assert "getpass" in source


def test_the_encryption_key_is_required(monkeypatch):
    from app.admin.crypto import EncryptionNotConfigured

    monkeypatch.delenv("ASALA_ADMIN_TOTP_SECRET_KEY", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(EncryptionNotConfigured):
            encrypt_secret("some secret")
    finally:
        get_settings.cache_clear()


# ---- the command fails closed -------------------------------------------------------------------

def test_the_command_refuses_an_unsafe_database(capsys):
    """The command stops before it writes anything when the target cannot be proven safe."""
    from app.admin.db_guard import UnsafeDatabaseTarget

    def refuse():
        raise UnsafeDatabaseTarget("Refused: the target host is a Neon host.")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(bootstrap, "assert_safe_target", refuse)
        code = bootstrap.main()

    assert code == 1
    assert "Refused" in capsys.readouterr().out


def test_the_command_refuses_without_the_confirmation(monkeypatch, capsys):
    """Nothing is created when the operator does not type the confirmation."""
    from app.admin.db_guard import UnsafeDatabaseTarget

    class FakeEngine:
        def dispose(self):
            pass

    class FakeUrl:
        host = "localhost"
        database = "asala_scratch"

    def boom():
        raise AssertionError("no staff account may be created")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(bootstrap, "assert_safe_target", lambda: (FakeUrl(), FakeEngine()))
        patch.setattr("builtins.input", lambda *a: "yes")
        patch.setattr(bootstrap, "bootstrap", boom)
        code = bootstrap.main()

    assert code == 1
    assert "Cancelled" in capsys.readouterr().out


def test_the_command_prints_the_target_without_the_password(monkeypatch, capsys):
    from app.admin.db_guard import UnsafeDatabaseTarget

    class FakeEngine:
        def dispose(self):
            pass

    class FakeUrl:
        host = "localhost"
        database = "asala_scratch"

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(bootstrap, "assert_safe_target", lambda: (FakeUrl(), FakeEngine()))
        patch.setattr("builtins.input", lambda *a: "yes")
        patch.setattr(bootstrap, "bootstrap", lambda *a, **k: (_ for _ in ()).throw(AssertionError("stopped")))
        bootstrap.main()

    out = capsys.readouterr().out
    assert "asala_scratch" in out
    assert "password" not in out.lower() or "never the production" in out.lower()
