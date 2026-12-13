# ASALA MVP Scope

Status: **Confirmed by the owner (MVP business rules are final).**
This file adds to, and never replaces, `docs/DB_SCHEMA.md` (Revision 5.2), `docs/DECISIONS.md` and `docs/MIGRATIONS.md`.
Where this file is simpler than the approved schema, the MVP uses a subset of the schema. Nothing approved is deleted.
Migrations 0001 to 0003 stay as they are. Any schema change goes into a new migration, never an edit of an old one.

## 1. Goal

Launch a working ASALA online shop as soon as possible, with essential security and data integrity.
Advanced accounting, FIFO costing, referrals, loyalty, shareholders and complex automation are deferred.

## 2. In scope

1. Premium responsive storefront that follows the approved design (`ASALA_com.html`), palette and original logo.
2. Product catalogue, categories, search and product detail pages.
3. Cart and guest checkout (no customer accounts).
4. Real order creation with a unique Order ID.
5. Guest order tracking with Order ID plus phone verification.
6. Admin login at `/tfo331094`.
7. Admin product, stock and order management.
8. Real Neon PostgreSQL and Cloudinary image uploads.

## 3. Deferred (not built in the MVP)

FIFO costing and inventory lots, production batches, sales and ledger posting, returns and refunds, referrals, loyalty and rewards,
shareholder management, customer accounts, 30-minute and 12-hour stock holds and the expiry sweep, delivery zone to district/area mapping,
the full permission matrix, automated payment gateways, reviews, coupons, QR codes.
The tables for these already exist in the schema and stay empty.

## 4. Confirmed business rules (final for the MVP)

### 4.1 Delivery charge (from the confirmed seed, editable by admin)

| Zone | Charge (BDT) |
|---|---|
| BPATC | 0 |
| Dhaka City | 60 |
| Outside Dhaka | 110 |

The customer selects one of the three zones at checkout. The backend recalculates the charge from `delivery_zones`; it never trusts the browser.

### 4.2 Advance payment and balance

| Case | Advance required | Collected on delivery |
|---|---|---|
| BPATC, COD | 0 (no advance payment) | Full order total |
| Dhaka City or Outside Dhaka, COD | Delivery charge, paid in advance | Product amount (total minus advance) |
| bKash or Nagad (any zone) | Delivery charge only, paid in advance | Product amount (total minus advance) |

- In every case `advance_required = delivery_charge`, so BPATC orders (charge 0) need no advance and no payment record.
- `balance_due_on_delivery = total - advance_required` (already a generated column in `orders`).
- The customer sends the advance by bKash or Nagad and enters the transaction ID (TrxID) at checkout.
  The system stores it as a `payments` row: `kind = payment`, `purpose = delivery_charge_advance`, `status = awaiting_verification`.
- The admin verifies the TrxID by hand. Verification does not change the order status.
- A payment `awaiting_verification` does not count. Only `verified` payments count (approved rule).
- No card data, PINs or gateway secrets are ever stored. No automated gateway is claimed.

### 4.3 Order confirmation (approved rule, unchanged)

- Every order needs admin confirmation.
- An order can be confirmed only when its advance requirement is met: either `advance_required = 0`, or verified payments cover `advance_required`.
  The database trigger `trg_orders_status_guard` backs this up.
- Payment verification and order confirmation are separate admin actions and separate events.

### 4.4 Order flow

`pending -> confirmed -> processing -> ready_for_dispatch -> shipped -> out_for_delivery -> delivered`.
Cancellation is allowed from `pending` up to `ready_for_dispatch`. Returns and refunds are deferred (handled manually outside the system for now).

### 4.5 Stock (simple MVP version)

- Source of truth in the MVP: `stock_levels.on_hand_qty`, adjusted by the admin through `stock_adjustments` and `stock_movements`. No lots.
- Available stock = `on_hand_qty` minus active `stock_reservations`.
- At order submission the system checks that stock is available. It does not place a hold (holds are deferred).
- When the admin confirms an order, the stock row is locked, availability is checked again and reservations are created in one transaction.
  If stock is short, confirmation fails and the admin cancels with reason `out_of_stock`.
