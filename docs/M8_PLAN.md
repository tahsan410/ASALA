# M8: Admin Order and Payment Management — architecture assessment and implementation plan

Status: **assessment only. Nothing has been coded.** Branch `feature/m8-order-management`,
based on `dfed04c` (main, merged M7). Waiting for approval before implementation.

> **Update — the owner approved all six decisions, and Phase 1 is done.**
>
> | # | Decision | What was approved |
> |---|---|---|
> | 1 | Tracking rate limit | **Both** per-identifier and per-IP |
> | 2 | Rate-limit storage | **Database-backed**, with an additive migration (not in-memory) |
> | 3 | Shipments | **Out of scope.** `shipments.manage` stays reserved |
> | 4 | Internal notes | Need **`orders.update`** (a write) |
> | 5 | `delivered` | **Really deducts the stock** through the M7 FIFO service, atomically and idempotently, with a full rollback on any failure |
> | 6 | `M6_PERMISSION_CODES` | **Rename** to a milestone-neutral name |
>
> Extra requirements: never deduct stock twice; never expose raw phones, IPs or
> payment data in logs or public answers; verify trusted-proxy handling before
> relying on forwarded headers; review the exact migration changes before
> implementing them; preserve every checkout rule, historical snapshot, audit
> requirement and M7 inventory invariant.
>
> **Phase 1 is complete** — the pure rules and their unit tests. See
> "Phase 1 result" at the end of this document.

Baseline verified on this branch before the plan was written:

| Check | Result |
|---|---|
| `backend` pytest (against a fresh local `asala_m8_test`) | 803 passed, exit 0 |
| `frontend` `npm test` | 251 passed, 0 failed, exit 0 |
| `frontend` `npm run typecheck` | exit 0 |
| Local PostgreSQL | `asala_m8_test` created fresh, `alembic upgrade head` → `0004_rbac (head)` |

Note on the local database: `asala_m5_test` carried residue from an earlier journey run
(one `super_admin` grant, one order). That produced 30 spurious failures in tests that
assume a clean database. They were **not** code defects. M8 will use a dedicated
`asala_m8_test` scratch database, recreated from `alembic upgrade head` before each
PG run, so the suite never depends on leftover state.

---

## A. Existing architecture and schema assessment

### A.1 Layers and how a request flows

```
frontend React (admin SPA at /tfo331094)  ──fetch + Bearer token──▶  FastAPI
                                                                   │
  app/main.py ──▶ middleware: body-size limit, admin body-size limit, CORS (outermost)
                ──▶ routers: catalog / checkout / admin-auth / admin-images
                            / admin-products / admin-staff
                ──▶ app/errors.py: one JSON envelope, no stack traces, never cached
                                                                   │
  routers ──▶ admin/deps.py: get_current_staff → require_permission(code)
          ──▶ admin/*_service.py: business rules, audit log, transaction
          ──▶ models/*.py: SQLAlchemy ORM
          ──▶ app/locking.py: the global lock hierarchy (LockScope)
```

Two error classes carry stable machine codes: `AdminError` (admin routes) and
`CheckoutError` (public checkout). Both render as `{detail, code, ...extra}` with
`Cache-Control: no-store`. The frontend maps codes to Bangla text via
`lib/apiError.ts`; `code` is the contract, `message` is never shown raw to a visitor.

### A.2 Order and payment schema — already complete, no migration needed

`backend/app/models/orders.py` is the whole of module 4. The M8 work is a **service
and API layer over an existing, already-constrained schema**. Concretely, these all exist
today and are seeded and enforced in Postgres:

| Table / object | What it already gives M8 |
|---|---|
| `orders` | `status` CHECK over the 10 states, `advance_required`, `balance_due_on_delivery` (generated), `subtotal`/`discount_total`/`delivery_charge`/`total` (generated), `payment_method`, contact + shipping **snapshots**, `confirmed_at`/`confirmed_by_staff_id`/`confirmed_via`, `attention_flagged_at`, `cancelled_at`/`cancel_reason_code`/`cancel_note`, `idempotency_key` UNIQUE, `tracking_token_hash` UNIQUE. Indexes on `(status, placed_at)`, `(contact_phone)`, `(customer_id, placed_at)`, partial index on `attention_flagged_at`. |
| `order_items` | **Immutable** price snapshot per line: `product_name`, `variant_label`, `sku`, `net_weight_g`, `unit_price`, `quantity`, `line_discount`, `line_total` (generated). `UNIQUE(order_id, variant_id)`. |
| `order_events` | Append-only. `event_type` CHECK already includes `placed`, `payment_submitted`, `payment_verified`, `payment_rejected`, `confirmed`, `status_changed`, `cancelled`, `attention_flagged`. `exactly_one_actor` CHECK (staff XOR system). |
| `payments` | `kind` (payment/refund), `purpose` (delivery_charge_advance / order_total / cod_balance), `method` (cod/bkash/nagad), `amount`, `status` (awaiting_verification/verified/rejected/expired), `gateway_txn_id` (the public TrxID), `payer_number_last4`, `verified_by_staff_id`, `verified_at`, `rejected_reason`. Partial UNIQUE `(method, gateway_txn_id)` — one TrxID pays one order. |
| `order_internal_notes` | Staff-only notes. Already exists, currently unwritten. |
| `shipments` | `status` (pending/assigned/out_for_delivery/delivered/failed/returned), courier, tracking ref, COD to collect. Partial UNIQUE for one open shipment per order. |
| `delivery_zones` / `delivery_zone_areas` | BPATC 0, Dhaka City 60, Outside Dhaka 110. NULL-safe area mapping with an exact-area-wins rule. |
| `stock_reservations` | `UNIQUE(order_item_id)`, status active/consumed/released, **no expiry column** — a confirmed reservation never expires on its own. |

### A.3 The advance rule is already computed in the database

`backend/migrations/versions/0002_db_objects.py` creates the view `order_payment_summary`:

```sql
has_active_payment      = bool_or(p.status IN ('verified','awaiting_verification'))
verified_amount         = sum(p.amount) filter (where p.status = 'verified')
advance_requirement_met = (o.advance_required = 0 OR verified_amount >= o.advance_required)
```

M8 should **read this view** rather than recompute the rule in Python. It is the single
definition of "the advance is met" and the DB trigger already uses it.

### A.4 The database already refuses an illegal confirmation

`trg_orders_status_guard` (migration 0002) fires `BEFORE UPDATE OF status ON orders`:

```sql
IF NEW.status = 'confirmed' AND OLD.status IS DISTINCT FROM 'confirmed' THEN
  IF NOT COALESCE((SELECT advance_requirement_met FROM order_payment_summary ...), false)
  THEN RAISE EXCEPTION 'Order % cannot be confirmed: its advance requirement is not met'
```

So "confirm only when the advance is verified" is enforced **twice**: by the service
(friendly error) and by the trigger (last line of defence). A service that skips the check
still cannot produce an illegal confirmation — it gets a `check_violation` instead.

Two other constraints shape the design:

- `ck_orders_confirmed_by_admin`: any status other than `pending`/`cancelled` requires
  `confirmed_at`, `confirmed_by_staff_id` and `confirmed_via` to be non-null. So the
  service **cannot** set `status='processing'` without first having written the
  confirmation columns. In practice the confirmation fields are written in the same
  statement as the status change.
- `ck_orders_cancel_reason_valid`: `cancel_reason_code` ∈ the 6 codes
  (`review_expired`, `customer_request`, `payment_rejected`, `out_of_stock`,
  `fraud_suspected`, `other`), and `review_expired` is only allowed when
  `advance_required > 0`.

### A.5 The lock hierarchy is already implemented and enforced

`backend/app/locking.py` implements the 9-level hierarchy from `docs/DB_SCHEMA.md` §11,
with a `LockScope` that raises `LockOrderError` if a code path violates it. The two
recipes M8 needs are already specified there:

**Confirm (class A, stock-affecting):**
`stock rows (1) → order (4) → read its payments → holds (6) → insert reservations (7)`
Requires `status = 'pending'` and `advance_requirement_met`. The from-hold path converts
an active, unexpired review hold and inserts a reservation; the re-check path recomputes
availability under the stock locks. Writes `confirmed_via` = `hold` or `recheck`.

> **Reality check (verified in the code, see G.8):** no `StockHold` row has ever been
> created by any code path, so the from-hold path is currently unreachable. **The
> re-check path is the only live path** and is the one M8 must get right. The from-hold
> path is still worth writing, because it is the documented recipe and it is cheap.

**Verify payment (class B, order-only):**
`read the payment's order_id (no lock) → order (4) → payment (5)`.
Re-check that the order is not cancelled and the payment is still `awaiting_verification`,
set `verified`, write `payment_verified`. **It never changes the order status.**

**Cancel (class B):**
`order (4) → payments (5, read) → holds (6) → reservations (7) → shipments (8) → customer_rewards (9)`

`run_locked_operation` already handles the class-A/class-B restart rule and bounded
deadlock retries (`40P01`, `40001`), with `lock_timeout = '5s'`.

Note the important asymmetry: **payment verification is class B (no stock locks) but
confirmation is class A (stock locks first).** These are different operation classes, so
they cannot be merged into one transaction. The rule "payment verification and order
confirmation remain separate actions" is therefore enforced structurally, not just by
convention.

