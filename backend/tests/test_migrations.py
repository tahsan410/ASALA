"""Step 7C: migration validation. Everything here runs OFFLINE: no database, no secrets, no Neon."""
import hashlib
import io
import re
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.models import Base, policy
from migrations.connection import MigrationConfigError, direct_migration_url
from migrations.snapshots import v0001, v0004, v0005

BACKEND = Path(__file__).resolve().parents[1]
HEAD = "0005_tracking_rate_limit"
PG = postgresql.dialect()

# sha256 of each frozen snapshot file (line endings normalized). Editing a snapshot file must fail this test:
# history is changed only by adding a NEW migration.
EXPECTED_SNAPSHOT_HASHES = {
    "__init__.py": "f87a99e0d7c68eacd1c941c23f222aca2f7bf9e995cf69cd91a4c880e5eef77c",
    "audit.py": "7bae98de17cbb6e895bdecf8c4047a13fe4f230b5dee613fa1fd8d3288002edb",
    "base.py": "e407b22f4352e533b52f8c5691a39737c655d7290cc38ea0d9e8a8408a5c8eb7",
    "catalog.py": "cc45c43450c3c1705cd52e3daa6ef4ed7850f83f22ea535fdaf72b97085793d4",
    "checkout.py": "b00b1909b4a76c665f345f8a0db16f421de8f23a339b98f833b5baef4122d0fa",
    "identity.py": "6a258f388bfcf196efd80ba04d401c90ec4c09b7736d58ba833531609fe8f1e7",
    "inventory.py": "76fe83d95b0130d9f4fee6e33c389613e8e60530fabd14405da2b0572dfed202",
    "orders.py": "2c941e7023996da57fca896b8f054227ed0b4ecb9e5acd53348b4c4042c14c33",
    "rewards.py": "b63ec00e1b2ebecdda45d801207b5ca243a191beb5607a1777449e618d219cec",
    "sales.py": "f099523e234cef47f91f4b6603fdeb4c9bfcc217abe4e2ddc1d47cd49df27471",
}

# The v0004 snapshot: the schema after `0004_rbac`. It is frozen in the same way.
EXPECTED_SNAPSHOT_HASHES_V0004 = {
    "__init__.py": "c5375d61e26f1e68996fc64f7c3b376bdf99dcfa2ce2599d70f506a954901615",
    "base.py": "14a42cdf509ac493ca54a75166ff8eef8673dab5c8a633c6e6aac7729ee3f842",
    "identity.py": "08cb582b9a2d10e74e3c3017f47178d0ea6033c2cbdcf63ef62be0907ee4a281",
}

# The v0005 snapshot: the schema after `0005_tracking_rate_limit`. Frozen in
# the same way.
EXPECTED_SNAPSHOT_HASHES_V0005 = {
    "__init__.py": "50940e9a5de373b0d394df6c7ee056d863cbe099f0a7c7e2e6383dc8d7e12289",
    "base.py": "aa844ddb65897e29ecdcfff030c8c2da10750e273533c59d66be05f57197f770",
    "tracking.py": "346618bba235b17656d9a7142c73a6e3453a28b92f5e78dda1832cdbaf8033d4",
}


# The tables that the v0004 snapshot declares itself. The rest are copied
# from v0001 unchanged.
DECLARED_IN_V0004 = {"staff_users", "staff_permissions", "asala_owner_holder"}

# The table that the v0005 snapshot declares itself.
DECLARED_IN_V0005 = {"tracking_failures"}


def make_config(buffer: io.StringIO | None = None) -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"), output_buffer=buffer)
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.set_main_option("prepend_sys_path", str(BACKEND))
    cfg.attributes["skip_logging"] = True
    return cfg


def offline_sql(direction: str) -> str:
    buffer = io.StringIO()
    cfg = make_config(buffer)
    if direction == "up":
        command.upgrade(cfg, "head", sql=True)
    else:
        command.downgrade(cfg, f"{HEAD}:base", sql=True)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def script() -> ScriptDirectory:
    return ScriptDirectory.from_config(make_config())


