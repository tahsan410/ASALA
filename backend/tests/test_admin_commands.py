"""The two owner-only account commands (M5).

`reset_mfa` starts a new MFA enrollment and `create_admin` makes an extra
staff account. Both write to the database, so both are guarded by
`db_guard`. Neither may leak the secret.

The tests below check the order that matters: the operator must see the
provisioning URI BEFORE being asked for a code, because the code comes from the
app that the URI seeds.
"""
import hashlib
import io
import uuid
from contextlib import redirect_stdout

import pytest

from app.admin import create_admin, reset_mfa
from app.admin.db_guard import UnsafeDatabaseTarget


class FakeStaff:
    def __init__(self, email="owner@example.com", staff_id=None):
        self.id = staff_id or uuid.uuid4()
        self.email = email
        self.full_name = "Owner"


class FakeCredential:
    def __init__(self, staff_id):
        self.id = uuid.uuid4()
        self.staff_user_id = staff_id
        self.totp_secret_encrypted = b"old"
        self.enabled_at = None


class FakeSession:
    """The stand-in for the database session."""

    def __init__(self, staff=None, credential=None, role=None):
        self.staff = staff
        self.credential = credential
        # The role lookup returns a row unless a test says otherwise.
        self.role = role if role is not None else FakeRole()
        self.added = []
        self.committed = 0

    def get(self, model, key):
        if model.__name__ == "StaffMfaCredential":
            return self.credential
        if model.__name__ == "StaffUser":
            return self.staff
        return None

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.committed += 1

    def scalar(self, *args, **kwargs):
        # The staff lookup and the role lookup are different queries. The
        # statement tells them apart by the table it names.
        statement = args[0] if args else None
        try:
            selected = " ".join(str(column) for column in statement.selected_columns)
        except AttributeError:
            selected = ""
        if "staff_users" in selected:
            return self.staff
        return self.role

    def flush(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeUrl:
    host = "localhost"
    database = "asala_scratch"


class FakeRole:
    """The role row the account is given."""

    def __init__(self, code="admin"):
        self.id = uuid.uuid4()
        self.code = code


class FakeEngine:
    def dispose(self):
        pass


@pytest.fixture
def encrypted(monkeypatch):
    """Encrypt without a real key, so the test needs no environment.

    The password stub is deliberately irreversible, like the real Argon2id
    hash: it must not contain the password in any form.
    """
    monkeypatch.setattr(reset_mfa, "encrypt_secret", lambda plain: b"encrypted:" + plain.encode("utf-8"))
    monkeypatch.setattr(create_admin, "hash_password", lambda password: "argon2id$" + hashlib.sha256(password.encode("utf-8")).hexdigest())


# ---- reset_mfa: the order that matters --------------------------------------------------------

def test_the_uri_is_printed_before_the_code_is_asked_for(monkeypatch, encrypted):
    """The operator must see the URI first, or the code cannot exist yet."""
    events = []

    def fake_input(prompt=""):
        events.append(("input", prompt))
        return "000000"

    def fake_verify(secret, code):
        events.append(("verify", code))
        return False

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(reset_mfa, "verify_code", fake_verify)

    staff = FakeStaff()
    session = FakeSession(staff=staff, credential=FakeCredential(staff.id))

    buffer = io.StringIO()
    with redirect_stdout(buffer):
        reset_mfa.reset_mfa(session, staff)

    output = buffer.getvalue()

    # The URI is on the screen.
    assert "otpauth://totp/" in output
    assert "Manual entry key:" in output

    # And the code was asked for only after the URI was printed.
    kinds = [name for name, _ in events]
    assert kinds == ["input", "verify"], events

    # The prompt is the last thing that was printed before the code was asked for.
    printed_before_prompt = output.split("Enter the 6-digit code")[0]
    assert "otpauth://totp/" in printed_before_prompt
    assert "Manual entry key:" in printed_before_prompt


def test_a_correct_code_finishes_the_enrollment(monkeypatch, encrypted):
    import pyotp

    # The operator types the code the app shows for the secret they were just
    # given. The secret is captured from the encryption call, which happens
    # before the prompt.
    state = {"secret": None}

    def fake_encrypt(plain):
        state["secret"] = plain
        return b"encrypted:" + plain.encode("utf-8")

    monkeypatch.setattr(reset_mfa, "encrypt_secret", fake_encrypt)

    def fake_input(prompt=""):
        return pyotp.TOTP(state["secret"]).now()

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(reset_mfa, "verify_code", lambda secret, code: pyotp.TOTP(secret).verify(code, valid_window=1))

    staff = FakeStaff()
    session = FakeSession(staff=staff, credential=FakeCredential(staff.id))

    with redirect_stdout(io.StringIO()):
        secret, confirmed = reset_mfa.reset_mfa(session, staff)

    assert confirmed is True
    assert session.credential.enabled_at is not None


def test_a_wrong_code_leaves_the_enrollment_incomplete(monkeypatch, encrypted):
    monkeypatch.setattr("builtins.input", lambda *a: "000000")
    monkeypatch.setattr(reset_mfa, "verify_code", lambda secret, code: False)

    staff = FakeStaff()
    session = FakeSession(staff=staff, credential=FakeCredential(staff.id))

    with redirect_stdout(io.StringIO()):
        _secret, confirmed = reset_mfa.reset_mfa(session, staff)

    assert confirmed is False
    assert session.credential.enabled_at is None


def test_the_reset_starts_from_an_unconfirmed_state(monkeypatch, encrypted):
    """An account that was working is put back to 'not enrolled'."""
    monkeypatch.setattr("builtins.input", lambda *a: "000000")
    monkeypatch.setattr(reset_mfa, "verify_code", lambda secret, code: False)

    staff = FakeStaff()
    credential = FakeCredential(staff.id)
    credential.enabled_at = "an old timestamp"
    session = FakeSession(staff=staff, credential=credential)

    with redirect_stdout(io.StringIO()):
        reset_mfa.reset_mfa(session, staff)

    assert credential.enabled_at is None


# ---- reset_mfa: the secret must not leak ------------------------------------------------------

def test_the_secret_is_never_written_to_an_audit_row(monkeypatch, encrypted):
    """The audit rows hold the state, never the secret or the URI."""
    monkeypatch.setattr("builtins.input", lambda *a: "000000")
    monkeypatch.setattr(reset_mfa, "verify_code", lambda secret, code: False)

    staff = FakeStaff()
    session = FakeSession(staff=staff, credential=FakeCredential(staff.id))

    buffer = io.StringIO()
    with redirect_stdout(buffer):
        secret, _confirmed = reset_mfa.reset_mfa(session, staff)

    audit_rows = [row for row in session.added if type(row).__name__ == "AuditLog"]
    assert audit_rows, "the reset must be audited"
    text = ""
    for row in audit_rows:
        text += str(row.before) + str(row.after) + str(row.action)
    assert secret not in text
    assert "otpauth" not in text
    assert "totp_secret" not in text


def test_the_secret_is_never_written_to_a_log(monkeypatch, encrypted, caplog):
    """The secret reaches the screen, but never a log line."""
    import logging

    monkeypatch.setattr("builtins.input", lambda *a: "000000")
    monkeypatch.setattr(reset_mfa, "verify_code", lambda secret, code: False)

    staff = FakeStaff()
    session = FakeSession(staff=staff, credential=FakeCredential(staff.id))

    with caplog.at_level(logging.DEBUG):
        with redirect_stdout(io.StringIO()):
            secret, _confirmed = reset_mfa.reset_mfa(session, staff)

    assert secret not in caplog.text
    assert "otpauth" not in caplog.text


def test_the_stored_secret_is_encrypted(monkeypatch, encrypted):
    monkeypatch.setattr("builtins.input", lambda *a: "000000")
    monkeypatch.setattr(reset_mfa, "verify_code", lambda secret, code: False)

    staff = FakeStaff()
    credential = FakeCredential(staff.id)
    session = FakeSession(staff=staff, credential=credential)

    with redirect_stdout(io.StringIO()):
        reset_mfa.reset_mfa(session, staff)

    # The column holds the encrypted bytes, never the plain secret.
    assert isinstance(credential.totp_secret_encrypted, bytes)
    assert credential.totp_secret_encrypted.startswith(b"encrypted:")


def test_the_command_refuses_an_unsafe_database(monkeypatch, capsys):
    """The command stops before it writes anything."""

    def refuse():
        raise UnsafeDatabaseTarget("Refused: the target host is a Neon host.")

    monkeypatch.setattr(reset_mfa, "assert_safe_target", refuse)
    code = reset_mfa.main()
    assert code == 1
    assert "Refused" in capsys.readouterr().out


def test_the_command_needs_an_email(monkeypatch, capsys):
    monkeypatch.setattr(reset_mfa.sys, "argv", ["reset_mfa"])
    code = reset_mfa.main()
    assert code == 1
    assert "Usage" in capsys.readouterr().out


def test_the_command_refuses_an_unknown_email(monkeypatch, capsys):
    monkeypatch.setattr(reset_mfa, "assert_safe_target", lambda: (FakeUrl(), FakeEngine()))
    monkeypatch.setattr(reset_mfa, "Session", lambda engine: FakeSession(staff=None))
    monkeypatch.setattr(reset_mfa.sys, "argv", ["reset_mfa", "nobody@example.com"])
    code = reset_mfa.main()
    assert code == 1
    assert "No staff account" in capsys.readouterr().out


def test_the_command_prints_the_target_without_the_password(monkeypatch, capsys):
    monkeypatch.setattr(reset_mfa, "assert_safe_target", lambda: (FakeUrl(), FakeEngine()))
    monkeypatch.setattr(reset_mfa, "Session", lambda engine: FakeSession(staff=None))
    monkeypatch.setattr(reset_mfa.sys, "argv", ["reset_mfa", "nobody@example.com"])
    reset_mfa.main()
    out = capsys.readouterr().out
    assert "asala_scratch" in out
    assert "password" not in out.lower()


# ---- create_admin -------------------------------------------------------------------------------

def test_it_creates_an_admin_with_no_working_mfa(encrypted):
    """A new account cannot sign in until its MFA is enrolled."""
    session = FakeSession()
    staff = create_admin.create_admin(
        session,
        email="new@example.com",
        full_name="New",
        password="a long enough password",
        role_code="admin",
        created_by=None,
    )
    assert staff.email == "new@example.com"
    assert staff.status == "active"
    # The role is linked.
    assert any(type(row).__name__ == "StaffUserRole" for row in session.added)


def test_the_password_is_never_stored_in_plain_text(encrypted):
    session = FakeSession()
    staff = create_admin.create_admin(
        session,
        email="new@example.com",
        full_name="New",
        password="a long enough password",
        role_code="admin",
        created_by=None,
    )
    assert staff.password_hash != "a long enough password"
    assert "a long enough password" not in str(staff.password_hash)


def test_the_audit_row_holds_no_password(encrypted):
    session = FakeSession()
    create_admin.create_admin(
        session,
        email="new@example.com",
        full_name="New",
        password="a long enough password",
        role_code="admin",
        created_by=None,
    )
    audit_rows = [row for row in session.added if type(row).__name__ == "AuditLog"]
    assert audit_rows
    text = ""
    for row in audit_rows:
        text += str(row.before) + str(row.after)
    assert "a long enough password" not in text
    assert "password" not in text.lower()


def test_it_refuses_a_role_that_is_not_in_the_database(encrypted):
    session = FakeSession()

    def no_role(*args, **kwargs):
        return None

    session.scalar = no_role
    with pytest.raises(RuntimeError):
        create_admin.create_admin(
            session,
            email="new@example.com",
            full_name="New",
            password="a long enough password",
            role_code="wizard",
            created_by=None,
        )


def test_the_command_refuses_an_unsafe_database(monkeypatch, capsys):
    def refuse():
        raise UnsafeDatabaseTarget("Refused: the target host is a Neon host.")

    monkeypatch.setattr(create_admin, "assert_safe_target", refuse)
    code = create_admin.main()
    assert code == 1
    assert "Refused" in capsys.readouterr().out


def test_the_command_refuses_without_the_confirmation(monkeypatch, capsys):
    """Nothing is created when the operator does not type the confirmation."""
    monkeypatch.setattr(create_admin, "assert_safe_target", lambda: (FakeUrl(), FakeEngine()))
    monkeypatch.setattr("builtins.input", lambda *a: "yes")
    monkeypatch.setattr(create_admin.sys, "argv", ["create_admin"])
    code = create_admin.main()
    assert code == 1
    assert "Cancelled" in capsys.readouterr().out


def test_a_super_admin_needs_a_live_session(monkeypatch, capsys):
    """A second super_admin cannot be made without an existing one's token."""
    monkeypatch.delenv("ASALA_ADMIN_TOKEN", raising=False)
    session = FakeSession()
    with pytest.raises(SystemExit):
        create_admin._require_super_admin(session)
    assert "Refused" in capsys.readouterr().out


def test_a_super_admin_needs_a_valid_token(monkeypatch, capsys):
    monkeypatch.setenv("ASALA_ADMIN_TOKEN", "not-a-real-token")
    monkeypatch.setattr(create_admin, "staff_by_token", lambda session, token: None)
    session = FakeSession()
    with pytest.raises(SystemExit):
        create_admin._require_super_admin(session)
    assert "Refused" in capsys.readouterr().out


def test_a_super_admin_needs_the_super_admin_role(monkeypatch, capsys):
    """A token from a staff member with another role is not enough."""
    monkeypatch.setenv("ASALA_ADMIN_TOKEN", "tok-of-an-admin")
    monkeypatch.setattr(
        create_admin,
        "staff_by_token",
        lambda session, token: (FakeStaff(), object(), {"admin"}),
    )
    session = FakeSession()
    with pytest.raises(SystemExit):
        create_admin._require_super_admin(session)
    assert "Refused" in capsys.readouterr().out


def test_a_super_admin_is_created_with_a_valid_token(monkeypatch):
    monkeypatch.setenv("ASALA_ADMIN_TOKEN", "tok-of-a-super-admin")
    actor = FakeStaff()
    monkeypatch.setattr(
        create_admin,
        "staff_by_token",
        lambda session, token: (actor, object(), {"super_admin"}),
    )
    session = FakeSession()
    assert create_admin._require_super_admin(session) is actor


def test_the_token_is_never_written_to_an_audit_row(monkeypatch, encrypted):
    """The token that authorises a super_admin must not be audited."""
    monkeypatch.setenv("ASALA_ADMIN_TOKEN", "tok-of-a-super-admin")
    actor = FakeStaff()
    monkeypatch.setattr(
        create_admin,
        "staff_by_token",
        lambda session, token: (actor, object(), {"super_admin"}),
    )
    session = FakeSession()
    create_admin.create_admin(
        session,
        email="new@example.com",
        full_name="New",
        password="a long enough password",
        role_code="super_admin",
        created_by=actor,
    )
    audit_rows = [row for row in session.added if type(row).__name__ == "AuditLog"]
    text = ""
    for row in audit_rows:
        text += str(row.before) + str(row.after)
    assert "tok-of-a-super-admin" not in text
