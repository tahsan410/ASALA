"""Step 7B: the SQLAlchemy models match docs/DB_SCHEMA.md Revision 5.2. No database is used."""
import re

import pytest
from sqlalchemy import Boolean, Float, Numeric, Uuid
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateSequence, CreateTable

from app.models import Base, policy
from app.models.audit import AppSetting
from app.models.checkout import StockHold, StockReservation
from app.models.identity import Customer
from app.models.inventory import InventoryLot
from app.models.orders import Order, OrderItem, order_number_seq

PG = postgresql.dialect()
TABLES = Base.metadata.tables

EXPECTED_TABLES = {
    # module 1
    "customers", "customer_addresses", "staff_users", "roles", "permissions", "role_permissions",
    "staff_user_roles", "staff_permissions", "asala_owner_holder", "staff_mfa_credentials",
    "staff_recovery_codes", "auth_sessions",
    "one_time_tokens", "login_attempts",
    # module 2
    "categories", "products", "product_variants", "variant_price_history", "product_images",
    # module 3
    "production_batches", "production_expense_categories", "production_batch_expenses",
    "production_batch_outputs", "inventory_lots", "stock_levels", "stock_adjustments",
    "stock_movements", "checkout_sessions", "stock_holds", "stock_reservations",
    # module 4
    "delivery_zones", "delivery_zone_areas", "orders", "order_items", "order_events",
    "order_internal_notes", "payments", "shipments", "shipment_courier_costs",
    # sales, returns, ledger
    "sales", "sale_items", "sale_cost_allocations", "sales_returns", "sales_return_items",
    "sales_return_item_allocations", "ledger_accounts", "ledger_account_classifications",
    "ledger_entries",
    # referrals, loyalty, rewards
    "referral_codes", "referrals", "referral_risk_signals", "referral_milestones",
    "referral_free_product_options", "loyalty_rules", "loyalty_events", "reward_eligible_variants",
    "customer_rewards", "reward_redemptions", "order_reward_margin_checks",
    "order_reward_margin_check_lines", "reward_release_events", "reward_return_reviews",
    # audit and settings
    "audit_logs", "app_settings",
    # public tracking rate limit (migration 0005_tracking_rate_limit)
    "tracking_failures",
}


def ddl(table) -> str:
    return str(CreateTable(table).compile(dialect=PG))


def where_of(table, index_name: str) -> str:
    index = next(i for i in table.indexes if i.name == index_name)
    return str(index.dialect_options["postgresql"]["where"])


def test_exactly_the_approved_tables_exist():
    assert set(TABLES) == EXPECTED_TABLES


def test_unbuilt_and_out_of_scope_tables_are_absent():
    for name in ("order_status_history", "price_lists", "reseller_accounts", "memberships", "expenses",
                 "shareholders", "coupons", "qr_codes", "reviews"):
        assert name not in TABLES


def test_every_foreign_key_resolves():
    for table in TABLES.values():
        for foreign_key in table.foreign_keys:
            assert foreign_key.column is not None


def test_primary_keys_are_uuid():
    for table in TABLES.values():
        assert list(table.primary_key.columns), table.name
        if [c.name for c in table.primary_key.columns] == ["id"]:
            column = table.c.id
            # asala_owner_holder holds exactly one row, so its primary key is a
            # constant boolean rather than a uuid. That is the single-row guard.
            if table.name == "asala_owner_holder":
                assert isinstance(column.type, Boolean), table.name
                continue
            assert isinstance(column.type, Uuid), table.name
            assert column.server_default is not None, table.name


def test_money_is_exact_numeric_never_float():
    allowed = {(12, 2), (14, 4), (14, 2), (5, 2)}
    for table in TABLES.values():
        for column in table.columns:
            assert not isinstance(column.type, Float), (table.name, column.name)
            if isinstance(column.type, Numeric):
                assert (column.type.precision, column.type.scale) in allowed, (table.name, column.name)
    for table, name in [("orders", "subtotal"), ("orders", "discount_total"), ("orders", "delivery_charge"),
                        ("orders", "total"), ("payments", "amount"), ("sales", "product_net_amount"),
                        ("inventory_lots", "unit_cost"), ("inventory_lots", "total_cost"),
                        ("order_items", "unit_price"), ("product_variants", "price")]:
        assert isinstance(TABLES[table].c[name].type, Numeric), (table, name)


def test_only_non_financial_foreign_keys_cascade():
    allowed = set(policy.CASCADE_FOREIGN_KEYS)
    for table in TABLES.values():
        for foreign_key in table.foreign_keys:
            if foreign_key.ondelete == "CASCADE":
                assert (table.name, foreign_key.parent.name) in allowed
            else:
                assert foreign_key.ondelete in (None, "RESTRICT", "NO ACTION"), (table.name, foreign_key.parent.name)


