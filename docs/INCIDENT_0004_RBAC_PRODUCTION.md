# Incident record: migration `0004_rbac` applied to the production database

Date: 2026-12-13
Milestone: M6, Gate 1 (custom RBAC)
Status: **acknowledged by the owner. The change is left in place. No further
migration may be run against production.**

Follow-up status: **closed.** The migration safety gate described under
"Follow-up" below is implemented on the separate branch
`fix/migration-safety-guard` (based on Gate 1 commit `fa84d99`). It is not
merged and nothing was deployed.

## What happened

While preparing the local test database for the Gate 1 browser journey, the
command

```powershell
.\.venv\Scripts\python -m alembic upgrade head
```

was run with the local database in `ASALA_DATABASE_URL`. Alembic ignored that
variable. `backend/migrations/env.py` reads the migration target from
`get_settings().migration_database_url`, which maps to
`ASALA_MIGRATION_DATABASE_URL` in the local, gitignored `backend/.env`. That
variable points at the Neon production database (`neondb`). The migration
therefore ran against production.

## Why the safety net did not catch it

The owner-only admin commands (`bootstrap_super_admin`, `designate_owner`,
`create_admin`, `reset_mfa`, `recover_owner_mfa`, `cleanup_e2e_accounts`) all
go through `app.admin.db_guard.assert_safe_target()`, which refuses a Neon
host, a pooled host, and any database outside
`ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE`. **Alembic does not use that guard.**
`migrations/env.py` has its own, weaker check: `direct_migration_url()` only
refuses a pooled (`-pooler`) host. A direct production host is accepted.

This is the gap that allowed the change. See "Follow-up" below.

## What changed in production

Migration `0004_rbac` was applied in full:

- `permissions`: the 24 catalogue codes were seeded (the table already
  existed and held 24 rows afterwards; the codes are inserted with
  `ON CONFLICT (code) DO NOTHING`, so no existing row was overwritten).
- `staff_permissions`: table created. **0 rows.**
- `asala_owner_holder`: table created, **0 rows.** No Owner was designated.
- `asala_guard_single_super_admin()` plus the trigger
  `trg_staff_user_roles_single_super_admin` on `staff_user_roles`: created.
- `ck_staff_users_status_valid` on `staff_users`: re-created with the added
  value `suspended`. The previous values (`active`, `disabled`) still hold and
  every existing row is unchanged.

Nothing was deleted, and no existing data was modified. Verified read-only
against production after the fact:

| Object | Rows |
|---|---|
| `staff_permissions` | 0 |
| `asala_owner_holder` | 0 |
| `staff_users` | 0 |
| `staff_user_roles` | 0 |
| `permissions` | 24 (the catalogue) |
| `products` | 6 (pre-existing) |
| `categories` | 6 (pre-existing) |
| `roles` | 7 (pre-existing) |

The application code was never deployed, so no application request could have
reached the new tables.

## Why the change was left in place

The owner's decision, and it is the correct one: production is now at
`0004_rbac`, the head of the chain, in a consistent state. Downgrading would
mean a **second** write against production to undo a first: it would drop
`staff_permissions` and `asala_owner_holder` and remove `suspended` from the
status check. That is more risk than leaving an additive, empty, consistent
schema in place. Production has no staff accounts, so no grant and no Owner
row exists and the schema grants nobody anything by itself.

## The operational rules that follow from this

1. **No Owner may be designated against production.** `designate_owner` is
   guarded and refuses a Neon host, so it cannot happen by accident.
2. **No production seeding, no production testing, no production deploy**
   until the owner says so.
3. **No further migration may be run against production** until the owner
   approves it. The next migration (`0005` or later) must be run on a scratch
   branch first, and the production run must be a deliberate, separate step.
4. `ASALA_MIGRATION_DATABASE_URL` in the local `.env` points at production.
   **Change it to a local or scratch database before running any Alembic
   command.** This is the root cause and it is still live.

## Follow-up: the migration safety gate (implemented)

The root cause is that `migrations/env.py` resolved its target differently
from every other database-writing command, and that the only check on that
path was "the URL is set" and "the host is not pooled".

The fix is a separate change on branch `fix/migration-safety-guard`, based on
Gate 1 commit `fa84d99`. The Gate 1 commit itself is unchanged, and the
migrations `0001` through `0004` are byte-for-byte unchanged.

### What was added

- `backend/migrations/guard.py`: a fail-closed pre-connection gate. It
  rejects a missing or non-PostgreSQL URL, a pooled host, an unknown host, a
  database that is not exactly allow-listed, a Neon target with no explicit
  host declaration, a Neon target with no matching authorization, conflicting
  scratch and production authorizations, and an authorization that names a
  different host or database than the target.
- `backend/migrations/env.py`: online migrations call
  `resolve_configured_target()` before connecting and
  `verify_connected_database()` before `context.run_migrations()`. The live
  `current_database()` must equal the allow-listed database before any DDL.
- `backend/app/config.py`: the five migration configuration values
  (`migration_allowed_database`, `migration_scratch_authorization`,
  `migration_production_authorization`, `migration_production_host`, plus the
  existing `migration_database_url`).
- `backend/tests/test_migration_guard.py` and
  `backend/tests/test_migration_guard_pg.py`: unit and real-PostgreSQL
  integration coverage of every authorization path.
- `.github/workflows/backend-tests.yml`: the CI migration step now declares
  `ASALA_MIGRATION_ALLOWED_DATABASE=asala_ci` for its disposable database.

### The three authorized target shapes

1. **Local disposable PostgreSQL** — the exact database is allow-listed.
2. **Neon scratch** — the exact database is allow-listed, the host is declared
   through `ASALA_MIGRATION_PRODUCTION_HOST`, and a separate
   `ASALA_MIGRATION_SCRATCH_AUTHORIZATION=host=database` names that exact
   host and database.
3. **Neon production** — the exact database is allow-listed, the host is
   declared through `ASALA_MIGRATION_PRODUCTION_HOST`, and a separate
   `ASALA_MIGRATION_PRODUCTION_AUTHORIZATION=host=database` names that exact
   host and database.

The authorization strings are target-bound, not flags: a merely non-empty
environment variable is not sufficient, and a scratch authorization never
authorizes production. The hostname substring `scratch` is never the
control. Pooled connections are always refused. Refusal messages never
contain a URL, password, or secret.

Offline SQL generation (`alembic upgrade head --sql`) is unchanged and stays
database-independent.

### Standing operational rules

1. **No Owner may be designated against production.** `designate_owner` is
   guarded and refuses a Neon host, so it cannot happen by accident.
2. **No production seeding, no production testing, no production deploy**
   until the owner says so.
3. **No further migration may be run against production** until the owner
   approves it. The next migration (`0005` or later) must be run on a scratch
   branch first, and the production run must be a deliberate, separate step
   with the two production authorization values set for that run only.
4. `ASALA_MIGRATION_DATABASE_URL` in the local `backend/.env` points at
   production. The gate now refuses that target by default, because the
   allow-list and the authorizations are not set. Do not rely on the local
   `.env` as a safety mechanism; set the variables explicitly per run.

### Note on an unsafe intermediate configuration

During development of the gate, one intermediate configuration allowed a
scratch-style authorization to reach a Neon target and returned a success
exit code. Read-only inspection afterwards showed no new write beyond the
already-applied `0004_rbac` schema: no new tables, no rows, no changed
version beyond `0004_rbac`. The design was then corrected so that a Neon
target requires an explicit `ASALA_MIGRATION_PRODUCTION_HOST` declaration,
and every subsequent production attempt refused with a non-zero exit code.
The final gate is the version described above.
