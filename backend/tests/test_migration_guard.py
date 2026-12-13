"""The migration safety gate (migrations/guard.py).

Every Alembic run that connects goes through this gate. The tests below prove
the gate is closed unless the target is authorized, and that it is closed
BEFORE a connection is opened, so an unauthorized target is never touched.

The three target kinds:

* a local disposable database, allowed only by an exact allow-list entry;
* a Neon scratch branch, allowed only by an exact allow-list entry AND a
  scratch authorization that names the exact host and database;
* the production Neon database, allowed only by an exact allow-list entry AND
  a production authorization that names the exact host and database.

Nothing here connects to a database.
"""
import pytest
from sqlalchemy.engine import make_url

from migrations.guard import (
    MigrationTargetRefused,
    describe_target,
    resolve_configured_target,
    resolve_target,
)

LOCAL_HOST = "127.0.0.1"
# Synthetic host names. The real production host must never appear in the
# repository, and a fixture that named it would also be misleading: these
# tests never connect to Neon.
PRODUCTION_HOST = "ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech"
SCRATCH_HOST = "ep-quiet-river-a1b2c3d4.c-4.ap-southeast-1.aws.neon.tech"
POOLED_HOST = "ep-production-fixture0000-pooler.c-4.ap-southeast-1.aws.neon.tech"


def _url(host: str, database: str = "asala_scratch"):
    return make_url(f"postgresql://user:supersecret@{host}:5432/{database}")


def _resolve(host: str, *, database: str = "asala_scratch", allowed="asala_scratch",
             scratch="", production="", production_host=""):
    return resolve_target(
        url=_url(host, database),
        allowed_databases=allowed,
        scratch_authorization=scratch,
        production_authorization=production,
        production_host_setting=production_host,
    )


# ---- a local disposable database ---------------------------------------------------------------


def test_a_local_database_on_the_allow_list_is_accepted():
    target = _resolve(LOCAL_HOST)
    assert target.database == "asala_scratch"
    assert target.is_production is False
    assert target.is_scratch is False


def test_a_local_database_needs_no_authorization():
    """A local disposable database is disposable. The allow-list is enough."""
    target = _resolve(LOCAL_HOST, scratch="", production="")
    assert target.is_production is False


def test_a_local_database_that_is_not_on_the_allow_list_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(LOCAL_HOST, database="asala_production", allowed="asala_scratch")
    assert "not listed" in str(info.value)


def test_an_empty_allow_list_refuses_everything():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(LOCAL_HOST, allowed="")
    assert "ASALA_MIGRATION_ALLOWED_DATABASE" in str(info.value)


def test_the_allow_list_matches_the_exact_database_name_only():
    """A prefix or a substring of the name is not the name."""
    with pytest.raises(MigrationTargetRefused):
        _resolve(LOCAL_HOST, database="asala_scratch_two", allowed="asala_scratch")
    with pytest.raises(MigrationTargetRefused):
        _resolve(LOCAL_HOST, database="scratch", allowed="asala_scratch")


def test_the_allow_list_accepts_several_exact_names():
    target = _resolve(LOCAL_HOST, database="asala_other", allowed="asala_scratch,asala_other")
    assert target.database == "asala_other"


# ---- a pooled connection is never a migration target -------------------------------------------


def test_a_pooled_host_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(POOLED_HOST, database="neondb", allowed="neondb")
    assert "pooled" in str(info.value)


def test_a_pooled_host_is_refused_even_with_a_production_authorization():
    """The pooled refusal comes first: no authorization can unlock it."""
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            POOLED_HOST,
            database="neondb",
            allowed="neondb",
            production=f"{POOLED_HOST}=neondb",
        )
    assert "pooled" in str(info.value)


def test_a_pooled_local_host_is_refused_too():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve("db-pooler.internal.example.com", database="asala_scratch")
    assert "pooled" in str(info.value)


# ---- a Neon scratch branch ---------------------------------------------------------------------


def test_a_neon_host_without_any_authorization_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(SCRATCH_HOST, database="asala_scratch", production_host=PRODUCTION_HOST)
    assert "not authorized" in str(info.value)


