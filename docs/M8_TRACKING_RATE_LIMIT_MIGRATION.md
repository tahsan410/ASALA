# M8 — Public tracking rate limit: migration proposal and revision file

**Revision 5 — the two final security corrections are applied: the tracking
hashes are keyed HMACs, and the per-address threshold is monitoring-only.**

**Status: the revision file is written and verified LOCALLY. Not applied to any
shared or production database. Not committed. Not pushed.**

**This document exists on disk.** It is at
`docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md` (absolute path
`C:\dev\ASALA\docs\M8_TRACKING_RATE_LIMIT_MIGRATION.md`).

The **migration revision file now exists too**:
`backend/migrations/versions/0005_tracking_rate_limit.py`. It was written
after the owner's approval, and it has been applied to the disposable local
`asala_m8_test` and to a clean disposable local `asala_m8_verify` (which was
dropped afterwards). **Neon was not contacted, and no shared or production
database was touched.**

**A separate approval is still required before it is applied to any shared or
production database.**

---

## 0. What changed in revision 5

The owner accepted revision 4 and asked for two final security corrections
before Phase 3.

| The owner's correction | What it changed here |
|---|---|
| **1.** `identifier_hash` and `order_number_hash` used a plain SHA-256, which is enumerable because the order numbers are small sequential numbers and the phone numbers are Bangladeshi numbers. Replace them with **keyed HMAC-SHA-256** under server-side secrets. No raw phone number or order number may be stored. Design the key rotation so **existing rate-limit counters do not reset**. | §2.2 (the keyed hashes) now describes the HMAC design and the separate address pepper; §2.3 stays the peppered address hash; §6 now covers **both** rotations, and the HMAC secret rotation is a first-class procedure. `identifier_hash()`, `order_number_hash()`, `identifier_hashes()`, `order_number_hashes()`, `require_secret()` and `secret_rotation_readiness()` in `app/tracking_rules.py`. `ASALA_TRACKING_HMAC_SECRET` and `ASALA_TRACKING_HMAC_SECRET_PREVIOUS` in `app/config.py`. The DDL is unchanged: HMAC-SHA-256 and SHA-256 both produce 64 hex characters, so `char(64)` is still right. |
| **2.** The socket peer is a **shared Render proxy address**, so a hard block on the 100-failures-per-address threshold would let one attacker **lock every legitimate customer out of tracking their own order**. Do not enforce it as a global hard block. Keep the 5-failures-per-identifier hard limit. The shared address may be kept as a **monitoring/abuse signal**. Keep forwarded headers untrusted. Document how reliable client-IP enforcement could be enabled later. | §1 (the limits table) marks the per-address threshold as **monitoring-only**; §9A (the trusted-proxy investigation) states the denial-of-service reasoning and the three conditions that would have to hold before a per-address block could ever be reintroduced. `is_rate_limited()` now refuses **only** on the per-identifier count; `is_address_over_threshold()` and `RateLimitDecision.address_over_threshold` expose the address count as a signal that never blocks. |

### What revision 5 added on top of revision 4

| The correction | Where it now lives in the code | Proved by |
|---|---|---|
| The identifier and order-number hashes are **keyed HMAC-SHA-256** | `identifier_hash()`, `order_number_hash()` in `app/tracking_rules.py` | `test_a_different_secret_gives_a_different_hash`, `test_the_hash_cannot_be_reproduced_without_the_secret`, `test_the_order_number_hash_is_keyed_too` |
| The address pepper stays a **separate secret** | `address_hash()` still uses the pepper, not the HMAC key | `test_the_address_hash_is_stable_and_hides_the_address`, `test_a_rotation_does_not_change_the_identifier_hash` |
| **No raw phone or order number** is stored | The table holds only finished hashes | `test_the_hash_does_not_contain_the_order_number_or_the_phone`, `test_the_hash_never_contains_the_address_or_the_pepper` |
| A missing secret **fails closed** | `require_secret()` raises `TrackingSecretMissing` | `test_a_missing_secret_is_refused`, `test_an_empty_secret_is_refused`, `test_a_whitespace_secret_is_refused`, `test_a_missing_secret_is_refused_by_the_rotation_check_too` |
| The counters stay **continuous** through the rotation | `identifier_hashes()` reads under both secrets | `test_two_secrets_give_two_hashes_so_the_counter_never_resets`, `test_the_counter_stays_continuous_across_the_secret_rotation`, `test_the_same_secret_in_both_slots_is_counted_once` |
| A NEW-alone deployment is **refused** | `secret_rotation_readiness()` | `test_a_new_secret_alone_is_refused_while_old_rows_may_exist`, `test_the_new_secret_alone_is_accepted_once_the_old_rows_are_gone` |
| The per-address threshold **never blocks** | `is_rate_limited()` ignores the address count | `test_the_per_address_limit_does_not_refuse`, `test_a_very_high_address_count_still_does_not_refuse`, `test_the_address_count_is_still_reported_as_over_the_threshold`, `test_the_decision_reports_the_address_signal_without_refusing` |

**Still not done:** the migration has not been applied to any shared or
production database, neither secret has been generated or set, the retention
job does not exist, and the public tracking endpoint itself is Phase 3.

---

## 0A0. What changed in revision 4

| The owner's correction | What it changed here |
|---|---|
| **1.** The rotation had a counter-reset gap between Deploy 1 and Deploy 2. The new pepper must never be deployed on its own | §6 (the corrected procedure), and `rotation_readiness()` in `app/tracking_rules.py`, which refuses a NEW-alone deployment |
| **2.** Do not trust the forwarded headers by default; inspect the actual request path and the actual proxy behaviour first | §9A (the investigation and the decision), which concludes: the socket peer is used, and no forwarded header is trusted |
| **3.** One hour as the initial retention target; the scheduler stays outside migration 0005; cleanup is mandatory before production; retention must not be shorter than the window | §5 (retention) |
| **4.** Write the migration revision file and its tests; run them only against the disposable local `asala_m8_test` | §2 (the DDL, now a real file), §8 (the tests, now real files) |

### What revision 4 added on top of revision 3

