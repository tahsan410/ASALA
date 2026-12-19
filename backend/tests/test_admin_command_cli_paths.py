"""Regression tests for the owner-only command CLI paths.

**The bug these tests exist for.** `designate_owner.main()` and
`create_admin.main()` print the account's e-mail address AFTER the
`with Session(engine) as session:` block has closed. The command function
commits, and SQLAlchemy's default `expire_on_commit=True` expires the ORM
instance at that point; once the session is closed the instance is detached
and any attribute access raises `DetachedInstanceError`.

So the designation itself committed correctly and the command then crashed
while printing its confirmation. The operator saw a traceback and could not
tell whether the Owner had really been designated.

**Why the test uses a real ORM instance.** The bug is a property of
SQLAlchemy's session lifecycle, not of the command's logic. A plain object
or a fake session would hide it, so these tests use a real mapped class in a
real `Session`: the instance is dirty at commit time, so the commit expires
it and closing the session detaches it, exactly as in production.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Column, String, create_engine
from sqlalchemy.orm import Session, declarative_base

from app.admin import create_admin, designate_owner

Base = declarative_base()


class Account(Base):
    """A tiny mapped class, so the real ORM lifecycle applies to it."""

    __tablename__ = "account"

    id = Column(String, primary_key=True)
    email = Column(String)
    full_name = Column(String)
    status = Column(String)


@pytest.fixture
def engine():
    """A real engine whose sessions expire on commit, like the real one."""
    eng = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(eng)
    return eng


class _SessionWrapper:
    """A real session, closed when the `with` block ends.

    The command reads the e-mail AFTER this block, so the instance must be
    detached by then. That is the whole point of the test.
    """

    def __init__(self, inner):
        self._inner = inner

    def __enter__(self):
        return self._inner

    def __exit__(self, *args):
        self._inner.close()
        return False

    def commit(self):
        return self._inner.commit()

    def get(self, *args, **kwargs):
        return self._inner.get(*args, **kwargs)

    def scalar(self, *args, **kwargs):
        return self._inner.scalar(*args, **kwargs)

    def add(self, *args, **kwargs):
        return self._inner.add(*args, **kwargs)

    def flush(self):
        return self._inner.flush()

    def execute(self, *args, **kwargs):
        return self._inner.execute(*args, **kwargs)


class _Engine:
    def __init__(self, inner):
        self._inner = inner

    def dispose(self):
        self._inner.dispose()


def _fake_sessionmaker(real_sessionmaker, engine):
    """A session factory bound to the real engine.

    The command calls `Session(engine)`, so the wrapper must hand out a real
    session bound to the real engine. Only the lifecycle (when it closes) is
    changed, so the instance really detaches.
    """

    def factory(bind=None, **kwargs):
        return _SessionWrapper(real_sessionmaker(bind=engine, **kwargs))

    return factory


def _make_account(session, email):
    """Add an account and return the live ORM instance.

    The instance stays in the session, so it is expired by the next commit
    and detached when the session closes.
    """
    account = Account(id=str(uuid.uuid4()), email=email, full_name="Owner", status="active")
    session.add(account)
    session.flush()
    return account


def test_reading_an_expired_attribute_after_the_session_closes_raises(engine):
    """The failure mode itself, asserted so the fix is understood.

    A dirty instance is expired by the commit and detached when the session
    closes, so reading its attribute afterwards raises. This is a plain
    SQLAlchemy fact; asserting it keeps the regression test honest.
    """
    with Session(engine) as session:
        account = _make_account(session, "a@b.c")
        account.status = "active"  # dirty
        session.commit()  # expires the instance
        detached = account

    with pytest.raises(Exception) as excinfo:
        _ = detached.email
    message = str(excinfo.value)
    assert "not bound to a Session" in message or "DetachedInstanceError" in message


def test_the_designate_owner_cli_prints_the_email_without_a_detached_instance(
    monkeypatch, capsys, engine
):
    """`designate_owner.main()` must print the e-mail without crashing.

    Before the fix this raised `DetachedInstanceError` at the print
    statement, even though the designation itself had committed.
    """
    email = "owner@example.com"

    def fake_designate_owner(session, *, email, actor_staff_id=None):
        account = _make_account(session, email)
        # The real command commits, which expires the instance.
        session.commit()
        return account

    monkeypatch.setattr(
        designate_owner, "Session", _fake_sessionmaker(designate_owner.Session, engine)
    )
    monkeypatch.setattr(designate_owner, "designate_owner", fake_designate_owner)
    monkeypatch.setattr(
        designate_owner, "assert_safe_target", lambda: (None, _Engine(engine))
    )
    monkeypatch.setattr(designate_owner, "describe_target", lambda url: "probe")
    monkeypatch.setattr("builtins.input", lambda *a: designate_owner.CONFIRMATION)
    monkeypatch.setattr(designate_owner.sys, "argv", ["designate_owner", email])

    code = designate_owner.main()
    out = capsys.readouterr().out

    assert code == 0
    assert email in out
    assert "is now the Owner" in out


def test_the_create_admin_cli_prints_the_email_without_a_detached_instance(
    monkeypatch, capsys, engine
):
    """`create_admin.main()` had the same defect and the same fix."""
    email = "staff@example.com"

    def fake_create_admin(session, *, email, full_name, password, role_code, created_by=None):
        account = _make_account(session, email)
        session.commit()
        return account

    monkeypatch.setattr(
        create_admin, "Session", _fake_sessionmaker(create_admin.Session, engine)
    )
    monkeypatch.setattr(create_admin, "create_admin", fake_create_admin)
    monkeypatch.setattr(
        create_admin, "assert_safe_target", lambda: (None, _Engine(engine))
    )
    monkeypatch.setattr(create_admin, "describe_target", lambda url: "probe")
    monkeypatch.setattr("builtins.input", lambda *a: create_admin.CONFIRMATION)
    monkeypatch.setattr(create_admin, "_prompt_email", lambda: email)
    monkeypatch.setattr(create_admin, "_prompt_name", lambda: "Staff")
    monkeypatch.setattr(create_admin, "_prompt_password", lambda: "a-long-enough-password")
    monkeypatch.setattr(create_admin.sys, "argv", ["create_admin"])

    code = create_admin.main()
    out = capsys.readouterr().out

    assert code == 0
    assert email in out
    assert "Created" in out
