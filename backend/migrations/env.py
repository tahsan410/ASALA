"""Alembic environment.

- Offline mode (`alembic upgrade head --sql`) needs no database and no secrets: it only renders SQL.
- Online mode goes through the safety gate in `migrations/guard.py`: the target must be a
  local disposable database, an authorized Neon scratch branch, or an authorized production
  database, and the connected database's identity is confirmed before any DDL runs.
- `target_metadata` is the CURRENT models, for `alembic revision --autogenerate` of FUTURE migrations only.
  Revision 0001 itself uses a frozen snapshot (migrations/snapshots/v0001).
"""
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.models import Base
from migrations.guard import resolve_configured_target, verify_connected_database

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
    # The safety gate. Every rule is checked BEFORE a connection is opened,
    # so an unauthorized target never even connects. See migrations/guard.py.
    target = resolve_configured_target()
    url = target.url
    engine = create_engine(url, poolclass=pool.NullPool, connect_args={"connect_timeout": 10})
    with engine.connect() as connection:
        # The identity of the connected database is confirmed before any DDL
        # runs, so a URL that points somewhere else is caught before it is
        # changed.
        verify_connected_database(connection, target.database)
        # The check above is a read, and SQLAlchemy 2 opens an implicit
        # transaction for it. That transaction must be closed before Alembic
        # takes over: while a transaction is already open, `begin_transaction()`
        # below becomes a no-op, so the migration would never be committed and
        # Alembic would report success while the DDL was discarded.
        connection.rollback()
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
