# ASALA Database Schema (design only, revision 5.2)

Status: **design document for review. No models, migrations or database changes exist yet.**
Labels: **Confirmed** = decided by the owner. **Proposed** = my recommendation, needs owner approval. **Open** = owner must decide before launch.

## 0. Revision history

**Revision 5.2 (this version, locking and returns clarification)**
- **Confirmed (owner approved):** the `LEAST` cap and proportional partial-return cost formula, the `BEFORE UPDATE` trigger enforcing the advance requirement before confirmation, and the deterministic reward margin estimate rule (items sorted by SKU then item id, "as if this order consumes next", ignoring other reservations and holds).
- **Locking fix:** the cancel-or-return recipe is split into explicit, hierarchy-safe recipes. Operations are now two classes: stock-affecting (start at stock rows) and order-only (never touch stock or lots). A return **after** delivery locks stock rows, then lots, then the order, then child rows. A return **before** delivery (and a cancellation) changes no stock, because stock leaves only at delivery, so it locks the order and its children only.
- **Hierarchy extended:** level 8 covers shipments, sales returns and other order child rows; new level 9 covers customer-level program rows (rewards, referrals), always taken after the order lock. Every return, refund, reward-review and delivery workflow was re-checked against the hierarchy.
- **State changes during a transaction:** an operation decides its class from an unlocked read and re-verifies under the order lock; if the state changed, it rolls back and restarts as the right class. It never requests stock locks while holding an order lock.
- Tests added for concurrent return-vs-delivery and return-vs-cancellation, including deadlock checks.
- **Confirmed (owner approved):** the two operation classes with the restart rule, and lock levels 8 and 9.
- **Business decision recorded (Confirmed): reward release on pre-delivery cancellation.** If an order that used a reward is cancelled before delivery, the reward is automatically released back to the customer in the same transaction as the cancellation. The original expiry date is preserved; a reward already expired stays expired. An append-only `reward_release_events` row with reason `order_cancelled_before_delivery` makes it auditable, and its uniqueness prevents a duplicate release.
- **Confirmed (owner approved) after review:** an order returned before delivery follows the admin-review path for its reward (only a cancellation releases a reward automatically); a referral is voided only when its order becomes fully `returned`; the two backing triggers (cumulative return cap, and `delivered -> returned` only when nothing is left to return); and `reward_redemptions.products_used` and `gift_box_used`. Refund amount calculation and the delivery-charge refund policy stay explicitly Open.
- **Business decision recorded (Confirmed): partial returns.** An order stays `delivered` while any delivered quantity is unreturned. Partial returns are tracked separately by return records with quantities, and the order becomes `returned` only when all delivered quantities have been returned. A derived view `order_return_summary` and a backing trigger enforce this.

**Revision 5.1 (clarification only)**
- **Confirmed:** the reward margin check covers the whole order, is evaluated once when the reward is applied at submission, and is never re-evaluated automatically.
- **New:** the FIFO COGS basis of that evaluation is now preserved line by line (`order_reward_margin_check_lines`, plus a `basis_version`), so it is reproducible. Revision 5 stored only the totals, which was not enough. Both the estimate and the real allocation use one shared deterministic cost function. Realized margin is reported separately after delivery through a derived view and never changes the stored evaluation.

**Revision 5**
1. **Confirmed:** the advance requirement must be met before an admin can confirm an order (zero-advance orders meet it without a payment; others need verified payments covering `advance_required`; a payment still awaiting verification does not count).
2. **Confirmed:** no stacking means one reward per order and one discount source per order line.
3. **Confirmed:** if a checkout hold expires before submission, live stock is re-checked under database locks; a fresh hold is created if stock is available, otherwise the whole submission is rejected. The uniqueness of holds per session and variant now applies to active holds only, so a fresh hold can be inserted.
4. **Confirmed:** exact-to-the-cent lot costs with fully deterministic remainder allocation (batch allocation, lot consumption and returns), including a cap that keeps `cost_remaining` valid.
5. **Confirmed:** reward margin = (net product revenue - FIFO COGS) / net product revenue x 100, after discounts, excluding delivery charges. A reward is **rejected** (not capped) when net revenue is zero or the margin is below the configurable minimum (15%). A new append-only `order_reward_margin_checks` table stores the evaluation, and a database check enforces the rule on stored rows.
6. **Confirmed:** a manually reinstated reward keeps its original expiry date.
Still open or configurable for later: referral fraud threshold values, legal retention periods, delivery-charge accounting classification.

**Revision 4:** zero-advance BPATC COD handling, reward expiry 90 days, minimum margin 15%, fraud review instead of auto-rejection, abandoned checkout retention 30 days, no automatic reward reinstatement, separate delivery-charge ledger account, global lock hierarchy, payment and confirmation locking, order item and lot constraints, guarded cleanup.
**Revision 3:** two hold durations, atomic hold-to-reservation conversion, `placed_at`, loyalty reversal events, NULL-safe delivery zone areas, subtotal definition.
**Revision 2:** holds vs reservations, mandatory admin confirmation, separate revenue streams, rounding, status flow, retention, rewards, NULL-safe stock movements, no hard deletes of financial history, safe anonymization.

All previously confirmed decisions and the referral and loyalty reward milestones are unchanged.

## 1. Conventions

- PostgreSQL via SQLAlchemy 2 (`DeclarativeBase`, `Mapped[]`, `mapped_column`), Alembic migrations, psycopg 3.
- Primary keys: `id uuid PRIMARY KEY DEFAULT gen_random_uuid()`. Exceptions: join tables use composite keys; `stock_levels` uses `variant_id`.
- Standard columns on mutable tables: `created_at timestamptz NOT NULL DEFAULT now()`, `updated_at timestamptz NOT NULL DEFAULT now()`. Master data uses `deleted_at timestamptz NULL` (archive, never delete).
- Money: `NUMERIC(12,2)` BDT, never float. Per-unit costs: `NUMERIC(14,4)`. Python: `Decimal`.
- **Rounding (Confirmed):** ROUND_HALF_UP to 2 decimals per line, using exact `Decimal` arithmetic. Cost allocation and consumption follow the deterministic rules in section 5 (batch allocation, lot consumption, returns), so the same inputs always give the same cents.
- Quantities `integer`; weights integer grams.
- Status and type columns are `text` + `CHECK (col IN (...))`, not native enums.
- One constraint naming convention (`pk_`, `fk_`, `uq_`, `ck_`, `ix_`). Relationships default to `lazy="raise"`.
- Email unique on `lower(email)`. Phone normalized `+8801XXXXXXXXX`.
- Derived money is computed (generated columns or views), not stored, wherever possible.
- **NULL rule:** a plain `UNIQUE` treats NULLs as distinct. Every unique key that includes a nullable column is either made `NOT NULL` or split into partial indexes (see stock movements). Intentional NULL cases are noted where they occur.

## 2. Relationship overview

```mermaid
erDiagram
  staff_users ||--o{ staff_user_roles : has
  roles ||--o{ staff_user_roles : grants
  roles ||--o{ role_permissions : has
  permissions ||--o{ role_permissions : in
  staff_users ||--o{ staff_permissions : holds
  permissions ||--o{ staff_permissions : granted
  staff_users ||--o| asala_owner_holder : is_the_owner_of
  customers ||--o{ customer_addresses : has
  categories ||--o{ products : contains
  products ||--o{ product_variants : has
  product_variants ||--|| stock_levels : "lock anchor"
  product_variants ||--o{ inventory_lots : "FIFO lots"
  inventory_lots ||--o{ stock_movements : logs
  production_batches ||--o{ production_batch_outputs : yields
  production_batch_outputs ||--o| inventory_lots : "creates once"
  customers ||--o{ checkout_sessions : starts
  checkout_sessions ||--o{ stock_holds : "temporary holds"
  checkout_sessions ||--o| orders : "submitted as"
  customers ||--o{ orders : places
  orders ||--o{ order_items : contains
  order_items ||--o| stock_holds : "review hold"
  order_items ||--o| stock_reservations : "confirmed reservation"
  orders ||--o{ order_events : tracks
  orders ||--o{ payments : paid_by
  orders ||--o{ shipments : delivered_by
  shipments ||--o{ shipment_courier_costs : costs
  orders ||--o| sales : "recognized once"
  sales ||--o{ sale_items : lines
  sale_items ||--o{ sale_cost_allocations : "FIFO cost"
  customers ||--o{ referrals : refers
  customers ||--o{ customer_rewards : earns
  customer_rewards ||--o{ reward_redemptions : used_in
```

## 3. Module 1: Users, roles, addresses

Customers and staff are separate tables with separate login flows.

**customers** (a row with `password_hash IS NULL` is a contact-only record, for example an offline customer added by staff with consent)
- `id`, `phone text NULL`, `email text NULL`, `full_name text NOT NULL`, `password_hash text NULL` (Argon2id), `status text NOT NULL DEFAULT 'active'` CHECK (`active`,`blocked`,`erased`), `phone_verified_at`, `email_verified_at`, `privacy_consent_at`, `last_login_at`, `erased_at timestamptz NULL`, standard columns.
- **`phone` is nullable only for erased customers:** `CHECK ((status = 'erased' AND phone IS NULL AND email IS NULL AND password_hash IS NULL) OR (status <> 'erased' AND phone IS NOT NULL))`.
- `UNIQUE (phone)` (NULLs are distinct here on purpose: many erased customers can have no phone); unique index on `lower(email)` WHERE email IS NOT NULL; `CHECK (phone IS NULL OR phone ~ '^\+[0-9]{8,15}$')`.
- Guest checkout does not create a customer; contact details are snapshotted on the order.

**Safe anonymization (erasure)**, one transaction:
1. `phone = NULL`, `email = NULL`, `password_hash = NULL`, `full_name = 'Erased customer'`, `status = 'erased'`, `erased_at = now()`. Setting the phone to NULL (not a fake value) cannot collide with the unique key and frees the number if the person registers again later; a new registration is a new customer row.
2. Hard-delete the customer's addresses, sessions, one-time tokens and referral code.
3. Unredeemed rewards become `revoked`; history stays.
4. The customer's orders, sales and referral records stay linked by `customer_id`, which no longer identifies anyone. Each order's `contact_scrub_after` is set to `erased_at + 90 days` (section 6).
5. No hash of the phone number is kept.
6. An audit entry records the erasure without personal data.
Subject to legal and accounting retention requirements (the owner or accountant confirms the required period; financial amounts are never deleted).