- Stock is deducted only when the order is marked delivered (approved rule). Reservations then become `consumed`.
- No negative stock, ever (database CHECK).
- Known MVP trade-off: two customers can order the last unit at the same time. The first order confirmed wins; the other is cancelled.
- Because there are no lots, the schema invariant `on_hand_qty = SUM(lots.quantity_remaining)` does not apply in the MVP.
  When accounting is built later, opening balance lots are created from the then-current `on_hand_qty`.

### 4.6 Order ID and tracking

- Each order gets a unique number from the existing database sequence (`order_number_seq`). It is shown to customers as `ASALA-000123`.
- Double-submit protection: one `idempotency_key` per checkout attempt plus the database unique constraint (approved rule).
- Each submitted order also gets one `checkout_sessions` row with status `submitted` (the schema requires it).
- Guest tracking needs the Order ID and the phone number used on the order.
  Phones are normalized to `+8801XXXXXXXXX`. Failed attempts are rate limited through `login_attempts`.
  A wrong Order ID and a wrong phone return the same generic message, so orders cannot be guessed.
- Tracking shows only status, items, totals and delivery zone. It never shows the full address to anyone who fails verification.

## 5. Admin (MVP)

- Route: `/tfo331094`. This path is hidden, not a security measure; real protection is below.
- Login with email and password (Argon2id) plus authenticator-app code (TOTP), as the staff MFA rule requires.
  Account lockout after repeated failures (`failed_login_count`, `locked_until`).
- Roles in the MVP: `super_admin` and `admin` have full access. Other role codes exist but the permission matrix stays open.
- Session: a random token sent in the `Authorization` header, stored only as a SHA-256 hash in `auth_sessions`, with an expiry and revocation.
  Cookies are not used because the free `pages.dev` and `onrender.com` addresses are different sites.
- Every admin write action is recorded in `audit_logs` (no passwords, hashes, tokens or full phone numbers).
- The first admin account is created by a local command that asks for the password on your own computer. Nobody else sees it.
- Admin can: manage categories, products, variants, prices and images; adjust stock; view and filter orders;
  verify or reject payments; confirm, process, ship, deliver and cancel orders; add internal notes.
- The admin area and the picture manager are described in `docs/ADMIN.md`.

### 5.1 Pictures (M5, implemented)

- The file is checked on the server before anything is stored: the format is read from the magic bytes, SVG and
  XML-SVG are refused, a corrupt file is refused, the file may not be larger than 10 MiB, the sides must be between
  200 and 6000 pixels, and a decompression bomb is refused (Pillow `MAX_IMAGE_PIXELS` = 40 million).
- The public ID is made by the server. The uploaded file name never reaches Cloudinary.
- A picture is removed from the database and committed **before** Cloudinary is asked to destroy the file. A destroy
  that fails is written down in `audit_logs`, so the orphan can be found later.
- An upload whose database write fails triggers a compensating destroy. A failed compensation is written down in a
  transaction of its own.
- The database keeps the public ID, never a URL. The storefront fields `image`, `imageAlt` and `images[]` are unchanged.

## 6. Hosting and services (free tiers, no custom domain)

- Storefront and admin: Cloudflare Pages (`*.pages.dev`).
- API: Render free web service (`*.onrender.com`). It sleeps when idle, so the site shows a visible "waking up" screen and retries (approved rule).
- Database: Neon, production branch, pooled connection for the API. Cloudinary for images (public ID stored, never a URL).
- API CORS allows only the Pages address. Public catalogue responses may be cached; carts, checkout, orders, tracking and admin are never cached.
- Secrets live only in Render, Cloudflare and GitHub Actions secrets. None are committed.

## 7. Database use

Used in the MVP:
`categories, products, product_variants, product_images, variant_price_history, stock_levels, stock_adjustments, stock_movements,
stock_reservations, delivery_zones, checkout_sessions, orders, order_items, order_events, order_internal_notes, payments, shipments,
staff_users, staff_mfa_credentials, staff_recovery_codes, auth_sessions, login_attempts, audit_logs, app_settings, roles, staff_user_roles`.

Left empty: all other tables (customers and addresses, lots, production, holds, sales, returns, ledger, referrals, loyalty, rewards).

Orders store a price and contact snapshot, so accounting can be built from delivered orders later without losing history.
Financial and history rows stay protected by the existing delete and update triggers.

## 8. Safety rules (unchanged)

