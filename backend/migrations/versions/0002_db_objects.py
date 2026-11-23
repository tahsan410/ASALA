"""Views, functions and triggers from docs/DB_SCHEMA.md Revision 5.2.

Views: order_payment_summary, order_return_summary, order_reward_margin_report.
Triggers: no-delete (financial and history tables), no-update (append-only tables), audit_logs guard,
  stock_holds and checkout_sessions delete guards, order status guard (advance requirement before
  confirmation; delivered -> returned only when fully returned), cumulative return quantity cap.
Functions: expiry sweep (one order or one checkout session per call), candidate finder,
  release_order_rewards, purge_abandoned_checkouts, purge_expired_audit_logs, purge_old_login_attempts,
  scrub_expired_order_contacts.

Nothing here creates roles, grants or passwords, and nothing reads a secret. Retention periods are read
from app_settings; a missing setting raises an error (no value is assumed).
"""
from alembic import op

revision = "0002_db_objects"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None

# Frozen copies of the policy lists (app/models/policy.py) as of this revision.
NEVER_DELETE_TABLES = (
    "orders", "order_items", "order_events", "payments", "shipments", "shipment_courier_costs",
    "sales", "sale_items", "sale_cost_allocations", "sales_returns", "sales_return_items",
    "sales_return_item_allocations", "stock_movements", "stock_adjustments", "inventory_lots",
    "stock_reservations", "production_batches", "production_batch_outputs", "production_batch_expenses",
    "ledger_entries", "ledger_account_classifications", "reward_redemptions", "reward_release_events",
    "order_reward_margin_checks", "order_reward_margin_check_lines", "reward_return_reviews",
    "referrals", "loyalty_events", "variant_price_history", "referral_risk_signals",
)
APPEND_ONLY_TABLES = (
    "order_events", "stock_movements", "ledger_entries", "ledger_account_classifications",
    "shipment_courier_costs", "audit_logs", "variant_price_history", "loyalty_events",
    "reward_redemptions", "reward_release_events", "order_reward_margin_checks",
    "order_reward_margin_check_lines", "referral_risk_signals", "sales_returns", "sales_return_items",
    "sales_return_item_allocations",
)
# audit_logs has its own guard (updates never; deletes only inside purge_expired_audit_logs)
NO_UPDATE_TABLES = tuple(t for t in APPEND_ONLY_TABLES if t != "audit_logs")

# ---------------------------------------------------------------------------------------- views

ORDER_PAYMENT_SUMMARY = """
CREATE VIEW order_payment_summary AS
SELECT o.id AS order_id,
       COALESCE(bool_or(p.status IN ('verified', 'awaiting_verification')), false) AS has_active_payment,
       COALESCE(SUM(p.amount) FILTER (WHERE p.status = 'verified'), 0)::numeric(12,2) AS verified_amount,
       (o.advance_required = 0
        OR COALESCE(SUM(p.amount) FILTER (WHERE p.status = 'verified'), 0) >= o.advance_required
       ) AS advance_requirement_met
FROM orders o
LEFT JOIN payments p ON p.order_id = o.id AND p.kind = 'payment'
GROUP BY o.id, o.advance_required
"""

ORDER_RETURN_SUMMARY = """
CREATE VIEW order_return_summary AS
SELECT s.order_id,
       COALESCE(SUM(si.quantity), 0)::bigint AS delivered_qty,
       COALESCE(SUM(r.returned_qty), 0)::bigint AS returned_qty,
       (COALESCE(SUM(si.quantity), 0) - COALESCE(SUM(r.returned_qty), 0))::bigint AS remaining_qty,
       (COALESCE(SUM(si.quantity), 0) > 0
        AND COALESCE(SUM(si.quantity), 0) = COALESCE(SUM(r.returned_qty), 0)) AS fully_returned
FROM sales s
JOIN sale_items si ON si.sale_id = s.id
LEFT JOIN (
    SELECT sri.sale_item_id, SUM(sri.quantity) AS returned_qty
    FROM sales_return_items sri
    GROUP BY sri.sale_item_id
) r ON r.sale_item_id = si.id
WHERE s.order_id IS NOT NULL
GROUP BY s.order_id
"""