**customer_addresses**: `id`, `customer_id FK ON DELETE CASCADE`, `label`, `recipient_name`, `phone`, `district`, `area`, `address_line`, `notes`, `is_default`, `deleted_at`. One default per customer (unique partial index).

**staff_users**: `id`, `email`, `full_name`, `password_hash`, `status` (`active`,`suspended`,`disabled`), `failed_login_count`, `locked_until`, `last_login_at`, `created_by_staff_id`, standard columns. Unique on `lower(email)`. Staff are disabled, never deleted. `suspended` was added by migration `0004_rbac`: it keeps the account but stops it signing in, and the Owner can lift it again.
**roles** (`code UNIQUE`: `super_admin`, `admin`, `order_manager`, `inventory_manager`, `accountant`, `customer_support`, `delivery_manager`), **permissions** (`code UNIQUE`), **role_permissions** `(role_id, permission_id)`, **staff_user_roles** `(staff_user_id, role_id)`. Authorization is always checked in the backend.

**Access control (migration `0004_rbac`)**
- `permissions` is **seeded** with the closed catalogue of **24 codes** (see `backend/app/admin/permissions.py`). A code outside the catalogue is never granted and never accepted. Six of the 24 (`orders.*`, `shipments.manage`, `payments.*`) are **reserved** for a later milestone: they are seeded like the rest, so the catalogue is whole, but they are not grantable yet. The refusal is in the service, not in the interface: a grant naming one is refused with `403` and the code `reserved_permission_forbidden`, for the Owner as well, and a row for a reserved code that somehow reached `staff_permissions` confers no access. The Owner still holds all 24 codes, because the Owner holds the catalogue through the `asala_owner_holder` row and not through grants.
- `staff_permissions` `(staff_user_id, permission_id)` is where the access that counts is written: one explicit grant, one named account. `permission_id` is `ON DELETE RESTRICT`, so a permission in use cannot be deleted and a granted access cannot vanish silently. `granted_by_staff_id` and `granted_at` say who granted it and when.
- `asala_owner_holder` holds **exactly one row**: `id` is a constant boolean with a `CHECK (id)`, so a second row cannot be inserted, and `staff_user_id` is `UNIQUE`. The Owner is named by a **row**, not by a role code. The table is created **empty** on purpose: a migration never designates an Owner, and no web endpoint can.
- The trigger `trg_staff_user_roles_single_super_admin` (function `asala_guard_single_super_admin`) refuses a second `super_admin` grant even when the row is inserted directly, so the "at most one Super Admin" rule does not depend on the application code.
- `role_permissions` and `staff_user_roles` are kept for the role codes, but they are **not** consulted at request time: a role bundle is never a way to gain access.

**Authentication support**
- `staff_mfa_credentials`: `staff_user_id PK/FK`, `totp_secret_encrypted bytea` (encrypted with a server-side key), `enabled_at`.
- `staff_recovery_codes`: `id`, `staff_user_id`, `code_hash`, `used_at`.
- `auth_sessions`: `id`, `customer_id NULL`, `staff_user_id NULL`, `refresh_token_hash UNIQUE`, `created_at`, `expires_at`, `revoked_at`; `CHECK (num_nonnulls(customer_id, staff_user_id) = 1)`. Only hashes are stored.
- `one_time_tokens`: `id`, `purpose`, `customer_id`/`staff_user_id` (exactly one), `token_hash UNIQUE`, `expires_at`, `used_at`. Single use via `UPDATE ... WHERE used_at IS NULL AND expires_at > now()`.
- `login_attempts`: `id`, `subject_kind`, `identifier_hash`, `ip inet NULL`, `succeeded`, `created_at`. Index `(identifier_hash, created_at)`. **Retention: 90 days (Confirmed).**

## 4. Module 2: Categories, products, variants

**categories**: `id`, `parent_id NULL`, `slug UNIQUE`, `name_bn`, `name_en`, `sort_order`, `is_active`, `deleted_at`.
**products**: `id`, `slug UNIQUE`, `name_bn`, `name_en`, `category_id FK`, `short_description`, `description`, `ingredients`, `usage_instructions`, `specifications jsonb`, `is_active`, `is_featured`, `seo_title`, `seo_description`, `deleted_at`.
**product_variants** (the sellable unit): `id`, `product_id FK`, `sku UNIQUE`, `label`, `net_weight_g int CHECK (> 0)`, `price numeric(12,2) CHECK (>= 0)`, `compare_at_price numeric(12,2) NULL` (previous price), `is_active`, `sort_order`, `deleted_at`; `UNIQUE (product_id, label)`; `CHECK (compare_at_price IS NULL OR compare_at_price >= price)`.
**variant_price_history** (append-only): `variant_id`, `price`, `compare_at_price`, `changed_by_staff_id`, `changed_at`.
**product_images**: `id`, `product_id`, `variant_id NULL`, `cloudinary_public_id` (ID only, not a URL), `alt_text`, `sort_order`, `is_primary` (one primary per product).

Reseller pricing is not built. Orders snapshot prices, so a future price list will not change existing tables.

## 5. Module 3: Inventory, FIFO, movements, holds and reservations

### 5.1 Production costing (built in Phase 4)
- **production_batches**: `id`, `batch_code UNIQUE`, `product_id`, `produced_on`, `status` (`draft`,`approved`,`cancelled`), `cost_allocation_method DEFAULT 'by_weight'`, `total_cost numeric(12,2) NULL`, `total_weight_g bigint NULL` (frozen at approval), `notes`, `created_by_staff_id`, `approved_by_staff_id`, `approved_at`.
- **production_expense_categories**: `id`, `name UNIQUE`, `is_active`.
- **production_batch_expenses**: `id`, `batch_id`, `category_id`, `description`, `amount CHECK (>= 0)`, `incurred_on`, `recorded_by_staff_id`. Locked once the batch is approved.
- **production_batch_outputs**: `id`, `batch_id`, `variant_id`, `quantity_produced CHECK (> 0)`, `unit_weight_g CHECK (> 0)`, `allocated_unit_cost numeric(14,4)`, `allocated_total_cost numeric(12,2)`, `CHECK (allocated_unit_cost >= 0 AND allocated_total_cost >= 0)`, `UNIQUE (batch_id, variant_id)`.
- **Deterministic batch allocation (Confirmed):** output weight = `quantity_produced x unit_weight_g`. Sort the outputs by variant SKU ascending (SKUs are unique). Every output except the last gets `ROUND_HALF_UP(batch_total_cost x output_weight / batch_total_weight, 2)`. **The last output gets `batch_total_cost` minus the sum of the others**, so the allocated totals equal the batch total exactly. If that remainder would be negative, approval is rejected with an error and nothing is clamped silently. `allocated_unit_cost = ROUND_HALF_UP(allocated_total_cost / quantity_produced, 4)`.
- Example: cost 6,800 over 10,000 g = 0.68 per g, so 100 g = 68.00 and 250 g = 170.00.

### 5.2 FIFO stock

**inventory_lots**: `id`, `variant_id`, `production_batch_output_id NULL`, `source_type` (`production`,`opening_balance`,`adjustment_in`,`return`), `received_at` (FIFO key), `unit_cost numeric(14,4) NOT NULL`, `total_cost numeric(12,2) NOT NULL`, `cost_remaining numeric(12,2) NOT NULL`, `quantity_received integer NOT NULL`, `quantity_remaining integer NOT NULL`, `expires_on NULL`.
- Cost and quantity constraints (all `CHECK`):
  - `quantity_received > 0`, `unit_cost >= 0`, `total_cost >= 0`
  - `quantity_remaining BETWEEN 0 AND quantity_received`
  - `cost_remaining BETWEEN 0 AND total_cost`
  - `quantity_remaining > 0 OR cost_remaining = 0` (an empty lot holds no cost)
  - `quantity_remaining < quantity_received OR cost_remaining = total_cost` (an untouched lot holds its full cost)
  - `ABS(total_cost - unit_cost * quantity_received) <= quantity_received * 0.00005 + 0.005` (total and per-unit cost agree within the rounding of a 4-decimal unit cost; `total_cost` is the authoritative figure)
  - `(source_type = 'production') = (production_batch_output_id IS NOT NULL)`
- `UNIQUE (production_batch_output_id)` (NULLs allowed on purpose for non-production lots): a batch output creates stock once.
- **Exact-to-the-cent cost settlement (Confirmed), deterministic.** The principle, the `LEAST` cap and the proportional partial-return formula are all Confirmed:
  - **Consuming `q` units** from a lot (FIFO, oldest `received_at` then `id` first): if `q = quantity_remaining` (the lot empties), the cost is `cost_remaining`; otherwise the cost is `LEAST(ROUND_HALF_UP(q x unit_cost, 2), cost_remaining)`. The cap keeps `cost_remaining` valid, and the last consumption always takes whatever is left, so a lot's outflow costs add up to its `total_cost` to the cent.
  - **A sale spanning several lots** writes one allocation row per lot, computed in FIFO order inside one transaction; the item's COGS is the sum of those rows. The result depends only on the lot state, so a retry gives the same cents.
  - **Returns** re-enter as a new `return` lot at their original allocation cost: returning all units of an allocation gives its `cost_amount`; a partial return gives `LEAST(ROUND_HALF_UP(cost_amount x q / allocation_quantity, 2), cost_amount - cost already returned)`.
  - **One shared function (Confirmed requirement):** real allocation at delivery and the submission-time reward margin estimate (section 9) use the same deterministic FIFO cost function, so both follow exactly the same method and rounding.
- Nightly reconciliation per lot: `total_cost = cost_remaining + SUM(sale_cost_allocations.cost_amount) + SUM(cost of damage, write-off and adjustment-out movements)`; returned stock enters as a new `return` lot at its original unit cost.
- FIFO index `(variant_id, received_at, id) WHERE quantity_remaining > 0`.