def test_a_neon_host_with_a_scratch_authorization_for_the_exact_target_is_accepted():
    target = _resolve(
        SCRATCH_HOST,
        database="asala_scratch",
        scratch=f"{SCRATCH_HOST}=asala_scratch",
        production_host=PRODUCTION_HOST,
    )
    assert target.is_scratch is True
    assert target.is_production is False


def test_a_neon_host_needs_the_production_host_to_be_declared():
    """Without the declaration the guard cannot classify the target, so it refuses.

    This is the fail-closed choice: rather than guess, it refuses every Neon
    host. So a scratch key can never open an undeclared host, which is
    exactly how production was opened before.
    """
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(SCRATCH_HOST, database="asala_scratch", scratch=f"{SCRATCH_HOST}=asala_scratch")
    assert "ASALA_MIGRATION_PRODUCTION_HOST" in str(info.value)


def test_the_hostname_alone_does_not_authorize_anything():
    """A branch that says 'scratch' in its name proves nothing.

    The authorization must name the host and the database. A host that merely
    contains the word is refused.
    """
    looks_like_scratch = "ep-scratch-branch.c-4.ap-southeast-1.aws.neon.tech"
    with pytest.raises(MigrationTargetRefused):
        _resolve(looks_like_scratch, database="asala_scratch", production_host=PRODUCTION_HOST)
    with pytest.raises(MigrationTargetRefused):
        _resolve(
            looks_like_scratch,
            database="asala_scratch",
            scratch=f"{looks_like_scratch}=asala_other",
            production_host=PRODUCTION_HOST,
        )


def test_a_scratch_authorization_for_another_database_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            SCRATCH_HOST,
            database="asala_scratch",
            scratch=f"{SCRATCH_HOST}=asala_other",
            production_host=PRODUCTION_HOST,
        )
    assert "not authorized" in str(info.value)


def test_a_scratch_authorization_for_another_host_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            SCRATCH_HOST,
            database="asala_scratch",
            scratch=f"{PRODUCTION_HOST}=asala_scratch",
            production_host=PRODUCTION_HOST,
        )
    assert "not authorized" in str(info.value)


def test_a_stale_scratch_authorization_is_refused():
    """An authorization left over from an earlier branch must not carry over."""
    with pytest.raises(MigrationTargetRefused):
        _resolve(
            SCRATCH_HOST,
            database="asala_scratch",
            scratch="ep-old-branch.example.neon.tech=asala_scratch",
            production_host=PRODUCTION_HOST,
        )


def test_a_scratch_authorization_never_authorizes_production():
    """The whole point: the scratch key cannot open the production database.

    The production host is declared separately, so this holds even when the
    production authorization is not set at all.
    """
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            PRODUCTION_HOST,
            database="neondb",
            allowed="neondb",
            scratch=f"{PRODUCTION_HOST}=neondb",
            production_host=PRODUCTION_HOST,
        )
    assert "production host" in str(info.value)


# ---- the production Neon database ----------------------------------------------------------------


def test_the_production_host_without_any_authorization_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(PRODUCTION_HOST, database="neondb", allowed="neondb", production_host=PRODUCTION_HOST)
    assert "production host" in str(info.value)


def test_the_production_host_with_a_production_authorization_for_the_exact_target_is_accepted():
    target = _resolve(
        PRODUCTION_HOST,
        database="neondb",
        allowed="neondb",
        production=f"{PRODUCTION_HOST}=neondb",
        production_host=PRODUCTION_HOST,
    )
    assert target.is_production is True
    assert target.is_scratch is False


def test_a_non_empty_production_authorization_is_not_enough():
    """Requirement: a merely non-empty variable must NOT authorize production.

    It has to name the exact host and database.
    """
    for value in (
        "yes",
        "1",
        "true",
        "authorized",
        "production",
        f"{PRODUCTION_HOST}",
        "=neondb",
        f"{PRODUCTION_HOST}=",
        "neondb",
    ):
        with pytest.raises(MigrationTargetRefused):
            _resolve(
                PRODUCTION_HOST,
                database="neondb",
                allowed="neondb",
                production=value,
                production_host=PRODUCTION_HOST,
            )