### A.6 RBAC as it stands

`backend/app/admin/permissions.py` holds a closed catalogue of **24 codes**. The six
order/payment codes are in `RESERVED_FUTURE_PERMISSION_CODES`:

```
orders.view, orders.update, orders.cancel, shipments.manage, payments.view, payments.verify
```

Reserved codes are:

- **not grantable** — `staff_service._validate_permission_codes` refuses them with
  `403 reserved_permission_forbidden`, *for the Owner as well*, and writes nothing;
- **not honoured** — `rbac.has_permission` returns `False` for a reserved code even if a
  row somehow reached `staff_permissions` (defence in depth);
- **still held by the Owner** — `rbac.effective_permissions` returns the full catalogue
  for the Owner, because the Owner holds permissions through the one
  `asala_owner_holder` row and not through grants.

The catalogue already contains the exact six codes M8 needs, and the `permissions` table
is already seeded with them by migration `0004_rbac`. **The codes exist; only the
"grantable" classification is wrong.**

`require_permission(code)` is a dependency factory that refuses an unknown code at
import time, so a typo cannot become an open door. The permission code is always a
literal in the source file, never a value from the request.

### A.7 M7 services that M8 must respect

- `admin/stock_service.py` — the FIFO ledger. Stock is never a typed number;
  `stock_levels.on_hand_qty` always equals `SUM(inventory_lots.quantity_remaining)`.
  Stock out consumes the oldest lots first. Every write takes the checkout's lock order
  (stock level, then lots).
- `admin/products_service.py` — archival, not deletion. `Product.deleted_at`,
  `ProductVariant.deleted_at`. `product_variants.price` changes append to
  `variant_price_history`.
- `admin/images_service.py` — Cloudinary upload → DB write, with a compensating destroy
  when the DB write fails, and an orphan row in `audit_logs` when a destroy fails.

**Price immutability is already structural.** `order_items.unit_price` is a snapshot
column with no FK-driven update path; changing `product_variants.price` cannot change an
existing order's price. M8 must simply never write to `order_items`.

### A.8 What does not exist yet

| Missing | Notes |
|---|---|
| Any admin order route | No router, service or schema for orders/payments. `app/main.py` registers only catalog, checkout, auth, images, products, staff. |
| Any order read endpoint | The order is write-only today: checkout writes it, and nothing reads it back. `MVP_SCOPE.md` §"M4" says explicitly "There is no way to read an order back by its number yet (tracking is a later module)." |
| Public order tracking | No route, no frontend page, no rate limiting. `orders.tracking_token_hash` exists (UNIQUE) but is never written — checkout does not populate it. |
| Shipment handling | `shipments` table and `lock_shipments` exist; no service or route writes one. `shipments.manage` is reserved. |
| Order internal notes | Table exists; nothing writes to it. |
| The expiry sweep | `docs/DB_SCHEMA.md` §5.3 specifies `sweep_expired_holds`. Not implemented. The docs are explicit that correctness must never depend on it: "Confirmation never relies on the sweep having run: the confirm step itself checks hold expiry and the advance requirement." |

### A.9 Frontend as it stands

- Admin SPA: `components/admin/AdminApp.tsx` — tabs `products` / `manage` / `staff`,
  session in `sessionStorage`, token read per call via `currentSessionToken()`.
- `lib/adminApi.ts` — one `exchange()` helper that attaches the bearer token, parses
  JSON, and throws `ApiError` with the server's stable `code`.
- `lib/adminPermissions.ts` — the browser's mirror of the catalogue, with
  `GRANTABLE_PERMISSION_CODES` and `grantablePermissions()` filtering out reserved codes.
- `components/admin/productManagerRules.ts` — the pattern for pure, testable rule
  modules (`productPermissions()`, `mediaPermissions()`).
- Public side: `lib/urlState.ts` `matchRoute()` has `home | product | checkout |
  orderConfirmation | admin | notFound`. **There is no `tracking` route.**
- `lib/phone.ts` — the browser's copy of the BD phone normaliser.
- `lib/api.ts` — the public API client.
- Tests: `node --test` on `src/**/*.test.ts` (no test framework dependency).

---

## B. Missing functionality

### B.1 Admin order list
Pagination, search, filters (status, zone, payment method, date range, attention flag),
and a stable sort. The `orders` table already has the indexes for the status+date filter
and the phone search; a free-text search over order number / name / phone needs a
`ILIKE` and will not use an index — acceptable for an admin list, and it should be
bounded and ordered by `placed_at DESC`.

### B.2 Admin order detail
Customer contact, full delivery address, items with quantities and snapshot prices,
delivery fee, totals, payment records, the event timeline, and internal notes.

### B.3 Payment verification and rejection
Manual bKash/Nagad TrxID verification with an audit log; rejection with a reason.
Must be class B (order lock → payment lock), must never change the order status, and
must not run concurrently with a confirmation that reads the same payment.

### B.4 Order confirmation
A separate action that: takes the stock locks first (class A), locks the order, checks
`status = 'pending'`, checks `advance_requirement_met` from the view, converts an active
review hold **or** re-checks availability, inserts `stock_reservations`, and writes the
`confirmed` event plus `confirmed_at`/`confirmed_by_staff_id`/`confirmed_via`.

### B.5 Order status transitions
`pending → confirmed → processing → ready_for_dispatch → shipped → out_for_delivery →
delivered`, plus cancellation from `pending` up to `ready_for_dispatch`. Each transition
needs an allowed-from check, an event row, and the confirmation columns preserved.

### B.6 Cancellation
Reason code from the allowed six, an optional note, an audit log, and the class-B lock
path (order → payments → holds → reservations → shipments).

### B.7 Public order tracking
Order ID + normalised phone number. Generic error for both a wrong order number and a
wrong phone. Rate limiting on failed attempts. Never expose the full address or sensitive
payment details.

### B.8 RBAC activation
The six codes exist and are seeded. They need to become grantable, and the admin area
needs the order tab.

### B.9 Shipments
`shipments.manage` is one of the six reserved codes. Creating/assigning a shipment is
the natural companion of `shipped` / `out_for_delivery` / `delivered`, but the MVP
requirement list for M8 does not ask for courier management — only for the status
transitions. **Decision needed (see G.3).**

---

## C. Proposed APIs and frontend changes

### C.1 Backend modules

```
backend/app/admin/orders_schemas.py     # pydantic request/response shapes
backend/app/admin/orders_service.py     # list, detail, confirm, transition, cancel
backend/app/admin/payments_service.py    # verify, reject
backend/app/admin/orders_router.py      # /api/admin/orders + /api/admin/payments
backend/app/tracking/router.py           # public tracking (new package)
backend/app/tracking/service.py
backend/app/tracking/schemas.py
backend/app/tracking/limits.py           # rate limit for failed attempts
```

Following the M7 split: `*_router.py` holds only HTTP concerns and the permission
dependency; `*_service.py` holds the rules, the audit log and the transaction.

### C.2 Admin order routes

| Route | Permission | What it does |
|---|---|---|
| `GET /api/admin/orders` | `orders.view` | The list. `search`, `status`, `zone_id`, `payment_method`, `placed_from`, `placed_to`, `attention_only`, `limit`, `offset`. Answers `{items, total}`. |
| `GET /api/admin/orders/{order_id}` | `orders.view` | The full detail: contact, address, items, money, payments, events, notes, shipment, reservation state, `advance_requirement_met`. |
| `GET /api/admin/orders/lookup?order_number=ASALA-000123` | `orders.view` | Find one order by its public number. (Registered **before** `/{order_id}` so the path shapes cannot compete — the same trick `main.py` uses for the picture routes.) |
| `POST /api/admin/orders/{order_id}/confirm` | `orders.update` | Confirm. Refuses with `409 advance_not_met` when the requirement is unmet. |
| `POST /api/admin/orders/{order_id}/status` | `orders.update` | Move to the next stage. Body `{status, note?}`. Refuses an illegal jump with `409 invalid_transition`. |
| `POST /api/admin/orders/{order_id}/cancel` | `orders.cancel` | Cancel with `{reason_code, note?}`. |
| `POST /api/admin/orders/{order_id}/notes` | `orders.view` | Add an internal note. (A note is not a state change, so `orders.view` is the right floor; see G.4.) |
| `POST /api/admin/payments/{payment_id}/verify` | `payments.verify` | Verify the TrxID. |
| `POST /api/admin/payments/{payment_id}/reject` | `payments.verify` | Reject with `{reason}`. |
| `GET /api/admin/payments` | `payments.view` | The payments list, with filters. |

**Payment verification and confirmation are two separate routes with two different
permissions.** There is no route that does both, and no route that verifies a payment
*because* an order was confirmed.

### C.3 Public tracking route

```
POST /api/tracking/lookup
Body: { orderNumber: "ASALA-000123", phone: "01712345678" }
```

- 200 → `{orderNumber, status, placedAt, zoneName, district, area, items[], subtotal,
  deliveryCharge, total, advanceRequired, balanceDueOnDelivery, advanceStatus}`
- 404 → the **same generic body** for a wrong order number, a wrong phone, and a
  non-existent order: `{"detail": "We could not find an order with these details."}`
- 429 → rate limited.