**stock_levels**: `variant_id PK/FK`, `on_hand_qty CHECK (>= 0)`, `low_stock_threshold NULL`. Lock anchor and counter; invariant `on_hand_qty = SUM(lots.quantity_remaining)`, checked by tests and a nightly query.

**stock_adjustments** (so every adjustment has a reference): `id`, `variant_id`, `lot_id NULL`, `quantity_delta CHECK (<> 0)`, `reason text NOT NULL CHECK (length(reason) > 0)`, `requested_by_staff_id`, `approved_by_staff_id`, `created_at`.

**stock_movements** (append-only)
- `id`, `variant_id`, `lot_id NULL`, `movement_type` (`production_in`,`opening_balance`,`sale_out`,`return_in`,`damage_out`,`write_off`,`adjustment_in`,`adjustment_out`), `quantity_delta CHECK (<> 0)`, `unit_cost NULL`, **`reference_type text NOT NULL`**, **`reference_id uuid NOT NULL`** (`production_batch_output`, `sale_item`, `sales_return_item`, `stock_adjustment`), `reason`, `actor_staff_id NULL`, `actor_system NULL`, `created_at`; `CHECK (num_nonnulls(actor_staff_id, actor_system) = 1)`.
- **NULL-safe uniqueness:** two partial unique indexes instead of one composite that NULLs would defeat:
  - `UNIQUE (movement_type, reference_type, reference_id, lot_id) WHERE lot_id IS NOT NULL`
  - `UNIQUE (movement_type, reference_type, reference_id) WHERE lot_id IS NULL`
  This is portable across PostgreSQL versions (no reliance on `NULLS NOT DISTINCT`).

### 5.3 Checkout holds, review holds and confirmed reservations

Two configurable durations (`app_settings`, **Confirmed**). Each value is copied into the hold's `expires_at` when it is set, so changing a setting affects only new holds.
- `checkout_hold_minutes = 30`: applies **before order submission**, while the customer is checking out.
- `order_review_hold_minutes = 720` (12 hours): applies **after submission**. The same hold receives this separate admin-review expiry, counted from the moment of submission.

| | Checkout hold | Review hold | Confirmed reservation |
|---|---|---|---|
| Table | `stock_holds`, `phase = 'checkout'` | `stock_holds`, `phase = 'review'` | `stock_reservations` |
| Created | Customer starts checkout | Order is submitted (same hold, re-timed) | Admin confirms the order |
| Lifetime | 30 min | 12 h from submission | **No expiry** |
| Expiry column | `expires_at NOT NULL` | `expires_at NOT NULL` | **none** (cannot auto-expire) |
| Ends by | `released`, `expired`, or becomes a review hold | `converted`, `released`, `expired` | `consumed` (delivery) or `released` (explicit cancel or return) |

**checkout_sessions**: `id`, `customer_id NULL`, `session_token_hash UNIQUE`, `status` (`open`,`submitted`,`expired`,`abandoned`), `created_at`, `submitted_at NULL`; `CHECK (status <> 'submitted' OR submitted_at IS NOT NULL)`. The hold rows are the only authority on expiry; the session status is a convenience updated by the sweep.

**stock_holds**
- `id`, `checkout_session_id FK NOT NULL ON DELETE RESTRICT`, `variant_id FK`, `quantity CHECK (> 0)`, `phase` (`checkout`,`review`), `status` (`active`,`converted`,`released`,`expired`), `expires_at NOT NULL`, `order_id FK NULL ON DELETE RESTRICT`, `order_item_id FK NULL ON DELETE RESTRICT`, `created_at`, `submitted_at NULL`, `ended_at NULL`.
- `CHECK ((phase = 'checkout' AND order_id IS NULL AND order_item_id IS NULL AND submitted_at IS NULL) OR (phase = 'review' AND order_id IS NOT NULL AND order_item_id IS NOT NULL AND submitted_at IS NOT NULL))`; `CHECK (status <> 'converted' OR phase = 'review')`.
- `UNIQUE (checkout_session_id, variant_id) WHERE status = 'active'` (one active hold per session and variant; expired or released rows stay as history, so a fresh hold can be inserted); `UNIQUE (order_item_id) WHERE order_item_id IS NOT NULL` (many unlinked checkout holds are intended, so this key is partial).
- Indexes: `(variant_id) WHERE status = 'active'` (availability); `(expires_at) WHERE status = 'active'` (sweep); `(checkout_session_id)` (cleanup).

**stock_reservations**: `id`, `order_id`, `order_item_id NOT NULL UNIQUE`, `variant_id`, `quantity CHECK (> 0)`, `status` (`active`,`consumed`,`released`), `created_at`, `ended_at`, `release_reason`. No expiry column. Index `(variant_id) WHERE status = 'active'`.

**Availability** (computed live, never from a counter; both hold phases count while active):
`available = on_hand_qty - SUM(active reservations) - SUM(holds WHERE status = 'active' AND expires_at > now())`.
An expired hold stops counting the instant it expires, whether or not any job has run.

**Lifecycle**
1. **Start checkout:** create a session and checkout holds (30 minutes). Changing quantities in the cart updates these holds (checkout phase only).
2. **Submit order (one transaction, all-or-nothing, Confirmed):** lock the stock rows. For each variant, if the checkout hold is still active and unexpired it is kept. **If it has expired (or been released), live stock is re-checked under the locks: when enough is available, a fresh hold is inserted in the same transaction; otherwise the whole submission is rejected with "stock changed" and no order is created.** Then create the order and items and link each hold (`order_id`, `order_item_id`), set `phase = 'review'`, `expires_at = now() + order_review_hold_minutes`, `submitted_at`, and set the session `submitted`.
3. **Admin confirms (one transaction).** **Confirmed rule:** an order can be confirmed only when its advance requirement is met: `advance_required = 0` (no payment needed, for example BPATC COD), or verified payments cover `advance_required`. A payment still `awaiting_verification` does not count; the admin verifies it first, as a separate event. Two paths:
   - **From hold:** the review hold is active and unexpired. It becomes `converted` and a reservation is inserted in the same transaction; stock was already held, so nothing can slip in between.
   - **Re-check:** the hold has expired but the order is still `pending` and flagged. Under the stock locks, availability is checked again; if enough stock exists a reservation is inserted, otherwise confirmation fails and the admin cancels (and refunds if a payment exists).
   - Either way `orders.confirmed_via` records `hold` or `recheck`.
4. **Review window ends:** stock is released immediately (availability ignores the expired hold). Then, by sweep, one order per transaction:
   - **`advance_required = 0`** (for example BPATC COD; **Confirmed**): the advance requirement is met without a payment record. The order stays `pending` and is flagged for admin attention. It is never auto-cancelled.
   - **`advance_required > 0` and an active payment exists** (`verified` or `awaiting_verification`): the order stays `pending` and is flagged.
   - **`advance_required > 0` and no active payment** (rejected or expired payments do not count): the order is cancelled with `cancel_reason_code = 'review_expired'`.
   In every flagged case a later confirmation uses the re-check path and must pass both the advance requirement and the stock re-check.
5. **Reservations never expire automatically.** They end only by delivery (`consumed`) or an explicit cancel or return (`released`).

Confirmation never relies on the sweep having run: the confirm step itself checks hold expiry and the advance requirement. An order with `advance_required > 0` and no active payment cannot be confirmed after its review hold expires, and the sweep then cancels it.

**Expiry sweep** (a function, for example `sweep_expired_holds(batch_size)`): idempotent and safe to run concurrently. Phase 1 finds candidates with a plain read (expired active holds, no locks taken). Phase 2 handles **one order (or one checkout session) per transaction** and follows the global lock order of section 11: it locks the order row with `FOR UPDATE SKIP LOCKED`, then reads its payments and locks its holds, re-checks that each hold is still active and expired, and only then marks holds `expired`, applies the outcome rule above and writes `hold_expired`, `attention_flagged` or `cancelled` events. If a row is locked by a confirmation, the sweep skips it and retries on its next run. For checkout-phase holds with no order it locks the session row, then the holds. It never takes stock or lot locks. It runs opportunistically (at checkout start and when the admin opens order lists) and from a scheduled job. Free-tier schedules are not guaranteed, so correctness never depends on it.

**Abandoned checkout cleanup** (retention **30 days, Confirmed**, `abandoned_checkout_retention_days`). One `SECURITY DEFINER` function, `purge_abandoned_checkouts(batch_size)`, owned by `asala_owner`, executable by `asala_app`, and the only code path that deletes these rows.
- **FK behaviour:** every FK into `checkout_sessions`, `orders` and `order_items` is `ON DELETE RESTRICT`, with no cascades, so a delete can never silently remove linked rows.
- **Eligible session:** `created_at < now() - retention`, status `open`, `expired` or `abandoned` (never `submitted`), **no order references it**, and none of its holds is `active`.
- **Order of operations, per session, in one transaction:**
  1. Lock the session row (`FOR UPDATE SKIP LOCKED`), then re-check that no order references it and no hold is active.
  2. Delete its **unlinked** holds only (`order_id IS NULL AND order_item_id IS NULL AND status <> 'active'`).
  3. Delete the session if no holds remain and no order exists.
  4. Skip and leave everything if any check fails.
- **Safety nets:** a `BEFORE DELETE` trigger on `stock_holds` rejects any hold with `order_id` or `order_item_id` set or with status `active`; a trigger on `checkout_sessions` rejects deletion of a `submitted` session or one referenced by an order. A purge racing a submit is safe because both take the session lock first.

## 6. Module 4: Orders, payments, delivery

**delivery_zones**: `id`, `code UNIQUE`, `name`, `charge CHECK (>= 0)`, `free_delivery_min_order NULL`, `min_order_amount NULL`, `is_active`, `sort_order`. Seed (Confirmed): BPATC 0, Dhaka City 60, Outside Dhaka 110, editable.

