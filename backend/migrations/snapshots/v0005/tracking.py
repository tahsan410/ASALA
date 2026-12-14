"""The public tracking rate limit as of revision 0005_tracking_rate_limit.

This is the v0004 schema unchanged, plus one table: `tracking_failures`, the
log of failed attempts at the public order tracking.

Everything else is the v0004 table, copied as it is, so the frozen snapshot
stays in step with the reviewed migration by construction.

The table holds only keyed hashes. It never holds an order number, a phone
number or a client address:

* `identifier_hash` is a keyed **HMAC-SHA-256** of the order number and the
  phone together, under `ASALA_TRACKING_HMAC_SECRET`.
* `order_number_hash` is a keyed **HMAC-SHA-256** of the order number alone.
* `address_hash` is the **peppered** SHA-256 of the client address, and it may
  be NULL when the client sent no address at all.

The HMAC is used because the order numbers and the phone numbers are small
enough to enumerate: a plain SHA-256 could be brute-forced back into the
exact orders and phones that were being looked up. Both HMAC-SHA-256 and
SHA-256 produce 32 bytes, stored as 64 hex characters, so the columns are
`char(64)`.

There is deliberately no foreign key (the failures belong to nobody) and no
no-delete trigger (this table is a log, and old attempts are meant to age
out). The retention requirement is mandatory before production deployment,
but the cleanup mechanism is a separate piece of work and is not part of
migration 0005.
"""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0004 import metadata as v0004_metadata
from migrations.snapshots.v0005.base import Base, uuid_pk


def _copy_unchanged_v0004_tables() -> None:
    """Copy every v0004 table into this snapshot's own MetaData.

    The copy keeps the reviewed columns, constraints and indexes. The one
    table that 0005 adds is declared below.
    """
    for _name, table in v0004_metadata.tables.items():
        table.to_metadata(Base.metadata)


_copy_unchanged_v0004_tables()


class TrackingFailure(Base):
    """One failed attempt to look up an order."""

    __tablename__ = "tracking_failures"

    id: Mapped[uuid.UUID] = uuid_pk()
    identifier_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    address_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    order_number_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    failed_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("length(btrim(identifier_hash)) = 64", name="identifier_hash_length"),
        CheckConstraint(
            "address_hash IS NULL OR length(btrim(address_hash)) = 64", name="address_hash_length"
        ),
        CheckConstraint("length(btrim(order_number_hash)) = 64", name="order_number_hash_length"),
    )


# The per-identifier count and the per-address count. Both lead with the hash
# and follow with the time, so a count inside the window is an index range
# scan.
Index("ix_tracking_failures_identifier_time", TrackingFailure.identifier_hash, TrackingFailure.failed_at)
Index("ix_tracking_failures_address_time", TrackingFailure.address_hash, TrackingFailure.failed_at)