@pytest.fixture(scope="module")
def up_sql() -> str:
    return offline_sql("up")


@pytest.fixture(scope="module")
def down_sql() -> str:
    return offline_sql("down")


def module_of(script: ScriptDirectory, revision: str):
    return script.get_revision(revision).module


# ---- revision history -------------------------------------------------------------------------------


def test_history_is_one_linear_chain_ending_at_the_expected_head(script):
    assert script.get_heads() == [HEAD]
    chain = [r.revision for r in script.walk_revisions()]
    assert chain == [HEAD, "0004_rbac", "0003_reference_data", "0002_db_objects", "0001_initial_schema"]
    assert script.get_revision("0001_initial_schema").down_revision is None


def test_every_revision_has_upgrade_and_downgrade(script):
    for revision in script.walk_revisions():
        assert callable(revision.module.upgrade) and callable(revision.module.downgrade)


# ---- offline DDL: upgrade --------------------------------------------------------------------------


def test_upgrade_creates_every_approved_table_exactly_once(up_sql):
    created = re.findall(r"CREATE TABLE (\w+)", up_sql)
    expected = set(v0005.metadata.tables) | {"alembic_version"}
    assert len(v0005.metadata.tables) == 65
    assert sorted(created) == sorted(expected)


def test_upgrade_creates_the_sequence_before_orders_and_indexes_after_all_tables(up_sql):
    positions = {m.group(1): m.start() for m in re.finditer(r"CREATE TABLE (\w+)", up_sql)}
    assert up_sql.index("CREATE SEQUENCE order_number_seq") < positions["orders"]
    first_index = min(m.start() for m in re.finditer(r"CREATE (?:UNIQUE )?INDEX ", up_sql))
    # The v0001 indexes come after every v0001 table. The two tables that 0004
    # adds come later still, because 0004 is a later revision.
    v0001_tables = set(v0001.metadata.tables)
    assert first_index > max(positions[t] for t in v0001_tables)
    assert positions["staff_permissions"] > max(positions[t] for t in v0001_tables)
    assert positions["asala_owner_holder"] > max(positions[t] for t in v0001_tables)
    # The table 0005 adds comes after every 0004 table, because 0005 is a
    # later revision.
    v0004_tables = set(v0004.metadata.tables)
    assert positions["tracking_failures"] > max(positions[t] for t in v0004_tables)


def test_upgrade_creates_every_explicit_index(up_sql):
    expected = {i.name for t in v0005.metadata.tables.values() for i in t.indexes}
    created = set(re.findall(r"CREATE (?:UNIQUE )?INDEX (\w+)", up_sql))
    assert created == expected and len(expected) >= 50


def test_upgrade_parents_come_before_children(up_sql):
    position = {m.group(1): m.start() for m in re.finditer(r"CREATE TABLE (\w+)", up_sql)}
    for table in v0005.metadata.tables.values():
        for foreign_key in table.foreign_keys:
            parent = foreign_key.column.table.name
            if parent != table.name:
                assert position[parent] < position[table.name], (parent, table.name)


def test_upgrade_creates_views_functions_and_triggers(up_sql, objects):
    m = objects
    for name, _ in m.VIEWS:
        assert f"CREATE VIEW {name} AS" in up_sql
    for name, _args, _sql in m.FUNCTIONS:
        assert f"CREATE OR REPLACE FUNCTION {name}(" in up_sql
    # 0004_rbac adds one trigger of its own: the single-super_admin guard.
    assert len(re.findall(r"CREATE (?:CONSTRAINT )?TRIGGER ", up_sql)) == len(m.TRIGGERS) + 1
    assert "CREATE TRIGGER trg_staff_user_roles_single_super_admin" in up_sql
    assert "CREATE OR REPLACE FUNCTION asala_guard_single_super_admin(" in up_sql
    assert up_sql.index("CREATE VIEW order_payment_summary") < up_sql.index("CREATE OR REPLACE FUNCTION asala_guard_order_status")
    assert up_sql.index("CREATE OR REPLACE FUNCTION asala_prevent_delete") < up_sql.index("CREATE TRIGGER trg_orders_no_delete")