**delivery_zone_areas** (maps what the customer selects to a zone): `id`, `zone_id FK`, `district NOT NULL`, `area NULL` (NULL means the whole district).
- **NULL-safe uniqueness** with two partial unique indexes: `UNIQUE (district, area) WHERE area IS NOT NULL` and `UNIQUE (district) WHERE area IS NULL`. A plain `UNIQUE (district, area)` would allow duplicate district-wide rows.
- Lookup rule: an exact `(district, area)` row wins over the district-wide row. The backend recalculates the charge from this table.

**orders**
- `id`, `order_number UNIQUE` (PG sequence), `checkout_session_id FK NOT NULL UNIQUE` (one order per checkout session), **`placed_at timestamptz NOT NULL DEFAULT now()`** (the submission time), `status` CHECK (`pending`,`confirmed`,`processing`,`ready_for_dispatch`,`shipped`,`out_for_delivery`,`delivered`,`cancelled`,`returned`,`refunded`).
- Customer: `customer_id FK NULL ON DELETE RESTRICT`. Contact snapshot `contact_name`, `contact_phone`, `contact_email`; shipping snapshot `ship_recipient_name`, `ship_phone`, `ship_district`, `ship_area`, `ship_address_line`, `ship_notes`. Nullable only after scrubbing: `CHECK (contact_scrubbed_at IS NOT NULL OR (contact_name IS NOT NULL AND contact_phone IS NOT NULL AND ship_recipient_name IS NOT NULL AND ship_phone IS NOT NULL AND ship_address_line IS NOT NULL))`.
- `delivery_zone_id FK`, `delivery_zone_name` (snapshot).
- **Money definitions**
  - `subtotal numeric(12,2)`: the **gross product amount before any discount** = `SUM(order_items.unit_price * quantity)`.
  - `discount_total numeric(12,2)`: `SUM(order_items.line_discount)`, product discounts only.
  - `delivery_charge numeric(12,2)`: from the delivery zone, recalculated by the backend.
  - `total = subtotal - discount_total + delivery_charge`, a `GENERATED ALWAYS ... STORED` column.
  - `CHECK (subtotal >= 0 AND discount_total >= 0 AND delivery_charge >= 0 AND discount_total <= subtotal)`.
  - The item sums are written by the service in the same transaction as the items, and verified by a test and a nightly query. Per item, `line_total = unit_price * quantity - line_discount`, so `SUM(line_total) = subtotal - discount_total`.
- `payment_method` (`cod`,`bkash`,`nagad`), `advance_required`, `balance_due_on_delivery GENERATED ALWAYS AS (total - advance_required) STORED`, `CHECK (advance_required BETWEEN 0 AND total)`. Confirmed COD rule: `advance_required = delivery_charge`.
- Duplicate protection: `idempotency_key text NOT NULL UNIQUE`, `request_hash` (same key with different content is rejected).
- Guest tracking: `tracking_token_hash UNIQUE`.
- Confirmation: `confirmed_at`, `confirmed_by_staff_id FK`, `confirmed_via` (`hold`,`recheck`). **`CHECK (status IN ('pending','cancelled') OR (confirmed_at IS NOT NULL AND confirmed_by_staff_id IS NOT NULL AND confirmed_via IS NOT NULL))`**.
- Attention flag: `attention_flagged_at NULL`, `attention_reason` CHECK (`review_window_expired`) NULL; `CHECK (attention_flagged_at IS NULL OR status = 'pending')` (cleared on confirmation or cancellation; the history stays in `order_events`).
- Cancellation: `cancelled_at`, `cancel_reason_code` CHECK (`review_expired`,`customer_request`,`payment_rejected`,`out_of_stock`,`fraud_suspected`,`other`), `cancel_note`. `CHECK (cancel_reason_code <> 'review_expired' OR advance_required > 0)`: a zero-advance order can never be cancelled by review expiry. An abandoned checkout has no order, so it has no cancel reason.
- Privacy: `contact_scrub_after NULL`, `contact_scrubbed_at NULL`. Reward: `applied_reward_id FK customer_rewards NULL` (at most one reward per order).
- Payment status is derived from `payments` through the view `order_payment_summary`, which exposes `has_active_payment` (any payment `verified` or `awaiting_verification`), `verified_amount`, and **`advance_requirement_met`** = (`advance_required = 0` OR `verified_amount >= advance_required`). A zero-advance order, such as BPATC COD, meets the requirement without any payment record (Confirmed).
- All FKs from orders and children are `ON DELETE RESTRICT`.
- Indexes: `(customer_id, placed_at DESC)`, `(status, placed_at)`, `(contact_phone)`, `(attention_flagged_at) WHERE attention_flagged_at IS NOT NULL`.

**order_items**: `id`, `order_id FK RESTRICT`, `variant_id FK RESTRICT`, snapshots (`product_name`, `variant_label`, `sku`, `net_weight_g`), `unit_price numeric(12,2)`, `quantity integer`, `line_discount numeric(12,2) DEFAULT 0`, `discount_source` CHECK (`reward`,`coupon`,`benefit`,`manual`) NULL, `line_total GENERATED ALWAYS AS (unit_price * quantity - line_discount) STORED`, `UNIQUE (order_id, variant_id)`.
- Constraints: `CHECK (unit_price >= 0)`, `CHECK (quantity > 0)`, `CHECK (line_discount >= 0 AND line_discount <= unit_price * quantity)` (a discount can never exceed the gross line amount), `CHECK (line_total >= 0)`, and `CHECK ((line_discount = 0) = (discount_source IS NULL))` (every discount names exactly one source, so nothing stacks).
- Free reward items carry the normal unit price and a **full** line discount with source `reward`, so `subtotal` stays the gross product amount and the discount is visible in reports. Items are immutable after submission.

**order_events** (append-only). Payment verification and admin confirmation are separate events.
- `id`, `order_id FK`, `event_type` CHECK (`placed`,`payment_submitted`,`payment_verified`,`payment_rejected`,`confirmed`,`status_changed`,`hold_expired`,`attention_flagged`,`cancelled`,`reward_released`,`partial_return_recorded`,`return_completed`,`refund_recorded`), `from_status NULL`, `to_status NULL`, `payment_id FK NULL`, `actor_staff_id NULL`, `actor_system NULL`, `note`, `created_at`; `CHECK (num_nonnulls(actor_staff_id, actor_system) = 1)`. Index `(order_id, created_at)`.
**order_internal_notes**: `id`, `order_id`, `staff_user_id`, `note`, `created_at`.

### Order flow (Confirmed)
Payment verification does **not** change order status. Admin confirmation is mandatory for COD and online orders.
`pending -> confirmed | cancelled`; `confirmed -> processing | cancelled`; `processing -> ready_for_dispatch | cancelled`; `ready_for_dispatch -> shipped | cancelled`; `shipped -> out_for_delivery | returned`; `out_for_delivery -> delivered | returned`; `delivered -> returned`; `returned -> refunded`. Enforced in the service layer; the database restricts the values. **`delivered -> returned` happens only when every delivered quantity has been returned (Confirmed).** A partial return keeps the order `delivered`; it is recorded in return records (section 7) and an event, not in the status. A trigger backs this up (Confirmed): a `BEFORE UPDATE` trigger on `orders` rejects `delivered -> returned` unless `order_return_summary` shows nothing left to return.
- **Confirmed precondition for `pending -> confirmed`:** `advance_requirement_met` (zero-advance orders satisfy it without a payment), plus the hold or re-check rules in section 5.3. Defense in depth (Confirmed): a `BEFORE UPDATE` trigger on `orders` rejects a change to `confirmed` unless the view `order_payment_summary` reports the requirement as met, because a `CHECK` constraint cannot read another table.
- Hold and review expiry behaviour is defined once, in section 5.3.
- **Stock leaves only at delivery.** A cancellation, or a return while the order is `shipped` or `out_for_delivery`, therefore releases a reservation and changes no stock. A return **after** delivery (full or partial) puts units back through new `return` lots (section 5.2). Locking for each case is in section 11.2.

**payments**: `id`, `order_id`, `kind` (`payment`,`refund`), `purpose` (`delivery_charge_advance`,`order_total`,`cod_balance`), `method`, `amount CHECK (> 0)`, `status` (`awaiting_verification`,`verified`,`rejected`,`expired`), `gateway_txn_id NULL`, `payer_number_last4 NULL`, `verified_by_staff_id`, `verified_at`, `rejected_reason`, `sales_return_id FK NULL` (set on refunds, linking a refund to the return it covers), `created_at`. `UNIQUE (method, gateway_txn_id) WHERE gateway_txn_id IS NOT NULL`. Only verified payments count. No card data, PINs or secrets are stored. Gateway callbacks (`payment_events`) are reserved for later.

**shipments**: `id`, `order_id FK RESTRICT`, `status` (`pending`,`assigned`,`out_for_delivery`,`delivered`,`failed`,`returned`), `assigned_staff_id NULL`, `courier_name`, `tracking_ref`, `cod_amount_to_collect`, `cod_collected_amount NULL`, `assigned_at`, `delivered_at`, `failed_reason`. One open shipment per order (unique partial index).
**shipment_courier_costs** (courier expenses, tracked separately): `id`, `shipment_id FK RESTRICT`, `amount CHECK (> 0)`, `paid_on`, `paid_to`, `payment_method`, `recorded_by_staff_id`, `notes`, `created_at`. Append-only; a correction is a reversal row with a reason.

## 7. Sales and accounting (designed now, built in Phases 4 and 5)

**Three money streams are kept apart, in different columns and different ledger accounts, and never summed into one revenue figure:**
1. **Product sales revenue** (what customers pay for products, after product discounts).
2. **Delivery charges collected** (what customers pay for delivery).
3. **Courier expenses** (what ASALA pays couriers).