| The correction | Where it now lives in the code | Proved by |
|---|---|---|
| The new pepper is **never** deployed alone | `rotation_readiness()` refuses it while old rows may exist | `test_a_new_pepper_alone_is_refused_while_old_rows_may_exist`, `test_the_new_pepper_alone_is_accepted_once_the_old_rows_are_gone` |
| The counters stay **continuous** through the rotation | `address_hashes()` reads under both peppers | `test_the_counter_stays_continuous_across_the_whole_rotation` |
| The same pepper in both slots is refused | `rotation_readiness()` | `test_the_same_pepper_in_both_slots_is_refused` |
| No forwarded header is trusted | `forwarded_address(trusted=False)` by default; no caller sets `trusted=True` | `test_the_forwarded_address_is_ignored_unless_a_proxy_is_configured` |
| The **migration file** exists | `backend/migrations/versions/0005_tracking_rate_limit.py` | `tests/test_migrations.py`, `tests/test_tracking_rate_limit_pg.py` |
| The **tests** exist | `tests/test_tracking_rate_limit_pg.py` (19 tests) | — |

**Still not done:** the migration has not been applied to any shared or
production database, the pepper has not been generated or set, the retention
job does not exist, and the public tracking endpoint itself is Phase 3.

---

## 0A. What changed in revision 3

| The owner's decision | What it changed here |
|---|---|
| **1.** The address hash must use a server-side pepper, stored only in an environment variable, never in the database or Git, failing closed when it is missing; no raw IP addresses | §2.1 (the pepper), §2.2 (the hash function), §3 (the columns), §6 (rotation) |
| **2.** Per-address threshold: **100** failures per 15-minute sliding window | §1 (the limits table), §8 (the tests) |
| **3.** Per-identifier threshold: **5** failures per 15-minute sliding window | unchanged from revision 1, restated in §1 |
| **4.** No retention sweep or scheduler in this revision; document retention as a separate follow-up decision | §5 (retention, now a documented follow-up and NOT a sweep design) |
| **5.** Explain pepper rotation without unexpectedly resetting every rate-limit identity | §6 (the rotation design) |

The sliding window itself is unchanged from revision 1: the count is the number
of rows newer than `now() - interval '15 minutes'`, because that is what the
Phase 1 rule in `app/tracking_rules.py` says and what its tests assert.

### What revision 3 added on top of revision 2

Revision 2 stated the owner's decisions. Revision 3 **implements** them in the
Phase 1 code, so that the code and this proposal can no longer drift apart:

| The decision | Where it now lives in the code | Proved by |
|---|---|---|
| The per-address limit is **100**, not 20 | `MAX_FAILURES_PER_ADDRESS = 100` in `app/tracking_rules.py` | `test_the_decided_limits_are_the_approved_ones` |
| The address hash is **peppered** | `address_hash(address, pepper)` in `app/tracking_rules.py` | `test_a_different_pepper_gives_a_different_hash`, `test_the_hash_never_contains_the_address_or_the_pepper` |
| A missing pepper **fails closed** | `require_pepper()` raises `TrackingPepperMissing` | `test_a_missing_pepper_is_refused`, `test_an_empty_pepper_is_refused` |
| The pepper is **only** in the environment | `tracking_pepper` / `tracking_pepper_previous` in `app/config.py`, both `SecretStr` | — |
| A rotation does **not** reset the counters | `address_hashes(address, pepper, previous_pepper)` returns the hash under both peppers | `test_two_peppers_give_two_hashes_so_the_counter_never_resets`, `test_the_same_pepper_in_both_slots_is_counted_once` |
| The per-identifier limit does **not** use the pepper | `identifier_hash` is unchanged | `test_a_rotation_does_not_change_the_identifier_hash` |

**Still not done:** the migration revision file does not exist, no migration has
been run, and the public tracking endpoint itself is Phase 3.

---

## 1. What the migration has to do

The public tracking endpoint lets a guest look up an order with the order
number and the phone. Without a limit, that endpoint is a free oracle: a guest
can walk through order numbers and phone guesses.

Phase 1 put the *rules* in place, in `backend/app/tracking_rules.py`, with no
database at all:

| Rule | Value | Where |
|---|---|---|
| Failures per identifier (order number + phone hash) | **5** | `MAX_FAILURES_PER_IDENTIFIER` |
| Failures per address (IP hash) — **monitoring only, never blocks** | **100** | `MAX_FAILURES_PER_ADDRESS` |
| The window | 15 minutes | `RATE_LIMIT_WINDOW_MINUTES` |
| The answer code when refused | `rate_limited` | `decide_rate_limit` |
| The retry hint | 900 seconds | `RateLimitDecision.retry_after_seconds` |

**The per-address limit moved from 20 to 100.** Revision 1 recommended keeping
20 but flagged the carrier-NAT concern. The owner has decided 100, which is
the right call for a Bangladeshi mobile carrier where hundreds of customers
share one NAT address.

**As of revision 5, the per-address count never refuses an attempt.** The
socket peer is a shared Render proxy address, so a hard block on it would
let one attacker lock every legitimate customer out of tracking their own
order. The count is kept, reported and alertable; the **per-identifier limit
of 5** is the real protection against guessing an order, and it is the only
limit that blocks. See §9A.

**The counts** are what the database has to keep. The decisions are already
made in Python; the migration only has to store the failures and make them
countable inside the window.

### The window is a sliding one, not a bucket

This is the decision that shapes the whole migration. Two shapes were possible:

1. **A fixed bucket** — one row per identifier, a counter and a window start.
   Cheap, one row to update. But it is wrong for this rule: a guest who fails
   4 times at 12:00 and 4 times at 12:14 would be at 8 in a bucket that
   "resets at 12:15", and a guest who fails 5 times spread over the bucket
   boundary would slip through.
2. **A sliding window** — one row per *failure*, and the count is the number of
   rows newer than `now() - interval '15 minutes'`. Exactly the rule that was
   written and tested in Phase 1.

**This proposal uses the sliding window.** The rule in `tracking_rules.py` says
"five failures in the last fifteen minutes", and only the sliding window says
that literally. The cost is one row per failure instead of one row per
identifier; the mitigation is the retention requirement in §5.

---

## 2. The exact migration revision

The file would be `backend/migrations/versions/0005_tracking_rate_limit.py`.

### 2.1 The pepper

The pepper is a server-side secret that is mixed into the address hash. Its
whole purpose is to make a **dictionary attack over the IPv4 space
impossible**: without it, anyone holding a copy of `tracking_failures` could
brute-force every address in a `/24` (16.7 million candidates) and recover
the customer addresses, because a bare SHA-256 of an IP is fast to compute.

**Where the pepper lives:**