def test_a_production_authorization_for_another_database_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            PRODUCTION_HOST,
            database="neondb",
            allowed="neondb",
            production=f"{PRODUCTION_HOST}=other",
            production_host=PRODUCTION_HOST,
        )
    assert "production host" in str(info.value)


def test_a_production_authorization_for_another_host_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            PRODUCTION_HOST,
            database="neondb",
            allowed="neondb",
            production=f"{SCRATCH_HOST}=neondb",
            production_host=PRODUCTION_HOST,
        )
    assert "production host" in str(info.value)


def test_the_production_host_also_needs_the_allow_list():
    """The authorization alone is not enough: the database must be listed too."""
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            PRODUCTION_HOST,
            database="neondb",
            allowed="asala_scratch",
            production=f"{PRODUCTION_HOST}=neondb",
            production_host=PRODUCTION_HOST,
        )
    assert "not listed" in str(info.value)


def test_a_scratch_authorization_does_not_conflict_with_a_production_one():
    """They may both be set, as long as they name different hosts."""
    target = _resolve(
        PRODUCTION_HOST,
        database="neondb",
        allowed="neondb",
        scratch=f"{SCRATCH_HOST}=asala_scratch",
        production=f"{PRODUCTION_HOST}=neondb",
        production_host=PRODUCTION_HOST,
    )
    assert target.is_production is True


def test_a_scratch_authorization_for_the_production_host_is_refused():
    """Both authorizations naming the same host is a conflict: refuse it."""
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            PRODUCTION_HOST,
            database="neondb",
            allowed="neondb",
            scratch=f"{PRODUCTION_HOST}=neondb",
            production=f"{PRODUCTION_HOST}=neondb",
            production_host=PRODUCTION_HOST,
        )
    assert "conflict" in str(info.value)


# ---- targets that are neither local nor Neon -----------------------------------------------------


def test_an_unknown_host_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve("db.internal.example.com", database="asala_scratch")
    assert "neither a local host nor a Neon host" in str(info.value)


def test_a_target_without_a_host_is_refused():
    url = make_url("postgresql://user:supersecret@/asala_scratch")
    with pytest.raises(MigrationTargetRefused) as info:
        resolve_target(
            url=url,
            allowed_databases="asala_scratch",
            scratch_authorization="",
            production_authorization="",
        )
    assert "no host" in str(info.value)


def test_a_target_without_a_database_is_refused():
    url = make_url(f"postgresql://user:supersecret@{LOCAL_HOST}:5432/")
    with pytest.raises(MigrationTargetRefused) as info:
        resolve_target(
            url=url,
            allowed_databases="asala_scratch",
            scratch_authorization="",
            production_authorization="",
        )
    assert "no database name" in str(info.value)


def test_an_unusable_database_name_is_refused():
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(LOCAL_HOST, database="A" * 100, allowed="A" * 100)
    assert "not usable" in str(info.value)


# ---- the configuration itself -------------------------------------------------------------------