- No migration and no connection to production Neon without the owner's explicit approval. The owner runs production commands.
- Migrations are first proven on a scratch database. A GitHub Actions workflow with a temporary PostgreSQL will run the migrations and tests on every push.
- No paid service without approval. No secrets in Git.
- Backups to Dropbox are required before real customer data is relied on (the backup job is not built yet).

## 9. Milestones (one small tested ZIP each)

| # | Delivers |
|---|---|
| M1 | Responsive storefront shell in the approved design with sample products, deployable to Cloudflare Pages |
| M2 | Backend catalogue API on the real schema, search, product pages, CI with PostgreSQL |
| M3 | Cart, guest checkout, real orders, tracking |
| M4 | Admin login at `/tfo331094` with MFA |
| M5 | Admin products, stock and Cloudinary uploads |
| M6 | Admin orders: verify payment, confirm, ship, deliver, cancel |
| M7 | Deploy to Render and Cloudflare, production migration (owner-approved), smoke test |

## 10. Assumptions to confirm (not blocking M1)

1. The advance for COD orders is also sent by bKash or Nagad (there is no other way to pay it in advance). The order's `payment_method`
   records the customer's chosen option. The product balance is collected by the courier on delivery.
2. Pending orders are never cancelled automatically in the MVP. The admin acts on them (the expiry sweep is deferred).
3. Returns are recorded outside the system until the returns feature is built.

## 11. Guest checkout as built (M4)

Numbering note: the work was split differently from the table in section 9. Milestone 3 became "storefront connected to the catalogue API"
and milestone 4 is guest checkout. Admin login, stock and order management follow.

Endpoints: `GET /api/checkout/options` (active zones with charges, bKash/Nagad receiving numbers) and `POST /api/checkout/orders`
(places a guest order, never cached). There is no way to read an order back by its number yet (tracking is a later module).

Rules implemented as in section 4: charges and totals are recalculated from `delivery_zones` and `product_variants`; the request cannot
carry a price, charge, total or status (unknown fields are refused); the advance equals the delivery charge; a zero advance creates no
payment row; a submitted TrxID is stored as `awaiting_verification` and the order stays `pending`; stock is checked but never reserved or
deducted; the order, items, advance payment, checkout session and events are written in one transaction.

Decisions taken while building (please confirm):

1. **COD with an advance** (Dhaka City, outside Dhaka): the customer says whether the advance was sent by bKash or Nagad and gives that
   TrxID. The order keeps `payment_method = cod`; the payment row has `method = bkash` or `nagad` (section 10, assumption 1).
2. **Receiving numbers** are not in the repository. They come from the environment variables `ASALA_BKASH_NUMBER` and `ASALA_NAGAD_NUMBER`.
   While a number is missing, the checkout page refuses orders that need an advance by that method.
3. **Delivery zone** is the customer's explicit choice and is never guessed. It is refused only when `delivery_zone_areas` maps the
   entered district/area to a different zone (the table is empty until the open mapping decision is made, so unmapped addresses are
   accepted as chosen). A zone's `min_order_amount` and `free_delivery_min_order` are honoured when set (the seed leaves them empty).
4. **Duplicates:** each checkout attempt has a key (`orders.idempotency_key`, unique). The same key with the same details returns the
   existing order (HTTP 200); the same key with different details is refused (409). The same TrxID cannot pay two orders of one provider.
5. **Available stock** = `on_hand_qty` minus active reservations minus active, unexpired holds (the formula of DB_SCHEMA 5.3). Two customers
   can still order the last unit; the first order the admin confirms wins (section 4.5).
6. **Order numbers** are `ASALA-` plus six digits of `order_number_seq`. A failed attempt can leave a gap in the numbers.
7. **Not built:** protection against automated order spam (rate limits, captcha). Orders always need admin confirmation, but this should be
   added before the shop is announced.

## 12. The admin area as built (M5)

Milestone 5 is split: this section covers what is now built, the rest of the table in section 9
(stock and order management) follows in M6.

**Built:** the admin sign-in at `/tfo331094`, the picture manager for the products, and the five owner-only
commands: `bootstrap_super_admin` (the first super admin), `create_admin` (further accounts), `reset_mfa`
(a new MFA enrollment), `find_orphan_assets` (read-only) and `cleanup_orphan_assets`. `docs/ADMIN.md` has the
full description.