The response deliberately omits: `ship_address_line`, `ship_notes`, `contact_email`,
`contact_name` (the full name), the TrxID, and `payer_number_last4`. It shows the
**district and area** but not the street address, matching `MVP_SCOPE.md` §4.6:
"Tracking shows only status, items, totals and delivery zone. It never shows the full
address to anyone who fails verification."

Two rate-limit designs, and the difference matters (see G.1):

- **Per-identifier** (count failed attempts for one order-number + phone pair) using
  `login_attempts`, which already exists with `subject_kind`, `identifier_hash`,
  `succeeded` and an index on `(identifier_hash, created_at)`. The `subject_kind` CHECK
  currently allows only `customer` and `staff` — **using it for tracking needs either a
  schema change or a separate table.**
- **Per-IP** (a sliding window of failed attempts from one address) — no schema change,
  but the same `login_attempts` CHECK problem applies.

### C.4 Frontend changes

```
frontend/src/lib/adminOrderTypes.ts        # types + parsers (mirrors adminProductTypes.ts)
frontend/src/lib/adminOrderRules.ts         # pure rules: permissions, labels, transitions
frontend/src/components/admin/OrderManager.tsx
frontend/src/components/admin/OrderList.tsx
frontend/src/components/admin/OrderDetail.tsx
frontend/src/components/admin/PaymentPanel.tsx
frontend/src/lib/trackingTypes.ts
frontend/src/lib/trackingRules.ts
frontend/src/components/OrderTrackingPage.tsx
frontend/src/lib/api.ts                     # + trackingLookup()
frontend/src/lib/urlState.ts                # + { name: 'tracking' } route
```

- `AdminApp.tsx` gains an **অর্ডার** tab, shown when the staff member holds
  `orders.view`. The tab sits next to the product tabs, and the permission helper lives
  in `adminOrderRules.ts` in the same shape as `productPermissions()`.
- `adminApi.ts` gains the order and payment methods, each one calling the matching route.
- `adminPermissions.ts` gains the six codes in `GRANTABLE_PERMISSION_CODES`.
- The public tracking page is a new route, reachable from the storefront footer.

### C.5 Response shapes

camelCase on the wire (the `to_camel` alias generator, as in `checkout/schemas.py`).
The admin detail answer:

```jsonc
{
  "id": "…", "orderNumber": "ASALA-000123", "status": "pending",
  "placedAt": "…", "paymentMethod": "cod", "deliveryZoneName": "Dhaka City",
  "contact": { "name": "…", "phone": "+8801…", "email": null },
  "delivery": { "recipientName": "…", "phone": "+8801…", "district": "…",
                "area": null, "addressLine": "…", "notes": null },
  "items": [ { "productName": "…", "variantLabel": "…", "sku": "…",
               "unitPrice": 350.00, "quantity": 2, "lineDiscount": 0,
               "lineTotal": 700.00 } ],
  "subtotal": 700.00, "discountTotal": 0.00, "deliveryCharge": 60.00, "total": 760.00,
  "advanceRequired": 60.00, "balanceDueOnDelivery": 700.00,
  "advanceRequirementMet": false,
  "verifiedPaymentAmount": 0.00, "hasActivePayment": true,
  "payments": [ { "id": "…", "method": "bkash", "amount": 60.00,
                  "status": "awaiting_verification", "trxId": "ABC123456",
                  "payerNumberLast4": "5678", "verifiedAt": null,
                  "rejectedReason": null, "createdAt": "…" } ],
  "events": [ { "type": "placed", "fromStatus": null, "toStatus": "pending",
                "actor": "checkout", "note": null, "createdAt": "…" } ],
  "notes": [ { "id": "…", "note": "…", "staffName": "…", "createdAt": "…" } ],
  "shipment": null,
  "reservationStatus": null
}
```

---

## D. RBAC permission plan

### D.1 The problem with the six codes as they stand

They are in `RESERVED_FUTURE_PERMISSION_CODES`, so they are refused at the grant path.
That refusal is deliberate and well-tested. Moving them naively into `M6_PERMISSION_CODES`
would work, but the name `M6_PERMISSION_CODES` is now a lie: it would hold M7 and M8
codes. The set should be renamed to something milestone-neutral.

### D.2 Recommendation: rename the set, keep the reserved set, move only what M8 needs

**Step 1 — rename `M6_PERMISSION_CODES` → `GRANTABLE_STAFF_PERMISSION_CODES`**
(milestone-neutral, and it describes what it actually is: the codes an ordinary staff
member may hold). Keep `GRANTABLE_PERMISSION_CODES` and `UNGRANTABLE_PERMISSION_CODES`
as the public names. The behaviour is unchanged; only the name moves. This is a
**pure rename** and touches no access decision.

**Step 2 — introduce a milestone-scoped activation set**

```python
# The codes M8 activates. shipments.manage stays reserved.
M8_PERMISSION_CODES = frozenset({
    "orders.view",
    "orders.update",
    "orders.cancel",
    "payments.view",
    "payments.verify",
})

# Everything an ordinary staff member may hold.
GRANTABLE_STAFF_PERMISSION_CODES = (
    frozenset({... the 12 M6 codes ...}) | M8_PERMISSION_CODES
)

RESERVED_FUTURE_PERMISSION_CODES = frozenset({"shipments.manage"})
```

**Step 3 — the reserved set shrinks, it does not disappear.** `shipments.manage` stays
reserved, so the catalogue is still closed at 24, the "a reserved code is never granted
and never honoured" rule still has a live example, and the defence-in-depth test
(`a_reserved_grant_row_confers_no_access`) still has something to test.

### D.3 Why activate five and not six

`shipments.manage` governs courier assignment, tracking references and COD collection.
The M8 MVP list asks for the status transitions, not for courier management, and
`shipments` is not written by anything today. Activating it now would put a permission
in the catalogue that no route uses — an offer the Owner could grant that buys nothing,
which is exactly the kind of loose end the reserved mechanism exists to prevent.

**If the owner wants shipments in M8**, the alternative is to activate all six and add
`GET/POST /api/admin/orders/{id}/shipment` (assign courier, tracking ref, COD to
collect) guarded by `shipments.manage`. That is a small addition, but it also opens the
`delivered` → COD-collected question. See G.3.

### D.4 What changes in the grant path

`_validate_permission_codes` keeps its current shape. The only change is which set
`reserved_permissions()` consults. The refusal contract stays identical:

- an unknown code → `422 unknown_permission`;
- a reserved code → `403 reserved_permission_forbidden`, naming the codes, for the Owner
  as well, and **nothing is written**;
- an owner-only code for a regular account → `403 owner_only_permission_forbidden`.

### D.5 What changes in the read path

`rbac.has_permission` and `rbac.effective_permissions` need no change at all: they
consult `is_reserved()`, which reads the shrinking reserved set. Once a code leaves the
reserved set it becomes grantable **and** honourable, automatically, because both paths
read the same set. This is the property the original design intended, and it is why the
activation is a one-line set change plus tests.

### D.6 The browser mirror

`frontend/src/lib/adminPermissions.ts` must mirror the same change, or the Owner would
see codes in the catalogue that the server refuses to grant:

- `GRANTABLE_PERMISSION_CODES` gains the five codes;
- the catalogue endpoint's `reserved` flag is computed server-side by
  `staff_service.permission_catalogue()` → `is_reserved(code)`, so it follows
  automatically;
- `grantablePermissions()` already filters on `!reserved`, so the staff manager starts
  offering them with no change to that function.

### D.7 The tests that pin the current behaviour, and how they change

`backend/tests/test_admin_reserved_permissions.py` and `..._pg.py` assert the current
partition. They must be updated deliberately, not mechanically:

| Current assertion | After M8 |
|---|---|
| `len(PERMISSION_CODES) == 24` | **unchanged** — the catalogue stays at 24 |
| `RESERVED_FUTURE_PERMISSION_CODES == {6 codes}` | becomes `{shipments.manage}` |
| `len(RESERVED_FUTURE_PERMISSION_CODES) == 6` | becomes `1` |
| `len(GRANTABLE_PERMISSION_CODES) == 18` | becomes `23` |
| `GRANTABLE == M6 ∪ OWNER_ONLY` | becomes `GRANTABLE == STAFF ∪ OWNER_ONLY` |
| `not (GRANTABLE & RESERVED)` | **unchanged** |
| "a reserved code is refused for the Owner too" | **unchanged**, now proven with `shipments.manage` |
| "a reserved grant row confers no access" | **unchanged**, now proven with `shipments.manage` |
| "the Owner still holds every catalogue permission" | **unchanged** |

The point of keeping one reserved code is that these tests keep their meaning instead of
being deleted. That is worth more than activating six codes.

---

## E. Database and migration requirements

### E.1 No migration for the order and payment tables

Everything M8 writes to — `orders`, `order_items`, `order_events`, `payments`,
`order_internal_notes`, `shipments`, `stock_reservations`, `stock_holds` — already
exists, with the constraints, the views and the triggers M8 needs. **No new table, no new
column, no new index is needed for the order management itself.**

### E.2 One migration is likely needed for the tracking rate limit

This is the one open schema question. `login_attempts.subject_kind` has
`CHECK (subject_kind IN ('customer','staff'))`. Two ways to give tracking a rate limit:

