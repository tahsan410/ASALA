"""Offline security and atomicity tests for production Owner provisioning."""
import hmac
import os
import shutil
import subprocess
import sys
import uuid
import warnings
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app.admin import recovery_codes
from app.admin import provision_production_owner as provision
from app.admin import owner_provision_guard as target_guard
from app.admin.owner_provision_guard import (
    AUTHORIZATION_ENV,
    ProvisionTargetRefused,
    authorization_matches,
    resolve_provision_target,
    verify_live_identity,
)
from app.admin.crypto import decrypt_secret
from app.config import get_settings
from app.models.audit import AuditLog
from app.models.identity import (
    OwnerHolder,
    Role,
    StaffMfaCredential,
    StaffRecoveryCode,
    StaffUser,
    StaffUserRole,
)

TEST_KEY = Fernet.generate_key().decode()
AUTH = "ep-prod.ap-southeast-1.aws.neon.tech=asala:temporary-authorization-value-with-more-than-forty-characters"
TARGET_ENV = {
    "ASALA_OWNER_PROVISION_DATABASE_URL": "postgresql://user:password@ep-prod.ap-southeast-1.aws.neon.tech/asala?sslmode=require",
    "ASALA_OWNER_PROVISION_EXPECTED_HOST": "ep-prod.ap-southeast-1.aws.neon.tech",
    "ASALA_OWNER_PROVISION_EXPECTED_DATABASE": "asala",
    AUTHORIZATION_ENV: AUTH,
}