ORDER_REWARD_MARGIN_REPORT = """
CREATE VIEW order_reward_margin_report AS
SELECT c.order_id,
       c.net_product_revenue AS estimated_net_product_revenue,
       c.fifo_cogs AS estimated_fifo_cogs,
       ROUND((c.net_product_revenue - c.fifo_cogs) * 100 / c.net_product_revenue, 2) AS estimated_margin_percent,
       s.product_net_amount AS realized_net_product_revenue,
       rc.cogs AS realized_cogs,
       CASE WHEN s.product_net_amount > 0
            THEN ROUND((s.product_net_amount - rc.cogs) * 100 / s.product_net_amount, 2)
       END AS realized_margin_percent,
       CASE WHEN s.product_net_amount > 0
            THEN ROUND((s.product_net_amount - rc.cogs) * 100 / s.product_net_amount, 2)
                 - ROUND((c.net_product_revenue - c.fifo_cogs) * 100 / c.net_product_revenue, 2)
       END AS variance_points
FROM order_reward_margin_checks c
JOIN sales s ON s.order_id = c.order_id
CROSS JOIN LATERAL (
    SELECT COALESCE(SUM(si.cogs_amount), 0) AS cogs
    FROM sale_items si
    WHERE si.sale_id = s.id
) rc
"""

VIEWS = (
    ("order_payment_summary", ORDER_PAYMENT_SUMMARY),
    ("order_return_summary", ORDER_RETURN_SUMMARY),
    ("order_reward_margin_report", ORDER_REWARD_MARGIN_REPORT),
)

# ------------------------------------------------------------------------------- trigger functions

PREVENT_DELETE = """
CREATE OR REPLACE FUNCTION asala_prevent_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'DELETE is not allowed on % (financial and history rows are never deleted)', TG_TABLE_NAME
    USING ERRCODE = 'restrict_violation';
  RETURN NULL;
END;
$$
"""

PREVENT_UPDATE = """
CREATE OR REPLACE FUNCTION asala_prevent_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'UPDATE is not allowed on % (append-only: record a reversal row instead)', TG_TABLE_NAME
    USING ERRCODE = 'restrict_violation';
  RETURN NULL;
END;
$$
"""

AUDIT_LOGS_GUARD = """
CREATE OR REPLACE FUNCTION asala_audit_logs_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    RAISE EXCEPTION 'audit_logs rows are append-only and cannot be updated'
      USING ERRCODE = 'restrict_violation';
  END IF;
  IF COALESCE(current_setting('asala.retention_job', true), 'off') <> 'on' THEN
    RAISE EXCEPTION 'audit_logs rows can only be deleted by purge_expired_audit_logs()'
      USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN OLD;
END;
$$
"""

GUARD_STOCK_HOLDS_DELETE = """
CREATE OR REPLACE FUNCTION asala_guard_stock_holds_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.order_id IS NOT NULL OR OLD.order_item_id IS NOT NULL OR OLD.status = 'active' THEN
    RAISE EXCEPTION 'stock_holds row % cannot be deleted: it is linked to an order or still active', OLD.id
      USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN OLD;
END;
$$
"""

GUARD_CHECKOUT_SESSIONS_DELETE = """
CREATE OR REPLACE FUNCTION asala_guard_checkout_sessions_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status = 'submitted' OR EXISTS (SELECT 1 FROM orders o WHERE o.checkout_session_id = OLD.id) THEN
    RAISE EXCEPTION 'checkout_sessions row % cannot be deleted: it produced an order', OLD.id
      USING ERRCODE = 'restrict_violation';
  END IF;
  RETURN OLD;
END;
$$
"""

GUARD_ORDER_STATUS = """
CREATE OR REPLACE FUNCTION asala_guard_order_status() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status = 'confirmed' AND OLD.status IS DISTINCT FROM 'confirmed' THEN
    IF NOT COALESCE(
         (SELECT s.advance_requirement_met FROM order_payment_summary s WHERE s.order_id = NEW.id), false) THEN
      RAISE EXCEPTION 'Order % cannot be confirmed: its advance requirement is not met', NEW.id
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  IF OLD.status = 'delivered' AND NEW.status = 'returned' THEN
    IF NOT COALESCE(
         (SELECT r.fully_returned FROM order_return_summary r WHERE r.order_id = NEW.id), false) THEN
      RAISE EXCEPTION 'Order % cannot become returned while delivered quantities remain unreturned', NEW.id
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END;
$$
"""