| | |
|---|---|
| **The variable** | `ASALA_TRACKING_PEPPER` |
| **Where the value lives** | The deployment's environment (Render secret), and the local gitignored `backend/.env` |
| **Where the value must never live** | The database, the Git repository, a log line, an error message, a screenshot, the migration file |
| **Where the *name* lives** | `backend/.env.example`, so a fresh checkout knows the variable is expected |
| **The type in the code** | `SecretStr`, so it cannot be printed by accident |

**Fail closed.** If `ASALA_TRACKING_PEPPER` is missing or empty, the tracking
endpoint must refuse to answer, and the failure must be loud in the server log
while staying silent in the client answer. This follows the pattern already in
`app/admin/crypto.py`: the TOTP encryption key is a `SecretStr` in
`app/config.py`, and `encrypt_secret` raises `EncryptionNotConfigured` rather
than falling back to a default.

**It is NOT in the migration.** The revision creates a table. It does not read
the pepper, does not write it, does not require it, and does not store it. The
pepper is an application concern; the database only ever sees a finished
hash.

**Why the pepper is not in the database.** A pepper stored beside the hashes
is not a pepper: it protects nothing. It has to live somewhere the database
dump cannot reach.

### 2.2 The hash function

The peppered hash, for the application (not part of the migration, but the
migration is useless without it):

```python
def address_hash(address: str | None, pepper: str) -> str | None:
    """A stable hash of a client address, or None when there is none.

    The pepper is a server-side secret. Without it, a table dump could be
    brute-forced back into customer addresses, because SHA-256 is fast and
    the IPv4 space is small.
    """
    if not address:
        return None
    payload = f"{pepper}\n{address.strip()}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
```

The pepper goes **first**, separated by a newline that cannot appear in an
address. Putting it first means the hash cannot be attacked with a plain
length-extension or a known-plaintext rainbow table built from unsalted
SHA-256.

**The identifier and order-number hashes need their OWN key, and it is not
the pepper.** This is revision 5's correction to revision 3, which used a
plain SHA-256 for both. See section 2.2.

### 2.2 The keyed hashes

**The problem with a plain SHA-256 here.** The order numbers are small
sequential numbers (`ASALA-000042`), and the phone numbers are Bangladeshi
numbers. Both spaces are small enough to **enumerate**, not merely to guess:

```
  order numbers:      ASALA-000001 .. ASALA-999999     ~1 million candidates
  phone numbers:      +8801XXXXXXXXX                    ~1 billion candidates
```

An attacker holding a copy of `tracking_failures` could hash every candidate
pair and recover **exactly which orders were being looked up and which phone
numbers were being guessed**. A digest that is not a secret is not a
protection, and the order number is precisely the thing being protected.

**The fix: a keyed HMAC.** `hmac.new(key, message, sha256)` needs the key.
Without the key the digest cannot be reproduced, so the enumeration above
does not work — the attacker would have to guess the key as well, and the key
is 256 bits of server-side secret.

```python
def identifier_hash(order_number: str, phone: str, secret: str) -> str:
    """A keyed HMAC of one order number and one phone.

    A plain SHA-256 would be reversible here: the order numbers are small
    sequential numbers and the phone numbers are Bangladeshi numbers, so
    both spaces are small enough to enumerate. An HMAC needs the key, and
    the key never leaves the server.
    """
    payload = f"identifier\n{order_number}\n{phone}"
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def order_number_hash(order_number: str, secret: str) -> str:
    """A keyed HMAC of one order number."""
    payload = f"order-number\n{order_number}"
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
```

Three details matter:

* **The label.** `identifier\n` and `order-number\n` differ, so the same order
  number never produces the same digest in the two columns. Without the
  labels, an attacker could confirm a guess of the order number from the
  `order_number_hash` column and then use it against `identifier_hash`.
* **The newline between the order number and the phone.** Without a
  separator, `("1", "23")` and `("12", "3")` would hash the same.
* **The key is separate from the pepper.** `ASALA_TRACKING_HMAC_SECRET` and
  `ASALA_TRACKING_PEPPER` must be **different values**. They protect
  different things, and coupling them would mean one leak compromises both.

**Where the HMAC secret lives:**

| | |
|---|---|
| **The variable** | `ASALA_TRACKING_HMAC_SECRET` |
| **Where the value lives** | The deployment's environment (Render secret), and the local gitignored `backend/.env` |
| **Where the value must never live** | The database, the Git repository, a log line, an error message, a screenshot, the migration file |
| **Where the *name* lives** | `backend/.env.example`, so a fresh checkout knows the variable is expected |
| **The type in the code** | `SecretStr`, so it cannot be printed by accident |

**Fail closed.** If `ASALA_TRACKING_HMAC_SECRET` is missing or empty, the
tracking endpoint must refuse to answer. `require_secret()` raises
`TrackingSecretMissing`, which is the same pattern as the pepper and as
`EncryptionNotConfigured` in `app/admin/crypto.py`.

**It is NOT in the migration.** The revision creates columns. It does not
read the secret, does not write it, does not require it, and does not store
it.

**The column lengths do not change.** HMAC-SHA-256 and SHA-256 both produce
32 bytes, stored as 64 hex characters, so `char(64)` is still the right type
for all three columns.

### 2.3 The peppered address hash

The peppered hash, for the application:

```python
def address_hash(address: str | None, pepper: str) -> str | None:
    """A stable hash of a client address, or None when there is none."""
    if not address:
        return None
    payload = f"{pepper}\n{address.strip()}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
```

The pepper goes **first**, separated by a newline that cannot appear in an
address, so the hash cannot be attacked with a length-extension or a
known-plaintext rainbow table built from unsalted SHA-256.

### 2.4 The DDL