**Option A — widen the CHECK (one migration).**
`ALTER TABLE login_attempts DROP CONSTRAINT ck_login_attempts_subject_kind_valid;
ALTER TABLE login_attempts ADD CONSTRAINT ck_login_attempts_subject_kind_valid
CHECK (subject_kind IN ('customer','staff','tracking'));`
Small, additive, touches only the CHECK. The table and its index already fit the use
(`identifier_hash` is a SHA-256 of the identifier, `created_at` is indexed).

**Option B — no migration, in-memory rate limiting.**
A per-process counter with a TTL, keyed by IP hash. No schema change at all, but the
limit resets on every deploy and is per-instance, so a free-tier Render instance that
scales out (or restarts) resets the counter. It is weaker, but it is *honest* — it is a
speed bump, not a security control.

**Recommendation:** Option A. The `login_attempts` table is exactly the right tool —
the docs already say "Failed attempts are rate limited through `login_attempts`"
(`MVP_SCOPE.md` §4.6) — and the only obstacle is a two-value CHECK. One migration,
additive, reversible.

### E.3 The migration, if Option A is chosen

`backend/migrations/versions/0005_tracking_attempts.py`, `down_revision = "0004_rbac"`.
It widens one CHECK and **changes no existing row**. It must:

- be proven on a scratch database first, never on Neon;
- pass `backend/tests/test_migrations.py` (which checks every approved table exists
  exactly once, that the catalogue is seeded, and that `downgrade` reverses everything in
  a safe order);
- pass `backend/tests/test_migration_guard.py` — the guard refuses a production target;
- add a test that the new value is accepted and the old ones still are.

**Per the safety instruction, no migration will be run against any database other than
the local disposable scratch database during development.** The owner runs the production
migration.

### E.4 `orders.tracking_token_hash`

The column exists, is UNIQUE and is nullable, but checkout never writes it. Tracking
authenticates with **order number + phone**, so the token is not needed for M8 and
**should be left NULL**. Writing a random token would not add security here (the phone
is the secret) and would add a column the tracking flow never reads. Left as-is, it stays
available for a future one-time tracking link.

### E.5 The audit log

`audit_logs` already exists, is append-only (a trigger refuses UPDATE and DELETE), and
`write_audit_log` already sanitises out secret-looking keys. M8 writes audit rows for:
payment verified, payment rejected, order confirmed, status changed, order cancelled,
note added. The `before`/`after` payloads hold public order data only — **never the
TrxID, never the full phone number, never the full address.**

This is a real constraint, because the TrxID is the one thing an admin needs to see to
verify a payment: it is shown in the **response body** to the admin, but it is **not**
written into the audit payload. The audit row records the payment id, the amount, the
method and the outcome.

---

## F. Testing plan and implementation phases

### F.1 Backend test layers

| Layer | File | What it proves |
|---|---|---|
| Pure unit | `tests/test_admin_order_rules.py` | The transition table: every legal move is allowed, every illegal move is refused. The advance rule per zone and method. The cancel-reason rules. No database. |
| Pure unit | `tests/test_tracking_rules.py` | Phone normalisation, order-number parsing, the generic-answer rule, the public projection (never a full address). |
| PG | `tests/test_admin_orders_pg.py` | The order list with pagination, search and filters against a real database. The detail answer. The advance summary view. |
| PG | `tests/test_admin_order_confirm_pg.py` | Confirmation: the from-hold path, the re-check path, the `409` when the advance is unmet, the reservation insert, the event rows, the `confirmed_via` value. The trigger refuses an illegal direct status update. |
| PG | `tests/test_admin_payments_pg.py` | Verify and reject: the class-B lock order, the payment state, the event rows, the audit rows, the refusal to verify a non-`awaiting_verification` payment, the refusal on a cancelled order. |
| HTTP/API | `tests/test_admin_orders_api_pg.py` | Every route asks for the right permission; a staff member without it gets `403` and no half-done write. The shapes are what the browser expects. The full journey over HTTP. |
| HTTP/API | `tests/test_tracking_api_pg.py` | The public lookup: the right order + right phone gives the projection; a wrong number and a wrong phone give the **identical** generic answer; the address is never in the answer; the rate limit engages. |
| RBAC | `tests/test_admin_reserved_permissions.py` (+ `_pg`) | **Updated** per D.7: the catalogue is still 24, the partition is now 23 + 1, `shipments.manage` is still refused, a reserved grant row still confers no access. |
| Migration | `tests/test_migrations.py`, `tests/test_migration_guard.py` (+ `_pg`) | The new migration creates exactly what it should, reverses cleanly, and the guard still refuses production. |

### F.2 Frontend test layers

- `src/lib/adminOrderTypes.test.ts` — the parsers: a good answer parses, a broken one
  does not, a missing field never crashes the screen.
- `src/lib/adminOrderRules.test.ts` — the permission helper (the Owner holds
  everything; a staff member holds exactly what the server said); the transition labels;
  the status labels in Bangla.
- `src/lib/trackingRules.test.ts` — the phone normalisation and the order-number parsing
  on the browser side.
- `src/components/admin/OrderManager.test.ts` — the list and the detail wiring, with a
  stub API.
- `src/components/admin/orderManagerImages.test.ts` — not needed; images are M7.

### F.3 Browser journey

`frontend/e2e/a`adminOrders.e2e.mjs``, following the `adminProducts.e2e.mjs` pattern
(real backend, real local PostgreSQL, Playwright + a local Chrome). It would:

1. place a real order through the public checkout (or seed one directly in the local DB);
2. sign in as the Owner and open the **অর্ডার** tab;
3. find the order in the list, by search and by filter;
4. open the detail and check the contact, address, items, prices, delivery fee and the
   payment record;
5. verify the TrxID and see the order become confirmable;
6. confirm the order and see the status change to `confirmed` and a reservation appear;
7. walk the order through `processing` → `ready_for_dispatch` → `shipped` →
   `out_for_delivery` → `delivered`;
8. cancel a second order with a reason and see the audit trail;
9. sign in as a staff member with **only** `orders.view` and confirm the write buttons
   are absent and the API refuses the write with `403`;
10. sign in as a staff member with **only** `payments.verify` and confirm the order tab
    does not leak order data;
11. use the public tracking page with the right order number and phone, then with a
    wrong phone, and check the generic answer and the rate limit.

A second journey for the public side, `frontend/e2e/tracking.e2e.mjs`, if the tracking
page is in scope.

### F.4 Phases

| Phase | What | Done when |
|---|---|---|
| **0. Branch and baseline** | Branch off `dfed04c`; a fresh local `asala_m8_test` at `alembic upgrade head` | ✅ done — 803 backend / 251 frontend green |
| **1. Rules and pure functions** | `admin/orders_service.py` rules extracted into pure functions; `orders_rules.py` + `tracking_rules.py` with their unit tests | ✅ done — 115 new tests, 918 backend green |
| **2. Read side** | The order list and the detail; the admin schemas; the router with `orders.view`; the PG and HTTP tests | ✅ done — 947 backend / 279 frontend green, 14/14 browser journey |
| **3. Payment verification** | `payments_service.py` (verify / reject), class B, the event and audit rows; the router with `payments.verify` | Verification and rejection are proven, and the order status provably does not move |
| **4. Confirmation** | The confirm path, class A: the **re-check path is the live one** (G.8), the from-hold path is written for completeness; the reservation insert; the router with `orders.update` | Confirmation is proven, including the `409` when the advance is unmet |
| **5. Transitions and cancellation** | The status machine, the cancel path with a reason, the internal notes | Every legal transition is proven, and every illegal one is refused |
| **6. RBAC activation** | The rename, the M8 set, the browser mirror, the updated reserved-permission tests | ✅ done — the partition is 23 + 1, `shipments.manage` is still refused, the Owner still holds all 24 |
| **7. Public tracking** | The tracking route, the service, the generic answer, the rate limit; the frontend page | A wrong number and a wrong phone give the identical answer; the address never appears |
| **8. Frontend admin UI** | The order tab, the list, the detail, the payment panel, the notes | ✅ partly done — the tab, the list and the detail are in (Phase 2); the payment panel and the notes come with Phase 3 |
| **9. Browser journeys** | `adminOrders.e2e.mjs` (+ tracking) | ✅ partly done — `adminOrders.e2e.mjs` is green (14/14); the tracking journey comes with Phase 3 |
| **10. Full verification** | The whole backend suite, the frontend suite, typecheck, the production build, the migration checks, the secret scan, `git diff --check` | Everything is green |
| **11. Docs** | `docs/ADMIN.md` §5 (the permission table), `docs/MVP_SCOPE.md` (M8 status), `docs/DB_SCHEMA.md` (if the migration changes anything) | The docs match the code |

**The phases are ordered so that each one leaves the tree green.** A phase that is not
finished is reverted rather than left half-done, because a half-finished order service
is worse than none: it is a way to confirm an order without the stock locks.

---

## G. Risks and unresolved decisions

### G.1 The tracking rate limit — per-identifier or per-IP? *(needs a decision)*

**Per-identifier** (count failures for one order-number + phone pair) is the tighter
control: an attacker cannot spray one order number from many addresses, and a real
customer who mistypes their phone is not locked out by someone else's attempts.

**Per-IP** is the simpler control and needs no correlation between the two identifiers,
but one attacker behind a rotating address pool defeats it, and a shared address (a
mobile carrier NAT, an office) can throttle a legitimate customer.