@pytest.fixture(autouse=True)
def _totp_key(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("ASALA_ADMIN_TOTP_SECRET_KEY", TEST_KEY)
    yield
    get_settings.cache_clear()


class FakeSession:
    def __init__(self, *, existing_staff=False, fail_flush_at=None):
        self.existing_staff = existing_staff
        self.fail_flush_at = fail_flush_at
        self.added = []
        self.flush_count = 0
        self.lock_params = None
        self.role = Role(id=uuid.uuid4(), code="super_admin", name="Super Admin", is_system=True)

    def execute(self, statement, params=None):
        if "pg_advisory_xact_lock" in str(statement):
            self.lock_params = params
        return object()

    def scalar(self, statement):
        sql = str(statement)
        if "FROM staff_users" in sql:
            return uuid.uuid4() if self.existing_staff else None
        if "FROM asala_owner_holder" in sql:
            return None
        if "FROM staff_user_roles" in sql:
            return None
        if "FROM roles" in sql:
            return self.role
        raise AssertionError(f"Unexpected query: {sql}")

    def add(self, row):
        self.added.append(row)

    def flush(self):
        self.flush_count += 1
        for row in self.added:
            if isinstance(row, StaffUser) and row.id is None:
                row.id = uuid.uuid4()
        if self.fail_flush_at == self.flush_count:
            raise RuntimeError("simulated database failure")


def _patch_crypto_and_codes(monkeypatch):
    monkeypatch.setattr(provision, "encrypt_secret", lambda value: b"ciphertext")
    monkeypatch.setattr(provision, "hash_password", lambda value: "argon2id-hash")
    monkeypatch.setattr(recovery_codes, "hash_password", lambda value: "recovery-hash")
    monkeypatch.setattr(recovery_codes, "_new_code", lambda: "ASALA-test-code")
    monkeypatch.setattr(provision, "verify_code", lambda secret, code: code == "123456")


def _provision(session):
    return provision.provision_owner(
        session,
        email="Owner@Example.com",
        full_name="Shop Owner",
        password="correct horse battery staple",
        secret="BASE32-TEST-SECRET",
        totp_code="123456",
    )


def test_complete_owner_provisioning_is_one_transactional_unit(monkeypatch):
    _patch_crypto_and_codes(monkeypatch)
    session = FakeSession()
    staff, codes = _provision(session)

    assert session.lock_params == {"key1": provision.LOCK_KEY_1, "key2": provision.LOCK_KEY_2}
    assert staff.email == "owner@example.com"
    assert staff.password_hash == "argon2id-hash"
    assert codes == ["ASALA-test-code"] * recovery_codes.CODES_PER_ENROLMENT
    assert len([row for row in session.added if isinstance(row, OwnerHolder)]) == 1
    assert len([row for row in session.added if isinstance(row, StaffUserRole)]) == 1
    credential = next(row for row in session.added if isinstance(row, StaffMfaCredential))
    assert credential.totp_secret_encrypted == b"ciphertext"
    assert credential.enabled_at is not None
    stored_codes = [row for row in session.added if isinstance(row, StaffRecoveryCode)]
    assert len(stored_codes) == recovery_codes.CODES_PER_ENROLMENT
    assert all(row.code_hash == "recovery-hash" for row in stored_codes)
    assert all(code not in row.code_hash for code in codes for row in stored_codes)
    audits = [row for row in session.added if isinstance(row, AuditLog)]
    assert {row.action for row in audits} == {
        "staff.owner_provisioned",
        "owner.designated",
        "owner.recovery_codes_issued",
    }
    assert all("BASE32-TEST-SECRET" not in str((row.before, row.after)) for row in audits)
    assert all("ASALA-test-code" not in str((row.before, row.after)) for row in audits)


def test_invalid_totp_creates_no_rows(monkeypatch):
    _patch_crypto_and_codes(monkeypatch)
    monkeypatch.setattr(provision, "verify_code", lambda secret, code: False)
    session = FakeSession()
    with pytest.raises(provision.ProvisioningRefused, match="authenticator code"):
        _provision(session)
    assert session.added == []


def test_totp_secret_is_encrypted_at_rest(monkeypatch):
    monkeypatch.setattr(provision, "hash_password", lambda value: "argon2id-hash")
    monkeypatch.setattr(recovery_codes, "hash_password", lambda value: "recovery-hash")
    monkeypatch.setattr(recovery_codes, "_new_code", lambda: "ASALA-test-code")
    monkeypatch.setattr(provision, "verify_code", lambda secret, code: code == "123456")
    session = FakeSession()
    _staff, _codes = _provision(session)
    credential = next(row for row in session.added if isinstance(row, StaffMfaCredential))
    assert b"BASE32-TEST-SECRET" not in credential.totp_secret_encrypted
    assert decrypt_secret(credential.totp_secret_encrypted) == "BASE32-TEST-SECRET"


def test_rerun_refuses_when_any_staff_account_exists(monkeypatch):
    _patch_crypto_and_codes(monkeypatch)
    session = FakeSession(existing_staff=True)
    with pytest.raises(provision.ProvisioningRefused, match="already exists"):
        _provision(session)
    assert session.added == []
    assert session.lock_params is not None


def test_database_failure_after_partial_flush_is_rolled_back_by_session_transaction(monkeypatch):
    _patch_crypto_and_codes(monkeypatch)

    class TransactionalFake(FakeSession):
        def begin(self):
            session = self

            class Transaction:
                def __enter__(self):
                    self.start = len(session.added)
                    return session

                def __exit__(self, exc_type, exc, tb):
                    if exc_type is not None:
                        del session.added[self.start:]
                    return False

            return Transaction()

    session = TransactionalFake(fail_flush_at=2)
    with pytest.raises(RuntimeError, match="simulated database failure"):
        with session.begin():
            _provision(session)
    assert session.added == []


@pytest.mark.parametrize(
    "updates",
    [
        {"ASALA_OWNER_PROVISION_EXPECTED_HOST": "other.neon.tech"},
        {"ASALA_OWNER_PROVISION_EXPECTED_DATABASE": "wrong_database"},
        {"ASALA_OWNER_PROVISION_DATABASE_URL": TARGET_ENV["ASALA_OWNER_PROVISION_DATABASE_URL"].replace("ep-prod", "ep-prod-pooler")},
        {AUTHORIZATION_ENV: "too-short"},
    ],
)
def test_target_refuses_wrong_host_database_pooler_or_missing_authorization(updates):
    env = {**TARGET_ENV, **updates}
    with pytest.raises(ProvisionTargetRefused):
        resolve_provision_target(env)


def test_target_requires_neon_and_sets_full_hostname_validation():
    target = resolve_provision_target(TARGET_ENV)
    assert target.host == "ep-prod.ap-southeast-1.aws.neon.tech"
    assert target.database == "asala"
    assert target.url.query["sslmode"] == "verify-full"


def test_target_database_name_comparison_is_case_sensitive():
    env = {
        **TARGET_ENV,
        "ASALA_OWNER_PROVISION_DATABASE_URL": TARGET_ENV["ASALA_OWNER_PROVISION_DATABASE_URL"].replace(
            "/asala?", "/ASALA?"
        ),
    }
    with pytest.raises(ProvisionTargetRefused, match="does not match"):
        resolve_provision_target(env)


def test_url_parse_failure_discards_raw_credential_exception_context(monkeypatch):
    marker = "database-password-must-not-escape"

    def fail_parse(_raw):
        raise RuntimeError(marker)

    monkeypatch.setattr(target_guard, "normalize_database_url", fail_parse)
    with pytest.raises(ProvisionTargetRefused) as info:
        resolve_provision_target(TARGET_ENV)
    assert marker not in str(info.value)
    assert info.value.__cause__ is None


def test_authorization_is_compared_without_disclosing_value():
    assert authorization_matches(AUTH, TARGET_ENV)
    assert not authorization_matches("incorrect", TARGET_ENV)


class _Result:
    def __init__(self, row):
        self.row = row

    def one(self):
        return self.row


class _Connection:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement):
        return _Result(self.row)


