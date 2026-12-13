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

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