```python
"""Public tracking rate limit: the recorded failures.

Adds one table, `tracking_failures`, which holds one row per **failed** public
tracking attempt. The count of the failures in the last fifteen minutes is
the rate limit, and it is a sliding window: the count is the number of rows
newer than `now() - interval '15 minutes'`.

Only hashes are stored. The order number, the phone number and the client
address never reach this table, so a leaked row cannot say which order was
being guessed and cannot say who was guessing.

The address hash is peppered by the application with a server-side secret
(`ASALA_TRACKING_PEPPER`). This revision neither reads nor stores that
secret: it only creates a column for a finished hash.

This revision creates a table and nothing else. It does not read, change or
delete any existing row, it does not touch the orders, the payments, the
stock or the catalogue, and it does not seed anything.

The rules themselves live in `app/tracking_rules.py` and are not changed here.
The limits (5 per identifier, 100 per address, 15 minutes) are read by the
application, not by the database, so the database stays free of business rules.
"""
from alembic import op

revision = "0005_tracking_rate_limit"
down_revision = "0004_rbac"
branch_labels = None
depends_on = None


# One row per failed attempt.
#
# `identifier_hash` is a keyed HMAC-SHA-256 of the order number and the phone
# together, under the server-side secret `ASALA_TRACKING_HMAC_SECRET`.
# `address_hash` is the peppered SHA-256 of the client address. The address
# itself is never stored, and neither the pepper nor the HMAC secret is: the
# database only ever sees a finished hash.
#
# `order_number_hash` is a keyed HMAC-SHA-256 of the order number alone, so the
# per-identifier rows of one order can be found without the order number ever
# being in the table.
#
# The hashes are 64 hex characters, which is what SHA-256 and HMAC-SHA-256
# both produce.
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

# The table is a log of failures. It has no referential parent and nothing
# points at it, so it is not in the never-delete list and it is not an
# append-only table: a later retention job deletes old rows from it.
#
# The retention job is a SEPARATE piece of work (see section 5). It is NOT
# part of this revision, and this revision adds no scheduler and no function.


def upgrade() -> None:
    op.execute(CREATE_TRACKING_FAILURES)
    op.execute(CREATE_INDEX_TRACKING_FAILURES)
    op.execute(CREATE_INDEX_TRACKING_FAILURES_ADDRESS)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_tracking_failures_address_time")
    op.execute("DROP INDEX IF EXISTS ix_tracking_failures_identifier_time")
    op.execute("DROP TABLE IF EXISTS tracking_failures")
```

### Why `char(64)` and not `text`

`char(64)` is exactly the length of a SHA-256 hex digest. `text` would allow
any length, and the CHECK constraint would then have to police it anyway.
`char(64)` is the smaller, tidier type and it says what the column holds.
`btrim` in the CHECK handles the blank-padding that `char` adds.

### Why there is no foreign key

There is nothing to point at. The failures belong to no customer, no order and
no staff member: the point of the table is that it holds nothing that
identifies anybody. A foreign key to `orders` would defeat the whole design
and would also make the retention job much harder.

### Why the row is not protected by a no-delete trigger

The failure rows are written by the tracking endpoint and will be deleted by
the later retention job. There is no `ON DELETE CASCADE` from anywhere, and
there is no `no-delete` trigger on this table — the opposite of `orders`,
`payments` and `order_events`, which must never lose a row. This table is a
log of attempts; old attempts are meant to disappear.

---

## 3. The constraints, listed

| Constraint | Kind | Definition | Why |
|---|---|---|---|
| `pk_tracking_failures` | PRIMARY KEY | `(id)` | One row per failure; the id is a uuid generated by the database (`gen_random_uuid()`) |
| `ck_tracking_failures_identifier_hash_length` | CHECK | `length(btrim(identifier_hash)) = 64` | A hash is always 64 hex characters; anything else is a bug or a tamper |
| `ck_tracking_failures_address_hash_length` | CHECK | `address_hash IS NULL OR length(btrim(address_hash)) = 64` | The address is optional (an unknown peer address is allowed), but a hash that is there must be a hash |
| `ck_tracking_failures_order_number_hash_length` | CHECK | `length(btrim(order_number_hash)) = 64` | Same, for the order number hash |

**Not constrained on purpose:**

- **No `NOT NULL` on `address_hash`.** The address may be unknown (a socket
  peer that cannot be read). The rule still works, because the per-identifier
  limit does not need the address.
- **No CHECK on the hash being hexadecimal.** `length` is enough to catch a
  wrong value; a stricter check would cost a regex scan on every insert for no
  real gain.
- **No CHECK on `failed_at`.** It is `NOT NULL DEFAULT now()`, and a future
  clock-skew correction may want to write an earlier time deliberately.
- **No column for the pepper, the address, or the phone.** Their absence is
  the design.

---

## 4. The indexes, listed

| Index | Columns | Serves | Write cost |
|---|---|---|---|
| `ix_tracking_failures_identifier_time` | `(identifier_hash, failed_at)` | The per-identifier count inside the window | One insert, one entry |
| `ix_tracking_failures_address_time` | `(address_hash, failed_at)` | The per-address count inside the window | One insert, one entry |
| `pk_tracking_failures` | `(id)` | The primary key | One insert, one entry |

Three index entries per failed attempt. A failed attempt is a rare event: the
limits are 5 and 100, so a well-behaved guest never writes a row at all (a
**successful** lookup writes nothing — only failures are recorded).

The two count queries the application will run look like this:

```sql
-- The per-identifier count inside the window.
SELECT count(*) FROM tracking_failures
 WHERE identifier_hash = :identifier_hash
   AND failed_at >= now() - interval '15 minutes';

-- The per-address count inside the window.
SELECT count(*) FROM tracking_failures
 WHERE address_hash = :address_hash
   AND failed_at >= now() - interval '15 minutes';
```

Both are index range scans on the leading column, reading only the rows in the
window. Neither touches the table body.

**Index sizes.** A row is roughly 8 + 64 + 64 + 64 + 8 bytes plus tuple
overhead, so around 250 bytes with the index entries. With the per-address
limit at 100, one address can write at most 100 rows per 15 minutes, which is
9,600 rows per day. At 250 bytes that is roughly 2.4 MB per day for one
continuously hostile address. The retention requirement in §5 is what keeps
this bounded.

---

## 5. Retention: a documented follow-up decision, not a sweep

**Per the owner's decision 4, this revision contains no retention sweep and no
scheduler.** The table will therefore grow until something deletes the old
rows. That is a known and accepted gap **for the short window between this
revision and the retention work**; it is not acceptable as a permanent state.

### The owner's decision on the retention target

The **initial retention target is one hour**. The cleanup scheduler stays
outside migration 0005.

**A cleanup mechanism is mandatory before production deployment.** The
tracking endpoint must not be enabled in production until something deletes
the aged-out rows, because until then the table grows without bound. This is
not a "nice to have"; it is a precondition of shipping the endpoint.

**Retention must not be shorter than the rate-limit window.** The window is
15 minutes, so the retention period must be at least 15 minutes. One hour is
four times the window, which leaves a comfortable margin: a row deleted too
early is a row the counts can no longer see, and a guest who is one failure
short of the limit would have their counter reset.

