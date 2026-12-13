# Database migrations (Alembic)

Status: written against `docs/DB_SCHEMA.md` Revision 5.2.

> **Migration `0004_rbac` was applied to the production Neon database by
> mistake.** The schema change was acknowledged by the owner and left in
> place; no data was changed. The full account is in
> `docs/INCIDENT_0004_RBAC_PRODUCTION.md`. Read it before running any Alembic
> command: the local `ASALA_MIGRATION_DATABASE_URL` still points at
> production, and Alembic does **not** use the `db_guard` that protects the
> owner-only admin commands.

## Layout (all under `backend/`)

- `alembic.ini`, `migrations/env.py`: configuration. No URL or secret is stored in either file.
- `migrations/snapshots/v0001/`: a FROZEN copy of the reviewed models. Revision 0001 is built from it, so it never changes when the application models change. Never edit it (a test checks).
- `migrations/versions/`
  - `0001_initial_schema`: the sequence, all 62 tables, constraints, foreign keys and indexes. Downgrade drops everything, and refuses to run if orders, payments, sales, stock, ledger, audit or customer rows exist.
  - `0002_db_objects`: 3 views, 15 functions, 50 triggers (see below). Downgrade drops them and touches no data.
  - `0003_reference_data`: only values you CONFIRMED (settings, 3 delivery zones, referral milestones, loyalty rule, 7 role codes). Downgrade removes just those rows.
  - `0004_rbac`: the M6 Gate 1 RBAC schema. It seeds the 24 permission codes, creates `staff_permissions` and `asala_owner_holder`, adds the `asala_guard_single_super_admin` guard, and extends the staff status check with `suspended`. It never designates an Owner. Downgrade drops the two new tables and the guard, and narrows the status check back.

## What 0002 contains

- Views: `order_payment_summary`, `order_return_summary`, `order_reward_margin_report`.
- Triggers: no DELETE on financial and history tables; no UPDATE on append-only tables; `audit_logs` guard (deletes only inside the retention function); `stock_holds` and `checkout_sessions` delete guards; order status guard (confirmation needs the advance requirement; `delivered -> returned` needs everything returned); cumulative return quantity cap.
- Functions: `sweep_expired_order`, `sweep_expired_checkout_session`, `find_expired_hold_candidates`, `release_order_rewards`, `purge_abandoned_checkouts`, `purge_expired_audit_logs`, `purge_old_login_attempts`, `scrub_expired_order_contacts`, plus the trigger functions.

## Safe order of work

1. Run the offline tests (no database): `.\.venv\Scripts\python -m pytest tests\test_migrations.py -v`
2. Preview the SQL without any database:
   `New-Item -ItemType Directory -Force restore-test | Out-Null`
   `.\.venv\Scripts\python -m alembic upgrade head --sql | Out-File -Encoding utf8 restore-test\preview.sql`
   (the `restore-test` folder is ignored by Git)
3. Only after you have reviewed it: create a **scratch Neon branch**, put its **direct** connection string (no `-pooler` in the host) in your local `.env` as `ASALA_MIGRATION_DATABASE_URL`, then `.\.venv\Scripts\python -m alembic upgrade head`. Migrations refuse to run without that variable or with a pooled host.
4. Never run a migration on the production branch before it has passed on a scratch branch.

> **Check the value of `ASALA_MIGRATION_DATABASE_URL` before every Alembic run.**
> Alembic resolves its target from that variable and **not** from
> `ASALA_DATABASE_URL`, and it does **not** use the `db_guard` that refuses a
> Neon host for the owner-only admin commands. A direct production host is
> accepted. Setting `ASALA_DATABASE_URL` to a local database does not protect
> the migration: this is exactly how `0004_rbac` reached production
> (`docs/INCIDENT_0004_RBAC_PRODUCTION.md`).

## M5 (admin sign-in and pictures) added no migration

The admin area of milestone 5 uses tables that already existed: `staff_users`, `staff_mfa_credentials`,
`auth_sessions`, `staff_user_roles`, `audit_logs` and `product_images`. The role codes `super_admin` and
`admin` were already seeded by `0003_reference_data`.

Nothing in `migrations/versions/` was changed and `migrations/snapshots/v0001/` was not touched, so
`alembic upgrade head --sql` still produces the same SQL as before M5. The offline migration tests
(`tests/test_migrations.py`) check that the history is one linear chain ending at the expected head, and
they still pass.

## Future migrations

`alembic revision --autogenerate -m "..."` compares the database with the current models. Review every generated file. Leave `snapshots/v0001` alone. When a later migration intentionally changes the models, update or remove `test_snapshot_ddl_equals_the_reviewed_models`.

## Ambiguities and limits (nothing was guessed)

1. **Not seeded, undecided:** zone-to-district/area mapping (`delivery_zone_areas`); the permission list and role-permission matrix; ledger accounts and their types; the delivery-charge classification; the five referral free products and `reward_eligible_variants`; production expense categories; `referral_review_burst_*` values.
2. **Roles and grants are not created.** `asala_owner`, `asala_app`, `asala_backup`, REVOKE and GRANT need passwords and a deployment decision. The triggers protect the data regardless of role, but until roles exist any session could set the `asala.retention_job` flag that lets `audit_logs` rows be deleted. Role separation closes that gap.
3. **Sweep shape:** the schema calls it one function; to keep "one order or session per transaction", it is `find_expired_hold_candidates(limit)` plus `sweep_expired_order(id)` and `sweep_expired_checkout_session(id)`. The application loops, one call per transaction.
4. **Sweep cancellation also releases rewards** (it is a cancellation before delivery). A `revoked` reward is not restored and gets no release event, because the release table only allows `earned` or `expired` afterwards.
5. **`order_payment_summary`** counts only `kind = 'payment'` rows (refunds are excluded) and does not filter by payment purpose.
6. **Append-only tables are also delete-protected** (`variant_price_history` and `referral_risk_signals` were missing from the 7B delete list; fixed).
7. The status guard is `UPDATE` only, as specified; an order inserted directly with status `confirmed` is not checked.
8. `TRUNCATE` is not trigger-guarded (it needs privileges the app role will not have once roles exist).
9. Customer erasure (anonymization) and the abandoned-session status updates beyond the sweep are service steps, not database functions.
