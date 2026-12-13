"""The database the owner-only commands may write to (M5).

These checks are what stops a mistyped environment variable from turning the
bootstrap command into a production database writer. No database is used: the
guard is checked before anything connects.
"""
import pytest

from app.admin import db_guard
from app.admin.db_guard import UnsafeDatabaseTarget, configured_target
from app.config import get_settings


@pytest.fixture(autouse=True)
def _clear_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _configure(monkeypatch, *, url=None, allowed="asala_scratch", app_env="development"):
    if url is not None:
        monkeypatch.setenv("ASALA_ADMIN_BOOTSTRAP_DATABASE_URL", url)
    monkeypatch.setenv("ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE", allowed)
    monkeypatch.setenv("ASALA_APP_ENV", app_env)
    get_settings.cache_clear()


def test_it_refuses_when_no_target_url_is_set(monkeypatch):
    monkeypatch.delenv("ASALA_ADMIN_BOOTSTRAP_DATABASE_URL", raising=False)
    _configure(monkeypatch, url=None)
    with pytest.raises(UnsafeDatabaseTarget) as info:
        configured_target()
    assert "ASALA_ADMIN_BOOTSTRAP_DATABASE_URL" in str(info.value)


def test_it_refuses_a_production_environment(monkeypatch):
    _configure(monkeypatch, url="postgresql://u:p@localhost:5432/asala_scratch", app_env="production")
    with pytest.raises(UnsafeDatabaseTarget) as info:
        configured_target()
    assert "production" in str(info.value)


def test_it_refuses_a_neon_host(monkeypatch):
    # A synthetic Neon host: the real production host must never appear in the
    # repository. The test only needs a host that the guard treats as Neon.
    _configure(monkeypatch, url="postgresql://u:p@ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech/neondb")
    with pytest.raises(UnsafeDatabaseTarget) as info:
        configured_target()
    assert "Neon" in str(info.value)


def test_it_refuses_a_pooled_host(monkeypatch):
    # A pooled host that is not a Neon host still reaches the pooled check.
    _configure(monkeypatch, url="postgresql://u:p@db-pooler.internal.example.com:5432/asala_scratch")
    with pytest.raises(UnsafeDatabaseTarget) as info:
        configured_target()
    assert "pooled" in str(info.value)


def test_a_neon_pooled_host_is_refused_too(monkeypatch):
    # Both checks refuse it; the Neon one is simply the first that fires.
    _configure(monkeypatch, url="postgresql://u:p@ep-x-pooler.c-4.ap-southeast-1.aws.neon.tech/neondb")
    with pytest.raises(UnsafeDatabaseTarget) as info:
        configured_target()
    assert "Refused" in str(info.value)


def test_it_refuses_a_database_that_is_not_on_the_allow_list(monkeypatch):
    _configure(monkeypatch, url="postgresql://u:p@localhost:5432/neondb", allowed="asala_scratch")
    with pytest.raises(UnsafeDatabaseTarget) as info:
        configured_target()
    assert "not listed" in str(info.value)


def test_it_refuses_when_the_allow_list_is_empty(monkeypatch):
    _configure(monkeypatch, url="postgresql://u:p@localhost:5432/asala_scratch", allowed="")
    with pytest.raises(UnsafeDatabaseTarget) as info:
        configured_target()
    assert "ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE" in str(info.value)


def test_it_refuses_a_url_that_is_not_postgresql(monkeypatch):
    _configure(monkeypatch, url="mysql://u:p@localhost/asala_scratch")
    with pytest.raises(UnsafeDatabaseTarget):
        configured_target()


def test_it_allows_a_local_scratch_database(monkeypatch):
    _configure(monkeypatch, url="postgresql://u:p@localhost:5432/asala_scratch", allowed="asala_scratch")
    url = configured_target()
    assert url.database == "asala_scratch"
    assert url.host == "localhost"


def test_it_allows_a_neon_host_that_is_marked_as_scratch(monkeypatch):
    _configure(
        monkeypatch,
        url="postgresql://u:p@ep-scratch-branch.c-4.ap-southeast-1.aws.neon.tech/asala_scratch",
        allowed="asala_scratch",
    )
    url = configured_target()
    assert url.database == "asala_scratch"


def test_the_guard_reports_the_target_without_the_password(monkeypatch):
    _configure(monkeypatch, url="postgresql://u:supersecret@localhost:5432/asala_scratch", allowed="asala_scratch")
    url = configured_target()
    described = db_guard.describe_target(url)
    assert "supersecret" not in described
    assert "asala_scratch" in described