### What the requirement is

> Every row in `tracking_failures` must be deleted within a bounded time after
> it was written, so the table stays proportional to the recent activity and
> not to the whole history.

The bound must be **longer than the 15-minute window**. A row that is deleted
too early is a row the counts can no longer see, and a guest who is one
failure short of the limit would get their counter reset. The decided bound is
**1 hour**, so a row stays visible for far longer than any counter can need
it. The existing retention settings in the schema follow the same shape
(`expiry_sweep`, `purge_expired_audit_logs`, `purge_old_login_attempts`
all read a period from `app_settings`).

### Why it is not in this revision

1. The application does not call a sweep yet. The migration would add a table
   that nothing ever reads or cleans, which is worse than not adding it.
2. The existing sweep functions read their retention period from
   `app_settings`, and **a missing setting raises an error rather than
   assuming a value**. Adding a fourth sweep means adding a setting, which is
   the Owner's decision, not this migration's.
3. The sweep needs its own approval, exactly like this migration.

### The two shapes the follow-up could take

**Shape A — a scheduled job.** A periodic `DELETE`:

```sql
DELETE FROM tracking_failures WHERE failed_at < now() - interval '1 hour';
```

Simple, but it needs a scheduler, and the application currently has none for
this purpose.

**Shape B — opportunistic, per identifier.** When the application is about to
record a new failure for an identifier, it first clears that identifier's old
rows:

```sql
DELETE FROM tracking_failures
 WHERE failed_at < now() - interval '1 hour'
   AND identifier_hash = :identifier_hash;
```

This keeps the table proportional to the *recent* activity without a
scheduler. **Shape B does not clean the per-address rows on their own**,
because the identifier hash and the address hash are different keys; a
separate address-scoped delete would be needed as well.

**Recommendation: Shape A**, with a Shape B pass as a backstop. Shape A is
the one that actually bounds the table, and the table has a third party
writing to it (the per-address rows) that Shape B does not reach.

### What the owner still has to decide

| Question | Why it matters |
|---|---|
| The retention period | Must exceed the 15-minute window. 1 hour is the recommendation. |
| Shape A or Shape B | A needs a scheduler; B needs a second delete for the address key |
| The `app_settings` key name | It has to be read from `app_settings`, and a missing setting must raise |
| Whether the job runs in the API process or a separate worker | The Render deployment currently runs the API |

---

## 6. Secret rotation (the HMAC key and the pepper)

**The owner's decision 5:** explain how rotation works without unexpectedly
resetting every rate-limit identity.

### Two independent secrets, two independent rotations

The table holds three hashes and they come from two different secrets:

| Column | Keyed with | Secret variable |
|---|---|---|
| `identifier_hash` | HMAC-SHA-256 | `ASALA_TRACKING_HMAC_SECRET` (+ `..._PREVIOUS`) |
| `order_number_hash` | HMAC-SHA-256 | `ASALA_TRACKING_HMAC_SECRET` (+ `..._PREVIOUS`) |
| `address_hash` | peppered SHA-256 | `ASALA_TRACKING_PEPPER` (+ `..._PREVIOUS`) |

**The address pepper stays separate from the HMAC secret on purpose.** The
address is only ever hashed by the application, and its pepper mixes into a
plain SHA-256, which is enough to stop a table dump from being brute-forced
over the small IPv4 space. The identifier and the order number need a
**keyed** hash, because their input spaces are enumerable in a way an
address space is not. Sharing one secret between the two would mean a single
leaked value exposes both, and would make the two rotations one rotation.

**The rotations are independent, and each has its own previous-variable.**
Rotating the HMAC secret does not touch the pepper, and rotating the pepper
does not touch the HMAC secret.

### The problem with the naive rotation

If a secret changes, every hash made with it changes. The old rows hold hashes
made with the old key; the new lookups compute hashes made with the new one.
The new hash matches **no** old row, so every counter reading that column
resets to zero.

**What that would actually do:** every guest's per-identifier counter resets to
zero. An attacker who had already made 4 failures would get 5 more before
being refused. **That is the counter-reset bug the whole design exists to
prevent**, and it applies to the HMAC secret as much as to the pepper — which
is precisely why the identifier hash is keyed and why the key rotation is
treated as a first-class operation rather than an afterthought.

### The design that avoids it: keep the old pepper, read both

The rotation is a **two-pepper** period, not a flag day.

```
ASALA_TRACKING_PEPPER           the current pepper  (new writes)
ASALA_TRACKING_PEPPER_PREVIOUS  the previous pepper (reads only, optional)
```

**Writing** always uses the current pepper.

**Reading** counts under **both** peppers and adds them:

```sql
SELECT count(*) FROM tracking_failures
 WHERE address_hash IN (:current_hash, :previous_hash)
   AND failed_at >= now() - interval '15 minutes';
```

Both hashes are looked up in the same index (`address_hash, failed_at`), so
this is still one index range scan per hash, not a table scan.

**This is already implemented.** `address_hashes(address, pepper,
previous_pepper)` in `app/tracking_rules.py` returns exactly the list of
hashes to count under, in the order above, with the current pepper first. It
de-duplicates, so a deployment where both variables hold the same value counts
once instead of twice — a double count would silently halve the limit.

```python
hashes = address_hashes(client_address, settings.tracking_pepper, settings.tracking_pepper_previous)
rows = await count_failures_under(conn, identifier_hash, hashes, since)
```

**Why this works.** During the overlap, a guest who already has 60 failures
under the old pepper still counts as 60: the read finds their old rows under
the previous pepper and their new rows under the current one. The counter
never resets. Only after the overlap window has passed — long enough for every
row written under the old pepper to be outside the 15-minute window — is the
old pepper dropped, and by then every old row is invisible to the count
anyway.

### The rotation procedure

1. **Generate** the new pepper: `python -c "import secrets; print(secrets.token_hex(32))"`.
2. **Set both** variables in the environment: the new one in
   `ASALA_TRACKING_PEPPER`, the current one in
   `ASALA_TRACKING_PEPPER_PREVIOUS`.
3. **Deploy.** From this moment, writes use the new pepper and reads use
   both. No counter resets.
4. **Wait for the full retention period.** The wait must exceed the retention
   period, not just the window, because a row written under the old pepper
   must be *deleted* before the old pepper can be dropped — otherwise it stays
   in the table forever, unhashable and uncountable, which is harmless but
   untidy. With the 1-hour retention, wait **2 hours**.