GUARD_RETURN_ITEM_CAP = """
CREATE OR REPLACE FUNCTION asala_guard_return_item_cap() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_cap integer;
  v_total bigint;
BEGIN
  SELECT si.quantity INTO v_cap FROM sale_items si WHERE si.id = NEW.sale_item_id FOR UPDATE;
  SELECT COALESCE(SUM(r.quantity), 0) INTO v_total FROM sales_return_items r WHERE r.sale_item_id = NEW.sale_item_id;
  IF v_total > v_cap THEN
    RAISE EXCEPTION 'Returned quantity % exceeds delivered quantity % for sale item %', v_total, v_cap, NEW.sale_item_id
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END;
$$
"""

# ------------------------------------------------------------------------- rewards, sweep, purges

RELEASE_ORDER_REWARDS = """
CREATE OR REPLACE FUNCTION release_order_rewards(p_order_id uuid, p_actor_staff_id uuid, p_actor_system text)
RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
  r record;
  v_reward customer_rewards%ROWTYPE;
  v_status text;
  v_count integer := 0;
BEGIN
  IF num_nonnulls(p_actor_staff_id, p_actor_system) <> 1 THEN
    RAISE EXCEPTION 'release_order_rewards needs exactly one actor' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM orders o WHERE o.id = p_order_id AND o.status = 'cancelled')
     OR EXISTS (SELECT 1 FROM sales s WHERE s.order_id = p_order_id) THEN
    RAISE EXCEPTION 'Order % was not cancelled before delivery; rewards are not released automatically', p_order_id
      USING ERRCODE = 'check_violation';
  END IF;
  FOR r IN
    SELECT rr.id, rr.reward_id, rr.products_used, rr.gift_box_used
    FROM reward_redemptions rr
    WHERE rr.order_id = p_order_id
      AND NOT EXISTS (SELECT 1 FROM reward_release_events e WHERE e.redemption_id = rr.id)
    ORDER BY rr.reward_id, rr.id
  LOOP
    SELECT * INTO v_reward FROM customer_rewards WHERE id = r.reward_id FOR UPDATE;
    IF v_reward.status = 'revoked' THEN
      CONTINUE;
    END IF;
    v_status := CASE WHEN v_reward.expires_at > now() THEN 'earned' ELSE 'expired' END;
    UPDATE customer_rewards
       SET products_remaining = products_remaining + r.products_used,
           gift_box_pending = gift_box_pending OR r.gift_box_used,
           status = v_status
     WHERE id = r.reward_id;
    INSERT INTO reward_release_events (redemption_id, reward_id, order_id, reason, products_released,
                                       gift_box_released, expires_at_preserved, status_after,
                                       actor_staff_id, actor_system)
    VALUES (r.id, r.reward_id, p_order_id, 'order_cancelled_before_delivery', r.products_used,
            r.gift_box_used, v_reward.expires_at, v_status, p_actor_staff_id, p_actor_system);
    INSERT INTO order_events (order_id, event_type, actor_staff_id, actor_system, note)
    VALUES (p_order_id, 'reward_released', p_actor_staff_id, p_actor_system, 'order_cancelled_before_delivery');
    v_count := v_count + 1;
  END LOOP;
  RETURN v_count;
END;
$$
"""

