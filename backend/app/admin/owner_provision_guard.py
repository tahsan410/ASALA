"""Fail-closed target gate for the one-time production Owner command.

This is intentionally separate from ``db_guard``: the existing local/scratch
bootstrap guard remains unchanged, and this command has its own exact target
and one-time operator authorization.
"""
from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from app.db import normalize_database_url

_NEON_SUFFIXES = (".neon.tech", ".neon.build")
_DATABASE_PATTERN = re.compile(r"^[a-z0-9_]{3,63}$")
AUTHORIZATION_ENV = "ASALA_OWNER_PROVISION_AUTHORIZATION"


class ProvisionTargetRefused(RuntimeError):
    """The configured production target or one-time authorization is unsafe."""


@dataclass(frozen=True)
class ProvisionTarget:
    url: URL
    host: str
    database: str


def resolve_provision_target(env: dict[str, str] | None = None) -> ProvisionTarget:
    """Validate the dedicated direct URL against exact, separately supplied identity."""
    values = os.environ if env is None else env
    raw_url = values.get("ASALA_OWNER_PROVISION_DATABASE_URL", "").strip()
    expected_host = values.get("ASALA_OWNER_PROVISION_EXPECTED_HOST", "").strip().lower()
    expected_database = values.get("ASALA_OWNER_PROVISION_EXPECTED_DATABASE", "").strip()
    authorization = values.get(AUTHORIZATION_ENV, "")

    if not raw_url:
        raise ProvisionTargetRefused("Refused: ASALA_OWNER_PROVISION_DATABASE_URL is not set.")
    if not expected_host or not expected_database:
        raise ProvisionTargetRefused("Refused: the exact expected production host and database are required.")
    if not _DATABASE_PATTERN.fullmatch(expected_database):
        raise ProvisionTargetRefused("Refused: the expected production database name is not usable.")
    authorization_prefix = f"{expected_host}={expected_database}:"
    if not authorization.startswith(authorization_prefix) or len(authorization[len(authorization_prefix) :]) < 40:
        raise ProvisionTargetRefused(
            "Refused: a high-entropy provisioning authorization bound to the exact target is required."
        )

    try:
        url = normalize_database_url(raw_url)
    except Exception:  # noqa: BLE001 - never retain the connection URL in exception context
        raise ProvisionTargetRefused("Refused: the provisioning target is not a valid PostgreSQL URL.") from None

    host = (url.host or "").strip().lower()
    database = (url.database or "").strip()
    if not host.endswith(_NEON_SUFFIXES):
        raise ProvisionTargetRefused("Refused: Owner provisioning requires a Neon direct connection.")
    if "-pooler" in host:
        raise ProvisionTargetRefused("Refused: use the direct Neon endpoint, not a pooled endpoint.")
    if host != expected_host or database != expected_database:
        raise ProvisionTargetRefused("Refused: the URL host or database does not match the declared production target.")

    # Require certificate validation for the exact configured Neon hostname.
    url = url.update_query_dict({"sslmode": "verify-full"})
    return ProvisionTarget(url=url, host=host, database=database)


def verify_live_identity(target: ProvisionTarget, *, engine_factory=create_engine) -> object:
    """Connect read-only and confirm the server reports the expected database."""
    engine = None
    try:
        # Engine creation belongs inside the sanitized path too: a missing
        # driver or malformed driver option must not produce a raw traceback.
        engine = engine_factory(
            target.url,
            poolclass=None,
            connect_args={"connect_timeout": 10},
        )
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT current_database(), current_user, inet_server_addr()")
            ).one()
            live_database = (row[0] or "").strip()
            server_address = row[2]
            if live_database != target.database or server_address is None:
                raise ProvisionTargetRefused(
                    "Refused: the live server identity does not match the declared production database."
                )
        return engine
    except ProvisionTargetRefused:
        if engine is not None:
            try:
                engine.dispose()
            except Exception:  # noqa: BLE001 - disposal errors are not safe to display
                pass
        raise
    except Exception:  # noqa: BLE001 - driver exceptions can contain credentials
        if engine is not None:
            try:
                engine.dispose()
            except Exception:  # noqa: BLE001 - disposal errors are not safe to display
                pass
        raise ProvisionTargetRefused(
            "Refused: the production database identity could not be verified."
        ) from None


def authorization_matches(candidate: str, env: dict[str, str] | None = None) -> bool:
    """Compare the operator-entered one-time authorization without leaking it."""
    values = os.environ if env is None else env
    expected = values.get(AUTHORIZATION_ENV, "")
    return bool(expected) and hmac.compare_digest(candidate.strip(), expected)
