# Incident record: migration `0004_rbac` applied to the production database

Date: 2026-12-13
Milestone: M6, Gate 1 (custom RBAC)
Status: **acknowledged by the owner. The change is left in place. No further
migration may be run against production.**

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

## Follow-up (not part of Gate 1)

The root cause is that `migrations/env.py` resolves its target differently
from every other database-writing command. Two changes would close it:

- make `migrations/env.py` use `app.admin.db_guard.assert_safe_target()` (or
  the same Neon and pooled-host checks) so a migration cannot reach production
  by accident, and
- make the Alembic invocation in the local documentation use a variable that
  cannot silently point at production.

Neither change is in this commit. The Gate 1 commit is limited to the reviewed
RBAC work, and changing the migration machinery inside it would mix an
unreviewed change into a reviewed milestone. This belongs in its own change
with its own review.
