"""The public tracking rate limit: the table of failed tracking attempts.

Added in migration 0005_tracking_rate_limit.

The public tracking endpoint lets a guest look up an order with the order
number and the phone. Without a limit it is a free oracle, so the endpoint
counts its failures and refuses when there have been too many. This module is
the storage for that count.

**The table holds only keyed hashes.** It never holds an order number, a
phone number or a client address:

* `identifier_hash` is a keyed **HMAC-SHA-256** of the order number and the
  phone together, under `ASALA_TRACKING_HMAC_SECRET`. It is what the
  per-identifier limit counts.
* `order_number_hash` is a keyed **HMAC-SHA-256** of the order number alone,
  so the rows of one order can be found without the order number ever being
  stored.
* `address_hash` is the **peppered** SHA-256 of the client address. The pepper
  is a server-side secret (`ASALA_TRACKING_PEPPER`) that lives only in the
  deployment environment, so a leaked copy of this table cannot be
  brute-forced back into customer addresses. It is NULL when the client sent
  no address at all.

**Why a keyed HMAC and not a plain SHA-256.** The order numbers are small
sequential numbers and the phone numbers are Bangladeshi numbers, so both
spaces are small enough to enumerate. A plain SHA-256 could be brute-forced
back into the exact orders and phones that were being looked up. An HMAC
needs the key, and the key never leaves the server.

Both HMAC-SHA-256 and SHA-256 produce 32 bytes, stored as 64 hex characters,
so the columns are `char(64)`.

**This table is a log, not history.** Unlike `orders` and `payments`, its rows
are meant to disappear: a later retention job deletes the ones that have
aged out. It is therefore deliberately NOT in `policy.NEVER_DELETE_TABLES`
and carries no no-delete trigger.

The retention requirement is mandatory before production deployment, but the
cleanup mechanism is a separate piece of work and is not part of migration
0005. See `docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md` section 5.
"""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, uuid_pk


class TrackingFailure(Base):
    """One failed attempt to look up an order."""

    __tablename__ = "tracking_failures"

    id: Mapped[uuid.UUID] = uuid_pk()
    # The SHA-256 of the order number and the phone together. Never NULL.
    identifier_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # The peppered SHA-256 of the client address. NULL when there was no address.
    address_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The SHA-256 of the order number alone.
    order_number_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    failed_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("length(btrim(identifier_hash)) = 64", name="identifier_hash_length"),
        CheckConstraint(
            "address_hash IS NULL OR length(btrim(address_hash)) = 64", name="address_hash_length"
        ),
        CheckConstraint("length(btrim(order_number_hash)) = 64", name="order_number_hash_length"),
    )


# The per-identifier count: "how many failures does this identifier have in
# the last fifteen minutes". The index leads with the hash and follows with
# the time, so the count is an index range scan.
Index("ix_tracking_failures_identifier_time", TrackingFailure.identifier_hash, TrackingFailure.failed_at)

# The per-address count, in the same way.
Index("ix_tracking_failures_address_time", TrackingFailure.address_hash, TrackingFailure.failed_at)


__all__ = ["TrackingFailure"]