- **sales**: `id`, `sale_number UNIQUE`, `source` (`online`,`offline`), **`order_id NULL UNIQUE`**, `customer_id NULL`, `sold_at`, `product_gross_amount` (= `orders.subtotal`), `product_discount_amount` (= `orders.discount_total`), `product_net_amount`, `delivery_charge_collected` (= `orders.delivery_charge`; 0 for most offline sales), `status` (`completed`,`reversed`), `recorded_by_staff_id NULL`, `payment_method NULL`, `notes`. `CHECK (product_net_amount = product_gross_amount - product_discount_amount)`; `CHECK ((source = 'online') = (order_id IS NOT NULL))`. The unique `order_id` makes a repeated "Delivered" unable to create a second sale (offline rows have NULL on purpose). Product gross profit uses `product_net_amount` only; delivery is excluded from sales revenue, margin and COGS ratios.
- **sale_items**: `id`, `sale_id`, `variant_id`, `quantity`, `unit_price`, `discount`, `net_amount`, `cogs_amount`.
- **sale_cost_allocations**: `sale_item_id`, `lot_id`, `quantity CHECK (> 0)`, `unit_cost CHECK (>= 0)`, `cost_amount CHECK (>= 0)`, `UNIQUE (sale_item_id, lot_id)`.
- **Returns after delivery (Confirmed: partial returns tracked separately, quantities per line).** Sales are never edited or deleted; every return is a new set of append-only rows. They are children of the order for locking purposes (section 11).
  - **sales_returns**: `id`, `return_number UNIQUE`, `sale_id FK RESTRICT`, `order_id FK RESTRICT NULL` (NULL for offline sales), `returned_at`, `reason text NOT NULL CHECK (length(reason) > 0)`, `recorded_by_staff_id NOT NULL`.
  - **sales_return_items**: `id`, `sales_return_id FK`, `sale_item_id FK`, `quantity CHECK (> 0)`, `disposition` (`restock`,`write_off`), `net_amount_reversed numeric(12,2) CHECK (>= 0)`, `cost_returned numeric(12,2) CHECK (>= 0)`. Restocked units re-enter through new `return` lots at their original allocation cost; written-off units are a loss (section 5.2 formulas).
  - **sales_return_item_allocations**: `return_item_id FK`, `allocation_id FK` (the original `sale_cost_allocations` row), `quantity CHECK (> 0)`, `cost_amount CHECK (>= 0)`, `return_lot_id FK NULL` (the new lot for restocked units), `UNIQUE (return_item_id, allocation_id)`. This is what the cumulative "cost already returned" cap reads.
  - **Cumulative cap:** for every sale item, the sum of returned quantities may not exceed the delivered quantity. It is enforced in the service under the stock and order locks (which serialize concurrent returns), verified by a nightly query, and backed by a constraint trigger (Confirmed) on `sales_return_items` that rejects an insert pushing the cumulative quantity above `sale_items.quantity`.
  - **order_return_summary** (derived view, per order): `delivered_qty`, `returned_qty`, `remaining_qty`, `fully_returned` (`returned_qty = delivered_qty`). It is computed from the sale and return rows, so it cannot drift.
  - **Status rule (Confirmed):** the return transaction recomputes the summary under the order lock. If `fully_returned`, the order becomes `returned` and `return_completed` is written; otherwise the order stays `delivered` and `partial_return_recorded` is written. A single full return and a sequence of partial returns therefore end the same way.
  - Refunds are `payments` rows of kind `refund` linked to a return through `sales_return_id`, and can be recorded per return, including for a partial return.
- **ledger_accounts** (seed includes `product_sales_revenue`, `delivery_charges_collected`, `courier_expense`, `cogs`, `inventory`, `operating_expense`, `owner_capital`) and **ledger_entries** (`entry_group_id`, `account_id`, `debit`, `credit`, `CHECK (debit >= 0 AND credit >= 0 AND (debit > 0) <> (credit > 0))`, `occurred_at`, `reference_type`, `reference_id`). Each group balances; checked by tests and a nightly query. Whether delivery charges are accounted as income or pass-through is an accounting classification that does not change this structure.
- **Delivery charges keep their own ledger account** (`delivery_charges_collected`). Its accounting classification is configurable later through `ledger_account_classifications` (`account_id`, `accounting_class` (`unclassified`,`income`,`pass_through`), `effective_from`, `set_by_staff_id`, `created_at`; append-only; seed `unclassified`). A change applies from its effective date and never rewrites past entries; reports show delivery charges separately under every classification (Confirmed).
- Free reward items consume stock, so their cost flows through COGS and shows up in profit reports automatically; their revenue is zero because the full discount offsets the gross price.

## 8. Audit logs and settings

**audit_logs** (append-only): `id`, `occurred_at`, `actor_type`, `actor_staff_id NULL`, `actor_customer_id NULL`, `action`, `entity_type`, `entity_id NULL`, `before jsonb`, `after jsonb`, `request_id`, `ip inet NULL`. Never logged: passwords, hashes, tokens, MFA secrets; phone numbers masked. **Retention: 2 years (Confirmed).**

**app_settings**: `key PK`, `value jsonb`, `updated_by_staff_id`, `updated_at`. Changing a setting needs the `settings.write` permission, is validated (positive durations, percentages 0 to 100) and is written to the audit log. No secrets.
- **Confirmed seeds:** `checkout_hold_minutes = 30`, `order_review_hold_minutes = 720`, `audit_log_retention_days = 730`, `login_attempts_retention_days = 90`, `erased_contact_scrub_days = 90`, `reward_expiry_days = 90`, `reward_min_margin_percent = 15` (admin-configurable), `abandoned_checkout_retention_days = 30`.
- **Configurable, numeric values Open:** `referral_review_burst_count`, `referral_review_burst_window_hours`.
- Duration settings are copied into rows when used (`expires_at`), so a later change affects only new rows.

**Scheduled and opportunistic jobs.** All are idempotent, work one order or session per transaction, follow the lock order in section 11, and none is required for correctness:
- **Expiry sweep** (section 5.3).
- **Abandoned checkout purge** (section 5.3), 30-day retention.
- `login_attempts` older than 90 days: deleted.
- `audit_logs` older than 2 years: removed only by one `SECURITY DEFINER` function owned by `asala_owner` that refuses rows younger than the retention setting. The append-only trigger allows deletes only inside that function.
- Order contact scrub: when `contact_scrub_after` has passed and the order is in a final status (`delivered`, `cancelled`, `returned`, `refunded`), contact and shipping snapshot fields become NULL and `contact_scrubbed_at = now()`. Amounts, items and payments stay.
All of this is subject to applicable legal and accounting requirements; financial amounts are never deleted.

## 9. Referral and loyalty rewards (agreed rewards preserved)

**Referral**
- `referral_codes`: `id`, `customer_id UNIQUE`, `code UNIQUE`, `status` (`active`,`void`), `created_by_staff_id NOT NULL` (only authorized admins generate codes), `created_at`.
- `referrals`: `id`, `referral_code_id`, `referrer_customer_id`, `referred_customer_id UNIQUE` (a customer can be referred only once), `qualifying_order_id NULL UNIQUE`, `status` (`pending`,`qualified`,`rejected`,`void`), `qualified_at`, `review_status` (`auto_ok`,`needs_review`,`admin_approved`,`admin_rejected`), `reviewed_by_staff_id NULL`, `reviewed_at NULL`, `review_note`.
  - `CHECK (referrer_customer_id <> referred_customer_id)` (self-referral is rejected at validation, as originally required).
  - `CHECK (review_status NOT IN ('admin_approved','admin_rejected') OR (reviewed_by_staff_id IS NOT NULL AND reviewed_at IS NOT NULL))`.
  - `CHECK (status <> 'rejected' OR review_status = 'admin_rejected')`: **a referral is only ever rejected by an admin decision**.
  - `CHECK (status <> 'qualified' OR review_status IN ('auto_ok','admin_approved'))`: a suspicious referral cannot qualify, and therefore cannot count toward a milestone, until an admin approves it.
- A referral is `qualified` only when its order is paid (verified payments cover the order as its method requires) **and** delivered, and is not cancelled or returned. **A referral is voided only when its order becomes fully `returned`; a partial return leaves it `qualified` (Confirmed).** Rewards already unlocked stay earned.
- `referral_risk_signals` (append-only): `referral_id`, `signal_type` (`same_phone`, `same_address`, `same_payer_last4`, `same_device_hash`, `rapid_burst`), `detail`, `created_at`. The first four always set `needs_review`; `rapid_burst` does so when the configurable thresholds `referral_review_burst_count` within `referral_review_burst_window_hours` are exceeded (values **Open**). **Signals never reject a referral automatically**; the referral stays `pending` until an admin approves or rejects it.

**Milestones (Confirmed rewards)**
- `referral_milestones`: `id`, `qualified_count UNIQUE`, `reward_type` (`percent_off_products`,`free_product_choice`), `percent_off NULL`, `max_products`, `is_active`. Seed: 10 → 50% off ONE eligible product; 20 → 75% off THREE eligible products; 25 → ONE free product chosen from FIVE ASALA-selected products (`referral_free_product_options`: `milestone_id`, `variant_id`).
- Each milestone unlocks once per customer.

**Loyalty**
- `loyalty_rules`: `id`, `qualifying_units` (seed 15), `count_mode` CHECK (`units`,`orders`) (seed `units`), `percent_off` (seed 10), `max_products` (seed 5), `gift_box boolean` (seed true), `is_active`.
- `loyalty_events` (append-only): `id`, `customer_id`, `rule_id`, `event_type` (`earned`,`reversed`), `order_item_id NOT NULL`, `sales_return_item_id NULL`, `units integer CHECK (units <> 0)`, `created_at`. `CHECK ((event_type = 'earned' AND units > 0 AND sales_return_item_id IS NULL) OR (event_type = 'reversed' AND units < 0 AND sales_return_item_id IS NOT NULL))`. Uniqueness is split by event type, so reversals can never collide with the original earn: `UNIQUE (order_item_id, rule_id) WHERE event_type = 'earned'` and `UNIQUE (sales_return_item_id, rule_id) WHERE event_type = 'reversed'`. Units are earned when the order is delivered. Each returned line creates its own reversal row, so partial and repeated returns work; total reversed units per order item may not exceed the earned units (checked in the service under lock and by a nightly query). Progress = `SUM(units)` per customer and rule; cancelled and returned purchases therefore do not count.