def test_ddl_compiles_and_identifiers_fit_postgresql():
    texts = [ddl(t) for t in TABLES.values()]
    texts += [str(CreateIndex(i).compile(dialect=PG)) for t in TABLES.values() for i in t.indexes]
    texts.append(str(CreateSequence(order_number_seq).compile(dialect=PG)))
    for statement in texts:
        for name in re.findall(r"CONSTRAINT (\w+)", statement) + re.findall(r"INDEX (\w+)", statement):
            assert len(name) <= 63, name


def test_policy_lists_refer_to_real_tables():
    for group in (policy.NEVER_DELETE_TABLES, policy.APPEND_ONLY_TABLES, policy.CONDITIONAL_DELETE_TABLES,
                  policy.ARCHIVE_ONLY_TABLES):
        assert set(group) <= set(TABLES)
    assert not set(policy.NEVER_DELETE_TABLES) & set(policy.ARCHIVE_ONLY_TABLES)
    assert "stock_holds" not in policy.NEVER_DELETE_TABLES  # only linked holds are protected, by trigger
    for required in ("orders", "payments", "sales", "stock_movements", "inventory_lots", "stock_reservations",
                     "reward_release_events", "order_reward_margin_check_lines"):
        assert required in policy.NEVER_DELETE_TABLES


# ---- orders ----------------------------------------------------------------------------------------


def test_order_money_columns_are_generated_and_subtotal_is_gross():
    text_ = ddl(Order.__table__)
    assert "GENERATED ALWAYS AS (subtotal - discount_total + delivery_charge) STORED" in text_
    assert "discount_total <= subtotal" in text_
    assert Order.__table__.c.total.computed is not None
    assert Order.__table__.c.balance_due_on_delivery.computed is not None


def test_order_has_placed_at_and_one_order_per_checkout_session():
    columns = Order.__table__.c
    assert not columns.placed_at.nullable and columns.placed_at.server_default is not None
    assert any(c.unique for c in [columns.checkout_session_id])
    assert columns.idempotency_key.unique


def test_admin_confirmation_is_mandatory_and_zero_advance_orders_never_expire_to_cancelled():
    text_ = ddl(Order.__table__)
    assert "confirmed_by_staff_id IS NOT NULL" in text_
    assert "confirmed_via IS NOT NULL" in text_
    assert "cancel_reason_code <> 'review_expired' OR advance_required > 0" in text_
    assert "attention_flagged_at IS NULL OR status = 'pending'" in text_


def test_order_items_constraints():
    text_ = ddl(OrderItem.__table__)
    assert "unit_price >= 0" in text_
    assert "line_discount >= 0 AND line_discount <= unit_price * quantity" in text_
    assert "(line_discount = 0) = (discount_source IS NULL)" in text_
    assert "GENERATED ALWAYS AS (unit_price * quantity - line_discount) STORED" in text_


def test_order_events_cover_separate_payment_confirmation_return_and_reward_events():
    text_ = ddl(TABLES["order_events"])
    for event in ("payment_verified", "confirmed", "reward_released", "partial_return_recorded", "return_completed"):
        assert f"'{event}'" in text_


def test_payment_trxid_and_open_shipment_are_unique():
    assert "gateway_txn_id IS NOT NULL" in where_of(TABLES["payments"], "uq_payments_method_txn")
    assert "status IN" in where_of(TABLES["shipments"], "uq_shipments_one_open")


# ---- holds, reservations, lots, movements ----------------------------------------------------------


def test_holds_always_expire_and_reservations_never_do():
    assert not StockHold.__table__.c.expires_at.nullable
    assert "expires_at" not in StockReservation.__table__.c
    assert "status = 'active'" in where_of(StockHold.__table__, "uq_stock_holds_active_session_variant")
    text_ = ddl(StockHold.__table__)
    assert "phase = 'checkout' AND order_id IS NULL" in text_
    assert "phase = 'review' AND order_id IS NOT NULL" in text_


def test_inventory_lot_cost_constraints():
    text_ = ddl(InventoryLot.__table__)
    for expected in (
        "cost_remaining >= 0 AND cost_remaining <= total_cost",
        "quantity_remaining > 0 OR cost_remaining = 0",
        "quantity_remaining < quantity_received OR cost_remaining = total_cost",
        "ABS(total_cost - unit_cost * quantity_received) <= quantity_received * 0.00005 + 0.005",
        "(source_type = 'production') = (production_batch_output_id IS NOT NULL)",
        "quantity_remaining >= 0 AND quantity_remaining <= quantity_received",
    ):
        assert expected in text_
    assert InventoryLot.__table__.c.production_batch_output_id.unique  # a batch output creates stock once
    assert "quantity_remaining > 0" in where_of(InventoryLot.__table__, "ix_inventory_lots_fifo")


def test_stock_movement_uniqueness_is_null_safe():
    table = TABLES["stock_movements"]
    assert "lot_id IS NOT NULL" in where_of(table, "uq_stock_movements_ref_lot")
    assert "lot_id IS NULL" in where_of(table, "uq_stock_movements_ref_nolot")
    assert not table.c.reference_type.nullable and not table.c.reference_id.nullable


