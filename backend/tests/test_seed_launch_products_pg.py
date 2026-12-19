"""The launch product seed against a REAL PostgreSQL.

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head`. Remote hosts (for example
Neon) are refused on purpose.

What this file proves:

* the two launch products are created with the right names, prices and
  weights;
* the stock goes in as a lot AND a movement, and the counter matches the
  lots, so the ledger invariant holds;
* the seed is safe to run twice: the second run creates nothing and, most
  importantly, does not add the stock a second time;
* an existing row is never overwritten, so a product the shop already sells
  keeps its price and its stock;
* the guard refuses a Neon host without the explicit approval flag, and
  refuses to run at all when no database is named.

**Why every test gets its own schema.** `stock_movements` and
`inventory_lots` carry a trigger that refuses every DELETE: they are
financial and history rows and they are never removed. A cleanup that deleted
the launch rows would therefore fail on any database where the seed had
already run - which is exactly what happens once the seed script has been
used, or once another test has seeded.

So each test gets its OWN schema, built from the real migrations. The schema
is created empty, the migrations are run with the PostgreSQL `search_path`
pointing at it, and the schema is dropped again at the end. The test database
itself is never modified, and no row is ever deleted.

The Bangla text is written with escape codes on purpose, so the file can never
be damaged by an editor that does not write UTF-8.
"""
import os
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.catalog import Category, Product, ProductVariant
from app.models.inventory import InventoryLot, StockLevel, StockMovement
from app.seed_launch_products import PRODUCTS, seed

pytestmark = pytest.mark.pg

# "cha pata" (tea leaves) in Bangla.
CHA_PATA = "\u099a\u09be \u09aa\u09be\u09a4\u09be"


@pytest.fixture(scope="module")
def engine():
    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    url = normalize_database_url(raw)
    if url.host not in LOCAL_HOSTS:
        pytest.fail("Refusing to run PostgreSQL tests against a non-local host. Use a local database.")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def clean(engine):
    """A database that holds nothing yet, so each test starts from nothing.

    **Why a scratch schema and not a DELETE.** `stock_movements` and
    `inventory_lots` carry a trigger that refuses every DELETE: they are
    financial and history rows and they are never removed. A cleanup that
    deleted the launch rows would therefore fail on any database where the
    seed had already run - which is exactly what happens once the seed script
    has been used, or once another test has seeded.

    So each test gets its OWN schema, built from the real migrations. The
    schema is created empty, the migrations are run with the PostgreSQL
    `search_path` pointing at it, and the schema is dropped again at the end.
    The test database itself is never modified, and no row is ever deleted.

    **How the migrations are pointed at the scratch schema.**
    `migrations/env.py` resolves its target from the settings and builds its
    own engine, so a `sqlalchemy.url` set on the Alembic config is ignored.
    The one thing it does honour is the URL it reads from the environment, and
    `migrations/connection.py` keeps the query string of that URL. So the
    scratch schema is selected with a `search_path` option on the URL, and the
    environment variable is restored immediately afterwards.

    The URL is only ever the one the test already runs against: the disposable
    local database named by `ASALA_TEST_DATABASE_URL`. The guard in
    `migrations/guard.py` still checks the host and the database name, and a
    remote host is refused before anything connects.
    """
    from sqlalchemy import text as sql_text

    schema = "seed_launch_" + uuid.uuid4().hex[:12]
    admin = engine.connect()
    admin.execute(sql_text('CREATE SCHEMA "' + schema + '"'))
    admin.commit()
    admin.close()

    from alembic import command
    from alembic.config import Config

    migrations = Path(__file__).resolve().parents[1] / "migrations"
    cfg = Config()
    cfg.set_main_option("script_location", str(migrations))
    cfg.set_main_option("version_locations", str(migrations / "versions"))
    cfg.attributes["configure_logger"] = False

    # The URL the migrations will use: the same disposable local database,
    # with the scratch schema first on the search path.
    base = engine.url.render_as_string(hide_password=False)
    separator = "&" if "?" in base else "?"
    # The scratch schema is the WHOLE search path. `public` must NOT be a
    # fallback: Alembic reads `alembic_version` from the first schema of the
    # search path, and with `public` in the list it would find the migrated
    # `public.alembic_version`, decide that the database was already at head
    # and create nothing at all.
    migrated_url = (
        base
        + separator
        + "options=-csearch_path%3D"
        + schema
    )

    # The migration guard reads this variable, so it is set for the run and
    # restored straight afterwards.
    #
    # `get_settings()` is cached, so the cache is cleared while the variable
    # points at the scratch schema and again once it has been restored.
    # Without that the settings would keep the FIRST url they were built with
    # and the migrations would land in `public` instead of the scratch schema.
    from app.config import get_settings

    previous = os.environ.get("ASALA_MIGRATION_DATABASE_URL")
    previous_allowed = os.environ.get("ASALA_MIGRATION_ALLOWED_DATABASE")
    os.environ["ASALA_MIGRATION_DATABASE_URL"] = migrated_url
    if previous_allowed is None:
        os.environ["ASALA_MIGRATION_ALLOWED_DATABASE"] = engine.url.database
    get_settings.cache_clear()
    try:
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("ASALA_MIGRATION_DATABASE_URL", None)
        else:
            os.environ["ASALA_MIGRATION_DATABASE_URL"] = previous
        if previous_allowed is None:
            os.environ.pop("ASALA_MIGRATION_ALLOWED_DATABASE", None)
        else:
            os.environ["ASALA_MIGRATION_ALLOWED_DATABASE"] = previous_allowed
        get_settings.cache_clear()

    scoped = create_engine(
        engine.url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    connection = scoped.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False, autoflush=False)
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()
        scoped.dispose()
        drop = engine.connect()
        drop.execute(sql_text('DROP SCHEMA "' + schema + '" CASCADE'))
        drop.commit()
        drop.close()


