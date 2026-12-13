"""Managing the products, the variants and their lifecycle.

The rules this module follows, and why:

* **An archived product stays archived.** `is_active` and the archive flag
  are changed by their own functions, never by an ordinary edit. An edit that
  tried to bring an archived product back would be a way to undo an
  intentional decision by accident, so it is refused.

* **Nothing is ever deleted.** A product, a variant and a picture are all
  archived, never deleted. Orders, lots and movements point at them with
  `ON DELETE RESTRICT`, so a hard delete would fail the moment a variant had
  been sold. Archiving keeps that history intact and keeps the storefront
  from showing the row.

* **The catalogue decides what is public.** The public catalogue shows a
  product only when the product is active, not archived, its category is
  active and not archived, and it has at least one active variant. This
  module never writes to the catalogue and never decides what is public: it
  writes the rows, and the catalogue reads them. That is why a saved product
  appears on the storefront with no extra work.

* **Every change is written to the audit log.** `audit_logs` is append-only.
  The `before` and `after` payloads hold only public product data.
"""
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.product_schemas import (
    ProductCreateRequest,
    ProductUpdateRequest,
    VariantCreateRequest,
    VariantUpdateRequest,
)
from app.catalog.util import cloudinary_image_url
from app.errors import AdminError
from app.models.catalog import Category, Product, ProductImage, ProductVariant, VariantPriceHistory
from app.models.inventory import StockLevel

# The width of the little picture in the admin product list.
LIST_IMAGE_WIDTH = 400

# The slug is part of the public URL, so it stays short, lowercase and boring.
SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_SLUG_LENGTH = 255

ACTION_CREATE = "product.create"
ACTION_UPDATE = "product.update"
ACTION_ACTIVATE = "product.activate"
ACTION_DEACTIVATE = "product.deactivate"
ACTION_ARCHIVE = "product.archive"
ACTION_VARIANT_CREATE = "product_variant.create"
ACTION_VARIANT_UPDATE = "product_variant.update"
ACTION_VARIANT_ARCHIVE = "product_variant.archive"
ACTION_PRICE_CHANGE = "product_variant.price_changed"


# ------------------------------------------------------------------ small helpers


def _decimal(value: Any, field_name: str) -> Decimal:
    """Turn the incoming price into a Decimal, or refuse it."""
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError) as exc:
        raise AdminError("invalid_price", f"The {field_name} is not a number.", 422) from exc
    if not parsed.is_finite():
        raise AdminError("invalid_price", f"The {field_name} is not a number.", 422)
    if parsed < 0:
        raise AdminError("invalid_price", f"The {field_name} may not be negative.", 422)
    if parsed > Decimal("9999999999.99"):
        raise AdminError("invalid_price", f"The {field_name} is too large.", 422)
    return parsed.quantize(Decimal("0.01"))


def slugify(text: str) -> str:
    """Turn a name into a slug.

    Bangla has no Latin letters to work with, so the slug is built from
    whatever Latin letters and digits the text holds. A name that holds none
    leaves an empty slug, and the caller must then give one.
    """
    lowered = text.strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", lowered)
    cleaned = cleaned.strip("-")
    return cleaned[:MAX_SLUG_LENGTH].strip("-")


def _unique_slug(session: Session, base: str, *, exclude_id: uuid.UUID | None = None) -> str:
    """A slug that is not taken yet.

    The slug is the public URL of the product, so it has to be unique. A
    second product with the same name gets a numeric suffix instead of
    failing.
    """
    candidate = base
    if not candidate:
        raise AdminError(
            "slug_required",
            "This name has no letters that can be used in a web address. Please give a web address (slug).",
            422,
        )
    suffix = 2
    while True:
        query = select(Product.id).where(Product.slug == candidate)
        if exclude_id is not None:
            query = query.where(Product.id != exclude_id)
        taken = session.scalar(query.limit(1))
        if taken is None:
            return candidate
        candidate = f"{base[: MAX_SLUG_LENGTH - 4]}-{suffix}"
        suffix += 1


def _category_or_404(session: Session, category_id: uuid.UUID) -> Category:
    category = session.get(Category, category_id)
    if category is None:
        raise AdminError("category_not_found", "That category does not exist.", 404)
    if category.deleted_at is not None:
        raise AdminError("category_archived", "That category is archived.", 422)
    if not category.is_active:
        raise AdminError("category_inactive", "That category is not active.", 422)
    return category


