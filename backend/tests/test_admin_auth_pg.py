"""Staff sign-in against a REAL PostgreSQL (marker: pg).

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose schema was created with
`alembic upgrade head` (GitHub Actions does both). Remote hosts (for example Neon) are refused on purpose.

Every test runs inside a transaction that is rolled back at the end, so no row is left behind.

What this file checks that `test_admin_auth.py` cannot, because that file uses a fake session:

* the session row really is written, and only the SHA-256 hash of the token is stored;
* the token really is found again by that hash;
* an expired or revoked session really is refused;
* the roles really come from `staff_user_roles` and `roles`;
* the failed attempts really are counted in `login_attempts`, and the lockout really works;
* the lower-case e-mail index really refuses two accounts that differ only in case;
* the foreign keys really refuse an orphan row.

The TOTP secret is encrypted with a throwaway key that lives only in this process. The real key is
in the server environment and is never committed.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pyotp
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin import service
from app.admin.crypto import encrypt_secret
from app.admin.passwords import hash_password
from app.admin.service import AccountLocked, LoginError
from app.admin.tokens import token_hash
from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.identity import (
    AuthSession,
    LoginAttempt,
    Role,
    StaffMfaCredential,
    StaffUser,
    StaffUserRole,
)

pytestmark = pytest.mark.pg

# A throwaway key for the tests only. The real one lives in the server environment.
TEST_TOTP_KEY = Fernet.generate_key().decode()

PASSWORD = "a long enough password"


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


@pytest.fixture(autouse=True)
def _totp_key(monkeypatch):
    """Give the settings a TOTP key, and forget the cached settings afterwards."""
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("ASALA_ADMIN_TOTP_SECRET_KEY", TEST_TOTP_KEY)
    yield
    get_settings.cache_clear()


def uid() -> str:
    return uuid.uuid4().hex[:8]


def make_staff(db, *, email=None, password=PASSWORD, status="active", roles=("super_admin",), mfa=True, secret=None):
    """A staff member with a password, a role and (by default) a finished MFA enrollment."""
    email = email or f"owner-{uid()}@example.com"
    staff = StaffUser(
        email=email,
        full_name="Owner",
        password_hash=hash_password(password),
        status=status,
        failed_login_count=0,
    )
    db.add(staff)
    db.flush()

    for code in roles:
        role = db.scalar(select(Role).where(Role.code == code))
        assert role is not None, f"the role {code} must be seeded by migration 0003"
        db.add(StaffUserRole(staff_user_id=staff.id, role_id=role.id))
    db.flush()

    if mfa:
        plain = secret or pyotp.random_base32()
        db.add(
            StaffMfaCredential(
                staff_user_id=staff.id,
                totp_secret_encrypted=encrypt_secret(plain),
                enabled_at=datetime.now(timezone.utc),
            )
        )
        db.flush()
        staff._test_secret = plain  # type: ignore[attr-defined]
    else:
        staff._test_secret = None  # type: ignore[attr-defined]

    db.flush()
    return staff


def current_code(staff) -> str:
    """The code the authenticator app shows for this staff member right now."""
    return pyotp.TOTP(staff._test_secret).now()


# ---- the session row and the token hash ------------------------------------------------------

def test_a_login_writes_a_session_and_stores_only_the_token_hash(db):
    staff = make_staff(db)

    _staff, raw_token, roles, _permissions = service.login(
        db,
        email=staff.email,
        password=PASSWORD,
        totp_code=current_code(staff),
    )

    # The raw token is returned to the caller...
    assert raw_token
    assert roles == {"super_admin"}

    # ...but only its hash is in the database.
    row = db.scalars(select(AuthSession).where(AuthSession.staff_user_id == staff.id)).one()
    assert row.refresh_token_hash == token_hash(raw_token)
    assert raw_token not in row.refresh_token_hash
    assert row.refresh_token_hash != raw_token
    assert row.revoked_at is None
    assert row.customer_id is None
    assert row.staff_user_id == staff.id
    assert row.expires_at > datetime.now(timezone.utc)


def test_the_token_is_found_again_by_its_hash(db):
    staff = make_staff(db)
    _staff, raw_token, roles, _permissions = service.login(
        db, email=staff.email, password=PASSWORD, totp_code=current_code(staff)
    )

    found = service.staff_by_token(db, raw_token)

    assert found is not None
    found_staff, auth_session, found_roles, found_permissions = found
    assert found_staff.id == staff.id
    assert found_roles == roles == {"super_admin"}
    assert auth_session.staff_user_id == staff.id


def test_an_unknown_token_is_refused(db):
    make_staff(db)
    assert service.staff_by_token(db, "not-a-real-token") is None
    assert service.staff_by_token(db, "") is None


def test_an_expired_session_is_refused(db):
    staff = make_staff(db)
    _staff, raw_token, _roles, _permissions = service.login(
        db, email=staff.email, password=PASSWORD, totp_code=current_code(staff)
    )

    # Expire the session in the database.
    row = db.scalars(select(AuthSession).where(AuthSession.staff_user_id == staff.id)).one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.flush()

    assert service.staff_by_token(db, raw_token) is None


def test_a_revoked_session_is_refused(db):
    staff = make_staff(db)
    _staff, raw_token, _roles, _permissions = service.login(
        db, email=staff.email, password=PASSWORD, totp_code=current_code(staff)
    )

    row = db.scalars(select(AuthSession).where(AuthSession.staff_user_id == staff.id)).one()
    service.logout(db, row)
    db.flush()

    assert row.revoked_at is not None
    assert service.staff_by_token(db, raw_token) is None


def test_a_disabled_staff_member_cannot_use_an_open_session(db):
    staff = make_staff(db)
    _staff, raw_token, _roles, _permissions = service.login(
        db, email=staff.email, password=PASSWORD, totp_code=current_code(staff)
    )

    staff.status = "disabled"
    db.flush()

    assert service.staff_by_token(db, raw_token) is None


# ---- the roles ------------------------------------------------------------------------------

def test_the_roles_come_from_the_real_role_tables(db):
    staff = make_staff(db, roles=("admin",))

    _staff, _token, roles, _permissions = service.login(
        db, email=staff.email, password=PASSWORD, totp_code=current_code(staff)
    )

    assert roles == {"admin"}

    # The link really is a row in staff_user_roles, not a hard-coded set.
    db.flush()
    links = db.scalars(
        select(StaffUserRole).where(StaffUserRole.staff_user_id == staff.id)
    ).all()
    assert len(links) == 1
    role = db.get(Role, links[0].role_id)
    assert role.code == "admin"


def test_a_staff_member_may_hold_several_roles(db):
    staff = make_staff(db, roles=("super_admin", "admin"))

    _staff, _token, roles, _permissions = service.login(
        db, email=staff.email, password=PASSWORD, totp_code=current_code(staff)
    )

    assert roles == {"super_admin", "admin"}


def test_a_staff_member_without_a_role_has_no_roles(db):
    staff = make_staff(db, roles=())

    _staff, _token, roles, _permissions = service.login(
        db, email=staff.email, password=PASSWORD, totp_code=current_code(staff)
    )

    assert roles == set()


# ---- the login attempts and the lockout -----------------------------------------------------

def test_a_failed_login_is_written_to_login_attempts(db):
    staff = make_staff(db)

    with pytest.raises(LoginError):
        service.login(db, email=staff.email, password="the wrong password", totp_code="123456")

    db.flush()
    rows = db.scalars(select(LoginAttempt)).all()
    assert rows
    # The plain e-mail address is never stored.
    assert all(staff.email not in row.identifier_hash for row in rows)
    assert all(row.subject_kind == "staff" for row in rows)
    assert any(row.succeeded is False for row in rows)


def test_a_successful_login_is_also_written_to_login_attempts(db):
    staff = make_staff(db)

    service.login(db, email=staff.email, password=PASSWORD, totp_code=current_code(staff))

    db.flush()
    rows = db.scalars(select(LoginAttempt)).all()
    assert any(row.succeeded is True for row in rows)


def test_an_unknown_e_mail_is_written_to_login_attempts(db):
    with pytest.raises(LoginError):
        service.login(db, email=f"nobody-{uid()}@example.com", password=PASSWORD, totp_code="123456")

    db.flush()
    rows = db.scalars(select(LoginAttempt)).all()
    assert rows
    assert all(row.succeeded is False for row in rows)


def test_the_account_is_locked_after_too_many_failures(db):
    """The counter lives in the row, so it survives a real transaction."""
    from app.config import get_settings

    settings = get_settings()
    staff = make_staff(db)

    for _ in range(settings.admin_max_login_failures):
        with pytest.raises(LoginError):
            service.login(db, email=staff.email, password="the wrong password", totp_code="123456")

    db.flush()
    db.refresh(staff)
    assert staff.failed_login_count >= settings.admin_max_login_failures
    assert staff.locked_until is not None
    assert staff.locked_until > datetime.now(timezone.utc)

    # The right password is refused too, because the account is locked.
    with pytest.raises(AccountLocked) as info:
        service.login(db, email=staff.email, password=PASSWORD, totp_code=current_code(staff))
    assert info.value.status_code == 429


def test_a_successful_login_clears_the_failure_counter(db):
    staff = make_staff(db)

    with pytest.raises(LoginError):
        service.login(db, email=staff.email, password="the wrong password", totp_code="123456")
    db.flush()
    db.refresh(staff)
    assert staff.failed_login_count == 1

    service.login(db, email=staff.email, password=PASSWORD, totp_code=current_code(staff))
    db.flush()
    db.refresh(staff)
    assert staff.failed_login_count == 0
    assert staff.locked_until is None
    assert staff.last_login_at is not None


def test_an_account_without_a_finished_enrollment_cannot_log_in(db):
    """`enabled_at IS NULL` keeps the account unusable."""
    staff = make_staff(db, mfa=False)
    db.add(
        StaffMfaCredential(
            staff_user_id=staff.id,
            totp_secret_encrypted=encrypt_secret(pyotp.random_base32()),
            enabled_at=None,
        )
    )
    db.flush()

    with pytest.raises(LoginError) as info:
        service.login(db, email=staff.email, password=PASSWORD, totp_code="123456")
    assert info.value.code == "mfa_not_enrolled"
    assert info.value.status_code == 403


# ---- the constraints ------------------------------------------------------------------------

def test_two_accounts_may_not_differ_only_in_case(db):
    """`uq_staff_users_email_lower` is a real unique index."""
    email = f"Case-{uid()}@example.com"
    make_staff(db, email=email)

    # The same address, only in a different case.
    duplicate = StaffUser(
        email=email.upper(),
        full_name="Other",
        password_hash=hash_password(PASSWORD),
        status="active",
    )
    db.add(duplicate)

    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_a_session_must_have_exactly_one_subject(db):
    """`ck_auth_sessions_exactly_one_subject`: a session belongs to a customer or a staff member."""
    staff = make_staff(db)

    both = AuthSession(
        customer_id=None,
        staff_user_id=staff.id,
        refresh_token_hash=token_hash("token-with-a-staff"),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db.add(both)
    db.flush()

    neither = AuthSession(
        customer_id=None,
        staff_user_id=None,
        refresh_token_hash=token_hash("token-with-nobody"),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db.add(neither)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_the_staff_user_check_constraint_holds(db):
    """`ck_staff_users_status_valid`: only the two known statuses are allowed."""
    staff = make_staff(db)
    staff.status = "deleted"
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_a_failed_login_count_may_not_be_negative(db):
    staff = make_staff(db)
    staff.failed_login_count = -1
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


# ---- the foreign keys -----------------------------------------------------------------------

def test_a_session_may_not_point_at_a_staff_member_that_does_not_exist(db):
    """`fk_auth_sessions_staff_user_id_staff_users` really refuses an orphan."""
    orphan = AuthSession(
        customer_id=None,
        staff_user_id=uuid.uuid4(),
        refresh_token_hash=token_hash("orphan-token"),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db.add(orphan)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_a_credential_may_not_point_at_a_staff_member_that_does_not_exist(db):
    """`fk_staff_mfa_credentials_staff_user_id_staff_users` really refuses an orphan."""
    orphan = StaffMfaCredential(
        staff_user_id=uuid.uuid4(),
        totp_secret_encrypted=encrypt_secret(pyotp.random_base32()),
        enabled_at=datetime.now(timezone.utc),
    )
    db.add(orphan)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_deleting_a_staff_member_removes_their_roles(db):
    """`ON DELETE CASCADE` on staff_user_roles."""
    staff = make_staff(db, roles=("admin",), mfa=False)
    staff_id = staff.id
    db.flush()

    assert db.scalars(select(StaffUserRole).where(StaffUserRole.staff_user_id == staff_id)).all()

    db.delete(staff)
    db.flush()

    assert db.scalars(select(StaffUserRole).where(StaffUserRole.staff_user_id == staff_id)).all() == []


def test_deleting_a_staff_member_is_refused_while_a_credential_exists(db):
    """`ON DELETE RESTRICT` on staff_mfa_credentials."""
    staff = make_staff(db)
    staff_id = staff.id
    db.flush()

    db.delete(staff)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


# ---- the transaction ------------------------------------------------------------------------

def test_a_rolled_back_login_leaves_nothing_behind(engine):
    """A login that is rolled back leaves no session and no attempt behind.

    The service commits, so the rollback has to be the OUTER transaction - that
    is what a real failure after the commit would look like. The state is read
    from a second connection, so the answer comes from the database and not
    from the session that did the work.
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
        staff = make_staff(session)
        staff_id = staff.id
        email = staff.email

        service.login(session, email=email, password=PASSWORD, totp_code=current_code(staff))

        # Inside the transaction the rows are there.
        assert session.scalars(select(AuthSession).where(AuthSession.staff_user_id == staff_id)).all()
        assert session.scalars(select(LoginAttempt)).all()

        outer.rollback()

        # A second connection sees the real state of the database.
        with engine.connect() as observer:
            assert observer.execute(
                text("SELECT count(*) FROM auth_sessions WHERE staff_user_id = :sid"),
                {"sid": staff_id},
            ).scalar() == 0
            assert observer.execute(text("SELECT count(*) FROM login_attempts")).scalar() == 0
            assert observer.execute(
                text("SELECT count(*) FROM audit_logs WHERE action = 'staff.login'")
            ).scalar() == 0
    finally:
        session.close()
        connection.close()


def test_the_role_of_a_deleted_staff_member_is_still_readable(db):
    """The role codes of a staff member that no longer exists are simply empty."""
    staff = make_staff(db, roles=("admin",), mfa=False)
    staff_id = staff.id
    db.flush()

    db.execute(text("DELETE FROM staff_users WHERE id = :sid"), {"sid": staff_id})
    db.flush()

    assert service._roles_of(db, staff_id) == set()