class _Engine:
    def __init__(self, row):
        self.row = row
        self.disposed = False

    def connect(self):
        return _Connection(self.row)

    def dispose(self):
        self.disposed = True


def test_live_database_identity_is_checked_before_any_writes():
    target = resolve_provision_target(TARGET_ENV)
    engine = _Engine(("otherdb", "asala_user", "127.0.0.1"))
    with pytest.raises(ProvisionTargetRefused, match="live server identity"):
        verify_live_identity(target, engine_factory=lambda *args, **kwargs: engine)
    assert engine.disposed


def test_live_database_identity_comparison_is_case_sensitive():
    target = resolve_provision_target(TARGET_ENV)
    engine = _Engine(("ASALA", "asala_user", "127.0.0.1"))
    with pytest.raises(ProvisionTargetRefused, match="live server identity"):
        verify_live_identity(target, engine_factory=lambda *args, **kwargs: engine)
    assert engine.disposed


def test_engine_factory_failure_uses_sanitized_refusal_without_exception_cause():
    target = resolve_provision_target(TARGET_ENV)
    credential_marker = "fake-database-password-marker"

    def fail_to_create_engine(*args, **kwargs):
        raise RuntimeError(f"driver failed for {credential_marker}")

    with pytest.raises(ProvisionTargetRefused) as info:
        verify_live_identity(target, engine_factory=fail_to_create_engine)
    assert credential_marker not in str(info.value)
    assert info.value.__cause__ is None


def test_live_database_identity_returns_engine_only_for_expected_database():
    target = resolve_provision_target(TARGET_ENV)
    engine = _Engine(("asala", "asala_user", "127.0.0.1"))
    assert verify_live_identity(target, engine_factory=lambda *args, **kwargs: engine) is engine


class _Terminal:
    def __init__(self, usable):
        self.usable = usable

    def isatty(self):
        return self.usable


def test_hidden_input_refuses_when_terminal_echo_cannot_be_controlled():
    with pytest.raises(provision.SecureInputUnavailable, match="no secret was requested"):
        provision._require_secure_terminal(stdin=_Terminal(False), stderr=_Terminal(True))


def test_getpass_echo_warning_aborts_without_using_fallback(monkeypatch):
    monkeypatch.setattr(provision.sys, "platform", "linux")
    monkeypatch.setattr(provision.sys, "stdin", _Terminal(True))
    monkeypatch.setattr(provision.sys, "stderr", _Terminal(True))
    fallback_called = []

    def fallback(prompt):
        fallback_called.append(prompt)
        warnings.warn("echo would be enabled", provision.getpass.GetPassWarning)
        return "not-safe-to-read"

    monkeypatch.setattr(provision.getpass, "getpass", fallback)
    with pytest.raises(provision.SecureInputUnavailable, match="could not guarantee hidden input") as info:
        provision._hidden_input("secret prompt")
    assert "not-safe-to-read" not in str(info.value)
    assert fallback_called == ["secret prompt"]


