"""Real PostgreSQL provisioning and recovery-code concurrency tests.

Only a disposable local test database is accepted. Each test gets a unique
temporary schema that is removed afterward; production, m3-testing, and other
database names are refused before connecting.
"""
import hashlib
import ipaddress
import os
import threading
import time
import uuid

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import Session

from app.admin import provision_production_owner as provision
from app.admin import recovery_codes
from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.audit import AuditLog
from app.models.identity import (
    Customer,
    OwnerHolder,
    Role,
    StaffMfaCredential,
    StaffRecoveryCode,
    StaffUser,
    StaffUserRole,
)

pytestmark = pytest.mark.pg
ALLOWED_LOCAL_TEST_DATABASES = {"asala_ci", "asala_owner_provision_test"}
PRIVATE_SERVER_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def _is_safe_local_server_address(value):
    """Accept loopback or RFC-style private addresses, never special/public IPs."""
    try:
        address = ipaddress.ip_address(str(value))
    except (TypeError, ValueError):
        return False

    if address.is_loopback:
        return True

    # Explicit RFC1918/IPv6 ULA ranges exclude documentation, link-local,
    # shared, multicast, unspecified, reserved, and globally routable ranges.
    return any(address.version == network.version and address in network for network in PRIVATE_SERVER_NETWORKS)


@pytest.fixture
def local_engine():
    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set; real PostgreSQL tests were not run")
    url = normalize_database_url(raw)
    database_name = (url.database or "").strip().lower()
    if url.host not in LOCAL_HOSTS:
        pytest.fail("Refusing provisioning integration tests against a non-local host.")
    if database_name == "m3-testing" or database_name not in ALLOWED_LOCAL_TEST_DATABASES:
        pytest.fail("Use only a disposable local asala_ci or asala_owner_provision_test database.")

    admin_engine = create_engine(url, pool_size=2, max_overflow=0)
    engine = None
    schema = f"owner_provision_test_{uuid.uuid4().hex}"
    schema_created = False
    try:
        # Verify the connected server before creating even the temporary schema.
        with admin_engine.connect() as connection:
            identity = connection.execute(
                text("SELECT current_database(), inet_server_addr(), inet_client_addr()")
            ).one()
        live_database = (identity[0] or "").strip().lower()
        server_address = identity[1]
        client_address = identity[2]
        if live_database != database_name or server_address is None:
            pytest.fail("Refusing integration tests because the live database identity did not match.")
        if not _is_safe_local_server_address(server_address):
            pytest.fail("Refusing integration tests because the connected PostgreSQL server address is not loopback or private.")
        if client_address is None:
            pytest.fail("Refusing integration tests because PostgreSQL did not report a client address.")

        with admin_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            schema_created = True

        engine = create_engine(url, pool_size=6, max_overflow=0)

        @event.listens_for(engine, "connect")
        def _set_test_search_path(dbapi_connection, _record):
            # SET is session state. Execute it in DBAPI autocommit mode so the
            # SQLAlchemy pool's rollback-on-return cannot undo it.
            old_autocommit = dbapi_connection.autocommit
            cursor = None
            try:
                dbapi_connection.autocommit = True
                cursor = dbapi_connection.cursor()
                cursor.execute(f'SET search_path TO "{schema}", public')
            finally:
                try:
                    if cursor is not None:
                        cursor.close()
                finally:
                    dbapi_connection.autocommit = old_autocommit

        # Create only the tables this workflow touches, in dependency order.
        tables = (
            Customer.__table__,
            StaffUser.__table__,
            Role.__table__,
            StaffUserRole.__table__,
            OwnerHolder.__table__,
            StaffMfaCredential.__table__,
            StaffRecoveryCode.__table__,
            AuditLog.__table__,
        )
        with engine.begin() as connection:
            for table in tables:
                table.create(connection, checkfirst=False)
        with Session(engine) as session, session.begin():
            session.add(Role(code="super_admin", name="Super Admin", is_system=True))
        yield engine
    finally:
        try:
            if engine is not None:
                engine.dispose()
        finally:
            try:
                if schema_created:
                    with admin_engine.begin() as connection:
                        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            finally:
                admin_engine.dispose()


def _fast_test_provisioning(monkeypatch, *, accepted_code="valid"):
    monkeypatch.setattr(provision, "verify_code", lambda _secret, code: code == accepted_code)
    monkeypatch.setattr(provision, "encrypt_secret", lambda _secret: b"test-ciphertext")
    monkeypatch.setattr(
        provision,
        "hash_password",
        lambda password: "test-password$" + hashlib.sha256(password.encode()).hexdigest(),
    )
    monkeypatch.setattr(
        recovery_codes,
        "hash_password",
        lambda code: "test-recovery$" + hashlib.sha256(code.encode()).hexdigest(),
    )


def _attempt_owner(session: Session, email: str, code: str = "valid"):
    return provision.provision_owner(
        session,
        email=email,
        full_name="Integration Owner",
        password="long-enough-test-password",
        secret="test-base32-secret",
        totp_code=code,
    )


def _assert_no_provisioned_rows(engine):
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(StaffUser)) == 0
        assert session.scalar(select(func.count()).select_from(OwnerHolder)) == 0
        assert session.scalar(select(func.count()).select_from(StaffUserRole)) == 0
        assert session.scalar(select(func.count()).select_from(StaffMfaCredential)) == 0
        assert session.scalar(select(func.count()).select_from(StaffRecoveryCode)) == 0
        assert session.scalar(select(func.count()).select_from(AuditLog)) == 0