def test_upgrade_seeds_only_confirmed_reference_data(up_sql):
    assert "'checkout_hold_minutes', '30'" in up_sql and "'order_review_hold_minutes', '720'" in up_sql
    assert "'reward_expiry_days', '90'" in up_sql and "'reward_min_margin_percent', '15'" in up_sql
    for code, charge in (("bpatc", 0), ("dhaka_city", 60), ("outside_dhaka", 110)):
        assert f"('{code}'," in up_sql and f", {charge}, " in up_sql
    assert "INSERT INTO referral_milestones" in up_sql and "INSERT INTO loyalty_rules" in up_sql
    for undecided in ("INSERT INTO delivery_zone_areas", "INSERT INTO role_permissions",
                      "INSERT INTO ledger_accounts", "INSERT INTO referral_free_product_options",
                      "INSERT INTO reward_eligible_variants", "referral_review_burst"):
        assert undecided not in up_sql


def test_upgrade_seeds_the_permission_catalogue(up_sql):
    """0004_rbac fills the `permissions` table with the closed catalogue."""
    m = module_of(ScriptDirectory.from_config(make_config()), "0004_rbac")
    assert len(m.PERMISSION_CODES) == 24
    assert "media.update" in m.PERMISSION_CODES
    assert "INSERT INTO permissions" in up_sql
    for code in m.PERMISSION_CODES:
        assert f"'{code}'" in up_sql


def test_upgrade_never_designates_an_owner(up_sql):
    """A migration must never guess which account is the Owner's."""
    assert "INSERT INTO asala_owner_holder" not in up_sql
    assert "INSERT INTO staff_user_roles" not in up_sql


def test_upgrade_contains_no_roles_grants_passwords_or_secrets(up_sql):
    for forbidden in ("CREATE ROLE", "CREATE USER", "GRANT ", "REVOKE ", "PASSWORD", "ASALA_", "postgresql://"):
        assert forbidden not in up_sql


def test_upgrade_is_transactional_per_migration(up_sql):
    assert up_sql.count("BEGIN;") >= 3
    assert up_sql.count("BEGIN;") == up_sql.count("COMMIT;")
    assert HEAD in up_sql


# ---- offline DDL: downgrade ---------------------------------------------------------------------------


def test_downgrade_reverses_everything_in_a_safe_order(down_sql):
    position = {m.group(1): m.start() for m in re.finditer(r"DROP TABLE (?:IF EXISTS )?(\w+)", down_sql)}
    assert set(v0005.metadata.tables) <= set(position)
    for table in v0005.metadata.tables.values():
        for foreign_key in table.foreign_keys:
            parent = foreign_key.column.table.name
            if parent != table.name:
                assert position[table.name] < position[parent], (table.name, parent)  # children first
    assert down_sql.index("DELETE FROM app_settings") < down_sql.index("DROP VIEW")
    # Every revision drops its triggers before its functions, and every
    # revision's functions before the views of the revision below it.
    assert down_sql.index("DROP TRIGGER IF EXISTS trg_staff_user_roles_single_super_admin") < down_sql.index(
        "DROP FUNCTION IF EXISTS asala_guard_single_super_admin"
    )
    assert down_sql.rindex("DROP TRIGGER") < down_sql.rindex("DROP FUNCTION")
    assert down_sql.rindex("DROP FUNCTION") < down_sql.index("DROP VIEW")
    # The views are dropped before the v0001 tables they read from. The two
    # tables 0004 adds are dropped earlier still, by revision 0004 itself, and
    # the table 0005 adds before those.
    assert down_sql.rindex("DROP VIEW") < min(position[t] for t in v0001.metadata.tables)
    assert position["staff_permissions"] < down_sql.index("DROP VIEW")
    assert position["asala_owner_holder"] < down_sql.index("DROP VIEW")
    assert position["tracking_failures"] < position["staff_permissions"]
    sequence = down_sql.index("DROP SEQUENCE order_number_seq")
    assert all(position[t] < sequence for t in v0005.metadata.tables)