def _product_or_404(session: Session, product_id: uuid.UUID) -> Product:
    product = session.get(Product, product_id)
    if product is None:
        raise AdminError("product_not_found", "That product does not exist.", 404)
    return product


def _variant_or_404(session: Session, product_id: uuid.UUID, variant_id: uuid.UUID) -> ProductVariant:
    variant = session.get(ProductVariant, variant_id)
    if variant is None or variant.product_id != product_id:
        raise AdminError("variant_not_found", "That variant does not exist.", 404)
    return variant


# ------------------------------------------------------------------ the views


@dataclass
class VariantView:
    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    label: str
    net_weight_g: int
    price: Decimal
    compare_at_price: Decimal | None
    is_active: bool
    sort_order: int
    is_archived: bool
    on_hand_qty: int
    available_qty: int
    low_stock_threshold: int | None


@dataclass
class ProductView:
    id: uuid.UUID
    slug: str
    name_bn: str
    name_en: str | None
    category_id: uuid.UUID
    category_name: str
    short_description: str | None
    description: str | None
    ingredients: str | None
    usage_instructions: str | None
    specifications: dict[str, Any]
    is_active: bool
    is_archived: bool
    is_featured: bool
    seo_title: str | None
    seo_description: str | None
    created_at: datetime
    updated_at: datetime
    variants: list[VariantView] = field(default_factory=list)
    images: list[ProductImage] = field(default_factory=list)

    @property
    def is_public(self) -> bool:
        """Would the storefront show this product right now?

        The same rule the catalogue uses: active, not archived, and at least
        one active variant. The category is checked by the catalogue query
        itself, because that is where the join lives.
        """
        return self.is_active and not self.is_archived and any(v.is_active and not v.is_archived for v in self.variants)


@dataclass
class ProductListView:
    id: uuid.UUID
    slug: str
    name_bn: str
    name_en: str | None
    category_name: str
    is_active: bool
    is_archived: bool
    is_featured: bool
    is_public: bool
    variant_count: int
    active_variant_count: int
    total_stock: int
    min_price: float | None
    primary_image_url: str | None
    updated_at: datetime


# ------------------------------------------------------------------ reading


def _stock_by_variant(session: Session, variant_ids: list[uuid.UUID]) -> dict[uuid.UUID, StockLevel]:
    if not variant_ids:
        return {}
    rows = session.scalars(select(StockLevel).where(StockLevel.variant_id.in_(variant_ids))).all()
    return {row.variant_id: row for row in rows}


