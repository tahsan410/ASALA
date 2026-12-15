"""The backup target guard. No database is opened by these tests.

These tests prove that the gate refuses everything it should and that no
refusal message carries a URL, a password or a secret.

**No test here connects to anything.** The remote hosts appear only as
strings that the gate refuses BEFORE it opens a connection.
"""
import pytest
from sqlalchemy.engine import make_url

from app.backup.guard import (
    BackupTargetRefused,
    resolve_backup_target,
)

# A synthetic host name. The real production host must never appear in the
# repository, and these tests never connect to it.
NEON_HOST = "ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech"
POOLED_HOST = "ep-production-fixture0000-pooler.c-4.ap-southeast-1.aws.neon.tech"
RENDER_HOST = "asala-api.onrender.com"

LOCAL_DB = "asala_backup_fixture"
LOCAL_HOST = "127.0.0.1"
LOCAL_HOSTS = "localhost,127.0.0.1,::1"

# A password that must never appear in a refusal message.
SECRET = "sup3r-secret-password"


def _url(raw: str):
    return make_url(raw)


def _resolve(url, *, databases=LOCAL_DB, hosts=LOCAL_HOSTS):
    return resolve_backup_target(
        url=url, allowed_databases=databases, allowed_hosts=hosts
    )


# ---- the allowed target -----------------------------------------------------------------------


def test_a_local_disposable_database_is_accepted():
    target = _resolve(_url(f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/{LOCAL_DB}"))
    assert target.database == LOCAL_DB
    assert target.host == LOCAL_HOST
    assert target.is_local is True


# ---- missing authorization --------------------------------------------------------------------


def test_a_missing_database_allow_list_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/{LOCAL_DB}"),
            databases="",
        )
    assert "ASALA_BACKUP_ALLOWED_DATABASE is not set" in str(info.value)


def test_a_missing_host_allow_list_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/{LOCAL_DB}"),
            hosts="",
        )
    assert "ASALA_BACKUP_ALLOWED_HOSTS is not set" in str(info.value)


def test_an_empty_allow_list_refuses_everything():
    """Fail closed: with no configuration, nothing is readable."""
    with pytest.raises(BackupTargetRefused):
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/{LOCAL_DB}"),
            databases="",
            hosts="",
        )


# ---- the wrong database name ------------------------------------------------------------------


def test_a_database_that_is_not_allow_listed_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/some_other_database"),
            databases=LOCAL_DB,
        )
    assert "not listed" in str(info.value)


def test_the_allow_list_matches_the_exact_name_only():
    """A prefix of the allowed name is not the allowed name."""
    with pytest.raises(BackupTargetRefused):
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/{LOCAL_DB}_other"),
            databases=LOCAL_DB,
        )


# ---- remote, Neon, Render and pooled hosts ----------------------------------------------------


def test_a_neon_host_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{NEON_HOST}:5432/{LOCAL_DB}"),
            databases=LOCAL_DB,
            hosts=LOCAL_HOSTS,
        )
    assert "remote database host" in str(info.value)


def test_a_render_host_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{RENDER_HOST}:5432/{LOCAL_DB}"),
            databases=LOCAL_DB,
            hosts=LOCAL_HOSTS,
        )
    assert "remote database host" in str(info.value)


def test_a_pooled_host_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{POOLED_HOST}:5432/{LOCAL_DB}"),
            databases=LOCAL_DB,
            hosts=LOCAL_HOSTS,
        )
    assert "pooled" in str(info.value)


def test_a_remote_host_that_is_on_the_allow_list_is_still_refused():
    """The forbidden-host list wins over the allow-list.

    A mistyped allow-list must not be able to open a remote database.
    """
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{NEON_HOST}:5432/{LOCAL_DB}"),
            databases=LOCAL_DB,
            hosts=f"{LOCAL_HOSTS},{NEON_HOST}",
        )
    assert "remote database host" in str(info.value)


def test_a_host_that_is_not_on_the_allow_list_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/{LOCAL_DB}"),
            hosts="localhost",
        )
    assert "not listed in ASALA_BACKUP_ALLOWED_HOSTS" in str(info.value)


def test_a_url_without_a_host_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(_url("postgresql:///"), databases=LOCAL_DB, hosts=LOCAL_HOSTS)
    assert "no host" in str(info.value)


def test_a_url_without_a_database_is_refused():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/"),
            databases=LOCAL_DB,
            hosts=LOCAL_HOSTS,
        )
    assert "no database name" in str(info.value)


# ---- nothing private is ever in a refusal message -----------------------------------------------


def test_no_refusal_message_contains_the_password():
    """Every refusal path must not leak the password."""
    cases = [
        (f"postgresql://postgres:{SECRET}@{NEON_HOST}:5432/{LOCAL_DB}", LOCAL_DB, LOCAL_HOSTS),
        (f"postgresql://postgres:{SECRET}@{POOLED_HOST}:5432/{LOCAL_DB}", LOCAL_DB, LOCAL_HOSTS),
        (f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/other_db", LOCAL_DB, LOCAL_HOSTS),
        (f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/{LOCAL_DB}", "", LOCAL_HOSTS),
        (f"postgresql://postgres:{SECRET}@{LOCAL_HOST}:5432/{LOCAL_DB}", LOCAL_DB, ""),
    ]
    for raw, databases, hosts in cases:
        with pytest.raises(BackupTargetRefused) as info:
            _resolve(_url(raw), databases=databases, hosts=hosts)
        message = str(info.value)
        assert SECRET not in message, f"The password leaked in: {message}"
        assert "postgresql://" not in message, f"The URL leaked in: {message}"


def test_no_refusal_message_contains_the_username():
    with pytest.raises(BackupTargetRefused) as info:
        _resolve(
            _url(f"postgresql://backupuser:{SECRET}@{LOCAL_HOST}:5432/other_db"),
            databases=LOCAL_DB,
        )
    assert "backupuser" not in str(info.value)