def test_unexpected_getpass_exception_is_sanitized(monkeypatch):
    monkeypatch.setattr(provision.sys, "platform", "linux")
    monkeypatch.setattr(provision.sys, "stdin", _Terminal(True))
    monkeypatch.setattr(provision.sys, "stderr", _Terminal(True))
    monkeypatch.setattr(
        provision.getpass,
        "getpass",
        lambda prompt: (_ for _ in ()).throw(RuntimeError("sensitive prompt context")),
    )
    with pytest.raises(provision.SecureInputUnavailable) as info:
        provision._hidden_input("password")
    assert "sensitive prompt context" not in str(info.value)
    assert info.value.__cause__ is None


def test_windows_authorization_uses_pre_prompt_clipboard_snapshot(monkeypatch, capsys):
    secret = "hidden-clipboard-authorization"
    clipboard = {"value": secret}

    monkeypatch.setattr(provision.sys, "platform", "win32")
    monkeypatch.setattr(provision, "_require_secure_terminal", lambda: None)

    def read_clipboard():
        return clipboard["value"]

    def press_enter(_prompt):
        # Simulate clipboard replacement while the hidden prompt is waiting.
        clipboard["value"] = "unrelated clipboard content"
        return ""

    monkeypatch.setattr(provision.getpass, "getpass", press_enter)
    monkeypatch.setattr(provision, "_read_windows_clipboard_text", read_clipboard)

    assert provision._hidden_input("Authorization: ", clipboard_on_empty=True) == secret
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert secret not in output


def test_windows_authorization_empty_clipboard_returns_empty_input(monkeypatch):
    monkeypatch.setattr(provision.sys, "platform", "win32")
    monkeypatch.setattr(provision, "_require_secure_terminal", lambda: None)
    monkeypatch.setattr(provision.getpass, "getpass", lambda _prompt: "")
    monkeypatch.setattr(provision, "_read_windows_clipboard_text", lambda: "")

    assert provision._hidden_input("Authorization: ", clipboard_on_empty=True) == ""


def test_windows_authorization_allows_hidden_typing_if_clipboard_is_unavailable(monkeypatch):
    monkeypatch.setattr(provision.sys, "platform", "win32")
    monkeypatch.setattr(provision, "_require_secure_terminal", lambda: None)
    monkeypatch.setattr(
        provision,
        "_read_windows_clipboard_text",
        lambda: (_ for _ in ()).throw(OSError("clipboard unavailable")),
    )
    monkeypatch.setattr(provision.getpass, "getpass", lambda _prompt: "typed-hidden-value")

    assert provision._hidden_input("Authorization: ", clipboard_on_empty=True) == "typed-hidden-value"


def test_windows_clipboard_decoder_accepts_bounded_terminated_unicode():
    assert provision._decode_windows_clipboard_text("auth-token\0".encode("utf-16-le")) == "auth-token"


def test_windows_clipboard_decoder_handles_powershell_unicode_bom_non_ascii_and_suffix():
    # Model the UTF-16LE CF_UNICODETEXT payload used by PowerShell's clipboard
    # cmdlets, including a leading BOM, non-ASCII UTF-16, and trailing text.
    value = f"\ufeff{AUTH}-雪-🛡-tail\r\n\0"
    payload = value.encode("utf-16-le")

    candidate = provision._decode_windows_clipboard_text(payload)
    assert candidate == f"{AUTH}-雪-🛡-tail\r\n"


def test_windows_clipboard_decoder_bom_normalization_preserves_exact_authorization():
    payload = f"\ufeff{AUTH}\0".encode("utf-16-le")

    candidate = provision._decode_windows_clipboard_text(payload)

    assert candidate == AUTH
    assert authorization_matches(candidate, TARGET_ENV)


