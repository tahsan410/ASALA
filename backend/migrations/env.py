"""Alembic environment.

- Offline mode (`alembic upgrade head --sql`) needs no database and no secrets: it only renders SQL.
- Online mode uses ASALA_MIGRATION_DATABASE_URL (direct Neon connection, owner role) and refuses to run without it.
- `target_metadata` is the CURRENT models, for `alembic revision --autogenerate` of FUTURE migrations only.
  Revision 0001 itself uses a frozen snapshot (migrations/snapshots/v0001).
"""
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.config import get_settings
from app.models import Base
from migrations.connection import direct_migration_url

config = context.config
if config.config_file_name is not None and not config.attributes.get("skip_logging"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url="postgresql+psycopg://",  # dialect only; nothing connects
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = direct_migration_url(get_settings().migration_database_url)
    engine = create_engine(url, poolclass=pool.NullPool, connect_args={"connect_timeout": 10})
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            transaction_per_migration=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
