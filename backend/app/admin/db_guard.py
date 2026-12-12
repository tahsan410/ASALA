"""Which database the owner-only commands may touch.

`bootstrap_super_admin`, `create_admin`, `reset_mfa`, `find_orphan_assets` and
`cleanup_orphan_assets` write to the database, so they must never be able to
reach the production Neon database by accident.

`ASALA_APP_ENV` alone is not enough: this project's own local `.env` points at
Neon while `ASALA_APP_ENV` is `development`. The target is therefore verified
from the connection itself, and every check fails closed: if the target cannot
be proven safe, the command aborts before it writes anything.

The checks are, in order:
1. the app environment must not be `production`;
2. `ASALA_ADMIN_BOOTSTRAP_DATABASE_URL` must be set and parseable;
3. the host must not be a Neon host, unless it is explicitly marked as scratch;
4. the host must not be a pooled (`-pooler`) host: that is the API's own connection;
5. the database name must be listed in `ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE`;
6. the live server must confirm that same database name.
"""
import re

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from app.config import get_settings
from app.db import normalize_database_url

# Neon hostnames end in .neon.tech (or the older .neon.tech / .neon.build shapes).
NEON_HOST_SUFFIXES = (".neon.tech", ".neon.build")

# A host that is explicitly a scratch branch carries this marker.
SCRATCH_HOST_MARKER = "scratch"

# A database name that is allowed to be written to.
ALLOWED_DATABASE_PATTERN = re.compile(r"^[a-z0-9_]{3,63}$")


class UnsafeDatabaseTarget(RuntimeError):
    """The configured database target cannot be proven safe to write to."""


def _is_neon_host(host: str) -> bool:
    lowered = host.lower()
    return any(lowered.endswith(suffix) for suffix in NEON_HOST_SUFFIXES)


def _is_pooled_host(host: str) -> bool:
    return "-pooler" in host.lower()


def configured_target() -> URL:
    """The parsed bootstrap target URL. Raises UnsafeDatabaseTarget when it cannot be trusted."""
    settings = get_settings()

    if settings.app_env == "production":
        raise UnsafeDatabaseTarget(
            "Refused: ASALA_APP_ENV is 'production'. These commands are for a scratch database only."
        )

    secret = settings.admin_bootstrap_database_url
    if secret is None:
        raise UnsafeDatabaseTarget(
            "Refused: ASALA_ADMIN_BOOTSTRAP_DATABASE_URL is not set. "
            "Point it at a scratch or local database, never the production database."
        )

    raw = secret.get_secret_value() if hasattr(secret, "get_secret_value") else str(secret)
    try:
        url = normalize_database_url(raw)
    except ValueError as exc:
        raise UnsafeDatabaseTarget("Refused: ASALA_ADMIN_BOOTSTRAP_DATABASE_URL is not a PostgreSQL URL.") from exc

    host = url.host or ""
    database = url.database or ""

    if _is_neon_host(host) and SCRATCH_HOST_MARKER not in host.lower():
        raise UnsafeDatabaseTarget(
            f"Refused: the target host '{host}' is a Neon host. These commands may only use a "
            f"scratch database. Create a scratch branch whose host contains '{SCRATCH_HOST_MARKER}', "
            "or use a local PostgreSQL database."
        )

    if _is_pooled_host(host):
        raise UnsafeDatabaseTarget(
            f"Refused: the target host '{host}' is a pooled (-pooler) host, which is the API's own "
            "connection string. These commands may only use a direct scratch database."
        )

    allowed = settings.admin_bootstrap_allowed_database
    if not allowed:
        raise UnsafeDatabaseTarget(
            "Refused: ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE is not set. "
            "List the name of the scratch database these commands may write to."
        )
    allowed_names = {part.strip().lower() for part in allowed.split(",") if part.strip()}
    if database.lower() not in allowed_names:
        raise UnsafeDatabaseTarget(
            f"Refused: the target database '{database}' is not listed in "
            f"ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE ({allowed})."
        )
    if not ALLOWED_DATABASE_PATTERN.match(database.lower()):
        raise UnsafeDatabaseTarget(f"Refused: the target database name '{database}' is not usable.")

    return url


def assert_safe_target() -> tuple[URL, object]:
    """Verify the target and confirm it with the live server.

    Returns (url, engine). The engine is closed by the caller's `finally`.
    """
    url = configured_target()

    engine = create_engine(
        url,
        poolclass=None,
        connect_args={"connect_timeout": 10},
    )
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT current_database() AS db, current_user AS usr")
            ).one()
    except Exception as exc:  # noqa: BLE001 - the message must not carry the URL
        engine.dispose()
        raise UnsafeDatabaseTarget(
            "Refused: the bootstrap database could not be reached, so its identity cannot be verified."
        ) from exc

    live_database = (row[0] or "").strip()
    expected = (url.database or "").strip()
    if live_database.lower() != expected.lower():
        engine.dispose()
        raise UnsafeDatabaseTarget(
            f"Refused: the connected database '{live_database}' does not match the configured "
            f"database '{expected}'. The target cannot be verified."
        )

    return url, engine


def describe_target(url: URL) -> str:
    """A one-line description of the target for the console. Never shows the password."""
    return f"host: {url.host}, database: {url.database}"