def test_windows_clipboard_decoder_preserves_non_ascii_and_all_trailing_characters():
    value = "authorization-雪-🛡-last\0"
    payload = value.encode("utf-16-le")

    assert provision._decode_windows_clipboard_text(payload) == value[:-1]


def test_windows_clipboard_decoder_stops_at_first_nul_in_larger_allocation():
    expected = "ep-test.neon.tech=asala:" + ("A" * 105)
    assert len(expected) == 129
    # GlobalSize can describe an allocation with unused/stale capacity after
    # the CF_UNICODETEXT terminator. The first NUL is authoritative.
    padded_allocation = (expected + "\0" + ("stale-content" * 73)).encode("utf-16-le")

    assert provision._decode_windows_clipboard_text(padded_allocation) == expected


def test_windows_clipboard_decoder_rejects_oversized_text():
    oversized = ("A" * (provision._WINDOWS_CLIPBOARD_MAX_UTF16_UNITS + 1) + "\0").encode("utf-16-le")
    with pytest.raises(provision.SecureInputUnavailable, match="invalid size"):
        provision._decode_windows_clipboard_text(oversized)


def test_windows_clipboard_decoder_rejects_unterminated_text():
    unterminated = "A" * (provision._WINDOWS_CLIPBOARD_MAX_UTF16_UNITS + 1)
    with pytest.raises(provision.SecureInputUnavailable, match="unterminated or too long"):
        provision._decode_windows_clipboard_text(unterminated.encode("utf-16-le"))


def test_windows_clipboard_decoder_rejects_malformed_utf16():
    with pytest.raises(provision.SecureInputUnavailable, match="malformed"):
        provision._decode_windows_clipboard_text(b"\x00\xd8\x00\x00")


def test_windows_hidden_input_interruption_does_not_print_clipboard_secret(monkeypatch, capsys):
    secret_marker = "hidden-input-interrupt-detail"
    monkeypatch.setattr(provision.sys, "platform", "win32")
    monkeypatch.setattr(provision, "_require_secure_terminal", lambda: None)
    monkeypatch.setattr(
        provision.getpass,
        "getpass",
        lambda _prompt: (_ for _ in ()).throw(KeyboardInterrupt(secret_marker)),
    )
    monkeypatch.setattr(provision, "_read_windows_clipboard_text", lambda: secret_marker)

    with pytest.raises(KeyboardInterrupt):
        provision._hidden_input("Authorization: ", clipboard_on_empty=True)
    assert secret_marker not in capsys.readouterr().err


def test_windows_authorization_clipboard_failure_is_sanitized(monkeypatch, capsys):
    secret_marker = "private-clipboard-diagnostic"
    monkeypatch.setattr(provision.sys, "platform", "win32")
    monkeypatch.setattr(provision, "_require_secure_terminal", lambda: None)
    monkeypatch.setattr(provision.getpass, "getpass", lambda _prompt: "")
    monkeypatch.setattr(
        provision,
        "_read_windows_clipboard_text",
        lambda: (_ for _ in ()).throw(RuntimeError(secret_marker)),
    )

    with pytest.raises(provision.SecureInputUnavailable) as info:
        provision._hidden_input("Authorization: ", clipboard_on_empty=True)
    assert secret_marker not in str(info.value)
    assert info.value.__cause__ is None
    assert secret_marker not in capsys.readouterr().err


def test_windows_authorization_refuses_clipboard_when_hidden_echo_is_unsupported(monkeypatch):
    monkeypatch.setattr(provision.sys, "platform", "win32")
    monkeypatch.setattr(provision.sys, "stdin", _Terminal(False))
    monkeypatch.setattr(provision.sys, "stderr", _Terminal(True))
    monkeypatch.setattr(
        provision,
        "_read_windows_clipboard_text",
        lambda: (_ for _ in ()).throw(AssertionError("clipboard must not be read without secure input")),
    )

    with pytest.raises(provision.SecureInputUnavailable, match="no secret was requested"):
        provision._hidden_input("Authorization: ", clipboard_on_empty=True)