SWEEP_EXPIRED_ORDER = """
CREATE OR REPLACE FUNCTION sweep_expired_order(p_order_id uuid) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_order orders%ROWTYPE;
  v_active boolean;
  v_expired integer;
BEGIN
  SELECT * INTO v_order FROM orders WHERE id = p_order_id FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN
    RETURN 'skipped';
  END IF;
  IF v_order.status <> 'pending' THEN
    RETURN 'not_pending';
  END IF;
  SELECT COALESCE(s.has_active_payment, false) INTO v_active
    FROM order_payment_summary s WHERE s.order_id = p_order_id;
  UPDATE stock_holds
     SET status = 'expired', ended_at = now()
   WHERE order_id = p_order_id AND phase = 'review' AND status = 'active' AND expires_at <= now();
  GET DIAGNOSTICS v_expired = ROW_COUNT;
  IF v_expired = 0 THEN
    RETURN 'nothing_expired';
  END IF;
  INSERT INTO order_events (order_id, event_type, actor_system, note)
  VALUES (p_order_id, 'hold_expired', 'expiry_sweep', 'admin review window ended');
  IF v_order.advance_required = 0 OR COALESCE(v_active, false) THEN
    UPDATE orders
       SET attention_flagged_at = now(), attention_reason = 'review_window_expired', updated_at = now()
     WHERE id = p_order_id;
    INSERT INTO order_events (order_id, event_type, actor_system, note)
    VALUES (p_order_id, 'attention_flagged', 'expiry_sweep', 'review_window_expired');
    RETURN 'flagged';
  END IF;
  UPDATE orders
     SET status = 'cancelled', cancelled_at = now(), cancel_reason_code = 'review_expired', updated_at = now()
   WHERE id = p_order_id;
  INSERT INTO order_events (order_id, event_type, from_status, to_status, actor_system, note)
  VALUES (p_order_id, 'cancelled', 'pending', 'cancelled', 'expiry_sweep', 'review_expired');
  PERFORM release_order_rewards(p_order_id, NULL, 'expiry_sweep');
  RETURN 'cancelled';
END;
$$
"""

SWEEP_EXPIRED_CHECKOUT_SESSION = """
CREATE OR REPLACE FUNCTION sweep_expired_checkout_session(p_session_id uuid) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_status text;
  v_expired integer;
  v_remaining integer;
BEGIN
  SELECT cs.status INTO v_status FROM checkout_sessions cs WHERE cs.id = p_session_id FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN
    RETURN 'skipped';
  END IF;
  IF v_status <> 'open' THEN
    RETURN 'not_open';
  END IF;
  UPDATE stock_holds
     SET status = 'expired', ended_at = now()
   WHERE checkout_session_id = p_session_id AND phase = 'checkout' AND status = 'active' AND expires_at <= now();
  GET DIAGNOSTICS v_expired = ROW_COUNT;
  SELECT count(*) INTO v_remaining
    FROM stock_holds h WHERE h.checkout_session_id = p_session_id AND h.status = 'active';
  IF v_expired > 0 AND v_remaining = 0 THEN
    UPDATE checkout_sessions SET status = 'expired' WHERE id = p_session_id;
    RETURN 'expired';
  END IF;
  IF v_expired > 0 THEN
    RETURN 'holds_expired';
  END IF;
  RETURN 'nothing_expired';
END;
$$
"""

FIND_EXPIRED_HOLD_CANDIDATES = """
CREATE OR REPLACE FUNCTION find_expired_hold_candidates(p_limit integer)
RETURNS TABLE (order_id uuid, checkout_session_id uuid) LANGUAGE sql STABLE AS $$
  SELECT d.order_id, d.checkout_session_id
  FROM (
    SELECT h.order_id,
           CASE WHEN h.order_id IS NULL THEN h.checkout_session_id END AS checkout_session_id,
           MIN(h.expires_at) AS first_expiry
    FROM stock_holds h
    WHERE h.status = 'active' AND h.expires_at <= now()
    GROUP BY h.order_id, CASE WHEN h.order_id IS NULL THEN h.checkout_session_id END
  ) d
  ORDER BY d.first_expiry
  LIMIT p_limit
$$
"""