def test_stock_cannot_go_negative():
    assert "on_hand_qty >= 0" in ddl(TABLES["stock_levels"])
    assert "quantity_remaining >= 0" in ddl(TABLES["inventory_lots"])


def test_delivery_zone_area_uniqueness_is_null_safe():
    table = TABLES["delivery_zone_areas"]
    assert "area IS NOT NULL" in where_of(table, "uq_delivery_zone_areas_area")
    assert "area IS NULL" in where_of(table, "uq_delivery_zone_areas_district")


# ---- customers, returns, rewards --------------------------------------------------------------------


def test_erased_customers_have_no_phone_and_phone_stays_unique():
    columns = Customer.__table__.c
    assert columns.phone.nullable and columns.phone.unique
    text_ = ddl(Customer.__table__)
    assert "status = 'erased' AND phone IS NULL" in text_
    assert "status <> 'erased' AND phone IS NOT NULL" in text_


def test_one_sale_per_order_and_net_equals_gross_minus_discount():
    assert TABLES["sales"].c.order_id.unique
    text_ = ddl(TABLES["sales"])
    assert "product_net_amount = product_gross_amount - product_discount_amount" in text_
    assert "delivery_charge_collected" in TABLES["sales"].c  # separate from product revenue


def test_returns_are_tracked_per_line_with_quantities():
    text_ = ddl(TABLES["sales_return_items"])
    assert "quantity > 0" in text_ and "'restock'" in text_ and "'write_off'" in text_
    assert [c.name for c in TABLES["sales_return_item_allocations"].primary_key.columns] == [
        "return_item_id", "allocation_id"]
    assert "sales_return_id" in TABLES["payments"].c


def test_loyalty_reversals_have_their_own_uniqueness():
    table = TABLES["loyalty_events"]
    assert "event_type = 'earned'" in where_of(table, "uq_loyalty_events_earned")
    assert "event_type = 'reversed'" in where_of(table, "uq_loyalty_events_reversed")
    text_ = ddl(table)
    assert "event_type = 'earned' AND units > 0 AND sales_return_item_id IS NULL" in text_
    assert "event_type = 'reversed' AND units < 0 AND sales_return_item_id IS NOT NULL" in text_


def test_referrals_are_never_rejected_automatically():
    text_ = ddl(TABLES["referrals"])
    assert "referrer_customer_id <> referred_customer_id" in text_
    assert "status <> 'rejected' OR review_status = 'admin_rejected'" in text_
    assert "status <> 'qualified' OR review_status IN ('auto_ok', 'admin_approved')" in text_
    assert TABLES["referrals"].c.referred_customer_id.unique


def test_reward_margin_check_is_exact_and_basis_is_preserved():
    text_ = ddl(TABLES["order_reward_margin_checks"])
    assert "net_product_revenue > 0" in text_
    assert "(net_product_revenue - fifo_cogs) * 100 >= min_margin_percent_applied * net_product_revenue" in text_
    lines = TABLES["order_reward_margin_check_lines"]
    for column in ("lot_id", "quantity", "lot_quantity_remaining_before", "lot_cost_remaining_before",
                   "unit_cost", "cost_amount"):
        assert column in lines.c
    assert "basis_version" in TABLES["order_reward_margin_checks"].c
    assert TABLES["order_reward_margin_checks"].c.order_id.unique


def test_reward_release_is_audited_once_and_preserves_expiry():
    table = TABLES["reward_release_events"]
    assert "reason = 'order_cancelled_before_delivery'" in ddl(table)
    assert table.c.redemption_id.unique  # no duplicate release
    assert not table.c.expires_at_preserved.nullable
    assert "'earned'" in ddl(table) and "'expired'" in ddl(table)


def test_reward_return_review_is_admin_decided_and_null_safe():
    table = TABLES["reward_return_reviews"]
    assert "sales_return_id IS NOT NULL" in where_of(table, "uq_reward_return_reviews_return")
    assert "sales_return_id IS NULL" in where_of(table, "uq_reward_return_reviews_predelivery")
    text_ = ddl(table)
    assert "decided_by_staff_id IS NOT NULL" in text_
    assert "products_reinstated" in text_


def test_customer_rewards_cannot_be_granted_twice_and_always_expire():
    table = TABLES["customer_rewards"]
    assert not table.c.expires_at.nullable
    assert "expires_at > earned_at" in ddl(table)
    assert any(
        {"customer_id", "source_type", "source_id", "cycle_no"} == {c.name for c in constraint.columns}
        for constraint in table.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    )


def test_delivery_charges_have_their_own_ledger_classification_table():
    assert "accounting_class" in TABLES["ledger_account_classifications"].c
    assert "'unclassified'" in ddl(TABLES["ledger_account_classifications"])


def test_app_settings_store_values_not_secrets():
    assert {c.name for c in AppSetting.__table__.columns} == {"key", "value", "updated_by_staff_id", "updated_at"}