@pytest.mark.skipif(
    sys.platform != "win32" or "ASALA_TEST_WINDOWS_CLIPBOARD_TEXT" not in os.environ,
    reason="requires Windows and an explicitly configured harmless clipboard test value",
)
def test_windows_native_clipboard_api_reads_explicit_test_value():
    expected = os.environ["ASALA_TEST_WINDOWS_CLIPBOARD_TEXT"]
    actual = provision._read_windows_clipboard_text().rstrip("\r\n")
    if not hmac.compare_digest(actual, expected):
        pytest.fail("Windows clipboard did not match the configured harmless test value")


@pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("ASALA_RUN_WINDOWS_CLIPBOARD_TESTS") != "1",
    reason="requires explicit opt-in; overwrites clipboard with harmless synthetic test values",
)
def test_windows_powershell_clipboard_repeated_target_bound_lengths():
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        pytest.fail("Windows PowerShell 5.1 was not found")

    prefix = "ep-test.neon.tech=asala:"
    expected_129 = prefix + ("A" * (129 - len(prefix)))
    values = [expected_129, prefix + "short-test-token", prefix + ("B" * 1057), expected_129]

    for expected in values:
        # Values are synthetic test data. Capture and suppress PowerShell output;
        # compare only in memory so clipboard contents never appear in output.
        command = f"Set-Clipboard -Value '{expected}'"
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode:
            if "Requested Clipboard operation did not succeed" in result.stderr:
                pytest.skip("Windows clipboard service is unavailable in this session")
            pytest.fail("PowerShell could not set the synthetic clipboard test value")
        actual = provision._read_windows_clipboard_text().rstrip("\r\n")
        if len(actual) != len(expected) or not hmac.compare_digest(actual, expected):
            pytest.fail("Native PowerShell clipboard read did not match the latest synthetic value")


def test_main_refuses_before_requesting_any_secret_when_no_terminal(monkeypatch, capsys):
    monkeypatch.setattr(
        provision,
        "_require_secure_terminal",
        lambda: (_ for _ in ()).throw(provision.SecureInputUnavailable("secure terminal required")),
    )
    monkeypatch.setattr(
        provision,
        "resolve_provision_target",
        lambda: (_ for _ in ()).throw(AssertionError("target lookup must follow terminal check")),
    )
    assert provision.main() == 1
    assert "secure terminal required" in capsys.readouterr().out


def _stub_main_to_provision(monkeypatch, transaction, provisioner):
    target = SimpleNamespace(host="ep-test.neon.tech", database="asala")
    engine = SimpleNamespace(dispose=lambda: None)

    class SessionStub:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def begin(self):
            return transaction

    inputs = iter([provision.CONFIRMATION, "owner@example.test", "Owner"])
    hidden = iter(["authorization", "123456"])
    monkeypatch.setattr(provision, "_require_secure_terminal", lambda: None)
    monkeypatch.setattr(provision, "resolve_provision_target", lambda: target)
    monkeypatch.setattr(provision, "_hidden_input", lambda _prompt, **_kwargs: next(hidden))
    monkeypatch.setattr(provision, "authorization_matches", lambda _candidate: True)
    monkeypatch.setattr(provision, "verify_live_identity", lambda _target: engine)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(inputs))
    monkeypatch.setattr(provision, "_prompt_password", lambda: "test-password")
    monkeypatch.setattr(provision, "generate_secret", lambda: "test-totp-secret")
    monkeypatch.setattr(provision, "provisioning_uri", lambda *_args: "otpauth://test")
    monkeypatch.setattr(provision, "Session", lambda *_args, **_kwargs: SessionStub())
    monkeypatch.setattr(provision, "provision_owner", provisioner)


def test_main_keyboard_interrupt_during_commit_warns_of_uncertain_outcome(monkeypatch, capsys):
    secret_marker = "private-database-and-recovery-secret"

    class Transaction:
        def rollback(self):
            raise AssertionError("must not attempt rollback after commit starts")

        def commit(self):
            raise KeyboardInterrupt(secret_marker)

    _stub_main_to_provision(
        monkeypatch,
        Transaction(),
        lambda *_args, **_kwargs: (SimpleNamespace(email="owner@example.test"), ["test-recovery-code"]),
    )

    assert provision.main() == 130
    output = capsys.readouterr().out
    assert "outcome is uncertain" in output
    assert "Do not assume rollback." in output
    assert "Do not rerun provisioning." in output
    assert "approved independent procedure" in output
    assert "discard" not in output.lower()
    assert secret_marker not in output