5. **Clear** `ASALA_TRACKING_PEPPER_PREVIOUS` and deploy again. Now only the
   current pepper is used.

**During step 4 the counters are continuous.** The old rows keep counting.

### The correction: the new pepper is NEVER deployed on its own

**This replaces a three-deployment procedure that revision 3 of this document
described.** That procedure had a gap: it deployed the new pepper alone
first, and only added the previous pepper in a second deployment. Between
those two deployments the old rows were unreadable and **every address
counter had reset to zero**. An attacker who had already made 99 failures
would have got 99 more before being refused.

**The corrected procedure has no such window.** The current and the previous
pepper are set **at the same time**, in the same deployment:

```
  DEPLOY 1  (the rotation begins)
            ASALA_TRACKING_PEPPER        = NEW
            ASALA_TRACKING_PEPPER_PREVIOUS = OLD
            -> new rows are written with NEW
            -> counters are read under BOTH NEW and OLD
            -> the old rows keep counting
            -> nothing resets, at any point

  DEPLOY 2  (only after the full retention period has elapsed
            and the old rows have been cleaned up)
            ASALA_TRACKING_PEPPER        = NEW
            ASALA_TRACKING_PEPPER_PREVIOUS = (empty)
            -> only NEW is used
```

**The rule this creates:** *never deploy NEW alone while OLD records may
still exist.* If the previous pepper must be removed before the retention
period has passed, then the correct action is to **wait**, not to shorten the
overlap. Removing it early is exactly the counter-reset bug.

**This is enforced in code, not only in the runbook.**
`rotation_readiness(pepper, previous_pepper, old_rows_may_exist=...)` in
`app/tracking_rules.py` refuses a configuration that would reset a counter:

* the current pepper must be present (otherwise the endpoint fails closed);
* while rows hashed with the old pepper may still exist, the previous pepper
  **must** be set — a NEW-alone deployment is refused;
* when the previous pepper is set, it must differ from the current one.

The refusal message names the problem and never the pepper value.

### What the rotation does not do

- It does not reset **any** counter. The per-identifier limit of 5, the
  per-address count, and the per-order row lookup all read under both the
  current and the previous key for the whole overlap.
- It does not delete anything. The old rows age out through the retention job
  from §5, on their own schedule.
- It does not require a migration. **Neither secret is a schema concern**: the
  columns are `char(64)`, and both HMAC-SHA-256 and peppered SHA-256 produce
  64 hex characters. The rotation needs **no DDL and no Alembic run at all** —
  it is an environment change and two deploys.

### The failure modes

| Failure | What happens | Is it safe? |
|---|---|---|
| The new secret is set but the previous one is forgotten | The old rows stop counting; the counters reset | **Not safe** — this is the failure the two-secret design exists to prevent |
| The previous secret is set but the current one is missing | The server must refuse to serve tracking | Safe — it fails closed |
| Both are set to the same value | The count is double-counted: the same row is found twice | **Not safe** — the count is doubled, so the limit is effectively half. The implementation must de-duplicate, or the deployment must never do this |
| The secret is empty or whitespace | The server must refuse to serve tracking | Safe — it fails closed |

The "both the same value" case is the one that needs care in the code. The
implementation must compute the two hashes and, if they are equal, count once.

### The HMAC secret rotation procedure

The procedure is **identical in shape** to the pepper rotation above, with the
HMAC variables in place of the pepper ones:

```
  DEPLOY 1  (the rotation begins)
            ASALA_TRACKING_HMAC_SECRET         = NEW
            ASALA_TRACKING_HMAC_SECRET_PREVIOUS = OLD
            -> new rows are written with NEW
            -> counters are read under BOTH NEW and OLD
            -> the old rows keep counting
            -> nothing resets, at any point

  DEPLOY 2  (only after the full retention period has elapsed
            and the old rows have been cleaned up)
            ASALA_TRACKING_HMAC_SECRET         = NEW
            ASALA_TRACKING_HMAC_SECRET_PREVIOUS = (empty)
            -> only NEW is used
```

**The rule this creates:** *never deploy NEW alone while OLD records may still
exist.* The same rule as for the pepper, and it is enforced the same way.

**This is enforced in code, not only in the runbook.**
`secret_rotation_readiness(secret, previous_secret, old_rows_may_exist=...)` in
`app/tracking_rules.py` refuses a configuration that would reset a counter:

* the current secret must be present (otherwise the endpoint fails closed);
* while rows hashed with the old secret may still exist, the previous secret
  **must** be set — a NEW-alone deployment is refused;
* when the previous secret is set, it must differ from the current one.

The refusal message names the problem and never the secret value. The
tracking endpoint must call `secret_rotation_readiness()` and
`rotation_readiness()` before it serves anything; **neither may be skipped**,
because a skipped check is exactly the counter-reset bug.

---

## 7. Rollback

**The downgrade is a full `DROP TABLE`.** That is correct and intended here,
because this table holds nothing but failure counts. Dropping it loses the
rate-limit history, and that is acceptable: the worst case is that a guest
who was being rate-limited gets a fresh start.

```python
def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_tracking_failures_address_time")
    op.execute("DROP INDEX IF EXISTS ix_tracking_failures_identifier_time")
    op.execute("DROP TABLE IF EXISTS tracking_failures")
```

**The order matters:** the indexes are dropped first, then the table. Dropping
the table would drop the indexes anyway, but dropping them explicitly keeps
the downgrade readable and works on a database where the table was renamed.

**What the downgrade does NOT do:**

- It does not touch `orders`, `payments`, `order_events`, `stock_reservations`
  or anything else. The change is additive and isolated.
- It does not need the guarded-table check that `0001_initial_schema` has. That
  check refuses to downgrade a database that holds real financial data; this
  table holds none, and the downgrade destroys nothing that matters.
- It is not reversible in the sense of "put the rows back". It does not need
  to be. There is nothing to put back.
- It does **not** touch the pepper, because the pepper is not in the database.
  After a downgrade the pepper is still set in the environment, and it is
  still needed by the application once the tracking endpoint exists.

**The one real risk in the rollback:** if the application is already writing
failures and the table is dropped, the tracking endpoint starts failing with a
`UndefinedTable` error on every failed lookup. So the downgrade must not be
run while the Phase 3 code that writes to this table is live. The downgrade
and the code removal must land together.

---

## 8. The tests the migration would need

