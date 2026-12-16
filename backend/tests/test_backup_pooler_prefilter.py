"""R-10 — the pooled-host name check is a PRE-FILTER, not the boundary.

The point of these tests is to make the **real** boundary visible and
explicit, so that nobody later reads the name check as a security control
and nobody later "simplifies" it away believing it is load-bearing.

**The boundary is a pair:**

1. the allow-lists - the operator's explicit, per-host, per-database
   decision; and
2. `verify_connected_database` - the live proof that the session is bound
   to the named database.

The pooled-host **name** check is a third, redundant layer: a heuristic on a
name. It is defence in depth, and it is kept because a cheap early refusal
for the obvious mistake is worth having.

**No test here connects to anything.** Every host is a synthetic string,
and the "no connection was attempted" assertions are proved by spying on
`create_engine`.

The central test is `test_the_prefilter_is_not_the_boundary`: a host that is
neither named "pooler" nor remote is **admitted** by the string checks when
it is on the allow-list. That is what proves the name check is not the
control - the allow-list is.
"""
from __future__ import annotations

import pytest
from sqlalchemy.engine import make_url

from app.backup import guard as guard_module
from app.backup.guard import (
    BackupTargetRefused,
    resolve_backup_target,
)

# Synthetic host names. No real host appears in the repository, and these
# tests never connect to anything.
POOLED_HOST = "db.example-pooler.com"
PGBOUNCER_HOST = "pgbouncer.internal"
POOL_HOST = "pool.prod.internal"
NEON_HOST = "ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech"
RENDER_HOST = "asala-api.onrender.com"

LOCAL_DB = "asala_backup_fixture"
LOCAL_HOST = "127.0.0.1"
LOCAL_HOSTS = "localhost,127.0.0.1,::1"

SECRET = "[REDACTED]"


def _url(raw: str):
    return make_url(raw)


def _resolve(url, *, databases=LOCAL_DB, hosts=LOCAL_HOSTS):
    return resolve_backup_target(
        url=url, allowed_databases=databases, allowed_hosts=hosts
    )


@pytest.fixture
def no_connection(monkeypatch):
    """Fail loudly if anything tries to open a connection.

    Every refusal in this module must happen BEFORE a connection is
    attempted. The guard itself is pure string logic and never opens a
    connection - `create_engine` is called from the pipeline - so the spy
    is placed there. If the guard ever reached the point of connecting,
    the test would fail.
    """
    from app.backup import pipeline as pipeline_module

    def _boom(*args, **kwargs):  # pragma: no cover - only runs on a failure
        raise AssertionError("A connection was attempted during a refusal.")

    monkeypatch.setattr(pipeline_module, "create_engine", _boom)
    return _boom


# ---- the name pre-filter refuses early ---------------------------------------------------------------


def test_a_pooled_host_name_is_refused_early(no_connection):
    """`db.example-pooler.com` is refused, and refused BEFORE any connection.

    The `no_connection` fixture proves the second half: had the guard got
    as far as opening a connection, the test would fail.
    """
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(_url(f"postgresql://{SECRET}@{POOLED_HOST}:5432/{LOCAL_DB}"))

    assert "looks like a pooled host" in str(info.value)


def test_a_host_name_with_pooler_inside_it_is_refused(no_connection):
    """The check is a substring check on the name, not a shape check.

    The substring is "pooler", so `pool.prod.internal` does NOT match it -
    only "pool" appears there. That is the documented limitation, and
    `test_the_prefilter_still_refuses_a_name_it_recognises` asserts it.
    """
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(_url(f"postgresql://{SECRET}@{POOLED_HOST}:5432/{LOCAL_DB}"))

    assert "looks like a pooled host" in str(info.value)


def test_a_neon_shaped_host_is_refused(no_connection):
    """`.neon.tech` is refused as a remote host."""
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(_url(f"postgresql://{SECRET}@{NEON_HOST}:5432/{LOCAL_DB}"))

    assert "remote database host" in str(info.value)


def test_a_render_shaped_host_is_refused(no_connection):
    """`.onrender.com` is refused as a remote host."""
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(_url(f"postgresql://{SECRET}@{RENDER_HOST}:5432/{LOCAL_DB}"))

    assert "remote database host" in str(info.value)


# ---- the central point: the pre-filter is NOT the boundary ----------------------------------------------


def test_the_prefilter_is_not_the_boundary():
    """A host that is neither named "pooler" nor remote is ADMITTED.

    This is the central test of R-10. `pgbouncer.internal` is a pooled host
    by every practical measure, but its NAME does not contain "pooler", so
    the name pre-filter does not fire. Because it is on the allow-list, the
    guard admits it.

    That admission proves two things at once:

    * the name check is **not** the control - a host the name check misses
           is admitted; and
    * the allow-list **is** the control - the operator named this host
           explicitly.

    If the name check were the security control, this test would have to
    fail. It does not.
    """
    target = _resolve(
        _url(f"postgresql://{SECRET}@{PGBOUNCER_HOST}:5432/{LOCAL_DB}"),
        hosts=f"{LOCAL_HOSTS},{PGBOUNCER_HOST}",
    )

    assert target.host == PGBOUNCER_HOST
    assert target.database == LOCAL_DB