def _reserved_and_held(session: Session, variant_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """How much of each variant is spoken for by reservations and holds."""
    from app.models.checkout import StockHold, StockReservation

    if not variant_ids:
        return {}
    reserved = session.execute(
        select(StockReservation.variant_id, func.coalesce(func.sum(StockReservation.quantity), 0))
        .where(StockReservation.variant_id.in_(variant_ids), StockReservation.status == "active")
        .group_by(StockReservation.variant_id)
    ).all()
    held = session.execute(
        select(StockHold.variant_id, func.coalesce(func.sum(StockHold.quantity), 0))
        .where(
            StockHold.variant_id.in_(variant_ids),
            StockHold.status == "active",
            StockHold.expires_at > func.now(),
        )
        .group_by(StockHold.variant_id)
    ).all()
    totals: dict[uuid.UUID, int] = {}
    for variant_id, quantity in list(reserved) + list(held):
        totals[variant_id] = totals.get(variant_id, 0) + int(quantity)
    return totals


def _variant_views(
    session: Session,
    variants: list[ProductVariant],
    stock: dict[uuid.UUID, StockLevel],
    spoken_for: dict[uuid.UUID, int],
) -> list[VariantView]:
    views: list[VariantView] = []
    for variant in variants:
        level = stock.get(variant.id)
        on_hand = int(level.on_hand_qty) if level is not None else 0
        views.append(
            VariantView(
                id=variant.id,
                product_id=variant.product_id,
                sku=variant.sku,
                label=variant.label,
                net_weight_g=variant.net_weight_g,
                price=variant.price,
                compare_at_price=variant.compare_at_price,
                is_active=variant.is_active,
                sort_order=variant.sort_order,
                is_archived=variant.deleted_at is not None,
                on_hand_qty=on_hand,
                available_qty=max(on_hand - spoken_for.get(variant.id, 0), 0),
                low_stock_threshold=level.low_stock_threshold if level is not None else None,
            )
        )
    return views


def _product_view(session: Session, product: Product, category: Category) -> ProductView:
    variants = session.scalars(
        select(ProductVariant)
        .where(ProductVariant.product_id == product.id)
        .order_by(ProductVariant.sort_order, ProductVariant.price, ProductVariant.label, ProductVariant.id)
    ).all()
    images = session.scalars(
        select(ProductImage)
        .where(ProductImage.product_id == product.id)
        .order_by(ProductImage.is_primary.desc(), ProductImage.sort_order, ProductImage.id)
    ).all()
    variant_ids = [variant.id for variant in variants]
    stock = _stock_by_variant(session, variant_ids)
    spoken_for = _reserved_and_held(session, variant_ids)
    return ProductView(
        id=product.id,
        slug=product.slug,
        name_bn=product.name_bn,
        name_en=product.name_en,
        category_id=product.category_id,
        category_name=category.name_bn,
        short_description=product.short_description,
        description=product.description,
        ingredients=product.ingredients,
        usage_instructions=product.usage_instructions,
        specifications=dict(product.specifications or {}),
        is_active=product.is_active,
        is_archived=product.deleted_at is not None,
        is_featured=product.is_featured,
        seo_title=product.seo_title,
        seo_description=product.seo_description,
        created_at=product.created_at,
        updated_at=product.updated_at,
        variants=_variant_views(session, list(variants), stock, spoken_for),
        images=list(images),
    )


def list_products(
    session: Session,
    *,
    search: str | None = None,
    category_id: uuid.UUID | None = None,
    include_archived: bool = True,
    only_active: bool = False,
    limit: int = 50,
    offset: int = 0,
    cloud_name: str | None = None,
) -> tuple[list[ProductListView], int]:
    """Every product, in every state.

    The admin list is NOT the public catalogue list. The catalogue only shows
    active, unarchived products that have an active variant, so an admin
    could never see a draft or an archived product with it. This list shows
    everything, and it says which state each product is in.
    """
    conditions = []
    if not include_archived:
        conditions.append(Product.deleted_at.is_(None))
    if only_active:
        conditions.append(Product.is_active.is_(True))
    if category_id is not None:
        conditions.append(Product.category_id == category_id)
    if search:
        needle = f"%{search.strip()}%"
        # The SKU lives on the variant, not on the product, so the search joins
        # it. A product matches on its own fields or on any of its variants.
        matching_variant = (
            select(ProductVariant.product_id)
            .where(ProductVariant.sku.ilike(needle))
            .correlate(Product)
            .exists()
        )
        conditions.append(
            or_(
                Product.name_bn.ilike(needle),
                Product.name_en.ilike(needle),
                Product.slug.ilike(needle),
                matching_variant,
            )
        )

    base = select(Product, Category).join(Category, Category.id == Product.category_id)
    if conditions:
        base = base.where(*conditions)

    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0

    rows = session.execute(
        base.order_by(Product.updated_at.desc(), Product.name_bn.asc(), Product.id.asc())
        .limit(limit)
        .offset(offset)
    ).all()

    products = [row[0] for row in rows]
    if not products:
        return [], int(total)

    product_ids = [product.id for product in products]
    variant_rows = session.execute(
        select(ProductVariant.product_id, ProductVariant, StockLevel.on_hand_qty)
        .outerjoin(StockLevel, StockLevel.variant_id == ProductVariant.id)
        .where(
            ProductVariant.product_id.in_(product_ids),
            ProductVariant.deleted_at.is_(None),
        )
        .order_by(ProductVariant.product_id, ProductVariant.sort_order)
    ).all()

    by_product: dict[uuid.UUID, list[tuple[ProductVariant, int]]] = {}
    for product_id, variant, on_hand in variant_rows:
        by_product.setdefault(product_id, []).append((variant, int(on_hand or 0)))

    # The main picture of each product. The rows are read in one go and the
    # first one for each product wins, because the table only ever holds one
    # main picture per product.
    image_rows = session.execute(
        select(ProductImage.product_id, ProductImage.cloudinary_public_id)
        .where(ProductImage.product_id.in_(product_ids), ProductImage.is_primary.is_(True))
        .order_by(ProductImage.product_id, ProductImage.sort_order)
    ).all()
    primary_images: dict[uuid.UUID, str] = {}
    for product_id, public_id in image_rows:
        primary_images.setdefault(product_id, public_id)

    views: list[ProductListView] = []
    for product, category in rows:
        entries = by_product.get(product.id, [])
        active = [variant for variant, _ in entries if variant.is_active]
        prices = [variant.price for variant, _ in entries if variant.is_active]
        views.append(
            ProductListView(
                id=product.id,
                slug=product.slug,
                name_bn=product.name_bn,
                name_en=product.name_en,
                category_name=category.name_bn,
                is_active=product.is_active,
                is_archived=product.deleted_at is not None,
                is_featured=product.is_featured,
                is_public=(
                    product.is_active
                    and product.deleted_at is None
                    and category.is_active
                    and category.deleted_at is None
                    and bool(active)
                ),
                variant_count=len(entries),
                active_variant_count=len(active),
                total_stock=sum(on_hand for _variant, on_hand in entries),
                min_price=float(min(prices)) if prices else None,
                primary_image_url=cloudinary_image_url(cloud_name, primary_images.get(product.id), LIST_IMAGE_WIDTH),
                updated_at=product.updated_at,
            )
        )
    return views, int(total)


def get_product(session: Session, product_id: uuid.UUID) -> ProductView:
    product = _product_or_404(session, product_id)
    category = session.get(Category, product.category_id)
    if category is None:  # pragma: no cover - the FK forbids this
        raise AdminError("category_not_found", "That product's category does not exist.", 404)
    return _product_view(session, product, category)


def list_categories(session: Session) -> list[Category]:
    """The categories a product may be put in: the active, unarchived ones."""
    return list(
        session.scalars(
            select(Category)
            .where(Category.is_active.is_(True), Category.deleted_at.is_(None))
            .order_by(Category.sort_order, Category.name_bn, Category.id)
        ).all()
    )


# ------------------------------------------------------------------ writing the product


def _product_snapshot(product: Product) -> dict[str, Any]:
    """The public fields of a product, for the audit log."""
    return {
        "slug": product.slug,
        "name_bn": product.name_bn,
        "name_en": product.name_en,
        "category_id": str(product.category_id),
        "short_description": product.short_description,
        "description": product.description,
        "ingredients": product.ingredients,
        "usage_instructions": product.usage_instructions,
        "specifications": dict(product.specifications or {}),
        "is_active": product.is_active,
        "is_featured": product.is_featured,
        "seo_title": product.seo_title,
        "seo_description": product.seo_description,
    }


def create_product(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    payload: ProductCreateRequest,
) -> ProductView:
    """Create one product.

    The product starts INACTIVE. A product that has no sellable variant yet
    cannot appear on the storefront anyway, and starting inactive means a
    half-finished product is never visible by accident. The admin activates
    it when it is ready.
    """
    category = _category_or_404(session, payload.category_id)

    base_slug = slugify(payload.slug or payload.name_en or payload.name_bn)
    slug = _unique_slug(session, base_slug)

    product = Product(
        slug=slug,
        name_bn=payload.name_bn.strip(),
        name_en=(payload.name_en or "").strip() or None,
        category_id=category.id,
        short_description=payload.short_description,
        description=payload.description,
        ingredients=payload.ingredients,
        usage_instructions=payload.usage_instructions,
        specifications=dict(payload.specifications or {}),
        is_active=False,
        is_featured=payload.is_featured,
        seo_title=payload.seo_title,
        seo_description=payload.seo_description,
    )
    session.add(product)
    session.flush()

    write_audit_log(
        session,
        action=ACTION_CREATE,
        entity_type="product",
        actor_staff_id=actor_staff_id,
        entity_id=product.id,
        after=_product_snapshot(product),
    )
    session.commit()
    return get_product(session, product.id)


def update_product(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    product_id: uuid.UUID,
    payload: ProductUpdateRequest,
) -> ProductView:
    """Change the editable fields of one product.

    The lifecycle is not touched here. An archived product refuses every
    ordinary edit, so an edit can never bring it back: only an explicit
    restore could, and that is not part of this milestone.
    """
    product = _product_or_404(session, product_id)
    if product.deleted_at is not None:
        raise AdminError(
            "product_archived",
            "This product is archived. It cannot be edited.",
            409,
        )

    before = _product_snapshot(product)

    if payload.name_bn is not None:
        product.name_bn = payload.name_bn.strip()
    if payload.name_en is not None:
        product.name_en = payload.name_en.strip() or None
    if payload.slug is not None:
        wanted = slugify(payload.slug)
        if wanted and wanted != product.slug:
            product.slug = _unique_slug(session, wanted, exclude_id=product.id)
    if payload.category_id is not None:
        category = _category_or_404(session, payload.category_id)
        product.category_id = category.id
    if payload.short_description is not None:
        product.short_description = payload.short_description
    if payload.description is not None:
        product.description = payload.description
    if payload.ingredients is not None:
        product.ingredients = payload.ingredients
    if payload.usage_instructions is not None:
        product.usage_instructions = payload.usage_instructions
    if payload.specifications is not None:
        product.specifications = dict(payload.specifications)
    if payload.is_featured is not None:
        product.is_featured = payload.is_featured
    if payload.seo_title is not None:
        product.seo_title = payload.seo_title
    if payload.seo_description is not None:
        product.seo_description = payload.seo_description

    session.flush()
    write_audit_log(
        session,
        action=ACTION_UPDATE,
        entity_type="product",
        actor_staff_id=actor_staff_id,
        entity_id=product.id,
        before=before,
        after=_product_snapshot(product),
    )
    session.commit()
    return get_product(session, product.id)


def set_product_active(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    product_id: uuid.UUID,
    active: bool,
) -> ProductView:
    """Activate or deactivate one product.

    Deactivating hides the product from the storefront. It is reversible: the
    product stays in the admin and keeps its variants and its history.
    """
    product = _product_or_404(session, product_id)
    if product.deleted_at is not None:
        raise AdminError(
            "product_archived",
            "This product is archived. It cannot be activated.",
            409,
        )

    before = _product_snapshot(product)
    product.is_active = active
    session.flush()

    write_audit_log(
        session,
        action=ACTION_ACTIVATE if active else ACTION_DEACTIVATE,
        entity_type="product",
        actor_staff_id=actor_staff_id,
        entity_id=product.id,
        before=before,
        after=_product_snapshot(product),
    )
    session.commit()
    return get_product(session, product.id)


def archive_product(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    product_id: uuid.UUID,
) -> ProductView:
    """Archive one product.

    The row is never deleted: orders, lots and movements point at it. The
    product leaves the storefront and the admin list keeps it, marked as
    archived.

    Every variant of the product is archived with it, so no active variant is
    left behind a product that no longer shows.
    """
    product = _product_or_404(session, product_id)
    if product.deleted_at is not None:
        raise AdminError("product_archived", "This product is already archived.", 409)

    before = _product_snapshot(product)
    now = datetime.now(timezone.utc)

    product.is_active = False
    product.deleted_at = now

    variants = session.scalars(
        select(ProductVariant).where(ProductVariant.product_id == product.id, ProductVariant.deleted_at.is_(None))
    ).all()
    archived_variants = 0
    for variant in variants:
        variant.is_active = False
        variant.deleted_at = now
        archived_variants += 1

    session.flush()
    write_audit_log(
        session,
        action=ACTION_ARCHIVE,
        entity_type="product",
        actor_staff_id=actor_staff_id,
        entity_id=product.id,
        before=before,
        after={**_product_snapshot(product), "archived_variants": archived_variants},
    )
    session.commit()
    return get_product(session, product.id)


# ------------------------------------------------------------------ the variants


def _variant_snapshot(variant: ProductVariant) -> dict[str, Any]:
    return {
        "sku": variant.sku,
        "label": variant.label,
        "net_weight_g": variant.net_weight_g,
        "price": str(variant.price),
        "compare_at_price": str(variant.compare_at_price) if variant.compare_at_price is not None else None,
        "is_active": variant.is_active,
        "sort_order": variant.sort_order,
    }


def create_variant(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    product_id: uuid.UUID,
    payload: VariantCreateRequest,
) -> ProductView:
    """Add one sellable variant to a product."""
    product = _product_or_404(session, product_id)
    if product.deleted_at is not None:
        raise AdminError("product_archived", "This product is archived.", 409)

    sku = payload.sku.strip()
    if session.scalar(select(ProductVariant.id).where(ProductVariant.sku == sku).limit(1)) is not None:
        raise AdminError("duplicate_sku", "That item code (SKU) is already in use.", 409)

    price = _decimal(payload.price, "price")
    compare_at = _decimal(payload.compare_at_price, "previous price") if payload.compare_at_price is not None else None
    if compare_at is not None and compare_at < price:
        raise AdminError(
            "compare_at_below_price",
            "The previous price may not be lower than the selling price.",
            422,
        )

    variant = ProductVariant(
        product_id=product.id,
        sku=sku,
        label=payload.label.strip(),
        net_weight_g=payload.net_weight_g,
        price=price,
        compare_at_price=compare_at,
        is_active=True,
        sort_order=payload.sort_order,
    )
    session.add(variant)
    session.flush()

    # The stock row is created empty. The stock itself is only ever changed
    # through a stock adjustment, so `on_hand_qty` always equals the sum of
    # the lots.
    if session.get(StockLevel, variant.id) is None:
        session.add(StockLevel(variant_id=variant.id, on_hand_qty=0))

    write_audit_log(
        session,
        action=ACTION_VARIANT_CREATE,
        entity_type="product_variant",
        actor_staff_id=actor_staff_id,
        entity_id=variant.id,
        after={**_variant_snapshot(variant), "product_id": str(product.id)},
    )
    session.commit()
    return get_product(session, product.id)


def update_variant(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    product_id: uuid.UUID,
    variant_id: uuid.UUID,
    payload: VariantUpdateRequest,
) -> ProductView:
    """Change one variant.

    A price change appends a row to `variant_price_history`, so the old
    prices are always on record.
    """
    product = _product_or_404(session, product_id)
    variant = _variant_or_404(session, product_id, variant_id)
    if variant.deleted_at is not None:
        raise AdminError("variant_archived", "This variant is archived.", 409)

    before = _variant_snapshot(variant)

    if payload.sku is not None:
        sku = payload.sku.strip()
        clash = session.scalar(
            select(ProductVariant.id).where(ProductVariant.sku == sku, ProductVariant.id != variant.id).limit(1)
        )
        if clash is not None:
            raise AdminError("duplicate_sku", "That item code (SKU) is already in use.", 409)
        variant.sku = sku
    if payload.label is not None:
        variant.label = payload.label.strip()
    if payload.net_weight_g is not None:
        variant.net_weight_g = payload.net_weight_g

    price_changed = False
    if payload.price is not None:
        new_price = _decimal(payload.price, "price")
        if new_price != variant.price:
            variant.price = new_price
            price_changed = True
    if payload.compare_at_price is not None:
        new_compare_at = _decimal(payload.compare_at_price, "previous price")
        if new_compare_at != variant.compare_at_price:
            variant.compare_at_price = new_compare_at
            price_changed = True
    if payload.sort_order is not None:
        variant.sort_order = payload.sort_order

    if variant.compare_at_price is not None and variant.compare_at_price < variant.price:
        raise AdminError(
            "compare_at_below_price",
            "The previous price may not be lower than the selling price.",
            422,
        )

    session.flush()

    if price_changed:
        session.add(
            VariantPriceHistory(
                variant_id=variant.id,
                price=variant.price,
                compare_at_price=variant.compare_at_price,
                changed_by_staff_id=actor_staff_id,
            )
        )
        session.flush()

    write_audit_log(
        session,
        action=ACTION_VARIANT_UPDATE,
        entity_type="product_variant",
        actor_staff_id=actor_staff_id,
        entity_id=variant.id,
        before=before,
        after=_variant_snapshot(variant),
    )
    session.commit()
    return get_product(session, product.id)


def archive_variant(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    product_id: uuid.UUID,
    variant_id: uuid.UUID,
) -> ProductView:
    """Archive one variant.

    The row is never deleted: lots, movements and order lines point at it.
    """
    product = _product_or_404(session, product_id)
    variant = _variant_or_404(session, product_id, variant_id)
    if variant.deleted_at is not None:
        raise AdminError("variant_archived", "This variant is already archived.", 409)

    before = _variant_snapshot(variant)
    variant.is_active = False
    variant.deleted_at = datetime.now(timezone.utc)
    session.flush()

    write_audit_log(
        session,
        action=ACTION_VARIANT_ARCHIVE,
        entity_type="product_variant",
        actor_staff_id=actor_staff_id,
        entity_id=variant.id,
        before=before,
        after=_variant_snapshot(variant),
    )
    session.commit()
    return get_product(session, product.id)


def price_history(session: Session, variant_id: uuid.UUID) -> list[dict[str, Any]]:
    """The price changes of one variant, newest first."""
    rows = session.scalars(
        select(VariantPriceHistory)
        .where(VariantPriceHistory.variant_id == variant_id)
        .order_by(VariantPriceHistory.changed_at.desc(), VariantPriceHistory.id.desc())
    ).all()
    return [
        {
            "price": float(row.price),
            "compare_at_price": float(row.compare_at_price) if row.compare_at_price is not None else None,
            "changed_at": row.changed_at,
        }
        for row in rows
    ]
