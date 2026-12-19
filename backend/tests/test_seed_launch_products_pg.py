"""The launch product seed against a REAL PostgreSQL.

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head`. Remote hosts (for example
Neon) are refused on purpose.

What this file proves:

* the two launch products are created with the right names, prices and
  weights;
* **the costs are right**: each packet carries its share of the packaging, the
  sticker, the transport and the tea, and the lot total agrees with the unit
  cost and the packet count;
* the stock goes in as a lot AND a movement, and the counter matches the
  lots, so the ledger invariant holds;
* the seed is safe to run twice: the second run creates nothing and, most
  importantly, does not add the stock a second time;
* an existing row is never overwritten, so a product the shop already sells
  keeps its price and its stock;
* an existing product that the operator deactivated stays deactivated;
* a SKU that already belongs to a DIFFERENT product aborts the seed safely,
  and a failure rolls the whole thing back;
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
from app.seed_launch_products import (
    PRODUCTS,
    SeedConflict,
    allocated_unit_cost,
    lot_total_cost,
    seed,
)

pytestmark = pytest.mark.pg

# "cha pata" (tea leaves) in Bangla.
CHA_PATA = "\u099a\u09be \u09aa\u09be\u09a4\u09be"

# The expected costs, written out by hand from the purchase.
#
# Tea Gold: 135 (tea) + 750/105 (packaging) + 450/100 (sticker) + 250/40
# (transport) = 152.8928571428... -> 152.8929 at the column's 4 places.
#
# BT-2: 100 (tea) + the same three shared costs = 117.8928571428... ->
# 117.8929.
#
# The lot totals are the STORED unit cost times the packet count, rounded to
# the 2 places that `total_cost` keeps:
#   Tea Gold  152.8929 x 16 = 2446.2864 -> 2446.29
#   BT-2      117.8929 x 24 = 2829.4296 -> 2829.43
TEA_GOLD_UNIT_COST = Decimal("152.8929")
TEA_GOLD_LOT_TOTAL = Decimal("2446.29")
TEA_GOLD_PACKETS = 16
BT2_UNIT_COST = Decimal("117.8929")
BT2_LOT_TOTAL = Decimal("2829.43")
BT2_PACKETS = 24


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
    #
    # **The real URL, with the real password.** `render_as_string` MASKS the
    # password by default (`hide_password=True`), and the masking convention
    # in this codebase is the literal text `[REDACTED]`. That is a DISPLAY
    # convention: the masked string is for showing a target to a human, not
    # for connecting. Building a connection URL from the masked form hands
    # the server the literal password `[REDACTED]`, and every migration then
    # fails with "password authentication failed".
    #
    # `hide_password=False` keeps the real password in the string. The URL is
    # never printed and never leaves this function: it goes into the
    # environment for the Alembic run and is restored straight afterwards.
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


def _variant(session, sku):
    return session.scalar(select(ProductVariant).where(ProductVariant.sku == sku))


def _lot(session, sku):
    variant = _variant(session, sku)
    assert variant is not None
    lots = session.scalars(select(InventoryLot).where(InventoryLot.variant_id == variant.id)).all()
    return lots


def _count(session, table):
    return session.scalar(text(f"SELECT count(*) FROM {table}"))


# ---- the catalogue ------------------------------------------------------------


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

    tea_variant = _variant(clean, "ASALA-TG-250")
    bt2_variant = _variant(clean, "ASALA-BT2-250")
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


# ---- the costs ---------------------------------------------------------------


def test_the_tea_gold_unit_cost_is_the_fully_allocated_cost():
    """135 tea + 750/105 packaging + 450/100 sticker + 250/40 transport."""
    unit = allocated_unit_cost(Decimal("135"))
    assert unit == TEA_GOLD_UNIT_COST
    # 152.8928571428... rounds UP at the fourth place.
    assert unit == Decimal("152.8929")


def test_the_bt2_unit_cost_is_the_fully_allocated_cost():
    """100 tea + the same three shared costs."""
    unit = allocated_unit_cost(Decimal("100"))
    assert unit == BT2_UNIT_COST
    assert unit == Decimal("117.8929")


def test_the_shared_costs_are_the_same_for_both_products():
    """The difference between the two products is ONLY the tea."""
    tea_gold = allocated_unit_cost(Decimal("135"))
    bt2 = allocated_unit_cost(Decimal("100"))
    assert tea_gold - bt2 == Decimal("35.0000")


def test_the_unit_costs_are_decimals_not_floats():
    """A float cannot hold 750/105 exactly, so the cost must not be a float."""
    unit = allocated_unit_cost(Decimal("135"))
    assert isinstance(unit, Decimal)
    assert not isinstance(unit, float)


def test_the_tea_gold_lot_carries_the_allocated_cost(clean):
    seed(clean)

    lots = _lot(clean, "ASALA-TG-250")
    assert len(lots) == 1
    lot = lots[0]

    assert lot.unit_cost == TEA_GOLD_UNIT_COST
    assert lot.total_cost == TEA_GOLD_LOT_TOTAL
    assert lot.cost_remaining == TEA_GOLD_LOT_TOTAL
    assert lot.quantity_received == TEA_GOLD_PACKETS
    assert lot.quantity_remaining == TEA_GOLD_PACKETS


def test_the_bt2_lot_carries_the_allocated_cost(clean):
    seed(clean)

    lots = _lot(clean, "ASALA-BT2-250")
    assert len(lots) == 1
    lot = lots[0]

    assert lot.unit_cost == BT2_UNIT_COST
    assert lot.total_cost == BT2_LOT_TOTAL
    assert lot.cost_remaining == BT2_LOT_TOTAL
    assert lot.quantity_received == BT2_PACKETS
    assert lot.quantity_remaining == BT2_PACKETS


def test_the_lot_total_is_the_unit_cost_times_the_packet_count(clean):
    """The lot total and the unit cost must describe the same packets."""
    seed(clean)

    for sku, unit, packets in (
        ("ASALA-TG-250", TEA_GOLD_UNIT_COST, TEA_GOLD_PACKETS),
        ("ASALA-BT2-250", BT2_UNIT_COST, BT2_PACKETS),
    ):
        lots = _lot(clean, sku)
        assert len(lots) == 1
        lot = lots[0]
        # The total is the stored unit cost times the count, at 2 places.
        assert lot.total_cost == lot_total_cost(lot.unit_cost, packets)
        assert lot.total_cost == (lot.unit_cost * packets).quantize(Decimal("0.01"))
        # And the remaining cost equals the total, because nothing was sold.
        assert lot.cost_remaining == lot.total_cost


def test_the_lot_cost_satisfies_the_database_check_constraint(clean):
    """The constraint the schema actually enforces.

    inventory_lots carries:
        ABS(total_cost - unit_cost * quantity_received)
            <= quantity_received * 0.00005 + 0.005
    """
    seed(clean)

    for sku in ("ASALA-TG-250", "ASALA-BT2-250"):
        lots = _lot(clean, sku)
        assert len(lots) == 1
        lot = lots[0]
        tolerance = lot.quantity_received * Decimal("0.00005") + Decimal("0.005")
        drift = abs(lot.total_cost - lot.unit_cost * lot.quantity_received)
        assert drift <= tolerance, f"{sku}: drift {drift} > tolerance {tolerance}"


def test_the_movement_carries_the_unit_cost_too(clean):
    """The movement is the ledger record of the same stock."""
    seed(clean)

    variant = _variant(clean, "ASALA-TG-250")
    assert variant is not None
    movements = clean.scalars(select(StockMovement).where(StockMovement.variant_id == variant.id)).all()
    assert len(movements) == 1
    assert movements[0].unit_cost == TEA_GOLD_UNIT_COST
    assert movements[0].quantity_delta == TEA_GOLD_PACKETS


# ---- the stock ---------------------------------------------------------------


def test_the_stock_goes_in_as_a_lot_and_a_movement(clean):
    seed(clean)

    variant = _variant(clean, "ASALA-TG-250")
    assert variant is not None

    lots = _lot(clean, "ASALA-TG-250")
    assert len(lots) == 1
    assert lots[0].quantity_received == 16
    assert lots[0].quantity_remaining == 16

    movements = clean.scalars(select(StockMovement).where(StockMovement.variant_id == variant.id)).all()
    assert len(movements) == 1
    assert movements[0].quantity_delta == 16
    assert movements[0].movement_type == "adjustment_in"


def test_the_bt2_stock_is_twenty_four_packets(clean):
    seed(clean)
    variant = _variant(clean, "ASALA-BT2-250")
    assert variant is not None
    level = clean.get(StockLevel, variant.id)
    assert level is not None
    assert level.on_hand_qty == 24


def test_the_counter_always_matches_the_lots(clean):
    """The ledger invariant: the counter equals the sum of the lots."""
    seed(clean)

    for sku in ("ASALA-TG-250", "ASALA-BT2-250"):
        variant = _variant(clean, sku)
        assert variant is not None
        level = clean.get(StockLevel, variant.id)
        assert level is not None
        lots = clean.scalars(select(InventoryLot).where(InventoryLot.variant_id == variant.id)).all()
        assert level.on_hand_qty == sum(lot.quantity_remaining for lot in lots)


# ---- idempotency -------------------------------------------------------------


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

    variant = _variant(clean, "ASALA-TG-250")
    assert variant is not None
    level = clean.get(StockLevel, variant.id)
    assert level is not None
    assert level.on_hand_qty == 16

    seed(clean)

    clean.expire_all()
    level = clean.get(StockLevel, variant.id)
    assert level is not None
    assert level.on_hand_qty == 16
    assert len(_lot(clean, "ASALA-TG-250")) == 1


def test_a_second_run_creates_no_duplicate_rows_at_all(clean):
    """Nothing is duplicated: not the category, products, variants, lots or
    movements."""
    seed(clean)

    def counts():
        return (
            _count(clean, "categories"),
            _count(clean, "products"),
            _count(clean, "product_variants"),
            _count(clean, "inventory_lots"),
            _count(clean, "stock_movements"),
            _count(clean, "stock_levels"),
        )

    first = counts()
    seed(clean)
    second = counts()

    assert first == second
    assert first == (1, 2, 2, 2, 2, 2)


def test_a_second_run_does_not_change_the_lot_costs(clean):
    """The cost of the opening lot is not recomputed on the second run."""
    seed(clean)
    first_costs = [lot.total_cost for lot in _lot(clean, "ASALA-TG-250")]

    seed(clean)

    second_costs = [lot.total_cost for lot in _lot(clean, "ASALA-TG-250")]
    assert second_costs == first_costs
    assert second_costs == [TEA_GOLD_LOT_TOTAL]


# ---- existing production data is never overwritten ----------------------------


def test_an_existing_product_keeps_its_price_and_its_stock(clean):
    """An existing row is never overwritten."""
    seed(clean)

    variant = _variant(clean, "ASALA-TG-250")
    assert variant is not None
    variant.price = Decimal("195.00")
    clean.commit()

    seed(clean)

    clean.expire_all()
    variant = _variant(clean, "ASALA-TG-250")
    assert variant is not None
    assert variant.price == Decimal("195.00")


def test_an_existing_category_is_not_overwritten(clean):
    """The category keeps its own names."""
    seed(clean)

    category = clean.scalar(select(Category).where(Category.slug == "cha-pata"))
    assert category is not None
    category.name_bn = "Something else"
    category.name_en = "Something else"
    clean.commit()

    seed(clean)

    clean.expire_all()
    category = clean.scalar(select(Category).where(Category.slug == "cha-pata"))
    assert category is not None
    assert category.name_bn == "Something else"
    assert category.name_en == "Something else"


def test_an_existing_variant_keeps_its_own_label_and_weight(clean):
    seed(clean)

    variant = _variant(clean, "ASALA-TG-250")
    assert variant is not None
    variant.label = "My own label"
    variant.net_weight_g = 500
    clean.commit()

    seed(clean)

    clean.expire_all()
    variant = _variant(clean, "ASALA-TG-250")
    assert variant is not None
    assert variant.label == "My own label"
    assert variant.net_weight_g == 500


def test_an_existing_inactive_product_is_not_activated(clean):
    """A product the operator withdrew stays withdrawn.

    The seed creates and activates its own products, but it never publishes a
    product somebody else deactivated: the shop may have pulled it on purpose.
    """
    seed(clean)

    product = clean.scalar(select(Product).where(Product.slug == "asala-tea-gold"))
    assert product is not None
    product.is_active = False
    clean.commit()

    seed(clean)

    clean.expire_all()
    product = clean.scalar(select(Product).where(Product.slug == "asala-tea-gold"))
    assert product is not None
    assert product.is_active is False


def test_an_existing_variants_stock_is_not_increased(clean):
    """The seed never tops up a variant that already has stock."""
    seed(clean)

    variant = _variant(clean, "ASALA-TG-250")
    assert variant is not None

    # The shop sold some of the opening stock.
    lot = _lot(clean, "ASALA-TG-250")[0]
    lot.quantity_remaining = 4
    lot.cost_remaining = lot_total_cost(lot.unit_cost, 4)
    level = clean.get(StockLevel, variant.id)
    assert level is not None
    level.on_hand_qty = 4
    clean.commit()

    seed(clean)

    clean.expire_all()
    level = clean.get(StockLevel, variant.id)
    assert level is not None
    assert level.on_hand_qty == 4
    lots = _lot(clean, "ASALA-TG-250")
    assert len(lots) == 1
    assert lots[0].quantity_remaining == 4


def test_a_pre_existing_variant_gets_no_launch_stock_at_all(clean):
    """A variant that already existed gets no launch lot and no movement.

    Only the Tea Gold variant exists beforehand. BT-2 is genuinely new, so it
    DOES get its opening stock - that is the whole point of the seed. What is
    checked here is that the variant which already existed is left alone.
    """
    category = Category(slug="cha-pata", name_bn=CHA_PATA, name_en="Tea Leaves", sort_order=0, is_active=True)
    clean.add(category)
    clean.flush()

    product = Product(
        slug="asala-tea-gold",
        name_bn="Existing",
        name_en="Existing",
        category_id=category.id,
        is_active=True,
    )
    clean.add(product)
    clean.flush()

    variant = ProductVariant(
        product_id=product.id,
        sku="ASALA-TG-250",
        label="Existing",
        net_weight_g=250,
        price=Decimal("180.00"),
        is_active=True,
        sort_order=0,
    )
    clean.add(variant)
    clean.commit()

    result = seed(clean)

    # The pre-existing variant was not created and got no stock.
    assert "ASALA-TG-250" not in result.variants_created
    assert ("ASALA-TG-250", 16) not in result.stock_added
    assert "asala-tea-gold" not in result.products_created

    assert len(_lot(clean, "ASALA-TG-250")) == 0
    existing = _variant(clean, "ASALA-TG-250")
    assert existing is not None
    movements = clean.scalars(
        select(StockMovement).where(StockMovement.variant_id == existing.id)
    ).all()
    assert len(movements) == 0
    level = clean.get(StockLevel, existing.id)
    assert level is None

    # The genuinely new product DID get its opening stock.
    assert ("ASALA-BT2-250", 24) in result.stock_added
    assert len(_lot(clean, "ASALA-BT2-250")) == 1


# ---- conflicts abort safely ---------------------------------------------------


def test_a_sku_on_another_product_aborts_the_seed(clean):
    """A SKU that belongs to a different product stops the seed.

    The SKU is unique across the whole catalogue. If it is already on another
    product, the launch configuration and the existing data disagree, and the
    script cannot know which side is right - so it stops.
    """
    category = Category(slug="cha-pata", name_bn=CHA_PATA, name_en="Tea Leaves", sort_order=0, is_active=True)
    clean.add(category)
    clean.flush()

    other = Product(
        slug="some-other-product",
        name_bn="Other",
        name_en="Other",
        category_id=category.id,
        is_active=True,
    )
    clean.add(other)
    clean.flush()

    stolen = ProductVariant(
        product_id=other.id,
        sku="ASALA-TG-250",
        label="Stolen",
        net_weight_g=250,
        price=Decimal("180.00"),
        is_active=True,
        sort_order=0,
    )
    clean.add(stolen)
    clean.commit()

    with pytest.raises(SeedConflict) as raised:
        seed(clean)

    assert "ASALA-TG-250" in str(raised.value)


def test_a_conflict_leaves_the_database_exactly_as_it_was(clean):
    """Nothing was written when the seed aborted."""
    category = Category(slug="cha-pata", name_bn=CHA_PATA, name_en="Tea Leaves", sort_order=0, is_active=True)
    clean.add(category)
    clean.flush()

    other = Product(
        slug="some-other-product",
        name_bn="Other",
        name_en="Other",
        category_id=category.id,
        is_active=True,
    )
    clean.add(other)
    clean.flush()

    stolen = ProductVariant(
        product_id=other.id,
        sku="ASALA-TG-250",
        label="Stolen",
        net_weight_g=250,
        price=Decimal("180.00"),
        is_active=True,
        sort_order=0,
    )
    clean.add(stolen)
    clean.commit()

    before = (
        _count(clean, "products"),
        _count(clean, "product_variants"),
        _count(clean, "inventory_lots"),
        _count(clean, "stock_movements"),
    )

    with pytest.raises(SeedConflict):
        seed(clean)

    clean.rollback()

    after = (
        _count(clean, "products"),
        _count(clean, "product_variants"),
        _count(clean, "inventory_lots"),
        _count(clean, "stock_movements"),
    )
    assert before == after
    assert before == (1, 1, 0, 0)


# ---- transaction safety -------------------------------------------------------


def test_a_failure_rolls_everything_back(clean):
    """A failure part-way through leaves nothing behind.

    The failure is injected after the category and the first product have
    been written, so a rollback that did not work would leave those rows
    behind. This is the case the whole one-transaction design exists for.
    """
    import app.seed_launch_products as module

    original = module._add_stock
    calls = {"n": 0}

    def exploding_add_stock(session, variant, packets, unit_cost):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("injected failure")
        return original(session, variant, packets, unit_cost)

    module._add_stock = exploding_add_stock
    try:
        with pytest.raises(RuntimeError):
            seed(clean)
    finally:
        module._add_stock = original

    clean.rollback()

    assert _count(clean, "categories") == 0
    assert _count(clean, "products") == 0
    assert _count(clean, "product_variants") == 0
    assert _count(clean, "inventory_lots") == 0
    assert _count(clean, "stock_movements") == 0
    assert _count(clean, "stock_levels") == 0


def test_a_conflict_after_a_partial_write_rolls_everything_back(clean):
    """The conflict is detected on the SECOND product, after the first one was
    written. The rollback must remove the first product too."""
    category = Category(slug="cha-pata", name_bn=CHA_PATA, name_en="Tea Leaves", sort_order=0, is_active=True)
    clean.add(category)
    clean.flush()

    other = Product(
        slug="some-other-product",
        name_bn="Other",
        name_en="Other",
        category_id=category.id,
        is_active=True,
    )
    clean.add(other)
    clean.flush()

    # The SECOND launch SKU is the one that conflicts.
    stolen = ProductVariant(
        product_id=other.id,
        sku="ASALA-BT2-250",
        label="Stolen",
        net_weight_g=250,
        price=Decimal("160.00"),
        is_active=True,
        sort_order=0,
    )
    clean.add(stolen)
    clean.commit()

    with pytest.raises(SeedConflict):
        seed(clean)

    clean.rollback()

    # The Tea Gold product and its stock, which the seed had already written,
    # are gone.
    assert _count(clean, "products") == 1
    assert _count(clean, "inventory_lots") == 0
    assert _count(clean, "stock_movements") == 0
    assert _count(clean, "stock_levels") == 0


def test_the_seed_writes_nothing_when_it_is_rolled_back(clean):
    """A rolled-back seed leaves the database empty, so the seed can be run
    again cleanly."""
    seed(clean)
    clean.rollback()

    assert _count(clean, "categories") == 0
    assert _count(clean, "products") == 0
    assert _count(clean, "inventory_lots") == 0


# ---- the guard ----------------------------------------------------------------


def test_the_seed_refuses_a_neon_host_without_the_approval_flag():
    from app.seed_launch_products import main

    import sys

    argv = sys.argv
    sys.argv = [
        "seed_launch_products",
        "--database",
        "postgresql://[REDACTED]@ep-example-1234.ap-southeast-1.aws.neon.tech/neondb",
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
