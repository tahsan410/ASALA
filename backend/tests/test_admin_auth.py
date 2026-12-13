"""Staff sign-in (M5 Gate 0).

No database: the session is a fake that records what was written, so these
tests check the rules without needing PostgreSQL.
"""
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.admin import service
from app.admin.crypto import encrypt_secret
from app.admin.passwords import hash_password, verify_password
from app.admin.totp import generate_secret, verify_code
from app.deps import get_write_session
from app.main import app

SECRET = "correct horse battery staple"

# A throwaway key for the tests only. The real one lives in the server
# environment and is never committed.
TEST_TOTP_KEY = Fernet.generate_key().decode()


@pytest.fixture(autouse=True)
def _totp_key(monkeypatch):
    """Give the settings a TOTP key, and forget the cached settings afterwards."""
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("ASALA_ADMIN_TOTP_SECRET_KEY", TEST_TOTP_KEY)
    yield
    get_settings.cache_clear()


class FakeQuery:
    def __init__(self, value=None, rows=None):
        self.value = value
        self.rows = rows or []

    def scalar_one_or_none(self):
        return self.value

    def all(self):
        return self.rows


class FakeSession:
    """A stand-in for a SQLAlchemy session that records what was added."""

    def __init__(self, staff=None, credential=None, roles=None):
        self.staff = staff
        self.credential = credential
        self.roles = roles or {"super_admin"}
        self.added = []
        self.committed = 0
        self.rolled_back = 0

    def scalar(self, *args, **kwargs):
        return self.staff

    def get(self, model, key):
        if model.__name__ == "StaffMfaCredential":
            return self.credential
        if model.__name__ == "StaffUser":
            return self.staff
        return None

    def execute(self, *args, **kwargs):
        # The role lookup returns one row per role code.
        return FakeQuery(rows=[(code,) for code in sorted(self.roles)])

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1

    def flush(self):
        pass


class FakeStaff:
    def __init__(self, email="owner@example.com", password_hash=None, status="active", failed=0, locked_until=None):
        self.id = uuid.uuid4()
        self.email = email
        self.full_name = "Owner"
        self.password_hash = password_hash
        self.status = status
        self.failed_login_count = failed
        self.locked_until = locked_until
        self.last_login_at = None


class FakeCredential:
    """Stands in for a `staff_mfa_credentials` row: the secret is stored encrypted."""

    def __init__(self, secret, enabled=True):
        self.staff_user_id = uuid.uuid4()
        self.secret = secret
        self.totp_secret_encrypted = encrypt_secret(secret)
        self.enabled_at = datetime.now(timezone.utc) if enabled else None


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[get_write_session] = lambda: FakeSession()
    yield TestClient(app)
    app.dependency_overrides.clear()


# ---- password hashing -------------------------------------------------------------------

def test_a_password_is_hashed_and_never_stored_in_plain_text():
    hashed = hash_password("a very long password")
    assert "a very long password" not in hashed
    assert hashed.startswith("$argon2")
    assert verify_password(hashed, "a very long password")
    assert not verify_password(hashed, "a different password")


def test_a_short_password_is_refused():
    from app.admin.passwords import PasswordTooShort, check_password_policy

    with pytest.raises(PasswordTooShort):
        check_password_policy("short")


def test_verify_never_raises_on_a_damaged_hash():
    assert not verify_password("not-a-hash", "whatever")
    assert not verify_password(None, "whatever")


# ---- TOTP ------------------------------------------------------------------------------

def test_a_generated_secret_verifies_its_own_code():
    import pyotp

    secret = generate_secret()
    assert verify_code(secret, pyotp.TOTP(secret).now())
    assert not verify_code(secret, "000000")


def test_a_wrong_code_is_not_accepted():
    secret = generate_secret()
    assert not verify_code(secret, "999999")
    assert not verify_code(secret, "")


# ---- the login rules -------------------------------------------------------------------

def test_an_unknown_email_gives_the_same_message_as_a_wrong_password():
    unknown = FakeSession(staff=None)
    with pytest.raises(service.LoginError) as info:
        service.login(unknown, email="nobody@example.com", password="x", totp_code="123456")
    assert info.value.code == "invalid_credentials"
    assert info.value.message == service.INVALID_CREDENTIALS


def test_a_wrong_password_gives_the_same_message():
    session = FakeSession(staff=FakeStaff(password_hash=hash_password("the right password")))
    with pytest.raises(service.LoginError) as info:
        service.login(session, email="owner@example.com", password="the wrong password", totp_code="123456")
    assert info.value.code == "invalid_credentials"
    assert info.value.message == service.INVALID_CREDENTIALS


def test_a_disabled_account_cannot_sign_in():
    session = FakeSession(staff=FakeStaff(password_hash=hash_password("the right password"), status="disabled"))
    with pytest.raises(service.LoginError) as info:
        service.login(session, email="owner@example.com", password="the right password", totp_code="123456")
    assert info.value.code == "invalid_credentials"


def test_a_locked_account_cannot_sign_in():
    locked = FakeStaff(password_hash=hash_password("the right password"))
    locked.locked_until = datetime.now(timezone.utc) + timedelta(minutes=10)
    session = FakeSession(staff=locked)
    with pytest.raises(service.AccountLocked):
        service.login(session, email="owner@example.com", password="the right password", totp_code="123456")


def test_a_failure_counts_towards_the_lockout():
    staff = FakeStaff(password_hash=hash_password("the right password"), failed=4)
    session = FakeSession(staff=staff)
    with pytest.raises(service.LoginError):
        service.login(session, email="owner@example.com", password="wrong", totp_code="1")
    assert staff.failed_login_count == 5
    assert staff.locked_until is not None