def test_two_concurrent_full_owner_attempts_leave_exactly_one_complete_owner(local_engine, monkeypatch):
    _fast_test_provisioning(monkeypatch)
    start = threading.Barrier(2)
    outcomes = []
    outcome_lock = threading.Lock()

    def attempt(index):
        result = "unexpected"
        try:
            with Session(local_engine) as session:
                with session.begin():
                    start.wait(timeout=10)
                    _attempt_owner(session, f"concurrent-owner-{index}@example.test")
                result = "success"
        except provision.ProvisioningRefused:
            result = "refused"
        except Exception as exc:  # preserve only an exception type, never driver text
            result = f"error:{type(exc).__name__}"
        with outcome_lock:
            outcomes.append(result)

    workers = [threading.Thread(target=attempt, args=(index,), daemon=True) for index in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=30)
    assert all(not worker.is_alive() for worker in workers)
    assert sorted(outcomes) == ["refused", "success"]

    with Session(local_engine) as session:
        assert session.scalar(select(func.count()).select_from(StaffUser)) == 1
        assert session.scalar(select(func.count()).select_from(OwnerHolder)) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(StaffUserRole)
                .join(Role, Role.id == StaffUserRole.role_id)
                .where(Role.code == "super_admin")
            )
            == 1
        )
        assert session.scalar(select(func.count()).select_from(StaffMfaCredential)) == 1
        assert session.scalar(select(func.count()).select_from(AuditLog)) == 3


def test_invalid_totp_rolls_back_and_a_clean_retry_can_succeed(local_engine, monkeypatch):
    _fast_test_provisioning(monkeypatch, accepted_code="valid")
    with Session(local_engine) as session:
        with pytest.raises(provision.ProvisioningRefused, match="authenticator code"):
            with session.begin():
                _attempt_owner(session, "retry-owner@example.test", code="invalid")
    _assert_no_provisioned_rows(local_engine)

    with Session(local_engine) as session:
        with session.begin():
            _attempt_owner(session, "retry-owner@example.test", code="valid")
    with Session(local_engine) as session:
        assert session.scalar(select(func.count()).select_from(StaffUser)) == 1
        assert session.scalar(select(func.count()).select_from(OwnerHolder)) == 1


def test_failure_after_owner_rows_flush_rolls_back_and_can_be_retried(local_engine, monkeypatch):
    _fast_test_provisioning(monkeypatch)
    real_issue_codes = provision.issue_recovery_codes

    def fail_after_owner_rows(*_args, **_kwargs):
        raise RuntimeError("simulated recovery-code issuance failure")

    monkeypatch.setattr(provision, "issue_recovery_codes", fail_after_owner_rows)
    with Session(local_engine) as session:
        with pytest.raises(RuntimeError, match="simulated recovery-code issuance failure"):
            with session.begin():
                _attempt_owner(session, "retry-after-db-failure@example.test")
    _assert_no_provisioned_rows(local_engine)

    monkeypatch.setattr(provision, "issue_recovery_codes", real_issue_codes)
    with Session(local_engine) as session:
        with session.begin():
            _attempt_owner(session, "retry-after-db-failure@example.test")
    with Session(local_engine) as session:
        assert session.scalar(select(func.count()).select_from(StaffUser)) == 1
        assert session.scalar(select(func.count()).select_from(OwnerHolder)) == 1


def test_simultaneous_recovery_code_consumption_has_one_winner(local_engine):
    raw_code = "ASALA-concurrent-integration-code"
    # Exercise the real Argon2id hash and verifier used by recovery_codes.
    code_hash = recovery_codes.hash_password(raw_code)
    with Session(local_engine) as session:
        staff = StaffUser(
            email="recovery-owner@example.test",
            full_name="Recovery Owner",
            password_hash="test-only-password-hash",
            status="active",
            failed_login_count=0,
        )
        session.add(staff)
        session.flush()
        staff_id = staff.id
        session.add(StaffRecoveryCode(staff_user_id=staff_id, code_hash=code_hash))
        session.commit()

    first_consumed = threading.Event()
    release_first = threading.Event()
    second_started = threading.Event()
    second_finished = threading.Event()
    results = []
    errors = []

    def first_consumer():
        try:
            with Session(local_engine) as session, session.begin():
                staff = session.get(StaffUser, staff_id)
                results.append(recovery_codes.consume_recovery_code(session, staff=staff, code=raw_code))
                first_consumed.set()
                if not release_first.wait(timeout=10):
                    raise AssertionError("test did not release the first recovery transaction")
        except Exception as exc:
            errors.append(type(exc).__name__)

    def second_consumer():
        try:
            if not first_consumed.wait(timeout=10):
                raise AssertionError("first recovery consumer did not start")
            with Session(local_engine) as session, session.begin():
                second_started.set()
                staff = session.get(StaffUser, staff_id)
                result = recovery_codes.consume_recovery_code(session, staff=staff, code=raw_code)
                results.append(result)
            second_finished.set()
        except Exception as exc:
            errors.append(type(exc).__name__)
            second_finished.set()

    first = threading.Thread(target=first_consumer, daemon=True)
    second = threading.Thread(target=second_consumer, daemon=True)
    first.start()
    second.start()
    assert second_started.wait(timeout=10)
    time.sleep(0.15)
    assert not second_finished.is_set(), "the second transaction did not wait on the recovery row lock"
    release_first.set()
    first.join(timeout=20)
    second.join(timeout=20)
    assert not first.is_alive() and not second.is_alive()
    assert not errors
    assert sorted(results) == [False, True]

    with Session(local_engine) as session:
        used_at = session.scalar(
            select(StaffRecoveryCode.used_at).where(StaffRecoveryCode.staff_user_id == staff_id)
        )
        assert used_at is not None
