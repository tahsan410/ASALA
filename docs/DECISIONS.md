# ASALA Decision Log

Only decisions confirmed by the owner are listed as Confirmed. Nothing is invented here.

## Confirmed

### Design
- Storefront follows `ASALA_com.html` exactly (layout, sections, text, spacing, interactions). No new hero, batch-trace card or extra sections.
- Locked palette: Cream #FBF6EC, Sand #F3E9D6, Warm White #FFFDF8, Line #E6D9C0, Honey #E0A42E, Espresso #2B1D12, Cocoa #6B5846, Terracotta #B4531A, Terracotta Deep #98430F, Brick #A63A2B. Changes need owner approval.
- Success green #4F7A4A only for status indicators (paid, delivered, in stock). Forest Green only in the original logo.
- Logo: temporary placeholder until the original high-resolution file is supplied. Never recreate or modify it.
- Demo images are kept as clearly labeled temporary samples. Final catalog and photos come from the owner later.

### Business rules
- Inventory costing: FIFO.
- Stock is reserved when an order is Confirmed, and released on cancellation or expiry. Expired reservations never reduce available stock, even if the cleanup job has not run.
- COD: the delivery charge is paid in advance; the product amount is collected on delivery.
- Payments at launch: COD and manual bKash/Nagad transaction-ID verification. No automated gateway is claimed until it is real.
- Delivery charges (configurable): BPATC 0, Dhaka City 60, outside Dhaka 110.
- Out of scope for the first release: reseller system, paid membership.

### Infrastructure and safety
- Budget is 0. No paid service or payment method without explicit owner approval.
- Hosting: Cloudflare Pages (site), Render free web service (API), Neon PostgreSQL, Cloudinary (images), GitHub (code, Actions).
- No false uptime claims. Cold starts are handled with a visible "waking up" screen and retries.
- Checkout uses one idempotency key per attempt plus a database unique constraint.
- Cached at Cloudflare: public product, category and site content only. Never cached: carts, checkout, orders, accounts, admin responses.
- Backups: encrypted before upload, stored in a Dropbox App Folder, private key kept offline on paper. A backup counts as tested only after an upload, an integrity check and a restore drill succeed.

### Access control (M6, confirmed by the owner)
- There is exactly **one Owner**, named by the single row of `asala_owner_holder` and not by a role code. The Owner holds every permission.
- Every other staff member holds **only explicit grants**. A role bundle is never consulted at request time.
- The permission catalogue is **closed** (24 codes). A code outside it is never granted and never accepted.
- Six of the 24 codes belong to a **later milestone** (`orders.*`, `shipments.manage`, `payments.*`). They stay in the catalogue, so it is whole and the codes are stable, but they are **not grantable yet**: the server refuses a grant that names one with `403`, for the Owner as well. The interface does not offer them either, but the interface is not the boundary; the service is. The Owner still holds all 24 codes, because the Owner holds the catalogue through the owner row and not through grants.
- The `staff.*` permissions are **Owner-only**. A regular Admin can never manage staff, grant permissions or change anybody's access, so there is no delegation and no self-promotion.
- Nobody may change their own permission set, and the Owner's account can neither be suspended nor have its permissions changed.
- There is **no way to create a second `super_admin`**: no command, no endpoint, and a database trigger refuses a second grant even if the row is inserted directly.
- A **migration never designates an Owner**. The designation is a separate, guarded local command.
- Until an Owner is explicitly designated, **every Owner-only endpoint answers 403**. There is no first-becomes-the-owner rule.
- MFA recovery uses **one-time hashed recovery codes** and needs the account password as well. A recovery grants no role and no permission, and the code is spent the moment it is used. Recovery and permission changes are written to the append-only audit log.

### Recorded incident (M6, Gate 1)
- Migration `0004_rbac` was applied to the **production** Neon database by mistake, because Alembic takes its target from `ASALA_MIGRATION_DATABASE_URL` and does not use the `db_guard` that protects the owner-only admin commands. The change was additive and empty: `staff_permissions` and `asala_owner_holder` hold 0 rows, no Owner was designated, no existing data was changed. The owner **acknowledged the change and left it in place**; production is at the head of the migration chain in a consistent state, and downgrading would mean a second write against production to undo the first.
- The rules that follow: **no Owner may be designated against production**, no production seeding, testing or deploy, and **no further migration may be run against production** without the owner's explicit approval.
- The full account, the evidence and the follow-up are in `docs/INCIDENT_0004_RBAC_PRODUCTION.md`. The root cause is still live: the local `ASALA_MIGRATION_DATABASE_URL` points at production.

## Open (owner to decide at the phase shown)

1. How long a stock reservation lasts before it expires (Phase 4).
2. Whether orders are confirmed automatically after the delivery charge is verified, or only by an admin (Phase 4).
3. Whether the delivery charge counts as revenue or is passed through to the courier (Phase 5).
4. Referral and loyalty reward limits so rewards never sell below cost, and how phone numbers are verified without SMS (Phase 6).
5. Review rules, for example verified buyers only (Phase 6).
6. Original logo file, final product list, product photos (before launch).