def test_downgrade_of_0001_refuses_to_drop_a_database_that_holds_data():
    source = (BACKEND / "migrations" / "versions" / "0001_initial_schema.py").read_text()
    assert "Refusing to downgrade 0001" in source and "is_offline_mode" in source
    guarded = ("orders", "payments", "sales", "stock_movements", "inventory_lots", "ledger_entries",
               "audit_logs", "customers")
    assert all(f'"{name}"' in source for name in guarded)
    assert set(guarded) <= set(v0001.metadata.tables)


# ---- the SQL objects ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def objects(script):
    return module_of(script, "0002_db_objects")


def all_sql(objects) -> list[str]:
    return [s for _, s in objects.VIEWS] + [s for *_, s in objects.FUNCTIONS] + [s for *_, s in objects.TRIGGERS]


def test_sql_text_is_safe_for_sqlalchemy_text(objects):
    bind_like = re.compile(r"(?<![:\w\\]):(\w+)(?!:)")
    for statement in all_sql(objects):
        assert not bind_like.search(statement), bind_like.search(statement).group(0)
        assert statement.count("$$") % 2 == 0


def test_functions_are_named_consistently_and_security_definer_sets_search_path(objects):
    for name, _args, sql in objects.FUNCTIONS:
        assert f"CREATE OR REPLACE FUNCTION {name}(" in sql
        if "SECURITY DEFINER" in sql:
            assert "SET search_path = public, pg_temp" in sql
    names = [n for n, *_ in objects.FUNCTIONS]
    assert len(names) == len(set(names))


def test_every_trigger_points_at_a_real_function_and_table(objects):
    functions = {n for n, *_ in objects.FUNCTIONS}
    tables = set(v0004.metadata.tables)
    trigger_names = [n for n, *_ in objects.TRIGGERS]
    assert len(trigger_names) == len(set(trigger_names)) and all(len(n) <= 63 for n in trigger_names)
    for name, table, sql in objects.TRIGGERS:
        assert table in tables
        assert re.search(r"EXECUTE FUNCTION (\w+)\(", sql).group(1) in functions


def test_delete_and_update_protection_cover_the_policy_lists(objects):
    assert set(objects.NEVER_DELETE_TABLES) == set(policy.NEVER_DELETE_TABLES)
    assert set(objects.APPEND_ONLY_TABLES) == set(policy.APPEND_ONLY_TABLES)
    deleted = {t for n, t, _ in objects.TRIGGERS if n.endswith("_no_delete")}
    updated = {t for n, t, _ in objects.TRIGGERS if n.endswith("_no_update")}
    assert deleted == set(policy.NEVER_DELETE_TABLES)
    assert updated == set(policy.APPEND_ONLY_TABLES) - {"audit_logs"}
    assert {"order_items", "payments", "sales", "stock_movements", "inventory_lots", "orders"} <= deleted
    assert "stock_holds" not in deleted and "checkout_sessions" not in deleted  # conditional guards instead


def test_append_only_tables_are_also_never_deleted():
    assert set(policy.APPEND_ONLY_TABLES) - {"audit_logs"} <= set(policy.NEVER_DELETE_TABLES)


def test_special_triggers_exist(objects):
    by_name = {n: sql for n, _t, sql in objects.TRIGGERS}
    assert "BEFORE UPDATE OR DELETE ON audit_logs" in by_name["trg_audit_logs_guard"]
    assert "BEFORE DELETE ON stock_holds" in by_name["trg_stock_holds_guard_delete"]
    assert "BEFORE DELETE ON checkout_sessions" in by_name["trg_checkout_sessions_guard_delete"]
    assert "BEFORE UPDATE OF status ON orders" in by_name["trg_orders_status_guard"]
    assert "CREATE CONSTRAINT TRIGGER" in by_name["trg_sales_return_items_cap"]
    assert "AFTER INSERT ON sales_return_items" in by_name["trg_sales_return_items_cap"]