The recommendation is **both**: a per-identifier limit (say 5 failures) and a per-IP
limit (say 20 failures in 15 minutes), both through `login_attempts`. The per-identifier
count needs the order number and the phone hash — the phone is hashed, never stored in
the clear. This is the one place where a schema change (`subject_kind = 'tracking'`)
becomes worthwhile.

**Open:** the exact thresholds and the window.

### G.2 Does M8 need a migration at all? *(depends on G.1)*

If the rate limit is per-IP and in-memory, **no migration**. If it uses `login_attempts`,
one additive CHECK widening. This is the only schema change under consideration, and it
is deliberately tiny.

**Recommendation:** Option A (the CHECK widening), because the docs already name
`login_attempts` as the rate-limit store, and an in-memory counter on a free-tier
Render instance is not a real control.

### G.3 Shipments: in or out of M8? *(needs a decision)*

The six reserved codes include `shipments.manage`. The MVP requirement list asks for the
status transitions but not for courier management.

- **Out (recommended).** `shipments.manage` stays reserved. M8 moves the order status
  without a shipment row. Simple, and it keeps one reserved code alive as a live test
  case.
- **In.** The status transitions `shipped` / `out_for_delivery` / `delivered` gain a
  courier name, a tracking reference and the COD amount to collect. This is a
  meaningful addition: the `Shipment` table already exists and `lock_shipments` is
  already in the lock hierarchy, so the work is a service, a route and a permission.
  But it also raises the COD-collection question at `delivered`, which is not in the
  MVP list.

**Recommendation:** out for M8, in for a later milestone. The transition to `delivered`
will then not record a COD collection, which is acceptable for the MVP because COD
collection is reconciled manually (the docs already say returns and refunds are handled
manually outside the system for now).

### G.4 Who may add an internal note? *(needs a decision)*

`orders.view` or `orders.update`? A note is not a state change, so `orders.view` is the
natural floor — but a note is a write, and a read-only staff member writing notes is a
small privilege.

**Recommendation:** `orders.view` for reading, and `orders.update` for writing a note.
It keeps the write permission meaningful and matches the M7 pattern, where
`products.view` reads and `products.update` writes. The alternative — a separate
`orders.note` code — would mean a 25th permission and a migration to seed it, which is
not worth it for a note.

### G.5 The advance rule and the four business cases

The rules in the request match the existing implementation exactly:

| Case | `advance_required` | Payment record | Confirmed when |
|---|---|---|---|
| BPATC, COD | 0 | none | immediately (the requirement is met by `advance_required = 0`) |
| Dhaka City / Outside Dhaka, COD | = `delivery_charge` | one, method bKash or Nagad | a verified payment covers the charge |
| bKash or Nagad, any zone | = `delivery_charge` | one, method matching the order | a verified payment covers the charge |

`plan_advance()` in `checkout/rules.py` already implements this and the checkout already
writes `advance_required` and the payment row. **M8 changes nothing here — it only reads
the result and refuses to confirm until the requirement is met.** The product balance
stays payable on delivery because `balance_due_on_delivery` is a generated column.

**Open:** none. This part is already settled by the schema.

### G.6 "Do not confirm an order automatically after payment verification"

This is enforced three ways, which is worth stating plainly:

1. **Structurally** — verification is class B (order lock → payment lock) and
   confirmation is class A (stock locks → order lock → …). They are different operation
   classes, so they cannot be one transaction.
2. **By the service** — `verify_payment` writes the payment state, the `payment_verified`
   event and the audit row, and nothing else. It never touches `orders.status`.
3. **By the UI** — the two actions are two separate buttons with two separate
   permissions. The detail screen shows "confirm" as a disabled button with the reason
   ("the advance is not verified yet") until the requirement is met.

### G.7 The `shipped` → `delivered` transition and the stock deduction

The docs are explicit: "Stock is deducted only when the order is marked delivered
(approved rule). Reservations then become `consumed`." And the delivery recipe is class
A with the full lock path (stock → lots → order → reservations → shipment), which
inserts a `sale`, the movements and the allocations.

That is a **substantial** piece of work: it crosses into the `sales` tables, which are
empty in the MVP and have never been written by any code. The M8 requirement list says
only "status transitions … → delivered".

**This is the largest open question in M8.** Two options:

- **Full delivery (recommended).** `delivered` really deducts the stock: reservations
  become `consumed`, the lots are consumed FIFO, `stock_movements` and `sale_items` are
  written, `stock_levels.on_hand_qty` is recalculated. This honours the M7 FIFO ledger,
  which was built for exactly this, and it is what "delivered" means in the docs. It is
  the larger piece of work.
- **Status-only delivery.** `delivered` moves the status and marks the reservations
  consumed, but the stock deduction is deferred to a later milestone. **This is
  dangerous**: it would leave `stock_levels.on_hand_qty` out of step with the lots, and
  the M7 invariant `on_hand_qty = SUM(lots.quantity_remaining)` would be broken by
  ordinary admin use. The M7 stock service would then be operating on a false counter.

**Recommendation:** full delivery, done properly with the FIFO lot consumption. The
M7 `stock_service.py` already has the FIFO machinery; the delivery path reuses it
rather than reinventing it. It adds a day or two of work and it is the difference
between an order system and a status-label system.

### G.8 The `confirmed_via` path and the review hold — **SETTLED, and it changes the design**

`confirmed_via` ∈ `hold` | `recheck`. The from-hold path requires an **active,
unexpired review hold** (`stock_holds`, phase `review`, linked to the order and the
order item).

**This was checked in the code before the plan was finalised, and the answer is
decisive: no hold has ever been created.**

Evidence:

- `StockHold` appears in only three places in `backend/app`: the model itself
  (`models/checkout.py`), the two read queries in `checkout/service.py` (availability)
  and `admin/products_service.py` (availability), and the lock builders in
  `locking.py`. **It is never instantiated** — `StockHold(...)` does not appear
  anywhere in `backend/app`.
- The same is true of `StockReservation(...)`.
- The live local database confirms it: `stock_holds = 0` rows and
  `stock_reservations = 0` rows, while `orders` has a row. The checkout writes the
  session, the order, the items, the payment and the events — and never a hold.

**Consequences for M8:**