**No migration was needed.** The tables (`staff_users`, `staff_mfa_credentials`, `auth_sessions`,
`staff_user_roles`, `audit_logs`, `product_images`) and the role codes (`super_admin`, `admin`) already
existed, and the historical migrations and `backend/migrations/snapshots/v0001/` are untouched.

Decisions taken while building (please confirm):

1. **Role codes, not a permission matrix.** Only `super_admin` and `admin` may change the shop. The other
   role codes exist but grant nothing yet, because the permission matrix stays open (section 5).
2. **Opaque bearer tokens.** The token is random, is kept only as a SHA-256 hash in `auth_sessions`, and
   lives in the browser's `sessionStorage`. It ends when the tab is closed.
3. **MFA enrollment is not optional.** A staff member whose `enabled_at` is `NULL` cannot sign in at all.
   The provisioning URI is printed once, by the local command, and never stored, logged or audited.
4. **The picture check happens on the server.** The browser check is a courtesy. The server reads the
   format from the magic bytes, refuses SVG, refuses a corrupt file, refuses a file above 10 MiB, refuses
   sides outside 200-6000 pixels and refuses a decompression bomb.
5. **Commit before destroy.** The database row is removed and committed before Cloudinary is asked to
   destroy the file. A destroy that fails becomes an orphan, and it is written down in `audit_logs` so it
   can be found later.
6. **The orphan cleanup is deliberately slow.** It needs the public IDs on the command line, `--confirm`,
   the exact text `DELETE ORPHANS`, and it checks the database again right before every delete.
7. **Not built:** the picture manager handles pictures only. Product, price, stock and order management are
   the next milestones. There is no staff self-service and no password reset: a forgotten password is
   changed by a local command.

## 13. The access control as built (M6)

**Built:** a closed catalogue of **24 permission codes**, the explicit grants of one staff member
(`staff_permissions`), the one designated Owner (`asala_owner_holder`), the Owner-only staff routes, the
one-time MFA recovery codes, and the `designate_owner` and `recover_owner_mfa` commands. `docs/ADMIN.md`
has the full description.

**One migration was needed:** `0004_rbac`. It seeds the permission catalogue, adds `staff_permissions` and
`asala_owner_holder`, extends `staff_users.status` with `suspended`, and adds the trigger
`asala_guard_single_super_admin` that refuses a second `super_admin` grant. The earlier migrations and
`backend/migrations/snapshots/v0001/` are untouched; the new snapshot is `backend/migrations/snapshots/v0004/`.

Decisions taken while building (please confirm):

1. **The Owner is a row, not a role.** The Owner is named by the one row of `asala_owner_holder` and holds
   every permission without a single grant row. A second `super_admin` can therefore never become the Owner.
2. **Explicit grants, not roles.** A role bundle is never consulted at request time. A regular staff member
   holds exactly what the Owner granted that account.
3. **The `staff.*` permissions are Owner-only.** A regular Admin can never manage staff or grant permissions,
   so there is no delegation and no self-promotion. `settings.manage` and `audit.view` are Owner-only too.
4. **No self-service.** Nobody may change their own permission set, and the Owner's account can neither be
   suspended nor have its permissions changed.
5. **A migration never designates an Owner.** The `asala_owner_holder` table is created empty; the designation
   is a separate, guarded local command. Until an Owner is designated, every Owner-only endpoint answers 403.
6. **Recovery codes are one-time and hashed.** They are printed once at enrollment, kept only as an Argon2id
   hash, and spent the moment they are used. A recovery grants no role and no permission.
7. **The password is not set through the web.** `POST /api/admin/staff` creates an account without one, because
   a password typed into a web page would travel through the browser. The local `create_admin` command sets it.
8. **Not built:** the catalogue is seeded but the orders, payments and shipments permissions are **reserved**
   for a later milestone. No order-management endpoint exists yet. The six reserved codes stay in the
   catalogue, so it is whole and the codes are stable, but they are **not grantable**: the server refuses a
   grant that names one with `403` and the code `reserved_permission_forbidden`, whoever asks, including the
   Owner. The staff manager does not offer them either, but the server is the boundary. The Owner still holds
   all 24 codes, because the Owner holds the catalogue through the `asala_owner_holder` row and not through
   grants, so a reserved code is still one the Owner may use.