These would be written **with** the migration, not before it. They are listed
here so the review can see what "done" means.

### 8.1 The schema tests (no database needed)

| Test | What it proves |
|---|---|
| The revision is one linear chain ending at the expected head | `0005_tracking_rate_limit` follows `0004_rbac` |
| The upgrade creates the table exactly once | The table is not created twice |
| The upgrade creates both indexes | Both count indexes exist |
| The downgrade reverses everything in a safe order | The indexes go before the table |
| The revision mentions no pepper and no secret | The migration file has no secret in it |

### 8.2 The constraint tests (need a database)

| Test | What it proves |
|---|---|
| A row with a 64-character hash is accepted | The happy path works |
| A row with a 63-character identifier hash is refused | The length CHECK bites |
| A row with a 65-character address hash is refused | The length CHECK bites |
| A row with a NULL address hash is accepted | The address is genuinely optional |
| A row with a NULL identifier hash is refused | The identifier is required |

### 8.3 The counting tests (need a database)

| Test | What it proves |
|---|---|
| Five failures in the window reach the per-identifier limit | The rule in `tracking_rules.py` holds against real rows |
| Four failures do not reach it | The boundary is exact |
| A failure older than the window is not counted | The sliding window really slides |
| One hundred failures reach the per-address limit | The per-address rule holds |
| Ninety-nine do not | The boundary is exact |
| A success writes no row | A customer who tracks correctly is never locked out |
| The two counts are independent | One identifier hitting its limit does not affect the address count |

### 8.4 The pepper tests (no database needed — these are application tests)

| Test | What it proves |
|---|---|
| The same address and the same pepper give the same hash | The hash is stable |
| A different pepper gives a different hash | The pepper really is mixed in |
| The pepper is never in the table | No column holds it |
| A row written for a known address contains none of its characters | The hash is a hash |
| The peppered address hash matches what the application computes | The application and the database agree |
| A missing pepper makes the endpoint refuse | It fails closed |
| An empty pepper makes the endpoint refuse | It fails closed |
| The pepper is never in an error message | No leak |

### 8.5 The rotation tests (no database needed)

| Test | What it proves |
|---|---|
| With one pepper, the count is the count | The normal path |
| With two peppers, the count is the sum under both | The overlap path |
| With the same value in both, the count is not doubled | The de-duplication |
| A rotation does not change the per-identifier hash | The order limit is untouched |

### 8.6 The index tests (need a database, plan inspection)

| Test | What it proves |
|---|---|
| The count query uses `ix_tracking_failures_identifier_time` | The count is an index scan |
| The count query uses `ix_tracking_failures_address_time` | The count is an index scan |
| No index exists on `order_number_hash` | The deliberate omission holds |

---

## 9. What has NOT been done

- **The pepper has not been generated, set or committed anywhere.** The
  variable `ASALA_TRACKING_PEPPER` does not exist yet in any environment.
- **No application code writes to this table yet.**
- The public tracking endpoint is **not** implemented (it arrives in Phase 3).
- The retention requirement is **documented, not implemented** (§5).
- **The migration has NOT been applied to any shared or production
  database.** It has been applied only to the disposable local
  `asala_m8_test` and to a clean disposable local `asala_m8_verify`, which
  was dropped afterwards. Neon was not contacted.

---

## 9A. The trusted-proxy question: investigated, and the answer is "no"

The owner asked for the actual request path and the actual proxy behaviour to
be inspected, rather than assumed. Here is what the investigation found.

### The request path

The storefront is hosted on Cloudflare Pages and the API is a Render web
service. The browser calls the API **directly**:

```
  Browser (on *.pages.dev)
        |
        |  fetch(API_BASE_URL + "/api/...", ...)
        |  API_BASE_URL = https://<service>.onrender.com
        v
  Render's load balancer  ->  the FastAPI app
```

The evidence, from the repository itself:

* `frontend/src/lib/config.ts` reads `VITE_API_BASE_URL` and the comment says
  to set it "for example in Cloudflare Pages" to the public API address.
* `frontend/.env.example` gives the example
  `https://your-service.onrender.com`, and says the backend must list the
  website address in `ASALA_CORS_ALLOWED_ORIGINS`.
* `backend/app/main.py` configures CORS for `settings.cors_allowed_origins`
  and its comment says "the browser on another address (Cloudflare Pages ->
  Render) first ask permission with an OPTIONS request".
* `docs/MVP_SCOPE.md` section 6: "Storefront and admin: Cloudflare Pages
  (`*.pages.dev`). API: Render free web service (`*.onrender.com`)."

**Cloudflare Pages serves static files only.** It does not proxy API
requests. There is no Cloudflare Worker, no Pages Function and no
`/_routes.json` in the repository. The storefront is a static bundle; the
`/api/...` calls go from the browser straight to Render.

**So the answer to "does the API request pass through Cloudflare's proxy?" is
no.** The customer's address reaches Render directly, and Render's own edge
is what sits in front of the application.

### What Render does with the address headers

Render's own documentation and its support staff say two things that matter:

1. **Render's load balancer terminates TLS and forwards the request**, so the
   application's socket peer is a Render proxy address, not the customer's.
   Render's DDoS article puts it plainly: "your app sees the proxy's IP by
   default. To get the real client IP, read the `x-forwarded-for` header."
2. **Render does NOT strip an incoming `X-Forwarded-For`.** It only appends
   to it. Render's staff said this on their own feature board: *"Render does
   not clear or reset any passed-in X-Forwarded-For header (it only appends
   to it), so a client could spoof its IP by setting this header itself."*