def test_order_status_guard_enforces_confirmed_rules(objects):
    sql = dict((n, s) for n, _a, s in objects.FUNCTIONS)["asala_guard_order_status"]
    assert "advance_requirement_met" in sql and "order_payment_summary" in sql
    assert "OLD.status = 'delivered' AND NEW.status = 'returned'" in sql and "fully_returned" in sql


def test_views_match_the_documented_columns(objects):
    views = dict(objects.VIEWS)
    for column in ("has_active_payment", "verified_amount", "advance_requirement_met"):
        assert column in views["order_payment_summary"]
    assert "p.kind = 'payment'" in views["order_payment_summary"]  # refunds are not payments
    for column in ("delivered_qty", "returned_qty", "remaining_qty", "fully_returned"):
        assert column in views["order_return_summary"]
    for column in ("estimated_margin_percent", "realized_margin_percent", "variance_points", "realized_cogs"):
        assert column in views["order_reward_margin_report"]
    assert "JOIN sales s ON s.order_id = c.order_id" in views["order_reward_margin_report"]  # only once the sale exists


def test_sweep_follows_the_confirmed_outcomes(objects):
    sql = dict((n, s) for n, _a, s in objects.FUNCTIONS)["sweep_expired_order"]
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "v_order.advance_required = 0 OR COALESCE(v_active, false)" in sql  # flagged, never cancelled
    assert "cancel_reason_code = 'review_expired'" in sql
    assert "release_order_rewards(p_order_id, NULL, 'expiry_sweep')" in sql
    assert sql.index("UPDATE stock_holds") < sql.index("'flagged'") < sql.index("status = 'cancelled'")
    session_sql = dict((n, s) for n, _a, s in objects.FUNCTIONS)["sweep_expired_checkout_session"]
    assert "FOR UPDATE SKIP LOCKED" in session_sql and "phase = 'checkout'" in session_sql


def test_reward_release_is_atomic_audited_and_preserves_expiry(objects):
    sql = dict((n, s) for n, _a, s in objects.FUNCTIONS)["release_order_rewards"]
    assert "'order_cancelled_before_delivery'" in sql and "reward_release_events" in sql
    assert "NOT EXISTS (SELECT 1 FROM reward_release_events" in sql  # no duplicate release
    assert "expires_at" in sql and "SET expires_at" not in sql and "expires_at =" not in sql
    assert "'reward_released'" in sql and "FOR UPDATE" in sql


def test_purges_read_retention_from_settings_and_never_assume_a_value(objects):
    functions = dict((n, s) for n, _a, s in objects.FUNCTIONS)
    for name, key in (("purge_abandoned_checkouts", "abandoned_checkout_retention_days"),
                      ("purge_expired_audit_logs", "audit_log_retention_days"),
                      ("purge_old_login_attempts", "login_attempts_retention_days")):
        assert f"a.key = '{key}'" in functions[name] and "must be set to a positive number" in functions[name]
    assert "SECURITY DEFINER" in functions["purge_expired_audit_logs"]
    assert "set_config('asala.retention_job', 'on', true)" in functions["purge_expired_audit_logs"]
    purge = functions["purge_abandoned_checkouts"]
    assert "status IN ('open', 'expired', 'abandoned')" in purge and "h.status <> 'active'" in purge
    assert "h.order_id IS NULL AND h.order_item_id IS NULL" in purge


# ---- reference data -------------------------------------------------------------------------------------