1. **The re-check path is the only live path.** The from-hold path is unreachable
   today, because there is no hold to convert. M8 must implement the re-check path
   properly: lock the stock rows, recompute availability under those locks, and insert
   the reservations in the same transaction. This is exactly what `MVP_SCOPE.md` §4.5
   describes for the MVP ("When the admin confirms an order, the stock row is locked,
   availability is checked again and reservations are created in one transaction").
2. **The from-hold path should still be written**, because it is the documented recipe
   and it is cheap: if a hold ever appears, it is used. `confirmed_via` is set to `hold`
   in that case and to `recheck` otherwise. The value is never left null, because
   `ck_orders_confirmed_by_admin` requires it.
3. **M8 must not create review holds.** That would be a change to the checkout
   contract (M4), it would need the review-window setting that the checkout does not
   have, and it is outside the M8 scope. The docs describe holds as part of the
   original checkout design; the MVP implementation moved to the simpler "check at
   submission, re-check at confirmation" model.
4. **This also settles G.9.** With no review hold and no sweep, there is no review
   window at all: an order waits in `pending` until an admin acts on it. The
   `attention_flagged_at` column therefore has no natural writer, and M8 should leave
   it alone rather than invent a rule. The admin list shows `pending` orders as
   pending — which is all the owner needs to know.

**Risk closed.** This was the single largest unknown in the plan, and it is now a
confirmed design input rather than an open question.

### G.9 The expiry sweep is out of scope, and that is safe

`docs/DB_SCHEMA.md` §5.3 specifies `sweep_expired_holds`. It is not implemented and M8
should not implement it. The docs are explicit that correctness does not depend on it:
"Confirmation never relies on the sweep having run: the confirm step itself checks hold
expiry and the advance requirement."

M8's confirm path checks the advance requirement itself. So an order that was never
confirmed stays `pending` and is simply visible in the admin list. That is acceptable
for the MVP and it avoids a scheduled job on a free-tier host, which the docs already
warn is unreliable ("Free-tier schedules are not guaranteed").

**Consequence, now settled by G.8:** with no review hold ever being created, there is
no review window for the sweep to end, so `attention_flagged_at` has no natural writer.
**M8 leaves it alone** — the list shows `pending` orders as pending, which is all the
owner needs. Inventing a review-window rule the checkout does not implement would be a
new business rule, not an implementation of an existing one.

### G.10 The M4 order-number format

`rules.format_order_number` produces `ASALA-000123` from the sequence value, and
`rules.parse_order_number` parses it back. The `orders` table stores only the bare
digits. The admin list should show `ASALA-000123` (the customer-facing form) and the
lookup route should accept either form.

**Open:** none, but the lookup route must normalise the input, or `ASALA-123` and
`ASALA-000123` would be two different orders to a user.

### G.11 Audit payloads must not carry the TrxID or the phone

The audit log is append-only and is read by the Owner. A TrxID in an audit row is a
payment credential sitting in a log forever, and a full phone number is personal data
that `MVP_SCOPE.md` §5 says must never be written ("Every admin write action is
recorded in `audit_logs` (no passwords, hashes, tokens or full phone numbers)").

**Rule for M8:** the TrxID and the full phone number are shown in the **response** to
the authorised admin, and are **not** written to `audit_logs`. The audit row records
the payment id, the amount, the method and the outcome. The phone is stored masked
(`+88017••••678`).

### G.12 Summary of what needs the owner's answer

| # | Question | Recommendation |
|---|---|---|
| 1 | Per-identifier or per-IP tracking rate limit? | Both, via `login_attempts` (one additive migration) |
| 2 | Migration or in-memory rate limit? | The migration (Option A) |
| 3 | Shipments in or out of M8? | Out; `shipments.manage` stays reserved |
| 4 | Who may write an internal note? | `orders.update` |
| 5 | Does `delivered` really deduct the stock? | **Yes** — full FIFO delivery |
| 6 | Does M8 create review holds at confirmation? | **Settled: no** — see G.8. The re-check path is the only live path |
| 7 | Rename `M6_PERMISSION_CODES`? | Yes, to a milestone-neutral name |

G.8 was checked against the code during the assessment and is **closed**, not an open
question. The remaining six are genuine decisions for the owner.

### G.13 What is not at risk

- **Historical order prices.** `order_items.unit_price` is a snapshot column with no
  update path. M8 never writes to `order_items`. A price change on
  `product_variants` cannot reach an existing order.
- **The advance rule.** It is in the schema, in the view and in the trigger.
- **Checkout.** M8 adds no checkout behaviour and changes no checkout rule. The
  checkout keeps writing `advance_required` and the payment row exactly as it does.
- **The stock invariant.** M7's `on_hand_qty = SUM(lots.quantity_remaining)` holds, and
  the delivery path (G.7) keeps it holding.
- **The catalogue.** Unchanged.
- **Neon and production.** Not touched. Not connected to.

---

## Approval needed

Nothing has been coded. The branch `feature/m8-order-management` exists at `dfed04c`
with a clean tree and a verified green baseline.

Before implementation starts, please confirm the decisions in G.12 — in
particular **G.7 (does `delivered` really deduct the stock)** and **G.3 (shipments in
or out)**, because they set the size of the milestone.

G.8 is already settled by the code check that ran during this assessment: no review
hold has ever been created, so the re-check path is the only live confirm path and M8
will not create review holds. It needs no answer from you, only the implementation
that follows from it.

---

## Phase 1 result: the pure rules and their unit tests

**Done.** Two rule modules and two test files, all new. No database, no
framework, no route, no schema change, no commit.

| File | What it holds |
|---|---|
| `backend/app/admin/orders_rules.py` | The status machine, the confirmation rule, the payment-verification rule, the delivery rule, the cancellation rule, the public projection |
| `backend/app/tracking_rules.py` | The order-number and phone normalisation, the identifier hash, the client-address handling, the rate-limit decision, the generic answer |
| `backend/tests/test_admin_order_rules.py` | 68 tests |
| `backend/tests/test_tracking_rules.py` | 47 tests |

### Verification

| Check | Result |
|---|---|
| The two new test files | 115 passed, exit 0 |
| The whole backend suite | **918 passed** (803 baseline + 115 new), exit 0 |
| The frontend | untouched — no file changed |
| `py_compile` on both modules | exit 0 |
| Commits / pushes | none |

### What the rules decide, and why each one matters

**The status machine is a table.** `next_status` gives the one state that
follows; `can_advance` allows only that one and refuses a jump, a move
backwards, and any move out of `pending`. The confirmation is a separate
action with its own permission, so a plain status move can never make the
`pending -> confirmed` step — it has to go through the confirm endpoint, which
checks the advance and takes the stock locks.

**The advance rule mirrors the database view.** `OrderSnapshot.advance_requirement_met`
is the same expression as `order_payment_summary.advance_requirement_met`:
`advance_required = 0 OR verified_amount >= advance_required`. A payment that is
only `awaiting_verification` does not count, so the rules and the trigger agree.

**Payment verification never advances the order.** There is no function in the
module that verifies a payment *and* returns a new status. The verification
only answers a question about the payment; the order's status is read, never
written. That is the rule, expressed as an absence.

**Delivery cannot happen twice.** `delivery_blocker` answers
`stock_already_consumed` when the stock has already left the ledger, whatever
the order's status says. So a double click, a retried request or a replayed
API call is refused before it can deduct anything. The database backs this up
as well: `sales.order_id` is UNIQUE, so a second sale for the same order cannot
be written even if the service were wrong.

**Cancellation is bounded.** Allowed from `pending` up to `ready_for_dispatch`,
never after the parcel has left. `review_expired` is refused for an admin,
because it is the expiry sweep's reason and not a person's.

**The public answer is an allow-list.** `public_projection` keeps only the
named fields, so a field added to the answer by mistake does not leave. The
full address, the contact name, the phone, the e-mail, the TrxID, the payer's
last four digits, the tracking token, the idempotency key and the client
address are all refused by name.

### The trusted-proxy finding

The requirement to verify the proxy handling turned up something that changes
the design, so it is worth stating plainly.

**The deployment has two proxies in front of the API.** The storefront is on
Cloudflare Pages and the API is on Render (`docs/DECISIONS.md`), so the socket
peer of the API is a **proxy address, not the customer's**. The application
today reads `request.client.host` and nothing else — it never trusts a
forwarded header, which is the safe default — but that also means the current
`request.client.host` would count **all customers together as one address**.

The rules therefore separate the two concerns:

- `socket_address` is the peer, used by default. It is still worth counting
  on, because it separates one proxy's traffic from another's, and it can
  never be influenced by the client.
- `forwarded_address` reads `X-Forwarded-For` **only when a trusted proxy is
  configured** (`trusted=True`), and it is off by default.

Why the default matters: a client can set `X-Forwarded-For` itself. If the
header were trusted, an attacker could spread their guesses over a thousand
made-up addresses and walk straight past the per-address limit, while the
per-identifier limit would still hold them. So the header is not read until a
trusted proxy is configured, and when it is, the **last** address in the chain
is used, because the trusted proxy appends the address it received the request
from at the end.

A consequence worth noting: with Cloudflare in front, the socket peer is
likely a small, shared set of proxy addresses. The per-address limit will
therefore be coarse in production, and the **per-identifier limit is the one
that does the real work**. That is exactly why decision 1 asks for both, and
why the per-identifier limit is the tighter of the two.

### The rate limit

Both ceilings count **failed** attempts only, in a 15-minute window:
5 per identifier, 20 per address. A customer who tracks their order twenty
times with the right details is never locked out, because a success is never
counted. The counts are kept against a SHA-256 hash of the order number and
the phone, so the table holds neither.

### Two things the tests caught, worth recording

1. **`ASALA-123` is not an order number.** The order numbers always have six
   digits, and the checkout's own `parse_order_number` agrees. My first draft
   of the rules accepted the short form; the test refused it and the rule was
   corrected to match the checkout, so the tracking accepts exactly the
   numbers the checkout produces.
2. **`019…` is a real Bangladeshi mobile prefix.** The rule accepts
   `1[3-9]`, so `01912345678` is a valid phone. The test was wrong, not the
   rule.

Both were caught by comparing the rules against the real checkout contract
rather than against my own assumptions.

### What Phase 1 does NOT contain

No route, no service, no schema, no permission change, no migration, no
frontend change, no commit. The RBAC rename (decision 6) and the additive
rate-limit migration (decision 2) are **not** started: the migration is a
restricted operation and is held for the owner's approval, as asked.

## Phase 2 result: the RBAC activation and the admin order read side

The owner approved Option 2 for the RBAC decision, and Phase 2 is done: the
permissions are activated, the admin order list and detail exist over HTTP, and
the browser can work an order.

### The RBAC decision, as it was implemented

`M6_PERMISSION_CODES` is now `GRANTABLE_STAFF_PERMISSION_CODES`. The name says
what the list is, and the milestone it belongs to is not in it any more.

| | Before | After |
|---|---|---|
| Grantable codes | 17 | 23 |
| Reserved codes | 7 | 1 |
| The Owner holds | 24 | 24 |

The five codes the owner named are active: `orders.view`, `orders.update`,
`orders.cancel`, `payments.view`, `payments.verify`. `shipments.manage` is the
one code that is still reserved and still refused by the server, so the
shipment work can start later without a second permission change.

No new code was invented. The browser mirror in
`frontend/src/lib/adminPermissions.ts` was updated to match, and the
reserved-permission tests now prove that `shipments.manage` is refused for a
regular account and for the Owner, and that the five M8 codes really do
confer access.

### The admin order read side

Two routes, both behind `orders.view`:

| Route | What it answers |
|---|---|
| `GET /api/admin/orders` | The list: pagination, a search, and the filters |
| `GET /api/admin/orders/{order_id}` | One order in full |

The list answers with `items`, `total`, `limit` and `offset`. The filters are
`status`, `zone_id`, `payment_method`, `placed_from`, `placed_to` and
`attention_only`; the search looks at the order number, the customer name, the
phone and the district and area. The page size is capped at 200 and the search
text at 100 characters.

The detail answers with the customer, the delivery address, the items, the
money, the payments, the events, the internal notes, the reservations and the
shipment.

### The rules the read side follows

* **The money is the snapshot.** The subtotal, the discount, the delivery
  charge and the total come from the order row. They are never recomputed from
  today's product prices, so a price change does not rewrite the history of an
  order. A test proves it: the price is raised after the order is placed, and
  the order still shows what the customer paid.
* **The advance summary comes from the database view.**
  `order_payment_summary` is the one definition of "the advance is met", and
  the confirmation trigger reads the same view. The screen and the database
  cannot disagree.
* **The order number is formatted, not stored.** The database keeps the
  sequence digits; the wire format is `ASALA-000123`, the same format the
  checkout hands to the customer.
* **Nothing is written.** A read touches no order, no event and no audit row.

### The sensitive parts, and where they live

The admin detail carries the customer's name, phone, address and the TrxID,
because the person answering the phone needs them. The public tracking answer
does not, and cannot: it is built from its own allow-list in
`app/tracking_rules.py` (`PUBLIC_TRACKING_FIELDS`), with a deny-list on top
(`FORBIDDEN_PUBLIC_FIELDS`). A test writes a full admin-shaped answer through
the public projection and checks that neither the TrxID, nor the phone, nor
the address line survives it.

The two shapes live in two different files on purpose. The admin router has no
way to serve the public projection, and the public projection has no way to
ask for the full order.

### The access that was proven

| Who | The list | The detail |
|---|---|---|
| The Owner | 200 | 200 |
| Staff with `orders.view` | 200 | 200 |
| Staff without `orders.view` | 403 | 403 |
| A suspended staff member | 401 | 401 |
| Nobody signed in | 401 | 401 |
| An order that does not exist | — | 404 |

The browser journey proves the same thing from the other side: the staff
member without `orders.view` does not see the order tab at all, so the button
is never on their screen.

### The browser

The order tab is in the admin area, and it appears only for an account that
holds `orders.view`. The list is on the left and the order on the right: the
customer, the address, the items with their snapshot prices, the money, the
payments (with the TrxID), and the events. The search finds an order by its
number, and a search that matches nothing gives an empty list rather than an
error.

### The verification

| Check | Result |
|---|---|
| The backend suite | **947 passed**, 10 warnings, exit 0 |
| The frontend suite | **279 passed**, 0 failed, exit 0 |
| The TypeScript typecheck | exit 0 |
| The browser journey `adminOrders.e2e.mjs` | **14/14** checks |
| The new backend tests | 24 PostgreSQL tests over HTTP |
| The new frontend tests | 28 tests (the types, the API, the rules) |

The backend suite was run against **two** local databases: a fresh one at
`alembic upgrade head` and one that already held orders from an earlier run.
Both give 947 passed. The order tests do not depend on a pristine database:
the checkout commits its own transaction, so the rows a test makes stay behind
after the test rolls back, and every assertion counts the rows of that test's
own order rather than the whole list.

### What Phase 2 does NOT contain

No write of any kind. There is no confirm, no status change, no cancellation,
no payment verification, no internal note and no public tracking endpoint.

**No migration was applied.** The rate-limit migration is a proposal only.

The **proposal document** exists on disk at
`docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md` (absolute path
`C:\dev\ASALA\docs\M8_TRACKING_RATE_LIMIT_MIGRATION.md`, revision 2, 30,324
bytes). It holds the exact DDL, the constraints, the indexes, the rollback and
the tests it would need.

The **migration revision file** is a different thing and does not exist:
`backend/migrations/versions/0005_tracking_rate_limit.py` has never been
written, and no Alembic run has ever included it. Nothing has been run against
any database.

### What still waits for the owner's approval

1. The **rate-limit migration**. The pepper question is **decided**: the
   address hash is peppered with a server-side secret (ASALA_TRACKING_PEPPER),
   stored only in the environment, failing closed when it is missing, and the
   per-address limit is **100** per 15 minutes. What is still open is the
   **trusted-proxy question** (the per-address limit is only as good as the
   address behind it) and the **retention decision** (the period and the sweep
   shape, which are a separate follow-up and are deliberately not in the
   migration).
2. **Phase 3**: the payment verification, the confirmation, the transitions,
   the cancellation and the notes — each with its own permission.
3. The **public tracking endpoint**, with its rate limit and its generic
   answer.

### The pepper decisions, settled and implemented

The owner settled the pepper questions before Phase 3. The Phase 1 code now
implements them, so the code and the proposal cannot drift apart:

| The decision | Where it lives | Proved by |
|---|---|---|
| The per-address limit is **100** per 15 minutes | `MAX_FAILURES_PER_ADDRESS = 100` in `backend/app/tracking_rules.py` | `test_the_decided_limits_are_the_approved_ones` |
| The per-identifier limit is **5** per 15 minutes | `MAX_FAILURES_PER_IDENTIFIER` (unchanged) | the same test |
| The address hash is **peppered** | `address_hash(address, pepper)` | `test_a_different_pepper_gives_a_different_hash` |
| A missing pepper **fails closed** | `require_pepper()` raises `TrackingPepperMissing` | `test_a_missing_pepper_is_refused` |
| The pepper lives **only** in the environment | `tracking_pepper` / `tracking_pepper_previous`, both `SecretStr` in `backend/app/config.py` | — |
| **No raw IP address** is stored | only the finished hash is written | — |
| A rotation does **not** reset the counters | `address_hashes(address, pepper, previous_pepper)` | `test_two_peppers_give_two_hashes_so_the_counter_never_resets` |
| The per-identifier hash does **not** use the pepper | `identifier_hash` is unchanged | `test_a_rotation_does_not_change_the_identifier_hash` |
| **No retention sweep or scheduler** in this migration | the retention need is documented as a follow-up in the proposal section 5 | — |

`backend/.env.example` now names `ASALA_TRACKING_PEPPER` and
`ASALA_TRACKING_PEPPER_PREVIOUS` with a placeholder value and the rotation
procedure. **The real value is not in the repository and not in the database.**

> **Updated in revision 5.** The row that read *"the per-identifier hash does
> not use the pepper"* is no longer the whole story: the identifier hash now
> uses its **own keyed HMAC secret**, separate from the pepper. The pepper
> still does not touch the identifier hash, and the HMAC secret still does not
> touch the address hash. See the revision 5 section at the end of this
> document.

The verification after these changes: the backend suite **959 passed**,
exit 0; the frontend suite **279 passed**, exit 0; the typecheck exit 0.

**What was still open then:** the trusted-proxy question and the retention
decision. Both are now settled (see below), and the migration file now
exists.

---

## The rate-limit migration, written and verified locally (revision 4)

The owner approved writing migration 0005 and its tests, with four
corrections. All four are applied.

### What exists now

| The thing | Where it is | State |
|---|---|---|
| The migration revision file | `backend/migrations/versions/0005_tracking_rate_limit.py` | written, verified locally |
| The frozen schema snapshot | `backend/migrations/snapshots/v0005/` | written, hash-frozen |
| The live model | `backend/app/models/tracking.py` | written |
| The migration tests | `backend/tests/test_migrations.py` (updated), `backend/tests/test_models_schema.py` (updated) | passing |
| The persistence tests | `backend/tests/test_tracking_rate_limit_pg.py` | 19 tests, passing |
| The proposal | `docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md` | revision 4 |

The table the migration creates, `tracking_failures`, holds only hashes:
`identifier_hash`, `order_number_hash`, and a **peppered** `address_hash`.
It has no foreign key, no no-delete trigger, and it is deliberately absent
from `policy.NEVER_DELETE_TABLES`, because it is a log of attempts and old
attempts are meant to age out.

### Correction 1: the pepper rotation has no counter-reset gap

The three-deployment procedure had a gap: it deployed the new pepper alone
first, so between Deploy 1 and Deploy 2 the old rows were unreadable and
every address counter had reset to zero.

**The corrected procedure** sets the current and the previous pepper
**together, in the same deployment**. The new pepper is never deployed on
its own while old records may still exist. The previous pepper is removed
only after the full retention period has elapsed and the old rows have been
cleaned up.

**This is enforced in code**, not only written down:
`rotation_readiness(pepper, previous_pepper, old_rows_may_exist=...)` in
`backend/app/tracking_rules.py` refuses a configuration that would reset a
counter, and the refusal message never carries a pepper value.

| The test | What it proves |
|---|---|
| `test_a_new_pepper_alone_is_refused_while_old_rows_may_exist` | the NEW-alone deployment is refused |
| `test_the_new_pepper_alone_is_accepted_once_the_old_rows_are_gone` | it is accepted only after the retention period |
| `test_the_new_and_the_old_pepper_together_are_accepted` | the corrected deployment is accepted |
| `test_the_same_pepper_in_both_slots_is_refused` | two identical peppers would count every failure twice |
| `test_the_refusal_never_names_the_pepper_value` | the refusal leaks no secret |
| `test_the_counter_stays_continuous_across_the_whole_rotation` | the counted number of failures never falls during the rotation |

### Correction 2: the trusted-proxy investigation

The owner asked for the actual request path and the actual proxy behaviour
to be inspected rather than assumed. The full findings are in the proposal,
section 9A. The short version:

**The request path.** The storefront is a static bundle on Cloudflare Pages
and the browser calls the Render API **directly**. Cloudflare Pages serves
static files only: there is no Worker, no Pages Function and no
`/_routes.json` in the repository, and `frontend/src/lib/config.ts` plus
`backend/app/main.py` both show the browser talking to `*.onrender.com`
with a CORS preflight. So the API requests do **not** pass through
Cloudflare's proxy.

**Render's behaviour.** Render's load balancer terminates TLS and forwards
the request, so the socket peer is a Render proxy address. Render does
**not** strip an incoming `X-Forwarded-For`; it only appends to it, so the
leftmost entry is chosen by the client and is forgeable. Render's own staff
have said this on their feature board. The `x-forwarded-for` advice in
Render's DDoS article is therefore not safe to follow blindly.

**The decision.** **No forwarded header is trusted. The socket peer is
used.** `forwarded_address()` is off by default (`trusted=False`) and no
caller anywhere in the application passes `trusted=True`. That is now
pinned by `test_no_application_code_trusts_a_forwarded_header`, which walks
every module under `app/` and fails if one ever turns it on.

**What it means.** The per-address limit of 100 is a coarse limit against a
broad spray, not a reliable per-customer limit, because the socket peer is a
shared Render proxy address. The **per-identifier limit of 5 is the
protection that actually matters**, and it does not depend on the address at
all.

Enabling a forwarded address later needs three things that are **not**
satisfied today: a verified trusted-proxy path that overwrites the header, a
published CIDR list of that proxy's source ranges to check the peer
against, and a test that proves a forged header is ignored. Render does not
publish load-balancer ranges for this purpose.

### Correction 3: the retention decision

The **initial retention target is one hour**. The cleanup scheduler stays
**outside** migration 0005, which creates no function, no scheduler and no
`app_settings` row.

**A cleanup mechanism is mandatory before production deployment**: the
tracking endpoint must not be enabled in production until something deletes
the aged-out rows.

**Retention must not be shorter than the rate-limit window.** The window is
15 minutes, so the retention period must be at least 15 minutes. One hour is
four times the window, which leaves room: a row deleted too early is a row
the counts can no longer see, and a guest one failure short of the limit
would have their counter reset.

### The verification

| The check | The result |
|---|---|
| The full backend suite, against the non-empty local `asala_m8_test` | **986 passed**, exit 0 |
| The full backend suite, against a clean local `asala_m8_verify` | **986 passed**, exit 0 |
| The whole migration chain, from an empty database | 0001 → 0002 → 0003 → 0004 → 0005, exit 0 |
| The persistence tests on the clean database | **19 passed**, exit 0 |
| `alembic downgrade 0004_rbac` then `upgrade head` | both exit 0, the table comes back empty |
| The pre-existing data in `asala_m8_test` | untouched: 6 orders, 6 order items, 6 payments, 6 products |

### What was NOT done

- **Neon was not contacted.** No shared or production database was touched.
- The migration was **not** applied to any shared or production database. It
  has been applied only to the disposable local `asala_m8_test` and to a
  clean disposable local `asala_m8_verify`, which was **dropped afterwards**.
- **No commit, no push, no deployment, no production write, no Owner
  designation.**
- The pepper was **not** generated, set or committed anywhere.
- The retention job does not exist.
- The public tracking endpoint is not implemented; that is Phase 3.

**Phase 3 has not been started.** The owner asked to stop before it and
wait for approval.

---

## The two final security corrections (revision 5)

The owner accepted the revision-4 migration and asked for two corrections
before Phase 3. Both are applied and verified locally.

### Correction 1: the tracking hashes are keyed HMACs

**The problem.** `identifier_hash` and `order_number_hash` were plain
SHA-256 hashes. A plain SHA-256 is not a secret: the order numbers are small
sequential numbers (`ASALA-000123`) and the phone numbers are Bangladeshi
numbers, so both input spaces are small enough to **enumerate**. Anyone
holding a copy of `tracking_failures` could hash every candidate pair and
recover exactly which orders were being looked up and which phone numbers were
being guessed.

**The fix.** Both hashes are now **keyed HMAC-SHA-256** under a server-side
secret, `ASALA_TRACKING_HMAC_SECRET`. An HMAC needs the key, the key never
leaves the server, and the same enumeration attack does not work.

**The address pepper stays a separate secret.** The address hash is still a
peppered SHA-256 under `ASALA_TRACKING_PEPPER`. The two secrets are
deliberately not shared: the address input space is not enumerable the way
the order-number space is, the address hash has its own rotation, and sharing
one value would turn two independent rotations into one and expose both
purposes if it leaked.

**Rotation without resetting a counter.** The rule is the same as for the
pepper, and it is enforced in code:

```
  DEPLOY 1  ASALA_TRACKING_HMAC_SECRET         = NEW
            ASALA_TRACKING_HMAC_SECRET_PREVIOUS = OLD
            -> rows are written with NEW, read under BOTH
            -> the old rows keep counting; nothing resets

  DEPLOY 2  (only after the retention period elapsed and the old rows are gone)
            ASALA_TRACKING_HMAC_SECRET         = NEW
            ASALA_TRACKING_HMAC_SECRET_PREVIOUS = (empty)
```

**The new secret is never deployed alone while old records may still exist.**
`secret_rotation_readiness(secret, previous_secret, old_rows_may_exist=...)`
refuses that deployment, refuses a missing secret, and refuses two identical
secrets — and its refusal message never carries a secret value.
`identifier_hashes()` and `order_number_hashes()` read under both secrets and
de-duplicate, so the same failure is never counted twice.

| The correction | Where it lives | Proved by |
|---|---|---|
| The identifier and order-number hashes are keyed HMAC-SHA-256 | `identifier_hash()`, `order_number_hash()` | `test_a_different_secret_gives_a_different_hash`, `test_the_hash_cannot_be_reproduced_without_the_secret`, `test_the_order_number_hash_is_keyed_too` |
| **No raw phone or order number** is stored | only finished hashes are written | `test_the_hash_does_not_contain_the_order_number_or_the_phone` |
| A missing secret **fails closed** | `require_secret()` raises `TrackingSecretMissing` | `test_a_missing_secret_is_refused`, `test_an_empty_secret_is_refused`, `test_a_missing_secret_is_refused_by_the_rotation_check_too` |
| The counters stay **continuous** through the rotation | `identifier_hashes()` reads under both secrets | `test_two_secrets_give_two_hashes_so_the_counter_never_resets`, `test_the_counter_stays_continuous_across_the_secret_rotation`, `test_the_same_secret_in_both_slots_is_counted_once` |
| A NEW-alone deployment is **refused** | `secret_rotation_readiness()` | `test_a_new_secret_alone_is_refused_while_old_rows_may_exist` |

**The DDL did not change.** HMAC-SHA-256 and SHA-256 both produce 32 bytes, so
both are still stored as 64 hex characters and `char(64)` is still the right
type. No column, constraint or index was added or removed by this correction.

### Correction 2: the per-address threshold is monitoring-only

**The problem.** The socket peer is a **shared Render proxy address**: every
customer of the shop arrives from the same few addresses. A hard block on the
100-failures-per-address threshold means **one attacker who makes 100
failures locks every legitimate customer out of tracking their own order** —
a denial of service the attacker triggers on purpose, and a worse outcome
than the broad spray the threshold was meant to stop.

**The fix.** `is_rate_limited()` now refuses an attempt **only** on the
per-identifier count:

```python
def is_rate_limited(identifier_failures, address_failures):
    return identifier_failures >= MAX_FAILURES_PER_IDENTIFIER
```

The address count is still kept, counted and reported, and it is surfaced as
`RateLimitDecision.address_over_threshold` so a burst from one address can be
logged and alerted on. It **never** sets `allowed=False`.

**What is unchanged.** The per-identifier limit of 5 is the real protection
against guessing an order, it does not depend on the address at all, and
**forwarded headers remain untrusted** — `forwarded_address()` is still off by
default and no application code passes `trusted=True`.

**How reliable client-IP enforcement could be enabled later.** It would need
all three of: a verified trusted-proxy path that **overwrites** the header
rather than appending to it; a published CIDR list of that proxy's source
ranges to check the socket peer against; and a test that proves a forged
header from a peer outside the allow-list is ignored. Render does not publish
load-balancer ranges for this purpose, so none of the three can be satisfied
today. Reintroducing a blocking per-address limit would then be a
**separate, explicit owner decision**, with the risk understood — and no
current code path would need to change to make that decision possible.

### The verification

| The check | The result |
|---|---|
| The tracking rules suite | **103 passed** |
| The persistence suite | **25 passed** |
| The full backend suite, against the non-empty local `asala_m8_test` | **1020 passed**, 10 warnings, exit 0 |
| The full backend suite, against a clean disposable local database | **1020 passed**, 10 warnings, exit 0 |
| The frontend suite | **279 passed**, 0 failed |
| The frontend typecheck | exit 0 |
| The whole migration chain, from an empty database | 0001 → 0002 → 0003 → 0004 → 0005, exit 0 |
| The final local `asala_m8_test` state | revision `0005_tracking_rate_limit`, `tracking_failures` = 0 rows |

### What was NOT done

- **Neon was not contacted.** No shared or production database was touched.
- The migration was **not** applied to any shared or production database. It
  has been applied only to disposable local databases.
- **No commit, no push, no deployment, no production write, no Owner
  designation.**
- Neither the HMAC secret nor the pepper was **generated, set or committed**
  anywhere.
- The retention job does not exist. It stays **mandatory before production
  enablement**.
- The public tracking endpoint is not implemented; that is Phase 3.

**Phase 3 has not been started.** The owner asked to stop and show the final
review report, and to wait for explicit approval.