PURGE_ABANDONED_CHECKOUTS = """
CREATE OR REPLACE FUNCTION purge_abandoned_checkouts(p_batch_size integer DEFAULT 1)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_days integer;
  v_deleted integer := 0;
  r record;
BEGIN
  SELECT (a.value #>> '{}')::integer INTO v_days FROM app_settings a WHERE a.key = 'abandoned_checkout_retention_days';
  IF v_days IS NULL OR v_days <= 0 THEN
    RAISE EXCEPTION 'app_settings.abandoned_checkout_retention_days must be set to a positive number';
  END IF;
  FOR r IN
    SELECT cs.id
    FROM checkout_sessions cs
    WHERE cs.created_at < now() - make_interval(days => v_days)
      AND cs.status IN ('open', 'expired', 'abandoned')
      AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.checkout_session_id = cs.id)
      AND NOT EXISTS (SELECT 1 FROM stock_holds h WHERE h.checkout_session_id = cs.id AND h.status = 'active')
    ORDER BY cs.created_at
    LIMIT p_batch_size
  LOOP
    PERFORM 1 FROM checkout_sessions cs WHERE cs.id = r.id FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN
      CONTINUE;
    END IF;
    IF EXISTS (SELECT 1 FROM orders o WHERE o.checkout_session_id = r.id)
       OR EXISTS (SELECT 1 FROM stock_holds h WHERE h.checkout_session_id = r.id AND h.status = 'active') THEN
      CONTINUE;
    END IF;
    DELETE FROM stock_holds h
     WHERE h.checkout_session_id = r.id AND h.order_id IS NULL AND h.order_item_id IS NULL AND h.status <> 'active';
    IF NOT EXISTS (SELECT 1 FROM stock_holds h WHERE h.checkout_session_id = r.id) THEN
      DELETE FROM checkout_sessions cs WHERE cs.id = r.id;
      v_deleted := v_deleted + 1;
    END IF;
  END LOOP;
  RETURN v_deleted;
END;
$$
"""

PURGE_EXPIRED_AUDIT_LOGS = """
CREATE OR REPLACE FUNCTION purge_expired_audit_logs(p_batch_size integer DEFAULT 10000)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_days integer;
  v_deleted integer;
BEGIN
  SELECT (a.value #>> '{}')::integer INTO v_days FROM app_settings a WHERE a.key = 'audit_log_retention_days';
  IF v_days IS NULL OR v_days <= 0 THEN
    RAISE EXCEPTION 'app_settings.audit_log_retention_days must be set to a positive number';
  END IF;
  PERFORM set_config('asala.retention_job', 'on', true);
  WITH doomed AS (
    SELECT l.id FROM audit_logs l
    WHERE l.occurred_at < now() - make_interval(days => v_days)
    ORDER BY l.occurred_at
    LIMIT p_batch_size
  )
  DELETE FROM audit_logs a USING doomed d WHERE a.id = d.id;
  GET DIAGNOSTICS v_deleted = ROW_COUNT;
  PERFORM set_config('asala.retention_job', 'off', true);
  RETURN v_deleted;
END;
$$
"""

PURGE_OLD_LOGIN_ATTEMPTS = """
CREATE OR REPLACE FUNCTION purge_old_login_attempts(p_batch_size integer DEFAULT 10000)
RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
  v_days integer;
  v_deleted integer;
BEGIN
  SELECT (a.value #>> '{}')::integer INTO v_days FROM app_settings a WHERE a.key = 'login_attempts_retention_days';
  IF v_days IS NULL OR v_days <= 0 THEN
    RAISE EXCEPTION 'app_settings.login_attempts_retention_days must be set to a positive number';
  END IF;
  DELETE FROM login_attempts la
   WHERE la.id IN (
     SELECT l.id FROM login_attempts l
     WHERE l.created_at < now() - make_interval(days => v_days)
     ORDER BY l.created_at
     LIMIT p_batch_size
   );
  GET DIAGNOSTICS v_deleted = ROW_COUNT;
  RETURN v_deleted;
END;
$$
"""

SCRUB_EXPIRED_ORDER_CONTACTS = """
CREATE OR REPLACE FUNCTION scrub_expired_order_contacts(p_batch_size integer DEFAULT 100)
RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
  v_count integer;
BEGIN
  UPDATE orders
     SET contact_name = NULL, contact_phone = NULL, contact_email = NULL,
         ship_recipient_name = NULL, ship_phone = NULL, ship_district = NULL, ship_area = NULL,
         ship_address_line = NULL, ship_notes = NULL,
         contact_scrubbed_at = now(), updated_at = now()
   WHERE id IN (
     SELECT o.id FROM orders o
     WHERE o.contact_scrub_after IS NOT NULL
       AND o.contact_scrub_after <= now()
       AND o.contact_scrubbed_at IS NULL
       AND o.status IN ('delivered', 'cancelled', 'returned', 'refunded')
     ORDER BY o.contact_scrub_after
     LIMIT p_batch_size
     FOR UPDATE SKIP LOCKED
   );
  GET DIAGNOSTICS v_count = ROW_COUNT;
  RETURN v_count;
END;
$$
"""