That second point is decisive, and it is why the naive advice ("just read
`x-forwarded-for`") is unsafe here:

```
  A client sends:
      X-Forwarded-For: 203.0.113.99        <- forged, chosen by the client

  Render appends its own address:
      X-Forwarded-For: 203.0.113.99, <render-proxy-address>

  The application reads the LEFTMOST entry -> 203.0.113.99
  -> the attacker chose their own rate-limit bucket.
```

The leftmost entry is the one a client controls. Render's own staff member
answered on the feature board that *"we set the first IP in the list to the
real client IP"*, but that is the behaviour of the **Cloudflare edge in
front of Render**, not of Render itself. Render's documented DDoS article
recommends reading `x-forwarded-for` without mentioning the spoofing, and a
published Render customer's write-up reaches the same conclusion:

> "Render's proxy does not strip incoming `X-Forwarded-For` headers — it just
> appends to them, making `X-Forwarded-For` trivially spoofable."

Render's own support team recommends using `True-Client-IP` or
`CF-Connecting-IP` instead, which Cloudflare overwrites at its edge and a
client therefore cannot forge.

### The decision

**No forwarded header is trusted. The socket peer is used.**

`app/tracking_rules.py` already works this way: `effective_client_address`
reads the socket address, and `forwarded_address` is offered but
**off by default** (`trusted=False`), with a `trusted_proxy` flag that is not
set anywhere in the application. There is no `ProxyHeadersMiddleware` and no
trusted-proxy configuration anywhere in the codebase.

**What the owner asked for, and what is now true:**

| The owner's instruction | What is in place |
|---|---|
| Do not trust `X-Forwarded-For`, `CF-Connecting-IP` or `True-Client-IP` by default | None of the three is read. `forwarded_address` defaults to `trusted=False` and no caller passes `trusted=True`. |
| Inspect the actual frontend-to-Render request path | Done: the browser calls Render directly; Cloudflare Pages serves static files only and does not proxy the API. |
| Inspect the actual Render proxy behaviour | Done: Render appends to `X-Forwarded-For` rather than replacing it, so the leftmost entry is client-controlled and spoofable. |
| Only enable a forwarded client address after the actual trusted proxy path and source ranges are verified | **Not enabled.** The verification could not be completed from the evidence available. |
| Otherwise use the socket peer | Done: `effective_client_address` uses the socket peer. |
| Retain the per-identifier protection | Done: the per-identifier limit of 5 does not depend on the address at all, and it is the real protection against guessing an order. |

### What the per-address threshold therefore means in practice

The socket peer seen by the application is a **Render proxy address**, shared
by many customers. The per-address count of 100 is consequently a **coarse,
shared signal**, and it is a **monitoring signal only — it never refuses an
attempt**.

The reasoning, stated plainly, because it is a denial-of-service risk in the
other direction:

* The socket peer is shared. Every customer of the shop arrives from the same
  few Render proxy addresses.
* A **hard block** on that address means one attacker who makes 100 failures
  **locks every legitimate customer out of tracking their own order**. The
  attacker gets one denial of service for the cost of 100 guesses.
* That is a worse outcome than the spray the threshold was meant to stop, so
  the threshold **must not** be enforced as a block.

**What was therefore changed.** `is_rate_limited()` now refuses an attempt
**only** on the per-identifier count:

```python
def is_rate_limited(identifier_failures, address_failures):
    return identifier_failures >= MAX_FAILURES_PER_IDENTIFIER
```

The address count is still kept, counted and reported. It is surfaced as
`RateLimitDecision.address_over_threshold` so that a burst from one address
can be logged and alerted on, and it is never allowed to set `allowed=False`.

**What is unaffected.** The per-identifier limit of 5 is the protection that
actually matters, it does not depend on the address at all, and it is the
real defence against guessing an order number.

### If a forwarded address is ever enabled

It must not be enabled on the strength of a header name. The three
requirements are:

1. **A verified trusted proxy path.** The header must be set by an edge that
   the client cannot reach directly, and that edge must overwrite the header
   rather than append to it.
2. **Verified source ranges.** The peer address must be checked against a
   published CIDR list of that proxy's ranges. A header is only believed
   when the socket peer is inside the allow-list. Render does **not** publish
   its load-balancer ranges for this purpose, so this cannot be satisfied
   with Render alone today.
3. **A test that proves the forgery fails.** A request carrying a forged
   header, from a peer outside the allow-list, must be shown to be ignored.

Until all three hold, the socket peer is the address, and the per-identifier
limit carries the protection.

**What would change if a reliable client address were available.** With a
genuine per-customer address, the per-address threshold could become a real
block again — but that would be a **separate, explicit decision**, taken only
when the three requirements above hold. The monitoring-only behaviour would
then be changed deliberately, with the new risk (one attacker behind one
address blocking only themselves) understood and accepted. **Nothing in the
current design assumes that this will happen**, and no code path reads a
forwarded header to make a blocking decision.

---

## 10. The order of work that is still to come

1. **Get a separate approval** for the migration, then apply it to a shared
   or production database. It has been written and verified locally only.
2. **Generate and set the two secrets** in the environment
   (`ASALA_TRACKING_HMAC_SECRET` and `ASALA_TRACKING_PEPPER`).
   Fail-closed behaviour ships with the tracking endpoint, not with the
   migration.
3. **Implement the public tracking endpoint** (Phase 3), which writes the
   failures, reads the counts under both the current and the previous value of
   each secret, and **fails closed** on an unsafe secret configuration.
4. **Implement the retention job** (Phase 3 or a later milestone). This is
   **mandatory before the tracking endpoint is enabled in production** (§5).

### What is already settled

The pepper and secret questions are **decided and implemented**; they are not on
this list. Specifically:

* the address hash uses a **server-side pepper** (`ASALA_TRACKING_PEPPER`), held
  only in the environment, never in the database and never in Git;
* the identifier and the order-number hashes use a **keyed HMAC-SHA-256** under
  `ASALA_TRACKING_HMAC_SECRET`, which is a **separate** secret from the
  address pepper;
* **no raw phone number, order number or IP address** is ever written to the
  database — only finished hashes;
* the endpoint **fails closed** when the pepper, the HMAC secret, or the
  previous value of either is missing or empty, instead of falling back to an
  unkeyed or unpeppered hash;
* the per-identifier limit is **5** failures per 15-minute sliding window, and
  it is the **only** limit that refuses an attempt;
* the per-address threshold is **100** failures per 15-minute sliding window,
  and it is a **monitoring signal only** — it never refuses an attempt, because
  the socket peer is a shared Render proxy address (§9A);
* **no retention sweep or scheduler** is part of this migration revision — the
  retention requirement is a **separate follow-up decision** (§5);
* **secret rotation** is handled by counting under both the current and the
  previous value of each secret (§6), so no counter is reset, and the current
  and the previous value are **always deployed together** — the new value is
  never deployed on its own;
* the **initial retention target is one hour**, and it must never be shorter
  than the 15-minute rate-limit window (§5);
* **no forwarded address header is trusted** (§9A). The socket peer is used,
  and the per-identifier limit of 5 carries the real protection.

The code that implements these is in place and tested (§0), and the migration
file now exists and has been verified locally. What remains is the
**approval to apply the migration anywhere shared**, the **retention job**,
and the **endpoint itself**.
