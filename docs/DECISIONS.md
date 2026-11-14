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

## Open (owner to decide at the phase shown)

1. How long a stock reservation lasts before it expires (Phase 4).
2. Whether orders are confirmed automatically after the delivery charge is verified, or only by an admin (Phase 4).
3. Whether the delivery charge counts as revenue or is passed through to the courier (Phase 5).
4. Referral and loyalty reward limits so rewards never sell below cost, and how phone numbers are verified without SMS (Phase 6).
5. Review rules, for example verified buyers only (Phase 6).
6. Original logo file, final product list, product photos (before launch).
