"""Deletion and mutation policy (docs section 10), as data for the migration triggers (7C) and tests."""

# Financial and history tables: ON DELETE RESTRICT everywhere and a BEFORE DELETE trigger.
NEVER_DELETE_TABLES = (
    "orders",
    "order_items",
    "order_events",
    "payments",
    "shipments",
    "shipment_courier_costs",
    "sales",
    "sale_items",
    "sale_cost_allocations",
    "sales_returns",
    "sales_return_items",
    "sales_return_item_allocations",
    "stock_movements",
    "stock_adjustments",
    "inventory_lots",
    "stock_reservations",
    "production_batches",
    "production_batch_outputs",
    "production_batch_expenses",
    "ledger_entries",
    "ledger_account_classifications",
    "reward_redemptions",
    "reward_release_events",
    "order_reward_margin_checks",
    "order_reward_margin_check_lines",
    "reward_return_reviews",
    "referrals",
    "loyalty_events",
    # append-only tables are also never deleted (corrections are new rows)
    "variant_price_history",
    "referral_risk_signals",
)

# Also reject UPDATE (corrections are new reversal rows). audit_logs has its own guard (retention function only).
APPEND_ONLY_TABLES = (
    "order_events",
    "stock_movements",
    "ledger_entries",
    "ledger_account_classifications",
    "shipment_courier_costs",
    "audit_logs",
    "variant_price_history",
    "loyalty_events",
    "reward_redemptions",
    "reward_release_events",
    "order_reward_margin_checks",
    "order_reward_margin_check_lines",
    "referral_risk_signals",
    "sales_returns",
    "sales_return_items",
    "sales_return_item_allocations",
)

# Rows can be deleted only by a guarded function, and only when unlinked (see purge_abandoned_checkouts).
CONDITIONAL_DELETE_TABLES = ("stock_holds", "checkout_sessions")

# Archived (deleted_at or status), never deleted.
ARCHIVE_ONLY_TABLES = (
    "customers",
    "staff_users",
    "products",
    "product_variants",
    "categories",
    "delivery_zones",
    "roles",
)

# The only foreign keys allowed to cascade: non-financial join and address tables.
CASCADE_FOREIGN_KEYS = (
    ("customer_addresses", "customer_id"),
    ("role_permissions", "role_id"),
    ("role_permissions", "permission_id"),
    ("staff_user_roles", "staff_user_id"),
    ("staff_user_roles", "role_id"),
    # The explicit per-staff grants are a plain join table: a grant cannot
    # outlive the account it was granted to.
    ("staff_permissions", "staff_user_id"),
)