def test_seed_values_are_exactly_the_confirmed_ones(script):
    m = module_of(script, "0003_reference_data")
    assert m.SETTINGS == {
        "checkout_hold_minutes": 30, "order_review_hold_minutes": 720, "audit_log_retention_days": 730,
        "login_attempts_retention_days": 90, "erased_contact_scrub_days": 90, "reward_expiry_days": 90,
        "reward_min_margin_percent": 15, "abandoned_checkout_retention_days": 30,
    }
    assert [(z[0], z[2]) for z in m.ZONES] == [("bpatc", 0), ("dhaka_city", 60), ("outside_dhaka", 110)]
    assert m.MILESTONES == ((10, "percent_off_products", 50, 1), (20, "percent_off_products", 75, 3),
                            (25, "free_product_choice", None, 1))
    assert m.LOYALTY_RULE == {"qualifying_units": 15, "count_mode": "units", "percent_off": 10,
                              "max_products": 5, "gift_box": True}
    assert [r[0] for r in m.ROLES] == ["super_admin", "admin", "order_manager", "inventory_manager",
                                       "accountant", "customer_support", "delivery_manager"]


# ---- connection safety ----------------------------------------------------------------------------------


def test_migrations_refuse_a_missing_or_pooled_connection():
    with pytest.raises(MigrationConfigError):
        direct_migration_url(None)
    with pytest.raises(MigrationConfigError):
        direct_migration_url(SecretStr("postgresql://u:p@ep-cool-123-pooler.example.neon.tech/neondb"))
    url = direct_migration_url(SecretStr("postgresql://u:p@ep-cool-123.example.neon.tech/neondb"))
    assert url.drivername == "postgresql+psycopg" and url.query["sslmode"] == "require"


def test_no_credentials_are_stored_in_migration_files():
    credential = re.compile(r"://[^/\s:]+:[^@\s]+@")
    files = [BACKEND / "alembic.ini", *(BACKEND / "migrations").rglob("*.py"), *(BACKEND / "migrations").rglob("*.mako")]
    for path in files:
        text = path.read_text()
        assert not credential.search(text), path
        assert "password=" not in text.lower(), path


# ---- the frozen snapshot -----------------------------------------------------------------------------------


def test_snapshot_does_not_import_the_live_models():
    for path in (BACKEND / "migrations" / "snapshots").glob("v000*/*.py"):
        assert "from app." not in path.read_text() and "import app" not in path.read_text(), path


def test_snapshot_ddl_equals_the_reviewed_models():
    """True until a later migration intentionally changes the models; then update or remove this test."""
    assert set(v0005.metadata.tables) == set(Base.metadata.tables)
    for name, table in Base.metadata.tables.items():
        live = str(CreateTable(table).compile(dialect=PG))
        frozen = str(CreateTable(v0005.metadata.tables[name]).compile(dialect=PG))
        if name in DECLARED_IN_V0005:
            # The table 0005 declares itself must render identically.
            assert live == frozen, name
        else:
            # The ones copied from v0001 (and the one 0004 declares, which v0005
            # copies) may order their constraints differently, so those are
            # compared structurally instead.
            assert _structure(live) == _structure(frozen), name


def _structure(ddl: str) -> str:
    """The DDL with the constraint order normalised away.
    The columns, the types, the NOT NULL flags and the constraint bodies all
    matter; the order the constraints are printed in does not.
    """
    # A trailing comma is where the last constraint happens to land, so it
    # carries no meaning either.
    lines = [line.strip().rstrip(",") for line in ddl.splitlines()]
    return "\n".join(sorted(line for line in lines if line))


def test_snapshot_files_are_unchanged():
    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()

    folder = BACKEND / "migrations" / "snapshots" / "v0001"
    actual = {p.name: digest(p) for p in sorted(folder.glob("*.py"))}
    assert actual == EXPECTED_SNAPSHOT_HASHES

    folder = BACKEND / "migrations" / "snapshots" / "v0004"
    actual = {p.name: digest(p) for p in sorted(folder.glob("*.py"))}
    assert actual == EXPECTED_SNAPSHOT_HASHES_V0004

    folder = BACKEND / "migrations" / "snapshots" / "v0005"
    actual = {p.name: digest(p) for p in sorted(folder.glob("*.py"))}
    assert actual == EXPECTED_SNAPSHOT_HASHES_V0005
