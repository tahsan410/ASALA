"""FROZEN snapshot of the schema as of revision 0001_initial_schema.

Never edit these files. Later schema changes are new Alembic revisions, so that
`alembic upgrade head` always rebuilds the same database from scratch.
"""
from migrations.snapshots.v0001 import audit, catalog, checkout, identity, inventory, orders, rewards, sales  # noqa: F401
from migrations.snapshots.v0001.base import Base
from migrations.snapshots.v0001.orders import order_number_seq

metadata = Base.metadata

__all__ = ["Base", "metadata", "order_number_seq"]
