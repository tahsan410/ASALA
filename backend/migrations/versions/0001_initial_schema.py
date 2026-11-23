"""Initial schema: every approved table, index, constraint and foreign key (docs/DB_SCHEMA.md Revision 5.2).

Built from the FROZEN snapshot migrations/snapshots/v0001, so this revision never changes when the
application models evolve. DDL objects are executed with op.execute so the same code works online
and in offline (--sql) mode.

Downgrade drops every table, and therefore all data. It refuses to run if any financial or history
table contains rows: restore from a backup instead of downgrading a database that holds real data.
"""
from alembic import context, op
from sqlalchemy import text
from sqlalchemy.schema import CreateIndex, CreateSequence, CreateTable, DropSequence, DropTable

from migrations.snapshots import v0001

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

# Tables that must be empty before this revision may be downgraded (financial and history data).
GUARDED_TABLES = (
    "orders",
    "payments",
    "sales",
    "stock_movements",
    "inventory_lots",
    "ledger_entries",
    "audit_logs",
    "customers",
)


def upgrade() -> None:
    op.execute(CreateSequence(v0001.order_number_seq))
    tables = v0001.metadata.sorted_tables  # parents before children
    for table in tables:
        op.execute(CreateTable(table))
    for table in tables:
        for index in sorted(table.indexes, key=lambda i: i.name):
            op.execute(CreateIndex(index))


def downgrade() -> None:
    if not context.is_offline_mode():
        connection = op.get_bind()
        for name in GUARDED_TABLES:
            count = connection.execute(text(f"SELECT count(*) FROM {name}")).scalar_one()
            if count:
                raise RuntimeError(
                    f"Refusing to downgrade 0001: table {name} contains {count} row(s). "
                    "Restore from a backup instead of dropping a database that holds real data."
                )
    for table in reversed(v0001.metadata.sorted_tables):  # children before parents
        op.execute(DropTable(table))
    op.execute(DropSequence(v0001.order_number_seq))