def test_mfa_that_was_never_completed_cannot_sign_in():
    # enabled_at is NULL: the enrollment was never finished.
    secret = generate_secret()
    staff = FakeStaff(password_hash=hash_password("the right password"))
    credential = FakeCredential(secret, enabled=False)
    credential.staff_user_id = staff.id
    session = FakeSession(staff=staff, credential=credential)
    with pytest.raises(service.LoginError) as info:
        service.login(session, email="owner@example.com", password="the right password", totp_code="123456")
    assert info.value.code == "mfa_not_enrolled"
    assert info.value.status_code == 403


def test_a_staff_member_without_any_credential_cannot_sign_in():
    staff = FakeStaff(password_hash=hash_password("the right password"))
    session = FakeSession(staff=staff, credential=None)
    with pytest.raises(service.LoginError) as info:
        service.login(session, email="owner@example.com", password="the right password", totp_code="123456")
    assert info.value.code == "mfa_not_enrolled"


def test_a_wrong_totp_code_is_refused():
    import pyotp

    secret = generate_secret()
    staff = FakeStaff(password_hash=hash_password("the right password"))
    credential = FakeCredential(secret)
    credential.staff_user_id = staff.id
    session = FakeSession(staff=staff, credential=credential)
    with pytest.raises(service.LoginError) as info:
        service.login(session, email="owner@example.com", password="the right password", totp_code="000000")
    assert info.value.code == "invalid_credentials"
    assert staff.failed_login_count == 1


def test_a_correct_login_returns_a_token_and_stores_only_its_hash():
    import pyotp

    secret = generate_secret()
    staff = FakeStaff(password_hash=hash_password("the right password"))
    credential = FakeCredential(secret)
    credential.staff_user_id = staff.id
    session = FakeSession(staff=staff, credential=credential)

    returned, token, roles, permissions = service.login(
        session,
        email="owner@example.com",
        password="the right password",
        totp_code=pyotp.TOTP(secret).now(),
    )

    assert returned is staff
    assert token and len(token) > 20
    assert roles == {"super_admin"}
    # The effective permissions come back with the login. This fake session
    # holds no grants, so the set is empty.
    assert permissions == set()
    assert staff.failed_login_count == 0
    assert staff.last_login_at is not None

    stored = [row for row in session.added if type(row).__name__ == "AuthSession"]
    assert len(stored) == 1
    # Only the hash is stored, never the token itself.
    assert stored[0].refresh_token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert token not in stored[0].refresh_token_hash
    assert stored[0].staff_user_id == staff.id
    assert stored[0].customer_id is None


def test_the_login_attempt_is_recorded_with_a_hash_of_the_email():
    import pyotp

    secret = generate_secret()
    staff = FakeStaff(password_hash=hash_password("the right password"))
    credential = FakeCredential(secret)
    credential.staff_user_id = staff.id
    session = FakeSession(staff=staff, credential=credential)
    service.login(
        session,
        email="owner@example.com",
        password="the right password",
        totp_code=pyotp.TOTP(secret).now(),
        ip="127.0.0.1",
    )
    attempts = [row for row in session.added if type(row).__name__ == "LoginAttempt"]
    assert len(attempts) == 1
    assert attempts[0].succeeded is True
    assert attempts[0].subject_kind == "staff"
    assert "owner@example.com" not in attempts[0].identifier_hash
    assert attempts[0].ip == "127.0.0.1"


def test_a_hostname_is_not_stored_in_the_inet_column():
    # The TestClient reports "testclient", which is not an IP address.
    import pyotp

    secret = generate_secret()
    staff = FakeStaff(password_hash=hash_password("the right password"))
    credential = FakeCredential(secret)
    credential.staff_user_id = staff.id
    session = FakeSession(staff=staff, credential=credential)
    service.login(
        session,
        email="owner@example.com",
        password="the right password",
        totp_code=pyotp.TOTP(secret).now(),
        ip="testclient",
    )
    attempts = [row for row in session.added if type(row).__name__ == "LoginAttempt"]
    assert attempts[0].ip is None


# ---- the routes -------------------------------------------------------------------------

def test_the_me_route_needs_a_token(client):
    response = client.get("/api/admin/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


def test_the_me_route_refuses_a_bogus_token(client):
    response = client.get("/api/admin/auth/me", headers={"Authorization": "Bearer not-a-token"})
    assert response.status_code == 401


def test_a_malformed_authorization_header_is_refused(client):
    for header in ("", "Bearer", "Basic abc", "token abc"):
        response = client.get("/api/admin/auth/me", headers={"Authorization": header})
        assert response.status_code == 401


def test_the_login_route_never_caches(client):
    response = client.post(
        "/api/admin/auth/login",
        json={"email": "nobody@example.com", "password": "wrong", "totp_code": "123456"},
    )
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_the_login_route_refuses_an_incomplete_body(client):
    response = client.post("/api/admin/auth/login", json={"email": "a@b.com"})
    assert response.status_code == 422


def test_no_public_route_creates_a_staff_account(client):
    """The staff routes exist, but they are Owner-only and never open."""
    for method in ("post", "put", "patch"):
        response = getattr(client, method)("/api/admin/staff", json={})
        # 401 without a session: the route is there and it is closed.
        # A method the router does not define answers 405, which is also closed.
        assert response.status_code in (401, 405), (method, response.status_code)
        if response.status_code == 401:
            assert response.json()["code"] == "unauthenticated"