def test_a_missing_url_is_refused(monkeypatch):
    from app.config import get_settings

    # The settings model reads the local `.env` as well as the environment, so
    # the variable is emptied rather than unset: that is what an operator who
    # blanks it actually gets.
    monkeypatch.setenv("ASALA_MIGRATION_DATABASE_URL", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(MigrationTargetRefused) as info:
            resolve_configured_target()
        assert "ASALA_MIGRATION_DATABASE_URL" in str(info.value)
    finally:
        get_settings.cache_clear()


def test_a_malformed_url_is_refused(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("ASALA_MIGRATION_DATABASE_URL", "mysql://user:supersecret@localhost/asala_scratch")
    get_settings.cache_clear()
    try:
        with pytest.raises(MigrationTargetRefused):
            resolve_configured_target()
    finally:
        get_settings.cache_clear()


def test_a_pooled_url_in_the_configuration_is_refused(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv(
        "ASALA_MIGRATION_DATABASE_URL",
        f"postgresql://user:supersecret@{POOLED_HOST}:5432/neondb",
    )
    monkeypatch.setenv("ASALA_MIGRATION_ALLOWED_DATABASE", "neondb")
    get_settings.cache_clear()
    try:
        with pytest.raises(MigrationTargetRefused) as info:
            resolve_configured_target()
        assert "pooled" in str(info.value)
    finally:
        get_settings.cache_clear()


def test_the_production_url_in_the_configuration_is_refused_without_an_authorization(monkeypatch):
    """This is the exact configuration that caused the incident.

    The local .env points ASALA_MIGRATION_DATABASE_URL at production. With no
    authorization the gate refuses it, before anything connects.
    """
    from app.config import get_settings

    monkeypatch.setenv(
        "ASALA_MIGRATION_DATABASE_URL",
        f"postgresql://user:supersecret@{PRODUCTION_HOST}:5432/neondb",
    )
    monkeypatch.setenv("ASALA_MIGRATION_ALLOWED_DATABASE", "neondb")
    monkeypatch.delenv("ASALA_MIGRATION_SCRATCH_AUTHORIZATION", raising=False)
    monkeypatch.delenv("ASALA_MIGRATION_PRODUCTION_AUTHORIZATION", raising=False)
    monkeypatch.delenv("ASALA_MIGRATION_PRODUCTION_HOST", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(MigrationTargetRefused) as info:
            resolve_configured_target()
        assert "ASALA_MIGRATION_PRODUCTION_HOST" in str(info.value)
    finally:
        get_settings.cache_clear()


def test_the_production_url_in_the_configuration_is_refused_with_a_scratch_key(monkeypatch):
    """A scratch key in the environment does not open the production database.

    This is the case that got through during development of this guard: with
    the production host undeclared, a scratch key was enough.
    """
    from app.config import get_settings

    monkeypatch.setenv(
        "ASALA_MIGRATION_DATABASE_URL",
        f"postgresql://user:supersecret@{PRODUCTION_HOST}:5432/neondb",
    )
    monkeypatch.setenv("ASALA_MIGRATION_ALLOWED_DATABASE", "neondb")
    monkeypatch.setenv("ASALA_MIGRATION_SCRATCH_AUTHORIZATION", f"{PRODUCTION_HOST}=neondb")
    monkeypatch.delenv("ASALA_MIGRATION_PRODUCTION_AUTHORIZATION", raising=False)
    monkeypatch.setenv("ASALA_MIGRATION_PRODUCTION_HOST", PRODUCTION_HOST)
    get_settings.cache_clear()
    try:
        with pytest.raises(MigrationTargetRefused) as info:
            resolve_configured_target()
        assert "production host" in str(info.value)
    finally:
        get_settings.cache_clear()


# ---- nothing is ever printed ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "host,database,allowed,scratch,production",
    [
        (POOLED_HOST, "neondb", "neondb", "", ""),
        (PRODUCTION_HOST, "neondb", "neondb", "", ""),
        (SCRATCH_HOST, "asala_scratch", "asala_scratch", "", ""),
        (LOCAL_HOST, "asala_other", "asala_scratch", "", ""),
        ("db.internal.example.com", "asala_scratch", "asala_scratch", "", ""),
    ],
)
def test_no_refusal_message_leaks_a_password_or_a_url(host, database, allowed, scratch, production):
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(
            host,
            database=database,
            allowed=allowed,
            scratch=scratch,
            production=production,
        )
    message = str(info.value)
    assert "supersecret" not in message
    assert "postgresql://" not in message
    assert "://" not in message
    assert "password" not in message.lower()


def test_describe_target_never_shows_the_password():
    described = describe_target(_url(LOCAL_HOST))
    assert "supersecret" not in described
    assert "asala_scratch" in described


def test_the_database_name_is_named_in_a_refusal():
    """The operator has to be able to see WHICH target was refused."""
    with pytest.raises(MigrationTargetRefused) as info:
        _resolve(LOCAL_HOST, database="asala_other", allowed="asala_scratch")
    assert "asala_other" in str(info.value)