# (name, argument types for DROP FUNCTION, CREATE statement)
FUNCTIONS = (
    ("asala_prevent_delete", "", PREVENT_DELETE),
    ("asala_prevent_update", "", PREVENT_UPDATE),
    ("asala_audit_logs_guard", "", AUDIT_LOGS_GUARD),
    ("asala_guard_stock_holds_delete", "", GUARD_STOCK_HOLDS_DELETE),
    ("asala_guard_checkout_sessions_delete", "", GUARD_CHECKOUT_SESSIONS_DELETE),
    ("asala_guard_order_status", "", GUARD_ORDER_STATUS),
    ("asala_guard_return_item_cap", "", GUARD_RETURN_ITEM_CAP),
    ("release_order_rewards", "uuid, uuid, text", RELEASE_ORDER_REWARDS),
    ("sweep_expired_order", "uuid", SWEEP_EXPIRED_ORDER),
    ("sweep_expired_checkout_session", "uuid", SWEEP_EXPIRED_CHECKOUT_SESSION),
    ("find_expired_hold_candidates", "integer", FIND_EXPIRED_HOLD_CANDIDATES),
    ("purge_abandoned_checkouts", "integer", PURGE_ABANDONED_CHECKOUTS),
    ("purge_expired_audit_logs", "integer", PURGE_EXPIRED_AUDIT_LOGS),
    ("purge_old_login_attempts", "integer", PURGE_OLD_LOGIN_ATTEMPTS),
    ("scrub_expired_order_contacts", "integer", SCRUB_EXPIRED_ORDER_CONTACTS),
)


def _triggers() -> tuple[tuple[str, str, str], ...]:
    """(trigger name, table, CREATE statement)."""
    result: list[tuple[str, str, str]] = []
    for table in NEVER_DELETE_TABLES:
        name = f"trg_{table}_no_delete"
        result.append((name, table, f"CREATE TRIGGER {name} BEFORE DELETE ON {table} "
                                    f"FOR EACH ROW EXECUTE FUNCTION asala_prevent_delete()"))
    for table in NO_UPDATE_TABLES:
        name = f"trg_{table}_no_update"
        result.append((name, table, f"CREATE TRIGGER {name} BEFORE UPDATE ON {table} "
                                    f"FOR EACH ROW EXECUTE FUNCTION asala_prevent_update()"))
    result.append(("trg_audit_logs_guard", "audit_logs",
                   "CREATE TRIGGER trg_audit_logs_guard BEFORE UPDATE OR DELETE ON audit_logs "
                   "FOR EACH ROW EXECUTE FUNCTION asala_audit_logs_guard()"))
    result.append(("trg_stock_holds_guard_delete", "stock_holds",
                   "CREATE TRIGGER trg_stock_holds_guard_delete BEFORE DELETE ON stock_holds "
                   "FOR EACH ROW EXECUTE FUNCTION asala_guard_stock_holds_delete()"))
    result.append(("trg_checkout_sessions_guard_delete", "checkout_sessions",
                   "CREATE TRIGGER trg_checkout_sessions_guard_delete BEFORE DELETE ON checkout_sessions "
                   "FOR EACH ROW EXECUTE FUNCTION asala_guard_checkout_sessions_delete()"))
    result.append(("trg_orders_status_guard", "orders",
                   "CREATE TRIGGER trg_orders_status_guard BEFORE UPDATE OF status ON orders "
                   "FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status) "
                   "EXECUTE FUNCTION asala_guard_order_status()"))
    result.append(("trg_sales_return_items_cap", "sales_return_items",
                   "CREATE CONSTRAINT TRIGGER trg_sales_return_items_cap AFTER INSERT ON sales_return_items "
                   "DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW EXECUTE FUNCTION asala_guard_return_item_cap()"))
    return tuple(result)


TRIGGERS = _triggers()


def upgrade() -> None:
    for _name, sql in VIEWS:
        op.execute(sql)
    for _name, _args, sql in FUNCTIONS:
        op.execute(sql)
    for _name, _table, sql in TRIGGERS:
        op.execute(sql)


def downgrade() -> None:
    for name, table, _sql in reversed(TRIGGERS):
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
    for name, args, _sql in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {name}({args})")
    for name, _sql in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS {name}")
