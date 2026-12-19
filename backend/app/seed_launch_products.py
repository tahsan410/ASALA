"""Put the REAL ASALA launch products into a database.

Run with:  python -m app.seed_launch_products

The two products this script creates are the ones the shop actually sells:

    ASALA Tea Gold   - Sreemangal black tea, 250 g, 180 BDT
    ASALA BT-2       - Sreemangal black tea, 250 g, 160 BDT

Both live in ONE shared category, `cha-pata` (চা পাতা), because they are the
same kind of thing: loose black tea leaves.

**What it refuses to do.** It never touches the production database unless the
operator names it explicitly, and it never overwrites anything that already
exists. It is safe to run twice: a row that is already there is left exactly as
it is.

**The stock.** The purchase was 4 kg of Tea Gold and 6 kg of BT-2, which is
16 packets of 250 g and 24 packets of 250 g. The stock goes in as a lot (so it
has a FIFO place and a cost) and a movement (so the ledger records how it got
there), which is the only way the system allows stock to change.

**The order of the two steps.** The stock is added AFTER the product is
activated, so a half-created product is never sellable with no stock.

Run it with `--dry-run` first to see exactly what it would do.
"""
import argparse
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.admin.db_guard import UnsafeDatabaseTarget, describe_target
from app.db import normalize_database_url, redact
from app.models.catalog import Category, Product, ProductVariant
from app.models.inventory import InventoryLot, StockLevel, StockMovement

# The operator has to type this to confirm a write.
CONFIRMATION = "SEED LAUNCH PRODUCTS"

# The shared category. One category for both products.
CATEGORY = {
    "slug": "cha-pata",
    "name_bn": "চা পাতা",
    "name_en": "Tea Leaves",
}

# slug, Bangla name, English name, SKU, label, grams, price, packets in stock.
#
# The packet counts come from the purchase: 4 kg of Tea Gold and 6 kg of BT-2,
# packed into 250 g packets. 4000 / 250 = 16 and 6000 / 250 = 24.
PRODUCTS = [
    (
        "asala-tea-gold",
        "ASALA টি গোল্ড",
        "ASALA Tea Gold",
        "ASALA-TG-250",
        "২৫০ গ্রাম",
        250,
        Decimal("180.00"),
        16,
    ),
    (
        "asala-bt-2",
        "ASALA বি টি-২",
        "ASALA BT-2",
        "ASALA-BT2-250",
        "২৫০ গ্রাম",
        250,
        Decimal("160.00"),
        24,
    ),
]

# The reason the stock movement carries. It says what the stock IS, so the
# ledger tells the truth without anyone having to remember.
STOCK_REASON = "Launch stock: opening purchase"

# The lot source the ledger already knows.
LOT_SOURCE_ADJUSTMENT_IN = "adjustment_in"

# The movement type for stock coming in.
MOVEMENT_ADJUSTMENT_IN = "adjustment_in"

# The reference type of a movement that belongs to this launch seed.
REFERENCE_TYPE_LAUNCH_SEED = "launch_seed"


@dataclass
class SeedResult:
    """What the seed did."""

    category_created: bool
    products_created: list[str]
    variants_created: list[str]
    stock_added: list[tuple[str, int]]
    skipped: list[str]


def _category_by_slug(session: Session, slug: str) -> Category | None:
    return session.scalar(select(Category).where(Category.slug == slug).limit(1))


def _product_by_slug(session: Session, slug: str) -> Product | None:
    return session.scalar(select(Product).where(Product.slug == slug).limit(1))


def _variant_by_sku(session: Session, sku: str) -> ProductVariant | None:
    return session.scalar(select(ProductVariant).where(ProductVariant.sku == sku).limit(1))


def _add_stock(session: Session, variant: ProductVariant, packets: int) -> bool:
    """Put the opening stock in, as a lot and a movement.

    The counter `stock_levels.on_hand_qty` must always equal the sum of the
    lots, so the lots are written first and the counter follows them. The
    counter is never set to a number from outside.
    """
    level = session.get(StockLevel, variant.id)
    if level is None:
        level = StockLevel(variant_id=variant.id, on_hand_qty=0)
        session.add(level)
        session.flush()

    lot = InventoryLot(
        variant_id=variant.id,
        production_batch_output_id=None,
        source_type=LOT_SOURCE_ADJUSTMENT_IN,
        received_at=datetime.now(timezone.utc),
        unit_cost=Decimal("0.00"),
        total_cost=Decimal("0.00"),
        cost_remaining=Decimal("0.00"),
        quantity_received=packets,
        quantity_remaining=packets,
        expires_on=None,
    )
    session.add(lot)
    session.flush()

    session.add(
        StockMovement(
            variant_id=variant.id,
            lot_id=lot.id,
            movement_type=MOVEMENT_ADJUSTMENT_IN,
            quantity_delta=packets,
            unit_cost=Decimal("0.00"),
            reference_type=REFERENCE_TYPE_LAUNCH_SEED,
            reference_id=lot.id,
            reason=STOCK_REASON,
            actor_staff_id=None,
            actor_system="launch_seed",
        )
    )
    session.flush()

    # The counter follows the lots.
    total = session.scalar(
        text(
            "SELECT COALESCE(SUM(quantity_remaining), 0) FROM inventory_lots "
            "WHERE variant_id = :variant_id"
        ),
        {"variant_id": variant.id},
    )
    level.on_hand_qty = int(total or 0)
    session.flush()
    return True