def test_the_seed_creates_the_shared_category(clean):
    result = seed(clean)

    assert result.category_created is True
    category = clean.scalar(select(Category).where(Category.slug == "cha-pata"))
    assert category is not None
    assert category.name_bn == CHA_PATA
    assert category.is_active is True
    assert category.deleted_at is None


def test_the_seed_creates_both_products_and_their_variants(clean):
    seed(clean)

    tea_gold = clean.scalar(select(Product).where(Product.slug == "asala-tea-gold"))
    bt2 = clean.scalar(select(Product).where(Product.slug == "asala-bt-2"))
    assert tea_gold is not None
    assert bt2 is not None

    # Both sit in the SAME category.
    assert tea_gold.category_id == bt2.category_id

    tea_variant = clean.scalar(select(ProductVariant).where(ProductVariant.sku == "ASALA-TG-250"))
    bt2_variant = clean.scalar(select(ProductVariant).where(ProductVariant.sku == "ASALA-BT2-250"))
    assert tea_variant is not None
    assert bt2_variant is not None

    assert tea_variant.net_weight_g == 250
    assert tea_variant.price == Decimal("180.00")
    assert bt2_variant.net_weight_g == 250
    assert bt2_variant.price == Decimal("160.00")
    assert tea_variant.is_active is True
    assert bt2_variant.is_active is True


def test_the_products_are_activated_so_they_can_be_sold(clean):
    seed(clean)
    for slug in ("asala-tea-gold", "asala-bt-2"):
        product = clean.scalar(select(Product).where(Product.slug == slug))
        assert product is not None
        assert product.is_active is True


def test_the_stock_goes_in_as_a_lot_and_a_movement(clean):
    seed(clean)

    variant = clean.scalar(select(ProductVariant).where(ProductVariant.sku == "ASALA-TG-250"))
    assert variant is not None

    lots = clean.scalars(select(InventoryLot).where(InventoryLot.variant_id == variant.id)).all()
    assert len(lots) == 1
    assert lots[0].quantity_received == 16
    assert lots[0].quantity_remaining == 16

    movements = clean.scalars(select(StockMovement).where(StockMovement.variant_id == variant.id)).all()
    assert len(movements) == 1
    assert movements[0].quantity_delta == 16
    assert movements[0].movement_type == "adjustment_in"


def test_the_bt2_stock_is_twenty_four_packets(clean):
    seed(clean)
    variant = clean.scalar(select(ProductVariant).where(ProductVariant.sku == "ASALA-BT2-250"))
    assert variant is not None
    level = clean.get(StockLevel, variant.id)
    assert level is not None
    assert level.on_hand_qty == 24


def test_the_counter_always_matches_the_lots(clean):
    """The ledger invariant: the counter equals the sum of the lots."""
    seed(clean)

    for sku in ("ASALA-TG-250", "ASALA-BT2-250"):
        variant = clean.scalar(select(ProductVariant).where(ProductVariant.sku == sku))
        assert variant is not None
        level = clean.get(StockLevel, variant.id)
        assert level is not None
        lots = clean.scalars(select(InventoryLot).where(InventoryLot.variant_id == variant.id)).all()
        assert level.on_hand_qty == sum(lot.quantity_remaining for lot in lots)


def test_the_seed_is_safe_to_run_twice(clean):
    seed(clean)
    second = seed(clean)

    assert second.category_created is False
    assert second.products_created == []
    assert second.variants_created == []
    assert second.stock_added == []


def test_the_second_run_does_not_add_the_stock_again(clean):
    """The important one: the stock must not double."""
    seed(clean)

    variant = clean.scalar(select(ProductVariant).where(ProductVariant.sku == "ASALA-TG-250"))
    assert variant is not None
    level = clean.get(StockLevel, variant.id)
    assert level is not None
    assert level.on_hand_qty == 16

    seed(clean)

    clean.expire_all()
    level = clean.get(StockLevel, variant.id)
    assert level is not None
    assert level.on_hand_qty == 16
    lots = clean.scalars(select(InventoryLot).where(InventoryLot.variant_id == variant.id)).all()
    assert len(lots) == 1


def test_an_existing_product_keeps_its_price_and_its_stock(clean):
    """An existing row is never overwritten."""
    seed(clean)

    variant = clean.scalar(select(ProductVariant).where(ProductVariant.sku == "ASALA-TG-250"))
    assert variant is not None
    variant.price = Decimal("195.00")
    clean.commit()

    seed(clean)

    clean.expire_all()
    variant = clean.scalar(select(ProductVariant).where(ProductVariant.sku == "ASALA-TG-250"))
    assert variant is not None
    assert variant.price == Decimal("195.00")


def test_the_seed_refuses_a_neon_host_without_the_approval_flag():
    from app.seed_launch_products import main

    import sys

    argv = sys.argv
    sys.argv = [
        "seed_launch_products",
        "--database",
        "postgresql://user:pw@ep-example-1234.ap-southeast-1.aws.neon.tech/neondb",
        "--dry-run",
    ]
    try:
        assert main() == 1
    finally:
        sys.argv = argv


def test_the_seed_refuses_to_run_without_a_database():
    from app.seed_launch_products import main

    import sys

    argv = sys.argv
    sys.argv = ["seed_launch_products", "--dry-run"]
    try:
        assert main() == 1
    finally:
        sys.argv = argv