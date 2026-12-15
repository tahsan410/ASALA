from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (prefix ASALA_)."""

    model_config = SettingsConfigDict(env_prefix="ASALA_", env_file=".env", extra="ignore")

    app_env: str = "development"  # "production" disables the interactive API docs
    cors_allowed_origins: str = "http://localhost:5173"  # comma-separated list
    database_url: SecretStr | None = None  # ASALA_DATABASE_URL, never printed or logged
    migration_database_url: SecretStr | None = None  # ASALA_MIGRATION_DATABASE_URL: DIRECT (non-pooled) Neon URL, migrations only
    cloudinary_cloud_name: str | None = None  # ASALA_CLOUDINARY_CLOUD_NAME (public)
    # Cloudinary API credentials. Server-side only: never sent to the browser.
    cloudinary_api_key: SecretStr | None = None  # ASALA_CLOUDINARY_API_KEY
    cloudinary_api_secret: SecretStr | None = None  # ASALA_CLOUDINARY_API_SECRET
    cloudinary_upload_folder: str = "asala/products"  # ASALA_CLOUDINARY_UPLOAD_FOLDER
    # Where customers send the advance payment. Public phone numbers, shown on the checkout page.
    bkash_number: str | None = None  # ASALA_BKASH_NUMBER
    nagad_number: str | None = None  # ASALA_NAGAD_NUMBER
    # Admin login (Gate 0 of M5).
    admin_totp_issuer: str = "ASALA"  # ASALA_ADMIN_TOTP_ISSUER
    # Server-side key that encrypts the TOTP secrets in staff_mfa_credentials.
    admin_totp_secret_key: SecretStr | None = None  # ASALA_ADMIN_TOTP_SECRET_KEY
    admin_session_ttl_minutes: int = 480  # ASALA_ADMIN_SESSION_TTL_MINUTES
    admin_max_login_failures: int = 5  # ASALA_ADMIN_MAX_LOGIN_FAILURES
    admin_lockout_minutes: int = 15  # ASALA_ADMIN_LOCKOUT_MINUTES
    # The server-side pepper that is mixed into the hash of a client address
    # before it is written to the tracking_failures table. It is what stops a
    # database dump from being brute-forced back into customer IP addresses:
    # a bare SHA-256 of an IPv4 address is fast to compute and the IPv4 space
    # is small.
    #
    # It lives ONLY in the environment (the Render secret, and the local
    # gitignored backend/.env). It is never stored in the database, never
    # committed, and never written to a log line or an error message.
    #
    # The tracking endpoint refuses to answer when it is missing, rather than
    # falling back to an unpeppered hash. See docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md.
    tracking_pepper: SecretStr | None = None  # ASALA_TRACKING_PEPPER
    # The pepper that was in use before the last rotation. During the overlap
    # the counts are read under BOTH peppers, so no counter is reset.
    tracking_pepper_previous: SecretStr | None = None  # ASALA_TRACKING_PEPPER_PREVIOUS
    # The keyed HMAC secret for the order-number hash. A plain SHA-256 of an
    # order number is trivially reversible: the order numbers are small
    # sequential numbers, so a table dump can be brute-forced back into every
    # order the customer ever looked up. A keyed HMAC cannot be, because the
    # key never leaves the server.
    #
    # It lives ONLY in the environment and is NEVER stored in the database.
    tracking_hmac_secret: SecretStr | None = None  # ASALA_TRACKING_HMAC_SECRET
    # The secret that was in use before the last rotation. During the overlap
    # the counters are read under BOTH secrets, so no counter is reset.
    tracking_hmac_secret_previous: SecretStr | None = None  # ASALA_TRACKING_HMAC_SECRET_PREVIOUS
    # How long a failed tracking attempt is kept before it is deleted, in
    # hours. It may never be shorter than the 15-minute rate-limit window,
    # because a row deleted early is a row the counters can no longer see.
    # The cleanup itself lives in app/tracking_retention.py.
    tracking_retention_hours: int = 24  # ASALA_TRACKING_RETENTION_HOURS
    # The public tracking endpoint is DISABLED until the owner turns it on.
    # It stays off while the cleanup is not yet running in production.
    tracking_enabled: bool = False  # ASALA_TRACKING_ENABLED
    # The ONLY database the owner-only admin commands may write to (scratch or local).
    admin_bootstrap_database_url: SecretStr | None = None  # ASALA_ADMIN_BOOTSTRAP_DATABASE_URL
    admin_bootstrap_allowed_database: str = ""  # ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE (comma separated names)
    # The migration safety gate (see migrations/guard.py and docs/MIGRATIONS.md).
    # The exact database name a migration may touch. Comma separated.
    migration_allowed_database: str = ""  # ASALA_MIGRATION_ALLOWED_DATABASE
    # The authorization for a Neon SCRATCH branch, as "host=database". It names
    # the exact target, so it cannot be reused for another database, and it
    # never authorizes production.
    migration_scratch_authorization: str = ""  # ASALA_MIGRATION_SCRATCH_AUTHORIZATION
    # The authorization for the PRODUCTION Neon database, as "host=database".
    # It names the exact target, so it cannot be reused for another database.
    migration_production_authorization: str = ""  # ASALA_MIGRATION_PRODUCTION_AUTHORIZATION
    # The host that IS production. It is declared explicitly, so a scratch
    # authorization can never open it: the two are never confused, whatever
    # the branch happens to be called.
    migration_production_host: str = ""  # ASALA_MIGRATION_PRODUCTION_HOST

    # The LOCAL-ONLY backup tooling (Phase 1). See docs/BACKUP_OPERATIONS.md
    # and app/backup/guard.py.
    #
    # The backup URL has its OWN variable and is NEVER taken from
    # ASALA_DATABASE_URL: the application URL is exactly the one that points
    # at production, so an implicit fallback would be the whole accident this
    # gate exists to prevent.
    backup_database_url: SecretStr | None = None  # ASALA_BACKUP_DATABASE_URL
    # The exact database name a backup may read. Comma separated.
    backup_allowed_database: str = ""  # ASALA_BACKUP_ALLOWED_DATABASE
    # The exact LOCAL hosts a backup may read. Comma separated. Empty means
    # every target is refused.
    backup_allowed_hosts: str = ""  # ASALA_BACKUP_ALLOWED_HOSTS
    # The age PUBLIC recipient key the artifact is encrypted to. It cannot
    # decrypt anything, so it is safe to store as a repository secret.
    backup_age_recipient: str = ""  # ASALA_BACKUP_AGE_RECIPIENT
    # Absolute paths to the external programs, when they are not on PATH.
    backup_pg_dump_bin: str = ""  # ASALA_BACKUP_PG_DUMP_BIN
    backup_pg_restore_bin: str = ""  # ASALA_BACKUP_PG_RESTORE_BIN
    backup_age_bin: str = ""  # ASALA_BACKUP_AGE_BIN
    # The PostgreSQL client major version to use, e.g. "16". Empty means the
    # newest installed client wins, which is the historical behaviour.
    #
    # A machine can have several clients installed side by side, and the
    # newest one is not necessarily the one that matches the server. When
    # this is set, BOTH pg_dump and pg_restore must be that version. If the
    # pinned version is not installed the run is REFUSED - never a fallback
    # to a different version, because a fallback would defeat the pin.
    backup_pg_client_version: str = ""  # ASALA_BACKUP_PG_CLIENT_VERSION
    # The exact database name a RESTORE may write to. Comma separated. Empty
    # means "fall back to ASALA_BACKUP_ALLOWED_DATABASE".
    #
    # A restore WRITES to its target, so the target needs its own gate. It is
    # normally a different database from the one that was backed up - a
    # disposable target - and it is never taken from ASALA_DATABASE_URL.
    backup_restore_allowed_database: str = ""  # ASALA_BACKUP_RESTORE_ALLOWED_DATABASE
    # The exact LOCAL hosts a RESTORE may write to. Comma separated. Empty
    # means "fall back to ASALA_BACKUP_ALLOWED_HOSTS". A remote host is
    # refused even when it is listed here.
    backup_restore_allowed_hosts: str = ""  # ASALA_BACKUP_RESTORE_ALLOWED_HOSTS

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