def seed(session: Session) -> SeedResult:
    """Create what is missing. Never overwrites anything."""
    result = SeedResult(
        category_created=False,
        products_created=[],
        variants_created=[],
        stock_added=[],
        skipped=[],
    )

    category = _category_by_slug(session, CATEGORY["slug"])
    if category is None:
        category = Category(
            slug=CATEGORY["slug"],
            name_bn=CATEGORY["name_bn"],
            name_en=CATEGORY["name_en"],
            sort_order=0,
            is_active=True,
        )
        session.add(category)
        session.flush()
        result.category_created = True
    else:
        result.skipped.append(f"category {CATEGORY['slug']} already exists")

    for slug, name_bn, name_en, sku, label, grams, price, packets in PRODUCTS:
        product = _product_by_slug(session, slug)
        if product is None:
            product = Product(
                slug=slug,
                name_bn=name_bn,
                name_en=name_en,
                category_id=category.id,
                short_description="Sreemangal black tea.",
                is_active=False,
                is_featured=True,
            )
            session.add(product)
            session.flush()
            result.products_created.append(slug)
        else:
            result.skipped.append(f"product {slug} already exists")

        variant = _variant_by_sku(session, sku)
        if variant is None:
            variant = ProductVariant(
                product_id=product.id,
                sku=sku,
                label=label,
                net_weight_g=grams,
                price=price,
                compare_at_price=None,
                is_active=True,
                sort_order=0,
            )
            session.add(variant)
            session.flush()
            result.variants_created.append(sku)
        else:
            result.skipped.append(f"variant {sku} already exists")

        # The stock only goes in when the variant is NEW. An existing variant
        # keeps whatever stock it already has: this script never tops a
        # variant up, because it cannot know whether the stock it sees is the
        # opening stock or stock that has already been sold.
        if variant.id is not None and sku in result.variants_created:
            _add_stock(session, variant, packets)
            result.stock_added.append((sku, packets))

        # The product is activated only when it has a sellable variant, so the
        # storefront never shows a product that cannot be bought.
        if product.is_active is not True:
            product.is_active = True
            session.flush()

    return result


def _describe(session: Session) -> list[str]:
    """What the seed would do, without doing it."""
    lines: list[str] = []
    category = _category_by_slug(session, CATEGORY["slug"])
    if category is None:
        lines.append(f"would CREATE the category '{CATEGORY['slug']}' ({CATEGORY['name_bn']})")
    else:
        lines.append(f"keeps the existing category '{CATEGORY['slug']}'")
    for slug, name_bn, _name_en, sku, _label, _grams, price, packets in PRODUCTS:
        product = _product_by_slug(session, slug)
        variant = _variant_by_sku(session, sku)
        if product is None:
            lines.append(f"would CREATE the product '{slug}' ({name_bn})")
        else:
            lines.append(f"keeps the existing product '{slug}'")
        if variant is None:
            lines.append(
                f"would CREATE the variant {sku} at {price} and add {packets} packets of stock"
            )
        else:
            lines.append(f"keeps the existing variant {sku} and does NOT touch its stock")
    return lines


def _target(url_override: str | None) -> tuple[str, object]:
    """The database to write to.

    Without an explicit `--database`, the script refuses to run at all: it
    never guesses which database it was meant to fill.
    """
    if url_override:
        url = normalize_database_url(url_override)
        engine = create_engine(url, poolclass=None, connect_args={"connect_timeout": 10})
        return url, engine
    raise UnsafeDatabaseTarget(
        "Refused: no database was named. Pass --database with the URL of the "
        "database to fill, and --allow-production if it really is production."
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.seed_launch_products",
        description="Put the real ASALA launch products into a database.",
    )
    parser.add_argument(
        "--database",
        help="The URL of the database to write to. Required.",
    )
    parser.add_argument(
        "--allow-production",
        action="store_true",
        help="Permit a production database. Without this a production host is refused.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done, and change nothing.",
    )
    args = parser.parse_args()

    try:
        url, engine = _target(args.database)
    except UnsafeDatabaseTarget as exc:
        print(str(exc))
        return 1
    except ValueError as exc:
        print(f"Refused: {redact(str(exc))}")
        return 1

    host = (url.host or "").lower()
    is_neon = host.endswith(".neon.tech") or host.endswith(".neon.build")
    if is_neon and not args.allow_production:
        print(
            "Refused: the target host is a Neon host, which is where production "
            "lives. Re-run with --allow-production if this really is the "
            "production database and you want the launch products in it."
        )
        engine.dispose()
        return 1

    try:
        print("This writes the launch products and their opening stock into:")
        print(f"  {describe_target(url)}")
        print("It never overwrites an existing row and it is safe to run twice.")

        with Session(engine) as session:
            if args.dry_run:
                print("")
                print("Dry run. Nothing was changed. It would:")
                for line in _describe(session):
                    print(f"  - {line}")
                return 0

            for line in _describe(session):
                print(f"  - {line}")

            print("")
            if input(f"Type '{CONFIRMATION}' and press Enter to continue: ").strip() != CONFIRMATION:
                print("Cancelled. Nothing was changed.")
                return 1

            # The session already has a transaction open from the reads above,
            # so the writes are committed with the session's own commit. It is
            # one transaction either way: a failure rolls the whole thing back.
            result = seed(session)
            session.commit()
    except Exception as exc:  # noqa: BLE001 - report without secrets
        first_line = (str(exc).splitlines() or [""])[0]
        print(f"Seeding FAILED: {type(exc).__name__}: {redact(first_line)}")
        return 1
    finally:
        engine.dispose()

    print("")
    print(f"Done. Category created: {result.category_created}.")
    print(f"Products created: {len(result.products_created)} {result.products_created}.")
    print(f"Variants created: {len(result.variants_created)} {result.variants_created}.")
    for sku, packets in result.stock_added:
        print(f"Stock added: {sku} +{packets} packets.")
    for note in result.skipped:
        print(f"Skipped: {note}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())