def test_main_keyboard_interrupt_before_commit_reports_precommit_state(monkeypatch, capsys):
    secret_marker = "private-database-and-totp-secret"

    class Transaction:
        rolled_back = False

        def rollback(self):
            self.rolled_back = True

        def commit(self):
            raise AssertionError("commit must not be attempted")

    transaction = Transaction()

    def interrupt_before_commit(*_args, **_kwargs):
        raise KeyboardInterrupt(secret_marker)

    _stub_main_to_provision(monkeypatch, transaction, interrupt_before_commit)

    assert provision.main() == 130
    output = capsys.readouterr().out
    assert transaction.rolled_back
    assert "before commit was attempted" in output
    assert "outcome is uncertain" not in output
    assert "Do not assume rollback." not in output
    assert secret_marker not in output


def test_main_commit_uncertainty_warns_not_to_retry_or_assume_rollback(monkeypatch, capsys):
    secret_marker = "private-database-and-recovery-secret"

    class Transaction:
        def rollback(self):
            raise AssertionError("must not attempt rollback after commit starts")

        def commit(self):
            raise RuntimeError(secret_marker)

    _stub_main_to_provision(
        monkeypatch,
        Transaction(),
        lambda *_args, **_kwargs: (SimpleNamespace(email="owner@example.test"), ["test-recovery-code"]),
    )

    assert provision.main() == 1
    output = capsys.readouterr().out
    assert "outcome is uncertain" in output
    assert "Do not assume rollback." in output
    assert "Do not rerun provisioning." in output
    assert "approved independent procedure" in output
    assert "rolled back" not in output.lower()
    assert "discard" not in output.lower()
    assert secret_marker not in output


def test_main_precommit_failure_says_commit_was_not_attempted(monkeypatch, capsys):
    secret_marker = "private-database-diagnostic"

    class Transaction:
        rolled_back = False

        def rollback(self):
            self.rolled_back = True

        def commit(self):
            raise AssertionError("commit must not be called")

    transaction = Transaction()

    def fail_before_commit(*_args, **_kwargs):
        raise RuntimeError(secret_marker)

    _stub_main_to_provision(monkeypatch, transaction, fail_before_commit)

    assert provision.main() == 1
    output = capsys.readouterr().out
    assert "before commit was attempted" in output
    assert "No provisioning changes were committed" in output
    assert transaction.rolled_back
    assert secret_marker not in output


def test_main_success_commits_and_reports_success(monkeypatch, capsys):
    class Transaction:
        committed = False
        rolled_back = False

        def rollback(self):
            self.rolled_back = True

        def commit(self):
            self.committed = True

    transaction = Transaction()
    _stub_main_to_provision(
        monkeypatch,
        transaction,
        lambda *_args, **_kwargs: (SimpleNamespace(email="owner@example.test"), ["test-recovery-code"]),
    )

    assert provision.main() == 0
    output = capsys.readouterr().out
    assert transaction.committed
    assert not transaction.rolled_back
    assert "Provisioned and designated owner@example.test" in output


def test_sequential_recovery_code_reuse_is_refused_and_query_locks_row(monkeypatch):
    row = SimpleNamespace(code_hash="argon2-hash", used_at=None)

    class RecoverySession:
        info = {}

        def __init__(self):
            self.statement = None

        def scalars(self, statement):
            self.statement = statement
            return SimpleNamespace(all=lambda: [row] if row.used_at is None else [])

        def flush(self):
            pass

    monkeypatch.setattr(recovery_codes, "verify_password", lambda stored, candidate: candidate == "valid-code")
    session = RecoverySession()
    staff = SimpleNamespace(id=uuid.uuid4())
    assert recovery_codes.consume_recovery_code(session, staff=staff, code="valid-code") is True
    assert "FOR UPDATE" in str(session.statement).upper()
    assert recovery_codes.consume_recovery_code(session, staff=staff, code="valid-code") is False