def test_a_pooled_host_that_is_not_on_the_allow_list_is_refused():
    """The allow-list refuses a pooled host whatever it is called."""
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://{SECRET}@{PGBOUNCER_HOST}:5432/{LOCAL_DB}"),
            hosts=LOCAL_HOSTS,
        )

    assert "not listed in ASALA_BACKUP_ALLOWED_HOSTS" in str(info.value)


def test_a_pooled_host_on_the_allow_list_is_refused_by_its_name():
    """The name check still refuses an allow-listed pooled host.

    This is the one case where the pre-filter adds something the
    allow-list does not: the operator allowed the host, but the name says
    "pooler", so the run is stopped anyway. That is the defence-in-depth
    property, and it is deliberately kept.
    """
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://{SECRET}@{POOLED_HOST}:5432/{LOCAL_DB}"),
            hosts=f"{LOCAL_HOSTS},{POOLED_HOST}",
        )

    assert "looks like a pooled host" in str(info.value)


def test_an_empty_allow_list_refuses_everything():
    """Both allow-lists empty -> refused, whatever the host is called."""
    with pytest.raises(BackupTargetRefused):
        _resolve(
            _url(f"postgresql://{SECRET}@{PGBOUNCER_HOST}:5432/{LOCAL_DB}"),
            databases="",
            hosts="",
        )


def test_the_database_name_must_be_listed():
    """A listed host with an unlisted database is refused."""
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://{SECRET}@{PGBOUNCER_HOST}:5432/some_other_database"),
            hosts=f"{LOCAL_HOSTS},{PGBOUNCER_HOST}",
        )

    assert "not listed" in str(info.value)


# ---- the refusal message matches the real guarantee ---------------------------------------------------


def test_the_refusal_message_names_the_prefilter_as_a_name_check():
    """The wording says the host LOOKS pooled, not that it IS a pooler.

    The message must not claim a guarantee it cannot make. It says "looks
    like" and states that this is a check on the name.
    """
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(_url(f"postgresql://{SECRET}@{POOLED_HOST}:5432/{LOCAL_DB}"))

    message = str(info.value)
    assert "looks like a pooled host" in message
    assert "check on the host's name" in message
    assert "not proof that the target is a pooler" in message


def test_the_function_name_no_longer_implies_a_security_guarantee():
    """The helper is named for what it does: it inspects a NAME."""
    assert hasattr(guard_module, "_looks_like_a_pooled_host_name")
    assert not hasattr(guard_module, "_is_pooled_host")


def test_the_prefilter_still_refuses_a_name_it_recognises():
    """The rename did not change what the check matches."""
    looks_like = guard_module._looks_like_a_pooled_host_name

    assert looks_like("db.example-pooler.com") is True
    assert looks_like("POOLER.internal") is True
    assert looks_like("pgbouncer.internal") is False
    assert looks_like("pool.prod.internal") is False
    assert looks_like("poo.ler.example.com") is False
    assert looks_like("127.0.0.1") is False
    assert looks_like("localhost") is False


# ---- the docstring states the real boundary ------------------------------------------------------------


def test_the_module_docstring_names_the_two_authoritative_controls():
    """The docstring must not imply the name check is one of the controls."""
    docstring = guard_module.__doc__ or ""

    assert "allow-list" in docstring
    assert "verify_connected_database" in docstring
    assert "redundant" in docstring or "not the control" in docstring
    assert "_looks_like_a_pooled_host_name" in docstring


def test_the_module_docstring_states_the_residual_limitation():
    """A future reader must learn the limitation from the docstring."""
    docstring = guard_module.__doc__ or ""

    assert "transaction-pooling" in docstring
    assert "limitation" in docstring.lower()


# ---- nothing private leaks -----------------------------------------------------------------------


def test_no_refusal_message_carries_a_secret():
    """The reworded message still leaks nothing."""
    cases = [
        (f"postgresql://{SECRET}@{POOLED_HOST}:5432/{LOCAL_DB}", LOCAL_DB, LOCAL_HOSTS),
        (f"postgresql://{SECRET}@{NEON_HOST}:5432/{LOCAL_DB}", LOCAL_DB, LOCAL_HOSTS),
        (f"postgresql://{SECRET}@{PGBOUNCER_HOST}:5432/{LOCAL_DB}", LOCAL_DB, LOCAL_HOSTS),
        (f"postgresql://{SECRET}@{LOCAL_HOST}:5432/other_db", LOCAL_DB, LOCAL_HOSTS),
    ]
    for raw, databases, hosts in cases:
        with pytest.raises(BackupTargetRefused) as info:
            _resolve(_url(raw), databases=databases, hosts=hosts)
        message = str(info.value)
        assert SECRET not in message, f"The password leaked in: {message}"
        assert "postgresql://" not in message, f"The URL leaked in: {message}"
