"""Put the 6 SAMPLE products of the storefront shell into a DEVELOPMENT database.

Run with:  python -m app.seed_sample

For a scratch or local database only. It refuses to run when ASALA_APP_ENV=production, shows which
database it will use (host and name, never the password) and waits for you to type SEED.
Safe to run twice: rows that already exist (same slug or SKU) are skipped.
"""
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine, normalize_database_url, redact
from app.models.catalog import Category, Product, ProductVariant
from app.models.inventory import StockLevel

CATEGORIES = [
    ("tea", "সিলেটি চা", "Sylheti Tea"),
    ("honey", "খাঁটি মধু", "Pure Honey"),
    ("spices", "প্রাকৃতিক মসলা", "Natural Spices"),
    ("ghee", "ঘি", "Ghee"),
    ("honey-nuts", "মধু ও বাদামের মিশ্রণ", "Honey and Nuts"),
    ("tea-gift", "চা গিফট সেট", "Tea Gift Sets"),
]

# slug, category slug, Bangla name, English name, sample SKU, label, grams, price, previous price, featured
PRODUCTS = [
    ("sylheti-premium-tea", "tea", "ASALA সিলেটি প্রিমিয়াম চা", "ASALA Sylheti Premium Tea", "SMP-TEA-250", "২৫০ গ্রাম", 250, "350.00", "420.00", True),
    ("signature-collection", "honey", "ASALA সিগনেচার কালেকশন", "ASALA Signature Collection", "SMP-SIG-500", "৫০০ গ্রাম", 500, "550.00", "650.00", False),
    ("premium-spice-blend", "spices", "ASALA প্রিমিয়াম স্পাইস ব্লেন্ড", "ASALA Premium Spice Blend", "SMP-SPC-200", "২০০ গ্রাম", 200, "280.00", "330.00", False),
    ("premium-cow-ghee", "ghee", "ASALA প্রিমিয়াম কাউ ঘি", "ASALA Premium Cow Ghee", "SMP-GHE-500", "৫০০ গ্রাম", 500, "650.00", "750.00", True),
    ("honey-glazed-nuts-mix", "honey-nuts", "ASALA হানি-গ্লেজড নাটস মিক্স", "ASALA Honey-Glazed Nuts Mix", "SMP-NUT-300", "৩০০ গ্রাম", 300, "450.00", "520.00", False),
    ("tea-gift-collection", "tea-gift", "ASALA টি গিফট কালেকশন", "ASALA Tea Gift Collection", "SMP-GFT-400", "৪০০ গ্রাম", 400, "500.00", "590.00", False),
]

SAMPLE_NOTE = "নমুনা পণ্য। চূড়ান্ত বিবরণ শীঘ্রই যুক্ত হবে।"
SAMPLE_STOCK = 100  # development databases only: lets test orders pass the stock check


def seed(session: Session) -> tuple[int, int, int]:
    """Insert missing sample rows. Returns (categories, products, variants) added."""
    added_c = added_p = added_v = 0
    by_slug: dict[str, Category] = {}
    for order, (slug, name_bn, name_en) in enumerate(CATEGORIES):
        row = session.scalar(select(Category).where(Category.slug == slug))
        if row is None:
            row = Category(slug=slug, name_bn=name_bn, name_en=name_en, sort_order=order)
            session.add(row)
            added_c += 1
        by_slug[slug] = row
    session.flush()

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)  # fixed, increasing: keeps the storefront's product order
    for index, (slug, cat, name_bn, name_en, sku, label, grams, price, old, featured) in enumerate(PRODUCTS):
        product = session.scalar(select(Product).where(Product.slug == slug))
        if product is None:
            product = Product(
                slug=slug,
                name_bn=name_bn,
                name_en=name_en,
                category_id=by_slug[cat].id,
                short_description=SAMPLE_NOTE,
                is_featured=featured,
                created_at=start + timedelta(minutes=index),
            )
            session.add(product)
            session.flush()
            added_p += 1
        if session.scalar(select(ProductVariant).where(ProductVariant.sku == sku)) is None:
            session.add(
                ProductVariant(
                    product_id=product.id,
                    sku=sku,
                    label=label,
                    net_weight_g=grams,
                    price=Decimal(price),
                    compare_at_price=Decimal(old),
                )
            )
            added_v += 1
    session.flush()
    # Sample stock for every sample variant that has no stock row yet (never changes an existing row).
    for variant in session.scalars(select(ProductVariant).where(ProductVariant.sku.like("SMP-%"))).all():
        if session.get(StockLevel, variant.id) is None:
            session.add(StockLevel(variant_id=variant.id, on_hand_qty=SAMPLE_STOCK))
    session.flush()
    return added_c, added_p, added_v


def main() -> int:
    settings = get_settings()
    if settings.app_env == "production":
        print("Refused: ASALA_APP_ENV is 'production'. Sample data is for development databases only.")
        return 1
    if settings.database_url is None:
        print("ASALA_DATABASE_URL is not set in your .env file.")
        return 1
    url = normalize_database_url(settings.database_url.get_secret_value())
    print("This writes SAMPLE products (with sample stock) into the database below (the password is not shown):")
    print(f"  host: {url.host}")
    print(f"  database: {url.database}")
    print("Use a scratch or local database only, never production.")
    if input("Type SEED and press Enter to continue: ").strip() != "SEED":
        print("Cancelled. Nothing was changed.")
        return 1
    try:
        with Session(get_engine()) as session, session.begin():
            c, p, v = seed(session)
    except Exception as exc:  # noqa: BLE001 - report without secrets
        first_line = (str(exc).splitlines() or [""])[0]
        print(f"Seeding FAILED: {type(exc).__name__}: {redact(first_line)}")
        return 1
    print(f"Done. Added {c} categories, {p} products, {v} variants (existing rows were left alone).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