**Rewards and redemption**
- `reward_eligible_variants`: `program` (`referral`,`loyalty`), `variant_id`, unique together. Only listed variants can receive or use rewards.
- `customer_rewards`: `id`, `customer_id`, `source_type` (`referral_milestone`,`loyalty`), `source_id`, `cycle_no int DEFAULT 1`, `percent_off NULL`, `products_remaining int CHECK (>= 0)`, `gift_box_pending boolean`, `status` (`earned`,`redeemed`,`expired`,`revoked`), `earned_at`, `expires_at NOT NULL CHECK (expires_at > earned_at)`, `UNIQUE (customer_id, source_type, source_id, cycle_no)` (no duplicate grants). **`expires_at = earned_at + reward_expiry_days` (90 days, Confirmed)**, copied when the reward is earned. Milestones always use cycle 1; loyalty may repeat with higher cycles.
- `reward_redemptions` (append-only): `id`, `reward_id`, `order_id`, `order_item_id UNIQUE`, `discount_amount numeric(12,2) CHECK (> 0)`, `products_used integer NOT NULL CHECK (> 0)` (how many of the reward's products this line used), `gift_box_used boolean NOT NULL DEFAULT false`, `redeemed_at`.
- `order_reward_margin_checks` (append-only): `id`, `order_id UNIQUE`, `reward_id`, `basis_version text NOT NULL` (the version of the margin and FIFO estimate rules used, so an old evaluation stays reproducible even if the rules change later), `net_product_revenue numeric(12,2)`, `fifo_cogs numeric(12,2)`, `min_margin_percent_applied numeric(5,2)`, `evaluated_at`. `CHECK (net_product_revenue > 0)`, `CHECK (fifo_cogs >= 0)`, and `CHECK ((net_product_revenue - fifo_cogs) * 100 >= min_margin_percent_applied * net_product_revenue)`. A row exists only for an accepted evaluation; a rejected evaluation creates no row and is written to the audit log. Every order with an `applied_reward_id` must have one row (service rule, covered by tests).
- `order_reward_margin_check_lines` (append-only): **the preserved FIFO COGS basis.** `id`, `check_id FK RESTRICT`, `order_item_id FK RESTRICT`, `lot_id FK RESTRICT`, `quantity CHECK (> 0)`, `lot_quantity_remaining_before CHECK (>= quantity)`, `lot_cost_remaining_before numeric(12,2) CHECK (>= 0)`, `unit_cost numeric(14,4) CHECK (>= 0)`, `cost_amount numeric(12,2) CHECK (>= 0)`, `UNIQUE (check_id, order_item_id, lot_id)`. Together the lines record exactly which lots, how many units and at what cost made up `fifo_cogs` at submission. `fifo_cogs = SUM(cost_amount)` over the lines; because a `CHECK` cannot span tables, the service writes both in one transaction and a test and a nightly query verify it.
  - **Estimate rule (Confirmed):** a pure function of the order's items (sorted by variant SKU, then order item id) and, per variant, the lots in FIFO order with their remaining quantity and remaining cost at that moment. It applies the section 5.2 consumption formulas as if this order were the next to consume, and **ignores other reservations and holds**. The inputs are read under the stock-row locks inside the submission transaction, so they are consistent, and the `*_before` columns record them. Re-running the function on the stored `*_before` values reproduces `fifo_cogs` exactly.
  - **Consistency with the real allocation:** the estimate and the delivery-time allocation use the same shared function (section 5.2), so the method and rounding are identical. The numbers can still legitimately differ at delivery, for example if other orders consume those lots first or newer lots arrive, which is exactly why the realized figure is reported separately.
- **Realized margin report (derived, after delivery):** the view `order_reward_margin_report` returns, per order: the stored estimate (`estimated_net_product_revenue`, `estimated_fifo_cogs`, `estimated_margin_percent`) and the realized figures taken live from the sale (`realized_net_product_revenue = sales.product_net_amount`, `realized_cogs = SUM(sale_items.cogs_amount)`, `realized_margin_percent`), plus `variance_points`. Margins are rounded ROUND_HALF_UP to 2 decimals and are NULL when revenue is zero. The view exists only once the sale exists, cannot drift, never changes the stored check or its lines, and triggers no automatic action. The check and its lines are append-only, and no job writes to them after submission.
- `reward_release_events` (append-only; **Confirmed: automatic release on pre-delivery cancellation**): `id`, `redemption_id FK RESTRICT UNIQUE`, `reward_id FK RESTRICT`, `order_id FK RESTRICT`, `reason text NOT NULL CHECK (reason = 'order_cancelled_before_delivery')`, `products_released integer CHECK (> 0)`, `gift_box_released boolean`, `expires_at_preserved timestamptz NOT NULL` (a copy of the reward's unchanged `expires_at`), `status_after` CHECK (`earned`,`expired`), `actor_staff_id NULL`, `actor_system NULL` (`CHECK (num_nonnulls(actor_staff_id, actor_system) = 1)`), `released_at`.
  - **Atomic:** the cancellation and the release run in one transaction (section 11.2). If any step fails, both roll back.
  - **No duplicate release:** `UNIQUE (redemption_id)` allows one release per redemption, and the cancellation itself can happen only once (status check under the order lock).
  - **Effect:** the reward's `products_remaining` is increased by the released products and the gift-box flag is restored. If `expires_at` is still in the future, the reward status returns to `earned`; if the date has passed, it **remains `expired`** and cannot be used. `expires_at` is never changed (original expiry preserved). An `order_events` row `reward_released` is also written.
- `reward_return_reviews` (for returned orders, unchanged rule: **never reinstated automatically**): `id`, `redemption_id FK`, `order_id FK RESTRICT`, `sales_return_id FK NULL` (NULL when the order was returned before delivery, so no sale exists), `status` (`pending`,`reinstated`,`declined`), `products_reinstated integer NULL`, `decided_by_staff_id NULL`, `decided_at NULL`, `note`, `created_at`.
  - NULL-safe uniqueness with two partial indexes: `UNIQUE (redemption_id, sales_return_id) WHERE sales_return_id IS NOT NULL` and `UNIQUE (redemption_id) WHERE sales_return_id IS NULL`.
  - `CHECK (status = 'pending' OR (decided_by_staff_id IS NOT NULL AND decided_at IS NOT NULL))` and `CHECK ((status = 'reinstated') = (products_reinstated IS NOT NULL AND products_reinstated > 0))`.
  - A row is created only when a returned line carried a reward discount (for a partial return, only if that line is among the returned lines). Only an admin can mark it `reinstated` or `declined`; the products reinstated may not exceed the redemption's `products_used`.
  - **Reinstatement preserves the original expiry date (Confirmed).** It restores `products_remaining` through a logged service action and never changes `expires_at`. If that date has already passed, the reward is simply expired; the system does not extend or reactivate it, and the admin sees a warning before deciding.
  - **Confirmed:** an order returned **before delivery** is a "returned order", so it follows this admin review path, while only a **cancellation** releases the reward automatically.

**Protections**
- **No stacking (Confirmed):** one reward per order (`orders.applied_reward_id`) and one discount source per order line (the `order_items` check). A line carrying a reward discount therefore carries no coupon, benefit or manual discount.
- **Eligible products only**, and a reward is usable only while `expires_at` is in the future (checked at redemption, not by a job).
- **Minimum margin (Confirmed definition and 15% default, admin-configurable via `reward_min_margin_percent`):**
  `margin % = (net product revenue - FIFO COGS) / net product revenue x 100`
  - Net product revenue is after all discounts and excludes delivery charges: `SUM(order_items.line_total) = subtotal - discount_total`.
  - FIFO COGS is the cost of the order's items taken from the oldest lots in FIFO order with the shared cost function of section 5.2, evaluated live under the stock locks (lots are only read; the stock locks already serialize every lot change). The basis is preserved line by line, see `order_reward_margin_check_lines` below.
  - **The reward is rejected (not capped)** when net product revenue is zero or the margin is below the minimum. The comparison is made with exact decimals without dividing: `(net - cogs) x 100 >= minimum x net`.
  - **Whole-order scope (Confirmed):** the check covers the whole order, not a single line. Judged per line, the agreed "free product" reward (100% discount, zero line revenue) could never pass; judged per order it passes when the customer also buys paid products at a healthy margin, and an order made only of a free item is rejected because net revenue is zero.
  - **Evaluated once (Confirmed):** when the reward is applied at order submission, and **never re-evaluated automatically**. Its basis is preserved (below). Realized margin is reported separately after delivery and never alters the stored evaluation.
- **Anti-fraud (Confirmed approach):** thresholds are configurable; suspicious referrals require admin review and are never rejected automatically; one referral per referred customer; one qualifying order per referral. Rewards for a referral under review are not granted until an admin approves it.
- Customers and staff can see progress, but reward grants are written only by the backend.

**Other reserved tables (not built now):** `expenses`, `expense_categories`, `shareholders`, `shareholder_transactions` (append-only), `customer_benefits`, `coupons`, `coupon_usage`, `qr_codes`, `qr_scan_daily_counts`, `reviews`, `site_content_blocks`, `support_tickets`. Not built at all: reseller or wholesale tables, paid membership.

## 10. Deletion policy

| Class | Tables | Rule |
|---|---|---|
| **Never delete** (financial and history) | orders, order_items, order_events, payments, shipments, shipment_courier_costs, sales, sale_items, sale_cost_allocations, sales_returns, sales_return_items, sales_return_item_allocations, stock_movements, stock_adjustments, inventory_lots, stock_reservations, **stock_holds linked to an order**, **checkout_sessions that produced an order**, production batches/outputs/expenses, ledger_entries, ledger_account_classifications, shareholder_transactions, reward_redemptions, reward_release_events, order_reward_margin_checks, order_reward_margin_check_lines, reward_return_reviews, referrals, loyalty_events | `ON DELETE RESTRICT` on every foreign key into them; `DELETE` revoked from `asala_app`; a `BEFORE DELETE` trigger raises an error; append-only tables also reject `UPDATE` |
| **Archive only** | customers (anonymize), staff_users, products, variants, categories, delivery zones, roles | `deleted_at` or `status`; FKs from orders keep them undeletable |
| **Hard delete allowed** | auth_sessions, one_time_tokens, login_attempts (90 days), customer_addresses (on erasure) | non-financial |
| **Guarded function only** | **abandoned checkout sessions and their unlinked, non-active holds** (30 days) via `purge_abandoned_checkouts`; audit_logs (2 years) via the retention function | the function applies the checks in section 5.3 and the triggers back it up |

## 11. Concurrency and locking

### 11.1 Global lock hierarchy (prevents deadlocks)

| Level | Rows locked | Order within the level |
|---|---|---|
| 1 | `stock_levels` | ascending `variant_id` |
| 2 | existing `inventory_lots` | `variant_id`, `received_at`, `id` (FIFO); newly inserted lots take no lock |
| 3 | `checkout_sessions` | `id` |
| 4 | `orders` | `id` |
| 5 | `payments` of that order | `id` |
| 6 | `stock_holds` | `id` |
| 7 | `stock_reservations` | `id` |
| 8 | `shipments`, `sales_returns` and other order child rows | `id` |
| 9 | customer-level program rows (`customer_rewards`, `referrals`) | `customer_id`, then `id` |

Append-only inserts (stock movements, order events, loyalty events, ledger entries, audit logs) lock nothing.

Rules:
1. Locks are taken only in ascending level. A transaction never requests a lower level while holding a higher one.
2. Within a level, rows are locked in ascending key order.
3. **Child rows (payments, holds, reservations, shipments, returns, items, events) are changed only while holding the parent lock**: the order row, or, for pre-submission holds, the checkout session row. A payment is never locked or updated on its own.
4. **A transaction holding an order lock never requests stock or lot locks (levels 1 and 2).** Every operation that needs stock or lots **and** an order takes the stock rows and lots first and the order afterwards.
5. Operations fall into two classes:
   - **Class A, stock-affecting:** submit, confirm re-check, deliver, return after delivery, stock adjustment, production approval. They start at level 1.
   - **Class B, order-only:** verify payment, cancel, return before delivery, refund recording, reward-return review, sweep, purge. They start at level 3 or 4 and never touch levels 1 and 2.
6. **Class selection:** the service chooses the class from an unlocked read of the order's state, takes that class's locks, then re-verifies the state under the order lock. If the state changed so that the other class is needed (for example a return that was prepared as "before delivery" finds the order already `delivered`), the transaction **rolls back and restarts** as the correct class. It never upgrades by asking for stock locks while holding the order lock. Restarts are bounded and the operations are idempotent.
7. Sweeps and cleanup process **one order or session per transaction** and use `FOR UPDATE SKIP LOCKED`, so they never queue behind a user action.
8. Interactive transactions run with `SET LOCAL lock_timeout = '5s'`. On a deadlock (`40P01`) or serialization failure (`40001`), the transaction rolls back and the idempotent operation is retried a small, bounded number of times.
9. All locking goes through one `locking` helper that enforces the hierarchy and the class rules, so no code path can take locks in another order.
Isolation level: READ COMMITTED plus explicit row locks.

### 11.2 Recipes (all follow the hierarchy)

**Class A (stock-affecting)**
- **Start or change checkout:** stock rows (1) → session (3) → holds (6). Fails with "insufficient stock" if availability is short.
- **Submit order (all-or-nothing):** stock rows (1) → session (3) → insert the order (its own new row) → keep, re-create or link holds (6) → the customer's reward row (9) when a reward applies. Lots are only read, under the stock locks, which already serialize every lot change. For an expired checkout hold, availability is recomputed live under the stock locks and a fresh hold is inserted, or the whole submission is rejected and nothing is created. When a reward applies, the margin rule of section 9 is evaluated here under the same locks. `idempotency_key` and `checkout_session_id` are unique, so a double submit creates nothing new.
- **Confirm (admin):** stock rows (1) → **order (4)** → read its payments (stable, because every payment change needs the order lock) → holds (6) → insert reservations (7). Require `status = 'pending'` and **`advance_requirement_met`** (a payment awaiting verification does not count). From-hold path: hold active and unexpired, so set it `converted`. Re-check path: recompute availability under the stock locks. Reject an `advance_required > 0` order with no active payment whose hold has expired. Write `confirmed`, set `confirmed_at`, `confirmed_by_staff_id`, `confirmed_via`, clear the attention flag.
- **Deliver:** stock rows (1) → existing lots in FIFO order (2) → order (4) → reservations (7) → shipment (8) → customer-level rows (9: referral qualification, reward progress; loyalty events are append-only). Insert the sale (unique `order_id`), movements and allocations; set `delivered`.
- **Return after delivery (adds stock; full or partial):**
  1. Read without locks: the order, its items, the sale and the cost allocations of the returned lines (all immutable rows), to learn the variants and costs.
  2. Stock rows (1), ascending `variant_id`.
  3. Lots (2): the returned units go into **new** `return` lots (inserts take no lock; existing lots are not changed). Only if the same transaction also writes off damaged units does it lock existing lots, in FIFO order.
  4. Order (4): re-verify `status = 'delivered'` and that the requested quantities are still returnable (delivered quantity minus every earlier return, per sale item).
  5. Child rows in ascending level: shipment (8), then `sales_returns`, their items and allocations, and the reward-return review row when a returned line carried a reward discount (all level-8 inserts), and only then customer-level rows (9: void the referral only if the order becomes fully returned). Insert the `return_in` movements and the loyalty reversal events (append-only). Then recompute `order_return_summary` under the order lock: if every delivered quantity is returned, set the order `returned` and write `return_completed`; otherwise the order stays `delivered` and `partial_return_recorded` is written.
  The stock-row lock also serializes concurrent returns of the same variant, so the cumulative "cost already returned" cap of section 5.2 is evaluated without a race.
- **Stock adjustment and production approval:** stock rows (1) → existing lots in FIFO order (2, only for write-offs; new lots are inserted). No order lock.

**Class B (order-only; no stock or lot locks)**
- **Verify payment:** read the payment's `order_id` (no lock) → **order (4)** → payment (5). Re-check that the order is not cancelled and the payment is still `awaiting_verification`, set `verified`, write `payment_verified`. It never changes the order status.
- **Cancel (no stock change):** order (4) → payments (5, read; a refund row is inserted when a verified payment exists) → holds (6) → reservations (7) → shipments (8) → `customer_rewards` (9). **If the order used a reward, the release happens in the same transaction:** lock the reward row (9), confirm there is no release event for this redemption, restore `products_remaining` and the gift-box flag, set the status back to `earned` (or leave it `expired` if `expires_at` has passed; `expires_at` is never changed), and insert the `reward_release_events` row (reason `order_cancelled_before_delivery`) and an `order_events` row `reward_released`. Cancellation and release commit or roll back together. Before delivery nothing was deducted, so only the hold or reservation is released.
- **Return before delivery** (`shipped` or `out_for_delivery` → `returned`): the same lock path as a cancellation without the reward release: order (4) → reservations (7) → shipment (8), plus a `pending` `reward_return_reviews` row (level-8 insert, `sales_return_id` NULL) for each reward-discounted line. Stock was never deducted, so no stock or lot lock is needed, and the reward is not released automatically.
- **Refund recording** (`returned -> refunded`): order (4) → payments (5), inserting the refund rows. No stock locks.
- **Reward-return review decision:** order (4) → `reward_return_reviews` (8) → `customer_rewards` (9).
- **Sweep:** read candidates without locks → **order (4)** `SKIP LOCKED` → payments (read) → holds (6). No stock locks.
- **Abandoned checkout purge:** session (3) `SKIP LOCKED` → holds (6). No order or stock locks.

### 11.3 Interleavings and their guaranteed outcomes
- **Sweep vs confirm on the same order:** whichever locks the order first wins. Confirm first: the hold becomes `converted`, and the sweep finds no active hold and does nothing. Sweep first: a zero-advance or paid order is flagged and its hold expired, so confirm takes the re-check path; an unpaid `advance_required > 0` order is cancelled, so confirm is rejected.
- **Payment verification vs confirm:** both take the order lock first, so they run one after the other. Confirm sees either the old or the new payment state, never a mix.
- **Payment verification vs sweep:** same order lock. If the payment becomes active first, the sweep flags instead of cancelling; if the sweep cancels first, the verification sees the cancelled order and records the payment for refund handling.
- **Purge vs submit:** both take the session lock; a session that gets an order is never purged.
- **Return after delivery vs delivery of another order on the same variants:** both start at the stock rows, so one waits for the other and no cycle can form. If the return commits first, its new `return` lot is the newest in FIFO order, so the delivery still consumes older lots first; if the delivery commits first, the return lot is inserted afterwards.
- **Return before delivery vs delivery of the same order:** the delivery already holds stock and lot locks and waits for the order; the return takes the order lock without stock locks and never waits for stock, so there is no cycle. Return first: the order becomes `returned`, the reservation is released, and the delivery fails its status check and rolls back, releasing its stock locks. Delivery first: the order is `delivered`, the return fails its status check, and restarts as a return after delivery (rule 6).
- **Cancellation with reward release vs a new order using the same reward:** both reach the reward row at level 9 after their other locks, so they run one after the other; the new order sees either the pre-release or the post-release `products_remaining`, never a half-applied state. Two concurrent cancellations of the same order serialize on the order lock; the second finds the order already cancelled and does nothing, and the unique release key would reject a duplicate in any case.
- **Two concurrent partial returns that together complete the order:** they serialize on the stock rows and the order lock; the second sees the first return's rows, and exactly one of them performs the `delivered -> returned` transition.
- **Return vs cancellation on the same order:** the status flow allows a cancellation only up to `ready_for_dispatch` and a return only from `shipped`, so after one commits the other fails its status check. Exactly one wins, and the reservation is released exactly once.
- **Two concurrent returns of the same delivered order:** both start at the stock rows, so they run one after the other; the second sees the updated returnable quantities and cumulative returned cost and can never exceed the allocation.
- **Return vs refund recording, and return vs reward-return review:** all take the same order lock, so they run sequentially.
- **Return after delivery vs sweep:** no shared rows (the sweep touches only `pending` orders and holds), so they cannot block each other.

## 12. Security and privacy

- No plaintext secrets. Argon2id password hashes; refresh and reset tokens stored only as hashes; MFA secrets encrypted with a server-side key.
- No card data, wallet PINs or gateway credentials are stored; payments keep only the public TrxID and the last 4 digits of the payer's number.
- Phone numbers and addresses are exposed only to permitted roles, masked elsewhere, never on public pages or QR URLs.
- Customer queries always filter by the authenticated `customer_id`.

## 13. Database roles and migrations

- `asala_owner`: migrations and the retention function, via Neon's direct connection.
- `asala_app`: the running API (pooled connection). DML only; no DDL; `DELETE` and `UPDATE` revoked per section 10.
- `asala_backup`: read-only, for the backup job.
- Every migration is tested on a scratch Neon branch first.
- Every online migration passes a fail-closed safety gate before it connects:
  an allow-listed database, a target-bound authorization, and a live
  `current_database()` check before any DDL. See `docs/MIGRATIONS.md` and
  `docs/INCIDENT_0004_RBAC_PRODUCTION.md`.

## 14. Free-tier sizing

An order is roughly 25 small rows (order, items, holds, reservations, events, payments, shipment, sale, movements, audit), a few KB. The 0.5 GB limit allows many thousands of orders. `audit_logs` (2-year retention), `order_events` and `stock_movements` grow fastest and are watched by the Usage Monitor.

## 15. Decisions status

**Resolved by the owner (Revision 5.2, final):**
1. The `LEAST` cap and proportional partial-return formula; the `BEFORE UPDATE` confirmation trigger; the deterministic margin estimate rule.
2. The two operation classes with the restart rule; lock levels 8 and 9.
3. **Reward release on pre-delivery cancellation:** automatic, atomic with the cancellation, original expiry preserved (an expired reward stays expired), audited as `order_cancelled_before_delivery`, with duplicate release prevented.
4. **Partial returns:** the order stays `delivered` until all delivered quantities are returned; partial returns are tracked in return records with quantities; `returned` only when everything is returned.
5. **Returned before delivery:** an order returned before delivery is a "returned order" and follows the admin-review path for its reward; only a cancellation releases a reward automatically.
6. **Referral and returns:** a referral is voided only when its order becomes fully `returned`; a partial return leaves it qualified.
7. **Two backing triggers:** the cumulative-return-quantity cap on `sales_return_items`, and the check that `delivered -> returned` requires nothing left to return.
8. **Reward consumption columns:** `reward_redemptions.products_used` and `gift_box_used`, so a release restores exactly what the order consumed and reinstatement can never exceed it.
Earlier decisions (Revisions 2 to 5.1) are unchanged.

**Open or configurable for later (no value assumed):**
1. Numeric values for `referral_review_burst_count` and `referral_review_burst_window_hours`.
2. Legal and accounting minimum retention periods for financial and customer records (the owner or accountant confirms; the 2-year audit, 90-day and 30-day periods are subject to them).
3. The accounting classification of delivery charges (income or pass-through), set later through the effective-dated classification table.
4. **Refund amount calculation and the delivery-charge refund policy** (including when an order becomes `refunded`) are explicitly Open for a later payment and refund implementation decision. Refund rows are linked to returns through `payments.sales_return_id`, but no amount rule is assumed.

**Proposed (technical, needs your confirmation):** none pending.

## 16. Next steps and tests

- **7B:** SQLAlchemy models for modules 1 to 4, checkout sessions and holds, reward and referral tables, and the `locking` helper's interface.
- **7C:** first Alembic migration, reviewed before it touches Neon, including the deletion-protection triggers, the sweep, purge and retention functions, and the confirmation trigger.
- **7D tests** (each rule has at least one):
  - **Advance requirement before confirmation:** a zero-advance BPATC COD order can be confirmed with no payment record; an `advance_required > 0` order cannot be confirmed with no payment, or with a payment that is only `awaiting_verification`, and can be after verification; the trigger rejects a direct update to `confirmed` that skips the service.
  - **Zero-advance BPATC COD review window:** after 12 hours the hold expires, stock is released, the order stays `pending` and is flagged, it is never cancelled, the database rejects `review_expired` on it, and a later confirmation re-checks stock (succeeds with stock, fails without).
  - **Advance orders after the review window:** no active payment is cancelled with `review_expired`; a `verified` or `awaiting_verification` payment stays pending and is flagged; rejected or expired payments count as no payment.
  - **Submission re-check:** an expired checkout hold with stock available gets a fresh hold and the order is created; without stock the whole submission is rejected and nothing is created (no order, no partial holds); the active-only uniqueness allows the fresh hold; a double submit creates one order.
  - **No stacking:** two rewards on one order rejected; two discount sources on one line rejected; a reward on one line and a coupon on another line is accepted.
  - **Lot costs and allocation:** the 6,800 batch example gives 68.00 and 170.00 per unit; the last output takes the remainder; a negative remainder is rejected; consuming from one and from several lots gives the same cents on retry; the last consumption takes exactly `cost_remaining`; the `LEAST` cap never makes `cost_remaining` negative; a lot's outflow costs always sum to `total_cost`; partial and repeated returns never exceed the allocation's cost; every invalid cost and quantity combination in section 5.2 is rejected.
  - **Reward margin:** zero net revenue rejected; margin below the minimum rejected; margin exactly at the minimum accepted; delivery charges excluded; discounts included; a free-product reward with paid items passes when the order margin is healthy and fails on an order of only the free item; an admin change to the 15% minimum applies to new evaluations and is audited with bounds; the stored check row satisfies the database check.
  - **Margin basis and reporting:** the stored lines sum to `fifo_cogs`; re-running the shared cost function on the stored `*_before` values reproduces the same cents and lots; later lot changes (other orders consuming, new lots arriving) never alter the stored check or lines; the check and lines reject updates and deletes; no job or code path re-evaluates a stored check; the real allocation and the estimate give identical results when run on identical lot state; the report view shows estimate and realized figures side by side, appears only after the sale exists, is NULL on zero revenue, and never writes anywhere.
  - **Reward lifecycle:** expiry is earned time plus 90 days; a reinstated reward keeps its original `expires_at`; a return creates a `pending` review and never reinstates automatically.
  - **Fraud review:** suspicious referrals become `needs_review`, are never `rejected` by the system, and cannot qualify until an admin approves.
  - **Concurrency:** sweep vs confirm on the same order in both orders of arrival and under repeated parallel runs; payment verification vs confirm; verification vs sweep; purge vs submit; many parallel checkouts for the last unit; no deadlock (`40P01`) in any combination; every combination ends in one of the outcomes of section 11.3.
  - **Returns and locking:** (a) a return after delivery runs the stock → lots → order → child-row recipe, and the helper fails any code path that asks for stock or lot locks while holding an order lock; (b) concurrent return-after-delivery vs delivery of another order on the same variants, repeated with both arrival orders, ends in a valid FIFO result with no deadlock; (c) concurrent return-before-delivery vs delivery of the same order in both arrival orders: exactly one wins, the loser rolls back cleanly, no deadlock, and a delivery that loses releases its stock locks; (d) the restart rule: a return prepared as "before delivery" that finds the order `delivered` rolls back and restarts as a return after delivery, never upgrading while holding the order lock; (e) concurrent return vs cancellation on the same order: exactly one wins and the reservation is released exactly once; (f) two concurrent returns of the same lines never exceed the returnable quantity or the allocation's cost; (g) return vs refund recording, return vs reward-return review, and return vs sweep run without deadlock; (h) a randomized stress run mixing submit, confirm, deliver, return, cancel, verify-payment, sweep and purge across the same variants and orders produces no `40P01` and leaves every invariant (stock sums, lot costs, one sale per order, one reservation release) intact.
  - **Reward release on cancellation:** cancelling an order that used a reward restores exactly the `products_used` and `gift_box_used` recorded on the redemption (`products_remaining` and the gift-box flag) and writes one `reward_release_events` row with reason `order_cancelled_before_delivery` plus a `reward_released` order event; a failure injected at any step (before or after the release) rolls back both the cancellation and the release; a second or concurrent cancellation does not release twice (the unique key also rejects a direct duplicate insert); the original `expires_at` is unchanged; a reward already expired stays `expired` with `status_after = 'expired'`; release vs a concurrent order using the same reward ends in a consistent `products_remaining`; an order returned before delivery creates a `pending` review row instead of an automatic release.
  - **Partial returns:** a partial return keeps the order `delivered` and writes `partial_return_recorded`; return records hold per-line quantities and dispositions; cumulative returns never exceed the delivered quantity (service and constraint trigger); the order becomes `returned` only when every delivered quantity is returned, whether by one full return or by several partial ones, and `return_completed` is written exactly once; the trigger rejects `delivered -> returned` while quantities remain; loyalty reversals are created per returned line; a referral stays qualified after a partial return and is voided when the order becomes fully returned; a reward review row is created only when a returned line carried a reward discount, and the products reinstated can never exceed the redemption's `products_used`; refunds can be recorded per return; two concurrent partial returns that together complete the order produce exactly one transition and no deadlock; `order_return_summary` always matches the underlying rows.
  - **Lock-order helper:** acquiring locks out of order raises an error in tests; `SKIP LOCKED` jobs skip busy rows and succeed on the next run.
  - **Holds and reservations:** expiry without any job; atomic hold-to-reservation conversion; reservations have no expiry path; the availability formula.
  - **Order items:** negative `unit_price` rejected; `line_discount` above `unit_price * quantity` rejected; a discount without a source rejected; a free reward item (full discount) accepted; subtotal, discount and total reconcile with the items.
  - **Abandoned cleanup:** sessions younger than 30 days or with an order or active hold are never deleted; unlinked holds go first and then the session; linked holds are never deleted; the triggers reject manual deletes; FK `RESTRICT` blocks cascades.
  - **Ledger:** delivery charges post to their own account; a classification change applies only from its effective date.
  - **Earlier rules still tested:** no negative stock, duplicate order, duplicate sale, NULL-safe uniqueness (stock movements, delivery zone areas), loyalty reversals, blocked deletes, safe anonymization.
