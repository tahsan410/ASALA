"""Which database a migration may touch.

This module is the safety gate for every Alembic run that connects. It exists
because of the incident in `docs/INCIDENT_0004_RBAC_PRODUCTION.md`: Alembic
took its target from `ASALA_MIGRATION_DATABASE_URL` and reached the
production Neon database, because the only check on that path was "the URL is
set" and "the host is not pooled". A direct production host passes both.

The rules here are deliberately strict and they fail closed. Every check
happens BEFORE a connection is opened, and the connected database's identity
is checked again before any DDL runs.

The three kinds of target:

* **A local disposable database.** Allowed only when its exact name is on
  the allow-list. This is what the test suite and the CI workflow use.
* **A Neon scratch branch.** Allowed for pre-production testing, but it needs
  the exact database on the allow-list AND a separate scratch authorization.
  The hostname is never the control: a branch may be named anything, and a
  branch that merely says "scratch" in its name proves nothing. What proves
  something is an authorization that names the exact host and database.
* **The production Neon database.** Allowed only with the exact database on
  the allow-list AND a separate production authorization that names the exact
  host and database. A scratch authorization never authorizes production, and
  an authorization for one database never authorizes another.

A pooled (`-pooler`) connection is never a migration target: that is the API's
own connection string, and a migration does DDL that the API role may not do.

No message in this module ever contains a URL, a password or a secret. Only
the host and the database name are ever named, and even those are reported
only when refusing, so that the operator can see which target was rejected.
"""
import re
from dataclasses import dataclass

from sqlalchemy.engine import URL

from app.config import get_settings
from app.db import LOCAL_HOSTS

# Neon hostnames end in .neon.tech (or the older .neon.build shape).
NEON_HOST_SUFFIXES = (".neon.tech", ".neon.build")

# A database name that may be named at all.
DATABASE_NAME_PATTERN = re.compile(r"^[a-z0-9_]{3,63}$")


class MigrationTargetRefused(RuntimeError):
    """The migration target cannot be proven safe to migrate.

    Raised before a connection is opened, and again when the connected
    database turns out not to be the one that was configured.
    """


@dataclass(frozen=True)
class MigrationTarget:
    """A migration target that passed every check.

    `is_production` says which authorization was required. `is_scratch` says
    the target is a Neon branch that is not production.
    """

    url: URL
    database: str
    host: str
    is_production: bool
    is_scratch: bool


def _is_neon_host(host: str) -> bool:
    lowered = host.lower()
    return any(lowered.endswith(suffix) for suffix in NEON_HOST_SUFFIXES)


def _is_pooled_host(host: str) -> bool:
    return "-pooler" in host.lower()


def _allowed_databases(raw: str) -> set[str]:
    """The database names on the allow-list, lowercased."""
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def _parse_authorization(raw: str) -> tuple[str, str]:
    """Split an authorization into (host, database).

    The authorization names the host and the database it applies to, so that a
    stale or misdirected authorization cannot open the wrong target.
    """
    host, _, database = raw.partition("=")
    return host.strip().lower(), database.strip().lower()


def describe_target(url: URL) -> str:
    """A one-line description of the target. Never shows the password."""
    return f"host: {url.host}, database: {url.database}"


