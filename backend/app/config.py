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
    cloudinary_cloud_name: str | None = None  # ASALA_CLOUDINARY_CLOUD_NAME

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
