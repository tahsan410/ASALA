"""Which database URL migrations may use (docs/DB_SCHEMA.md section 13).

Migrations run as the owner role over a DIRECT (non-pooled) connection. The pooled URL used
by the running API is never used for migrations, and no URL is ever stored in the repository.

This module only PARSES the URL. Whether the target may actually be migrated is decided by
`migrations/guard.py`, which applies the allow-list and the authorization rules. Keeping the
parsing here and the policy there is deliberate: the two do not drift apart.
"""
from typing import Any

from sqlalchemy.engine import URL

from app.db import normalize_database_url


class MigrationConfigError(RuntimeError):
    """The migration connection is missing or unsafe."""


def direct_migration_url(secret: Any) -> URL:
    if secret is None:
        raise MigrationConfigError(
            "Set ASALA_MIGRATION_DATABASE_URL (the DIRECT, non-pooled Neon connection string) in your local .env."
        )
    raw = secret.get_secret_value() if hasattr(secret, "get_secret_value") else str(secret)
    url = normalize_database_url(raw)
    if "-pooler" in (url.host or ""):
        raise MigrationConfigError(
            "ASALA_MIGRATION_DATABASE_URL points at a pooled (-pooler) host. Migrations need the direct connection."
        )
    return url
