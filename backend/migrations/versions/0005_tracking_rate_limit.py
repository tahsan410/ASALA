"""The public tracking rate limit: the table of failed attempts.

This revision adds the storage that the public tracking endpoint needs to
count its failures.

**The problem.** The public tracking endpoint lets a guest look up an order
with the order number and the phone. Without a limit it is a free oracle: a
guest can walk through order numbers and phone guesses and find out which
orders exist. Phase 1 put the *rules* in place, in `app/tracking_rules.py`,
with no database at all: 5 failures per identifier per 15 minutes, and 100
failures per address per 15 minutes. This revision gives those rules somewhere
to count.

**The table.** One row per failed attempt. It holds only keyed hashes:

* `identifier_hash` is a **keyed HMAC-SHA-256** of the order number and the
  phone together, under the server-side secret `ASALA_TRACKING_HMAC_SECRET`.
  It is what the per-identifier limit counts.
* `order_number_hash` is a **keyed HMAC-SHA-256** of the order number alone,
  so the rows of one order can be found without the order number ever being in
  the table.
* `address_hash` is a **peppered SHA-256** of the client address. The pepper
  is a server-side secret (`ASALA_TRACKING_PEPPER`) that lives only in the
  deployment environment.

**Why a keyed HMAC and not a plain SHA-256.** A plain SHA-256 of an order
number is not really a secret. The order numbers are small sequential
numbers, and the phone numbers are Bangladeshi numbers, so both spaces are
small enough to enumerate: anyone holding a copy of this table could hash
every candidate and recover exactly which orders were being looked up, and
which phone numbers were being guessed. An HMAC needs the key, and the key
never leaves the server, so the same attack does not work. The address
carries a pepper for the same reason.

**The column lengths do not change.** HMAC-SHA-256 and SHA-256 both produce
32 bytes, and both are stored as 64 hex characters, so `char(64)` is still
the right type.

**What is deliberately NOT here.**

* **No raw address.** The client address is never written. Only the finished
  hash is.
* **No secret and no pepper.** This revision does not read, write, require or
  store the HMAC secret or the pepper. It creates columns for finished hashes
  and nothing more. The secrets are an application concern; the database only
  ever sees a hash.
* **No scheduler and no sweep.** The retention requirement is real and it is
  **mandatory before production deployment**, but the cleanup mechanism is a
  separate piece of work and is deliberately not in this revision. See
  `docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md` section 5.
* **No foreign key.** The failures belong to no customer, no order and no
  staff member. The whole point of the table is that it holds nothing that
  identifies anybody.
* **No no-delete trigger.** The opposite of `orders`, `payments` and
  `order_events`, which must never lose a row. This table is a log of
  attempts; old attempts are meant to disappear.

This revision creates one table and two indexes. It does not read, change or
delete any existing row, it does not touch the orders, the payments, the stock
or the catalogue, and it does not seed anything.
"""
from alembic import op

revision = "0005_tracking_rate_limit"
down_revision = "0004_rbac"
branch_labels = None
depends_on = None


# The hashes are 64 hex characters, which is what SHA-256 produces.
#
# `char(64)` is exactly that length. `text` would allow any length, and the
# CHECK constraint would then have to police it anyway. `char(64)` is the
# smaller, tidier type and it says what the column holds. `btrim` in the
# CHECK handles the blank padding that `char` adds.
CREATE_TRACKING_FAILURES = """
CREATE TABLE tracking_failures (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    identifier_hash char(64) NOT NULL,
    address_hash char(64),
    order_number_hash char(64) NOT NULL,
    failed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_tracking_failures PRIMARY KEY (id),
    CONSTRAINT ck_tracking_failures_identifier_hash_length
        CHECK (length(btrim(identifier_hash)) = 64),
    CONSTRAINT ck_tracking_failures_address_hash_length
        CHECK (address_hash IS NULL OR length(btrim(address_hash)) = 64),
    CONSTRAINT ck_tracking_failures_order_number_hash_length
        CHECK (length(btrim(order_number_hash)) = 64)
)
"""

# Two indexes, and only two.
#
# `ix_tracking_failures_identifier_time` serves the per-identifier count:
# "how many failures does this identifier have in the last fifteen minutes".
# The index leads with the hash and follows with the time, so the count is an
# index range scan and does not read the table.
#
# `ix_tracking_failures_address_time` serves the per-address count in the
# same way.
#
# There is deliberately NO index on `order_number_hash`. The per-identifier
# rows of one order are found through the identifier index, which already
# leads with the hash the application computed. An index here would be written
# on every failure and read rarely: a bad trade.
CREATE_INDEX_TRACKING_FAILURES = """
CREATE INDEX ix_tracking_failures_identifier_time
    ON tracking_failures (identifier_hash, failed_at)
"""

CREATE_INDEX_TRACKING_FAILURES_ADDRESS = """
CREATE INDEX ix_tracking_failures_address_time
    ON tracking_failures (address_hash, failed_at)
"""


def upgrade() -> None:
    op.execute(CREATE_TRACKING_FAILURES)
    op.execute(CREATE_INDEX_TRACKING_FAILURES)
    op.execute(CREATE_INDEX_TRACKING_FAILURES_ADDRESS)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_tracking_failures_address_time")
    op.execute("DROP INDEX IF EXISTS ix_tracking_failures_identifier_time")
    op.execute("DROP TABLE IF EXISTS tracking_failures")
