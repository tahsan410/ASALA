"""Reference data that the owner has CONFIRMED (docs/DB_SCHEMA.md Revision 5.2 and DECISIONS).

Seeded: confirmed app_settings, the three delivery zones with their confirmed charges, the confirmed
referral milestones, the confirmed loyalty rule and the seven confirmed role codes.

Deliberately NOT seeded (not decided yet, nothing is guessed):
  - delivery_zone_areas (which districts and areas belong to which zone)
  - permissions and role_permissions (the permission list and the role matrix)
  - ledger_accounts and their types, and the delivery-charge classification
  - the five referral free-product options and reward_eligible_variants (need the final catalog)
  - production_expense_categories
  - referral_review_burst_count / referral_review_burst_window_hours (values Open)

Inserts are idempotent (ON CONFLICT DO NOTHING). The downgrade removes only these seeded rows; it fails
safely (foreign keys) if the rows are already in use.
"""
from alembic import op

revision = "0003_reference_data"
down_revision = "0002_db_objects"
branch_labels = None
depends_on = None

SETTINGS = {
    "checkout_hold_minutes": 30,
    "order_review_hold_minutes": 720,
    "audit_log_retention_days": 730,
    "login_attempts_retention_days": 90,
    "erased_contact_scrub_days": 90,
    "reward_expiry_days": 90,
    "reward_min_margin_percent": 15,
    "abandoned_checkout_retention_days": 30,
}
# (code, name, charge in BDT, sort order): confirmed charges, editable by the admin afterwards
ZONES = (
    ("bpatc", "BPATC", 0, 1),
    ("dhaka_city", "Dhaka City", 60, 2),
    ("outside_dhaka", "Outside Dhaka", 110, 3),
)
# (qualified referrals, reward type, percent off or None, max products)
MILESTONES = (
    (10, "percent_off_products", 50, 1),
    (20, "percent_off_products", 75, 3),
    (25, "free_product_choice", None, 1),
)
LOYALTY_RULE = {"qualifying_units": 15, "count_mode": "units", "percent_off": 10, "max_products": 5, "gift_box": True}
ROLES = (
    ("super_admin", "Super Admin"),
    ("admin", "Admin"),
    ("order_manager", "Order Manager"),
    ("inventory_manager", "Inventory Manager"),
    ("accountant", "Accountant"),
    ("customer_support", "Customer Support"),
    ("delivery_manager", "Delivery Manager"),
)


def upgrade() -> None:
    for key, value in SETTINGS.items():
        op.execute(
            f"INSERT INTO app_settings (key, value) VALUES ('{key}', '{value}'::jsonb) ON CONFLICT (key) DO NOTHING"
        )
    for code, name, charge, order in ZONES:
        op.execute(
            "INSERT INTO delivery_zones (code, name, charge, sort_order) "
            f"VALUES ('{code}', '{name}', {charge}, {order}) ON CONFLICT (code) DO NOTHING"
        )
    for count, reward_type, percent, max_products in MILESTONES:
        percent_sql = "NULL" if percent is None else str(percent)
        op.execute(
            "INSERT INTO referral_milestones (qualified_count, reward_type, percent_off, max_products) "
            f"VALUES ({count}, '{reward_type}', {percent_sql}, {max_products}) ON CONFLICT (qualified_count) DO NOTHING"
        )
    rule = LOYALTY_RULE
    op.execute(
        "INSERT INTO loyalty_rules (qualifying_units, count_mode, percent_off, max_products, gift_box, is_active) "
        f"SELECT {rule['qualifying_units']}, '{rule['count_mode']}', {rule['percent_off']}, {rule['max_products']}, "
        f"{str(rule['gift_box']).lower()}, true WHERE NOT EXISTS (SELECT 1 FROM loyalty_rules)"
    )
    for code, name in ROLES:
        op.execute(
            f"INSERT INTO roles (code, name, is_system) VALUES ('{code}', '{name}', true) ON CONFLICT (code) DO NOTHING"
        )


def downgrade() -> None:
    codes = ", ".join(f"'{code}'" for code, _ in ROLES)
    op.execute(f"DELETE FROM roles WHERE is_system AND code IN ({codes})")
    rule = LOYALTY_RULE
    op.execute(
        "DELETE FROM loyalty_rules WHERE "
        f"qualifying_units = {rule['qualifying_units']} AND count_mode = '{rule['count_mode']}' "
        f"AND percent_off = {rule['percent_off']} AND max_products = {rule['max_products']}"
    )
    counts = ", ".join(str(m[0]) for m in MILESTONES)
    op.execute(f"DELETE FROM referral_milestones WHERE qualified_count IN ({counts})")
    zone_codes = ", ".join(f"'{z[0]}'" for z in ZONES)
    op.execute(f"DELETE FROM delivery_zones WHERE code IN ({zone_codes})")
    keys = ", ".join(f"'{k}'" for k in SETTINGS)
    op.execute(f"DELETE FROM app_settings WHERE key IN ({keys})")