def resolve_target(
    *,
    url: URL,
    allowed_databases: str,
    scratch_authorization: str,
    production_authorization: str,
    production_host_setting: str = "",
) -> MigrationTarget:
    """Check the target against every rule. Raises before anything connects.

    The order is deliberate: the cheapest and most decisive checks come
    first, so a pooled production connection is refused before anybody starts
    thinking about authorizations.
    """
    host = (url.host or "").strip()
    database = (url.database or "").strip()

    if not host:
        raise MigrationTargetRefused("Refused: the migration target has no host.")
    if not database:
        raise MigrationTargetRefused("Refused: the migration target has no database name.")

    # A pooled connection is the API's own connection string. A migration does
    # DDL that the API role may not do, and a pooled endpoint cannot run it.
    if _is_pooled_host(host):
        raise MigrationTargetRefused(
            f"Refused: the target host '{host}' is a pooled (-pooler) host. That is the API's "
            "own connection string. Migrations need a direct connection."
        )

    if not DATABASE_NAME_PATTERN.match(database.lower()):
        raise MigrationTargetRefused(
            f"Refused: the target database name '{database}' is not usable."
        )

    allowed = _allowed_databases(allowed_databases)
    if not allowed:
        raise MigrationTargetRefused(
            "Refused: ASALA_MIGRATION_ALLOWED_DATABASE is not set. "
            "List the exact name of the database this migration may touch."
        )
    if database.lower() not in allowed:
        raise MigrationTargetRefused(
            f"Refused: the target database '{database}' is not listed in "
            "ASALA_MIGRATION_ALLOWED_DATABASE."
        )

    is_local = host.lower() in LOCAL_HOSTS
    is_neon = _is_neon_host(host)

    if is_local:
        # A local database needs the allow-list entry, which it has. It needs
        # no authorization: it is disposable by definition, and the live
        # identity check below still applies.
        return MigrationTarget(
            url=url,
            database=database,
            host=host,
            is_production=False,
            is_scratch=False,
        )

    if not is_neon:
        raise MigrationTargetRefused(
            f"Refused: the target host '{host}' is neither a local host nor a Neon host. "
            "Migrations may only use a local database, a Neon scratch branch or production."
        )

    # A Neon host. It is either scratch or production, and the two need
    # different authorizations. Which one it is comes from the authorizations
    # themselves, not from the hostname: a branch may be named anything.
    scratch_host, scratch_database = _parse_authorization(scratch_authorization)
    production_auth_host, production_auth_database = _parse_authorization(production_authorization)

    # The host that IS production is declared separately, and that declaration
    # is what makes "a scratch authorization never authorizes production" true.
    #
    # The declaration is REQUIRED for any Neon target to be opened at all.
    # Without it the guard cannot tell production from scratch, so it refuses
    # every Neon host rather than guess. That is the fail-closed choice: an
    # operator who has not declared which host is production cannot accidentally
    # open production with a scratch key.
    declared_production = (production_host_setting or "").strip().lower()
    if not declared_production:
        raise MigrationTargetRefused(
            "Refused: ASALA_MIGRATION_PRODUCTION_HOST is not set, so this Neon target cannot be "
            "classified as scratch or production. Declare which host is production before "
            "migrating any Neon target."
        )

    if host.lower() == declared_production:
        # The production host. Only the production authorization opens it, and
        # it has to name this exact host and database.
        if production_auth_host == host.lower() and production_auth_database == database.lower():
            if scratch_host and scratch_host == host.lower():
                raise MigrationTargetRefused(
                    "Refused: the scratch authorization names the same host as the production "
                    "authorization. The two authorizations conflict, so neither can be trusted."
                )
            return MigrationTarget(
                url=url,
                database=database,
                host=host,
                is_production=True,
                is_scratch=False,
            )
        raise MigrationTargetRefused(
            f"Refused: the target host '{host}' is the declared production host, so it needs "
            "ASALA_MIGRATION_PRODUCTION_AUTHORIZATION naming exactly that host and database. "
            "A scratch authorization never authorizes production."
        )

    # Not the production host, so it is a scratch branch. The scratch
    # authorization has to name this exact host and database.
    if scratch_host and scratch_database:
        if scratch_host == host.lower() and scratch_database == database.lower():
            return MigrationTarget(
                url=url,
                database=database,
                host=host,
                is_production=False,
                is_scratch=True,
            )

    # Neither authorization names this exact target. Say which one was
    # expected, so the operator can see that the authorization is stale or
    # aimed at a different database.
    raise MigrationTargetRefused(
        f"Refused: the target '{host}/{database}' is not authorized for a migration. "
        "A Neon target needs ASALA_MIGRATION_SCRATCH_AUTHORIZATION naming exactly that host "
        "and database, or ASALA_MIGRATION_PRODUCTION_AUTHORIZATION naming exactly that host "
        "and database. A scratch authorization never authorizes production."
    )


def verify_connected_database(connection, expected_database: str) -> None:
    """Confirm the connected database is the one that was configured.

    This runs after the connection is open but before any DDL, so a URL that
    silently points at a different database is caught before anything is
    changed there.
    """
    from sqlalchemy import text

    row = connection.execute(
        text("SELECT current_database() AS db, current_user AS usr")
    ).one()
    live_database = (row[0] or "").strip()
    if live_database.lower() != expected_database.strip().lower():
        raise MigrationTargetRefused(
            f"Refused: the connected database '{live_database}' is not the configured database "
            f"'{expected_database}'. The target cannot be verified."
        )


def resolve_configured_target() -> MigrationTarget:
    """Resolve the target from the environment and check it.

    This is what `migrations/env.py` calls. It reads the configuration, parses
    the URL and applies every rule, in that order, before anything connects.
    """
    from migrations.connection import direct_migration_url

    settings = get_settings()

    # An empty value is a missing value. The settings model reads the local
    # `.env` as well as the environment, so an operator who unsets the
    # variable in their shell can still end up with the `.env` value; an
    # explicitly empty value must not slip past as a target.
    raw_url = settings.migration_database_url
    raw_text = raw_url.get_secret_value() if hasattr(raw_url, "get_secret_value") else raw_url
    if raw_url is None or not str(raw_text or "").strip():
        raise MigrationTargetRefused(
            "Refused: ASALA_MIGRATION_DATABASE_URL is not set. "
            "Point it at a local or scratch database, never the production database."
        )

    try:
        url = direct_migration_url(settings.migration_database_url)
    except Exception as exc:  # noqa: BLE001 - re-raised as a refusal, without the URL
        raise MigrationTargetRefused(str(exc)) from exc

    return resolve_target(
        url=url,
        allowed_databases=settings.migration_allowed_database,
        scratch_authorization=settings.migration_scratch_authorization,
        production_authorization=settings.migration_production_authorization,
        production_host_setting=settings.migration_production_host,
    )