"""Read-only queries for the public catalogue.

A product is public only when ALL of these hold: it is active and not archived, its category is active
and not archived, and it has at least one active, non-archived variant.
"""
import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.orm import Session

from app.catalog.schemas import (
    CategoryList,
    CategoryOut,
    CategoryRef,
    ImageOut,
    ProductDetail,
    ProductListItem,
    ProductPage,
    VariantOut,
)
from app.catalog.util import cloudinary_image_url, discount_percent, escape_like, split_terms
from app.models.catalog import Category, Product, ProductImage, ProductVariant

LIST_IMAGE_WIDTH = 800
DETAIL_IMAGE_WIDTH = 1200


def _has_sellable_variant() -> ColumnElement[bool]:
    return exists().where(
        ProductVariant.product_id == Product.id,
        ProductVariant.is_active.is_(True),
        ProductVariant.deleted_at.is_(None),
    )


def _public_conditions() -> list[ColumnElement[bool]]:
    """Conditions for queries that select from Product joined to Category."""
    return [
        Product.is_active.is_(True),
        Product.deleted_at.is_(None),
        Category.is_active.is_(True),
        Category.deleted_at.is_(None),
        _has_sellable_variant(),
    ]


def _term_condition(term: str) -> ColumnElement[bool]:
    pattern = f"%{escape_like(term)}%"
    columns = (Product.name_bn, Product.name_en, Product.short_description, Product.slug, Category.name_bn, Category.name_en)
    return or_(*[column.ilike(pattern, escape="\\") for column in columns])


def _lowest_price() -> Any:
    return (
        select(func.min(ProductVariant.price))
        .where(
            ProductVariant.product_id == Product.id,
            ProductVariant.is_active.is_(True),
            ProductVariant.deleted_at.is_(None),
        )
        .correlate(Product)
        .scalar_subquery()
    )


def _ordering(sort: str) -> list[Any]:
    if sort == "price_asc":
        return [_lowest_price().asc(), Product.name_bn.asc(), Product.id.asc()]
    if sort == "price_desc":
        return [_lowest_price().desc(), Product.name_bn.asc(), Product.id.asc()]
    if sort == "newest":
        return [Product.created_at.desc(), Product.name_bn.asc(), Product.id.asc()]
    return [Product.is_featured.desc(), Product.created_at.asc(), Product.name_bn.asc(), Product.id.asc()]


def _sellable_variants(session: Session, product_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[ProductVariant]]:
    rows = session.scalars(
        select(ProductVariant)
        .where(
            ProductVariant.product_id.in_(product_ids),
            ProductVariant.is_active.is_(True),
            ProductVariant.deleted_at.is_(None),
        )
        .order_by(ProductVariant.sort_order, ProductVariant.price, ProductVariant.label, ProductVariant.id)
    ).all()
    grouped: dict[uuid.UUID, list[ProductVariant]] = defaultdict(list)
    for row in rows:
        grouped[row.product_id].append(row)
    return grouped


def _images(session: Session, product_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[ProductImage]]:
    rows = session.scalars(
        select(ProductImage)
        .where(ProductImage.product_id.in_(product_ids))
        .order_by(ProductImage.product_id, ProductImage.is_primary.desc(), ProductImage.sort_order, ProductImage.id)
    ).all()
    grouped: dict[uuid.UUID, list[ProductImage]] = defaultdict(list)
    for row in rows:
        grouped[row.product_id].append(row)
    return grouped


def _variant_out(variant: ProductVariant) -> VariantOut:
    return VariantOut(
        id=variant.id,
        sku=variant.sku,
        label=variant.label,
        net_weight_g=variant.net_weight_g,
        price=float(variant.price),
        compare_at_price=float(variant.compare_at_price) if variant.compare_at_price is not None else None,
        discount_percent=discount_percent(variant.price, variant.compare_at_price),
    )


def _item_fields(
    product: Product,
    category: Category,
    variants: list[ProductVariant],
    images: list[ProductImage],
    cloud_name: str | None,
    width: int,
) -> dict[str, Any]:
    default = min(variants, key=lambda v: (v.price, v.sort_order, v.label))
    main_image = images[0] if images else None
    return {
        "id": product.id,
        "slug": product.slug,
        "name": product.name_bn,
        "name_en": product.name_en,
        "short_description": product.short_description,
        "category": CategoryRef(slug=category.slug, name=category.name_bn),
        "price": float(default.price),
        "compare_at_price": float(default.compare_at_price) if default.compare_at_price is not None else None,
        "discount_percent": discount_percent(default.price, default.compare_at_price),
        "image": cloudinary_image_url(cloud_name, main_image.cloudinary_public_id, width) if main_image else None,
        "image_alt": (main_image.alt_text if main_image and main_image.alt_text else product.name_bn) if main_image else None,
        "is_featured": product.is_featured,
        "variants": [_variant_out(v) for v in variants],
    }


def list_categories(session: Session, cloud_name: str | None = None) -> CategoryList:
    """Active categories that have at least one public product, in display order."""
    categories = session.scalars(
        select(Category)
        .where(Category.is_active.is_(True), Category.deleted_at.is_(None))
        .order_by(Category.sort_order, Category.name_bn, Category.id)
    ).all()

    count_rows = session.execute(
        select(Product.category_id, func.count())
        .where(Product.is_active.is_(True), Product.deleted_at.is_(None), _has_sellable_variant())
        .group_by(Product.category_id)
    ).all()
    counts = {row[0]: int(row[1]) for row in count_rows}

    image_rows = session.execute(
        select(Product.category_id, ProductImage.cloudinary_public_id)
        .join(ProductImage, ProductImage.product_id == Product.id)
        .where(
            Product.is_active.is_(True),
            Product.deleted_at.is_(None),
            _has_sellable_variant(),
            ProductImage.is_primary.is_(True),
        )
        .order_by(Product.category_id, Product.is_featured.desc(), Product.created_at, Product.id)
        .distinct(Product.category_id)
    ).all()
    category_images = {row[0]: row[1] for row in image_rows}

    items = [
        CategoryOut(
            id=c.id,
            slug=c.slug,
            name=c.name_bn,
            name_en=c.name_en,
            sort_order=c.sort_order,
            product_count=counts[c.id],
            image=cloudinary_image_url(cloud_name, category_images.get(c.id), LIST_IMAGE_WIDTH),
        )
        for c in categories
        if counts.get(c.id, 0) > 0
    ]
    return CategoryList(items=items)


def list_products(
    session: Session,
    *,
    category_slug: str | None = None,
    search: str | None = None,
    sort: str = "featured",
    limit: int = 24,
    offset: int = 0,
    cloud_name: str | None = None,
) -> ProductPage:
    conditions = _public_conditions()
    if category_slug:
        conditions.append(Category.slug == category_slug)
    for term in split_terms(search):  # every word must match somewhere
        conditions.append(_term_condition(term))

    total = (
        session.scalar(
            select(func.count()).select_from(Product).join(Category, Category.id == Product.category_id).where(*conditions)
        )
        or 0
    )

    rows = session.execute(
        select(Product, Category)
        .join(Category, Category.id == Product.category_id)
        .where(*conditions)
        .order_by(*_ordering(sort))
        .limit(limit)
        .offset(offset)
    ).all()

    ids = [product.id for product, _ in rows]
    variants = _sellable_variants(session, ids) if ids else {}
    images = _images(session, ids) if ids else {}

    items: list[ProductListItem] = []
    for product, category in rows:
        product_variants = variants.get(product.id)
        if not product_variants:  # changed between the two queries: leave it out
            continue
        items.append(
            ProductListItem(**_item_fields(product, category, product_variants, images.get(product.id, []), cloud_name, LIST_IMAGE_WIDTH))
        )
    return ProductPage(items=items, total=int(total), limit=limit, offset=offset)


def get_product(session: Session, slug: str, cloud_name: str | None = None) -> ProductDetail | None:
    """One public product by slug, or None (inactive, archived and unknown all look the same)."""
    row = session.execute(
        select(Product, Category)
        .join(Category, Category.id == Product.category_id)
        .where(Product.slug == slug, *_public_conditions())
    ).first()
    if row is None:
        return None
    product, category = row

    variants = _sellable_variants(session, [product.id]).get(product.id)
    if not variants:
        return None
    images = _images(session, [product.id]).get(product.id, [])

    fields = _item_fields(product, category, variants, images, cloud_name, DETAIL_IMAGE_WIDTH)
    image_out: list[ImageOut] = []
    for image in images:
        url = cloudinary_image_url(cloud_name, image.cloudinary_public_id, DETAIL_IMAGE_WIDTH)
        if url is not None:
            image_out.append(ImageOut(url=url, alt=image.alt_text or product.name_bn, is_primary=image.is_primary))

    return ProductDetail(
        **fields,
        description=product.description,
        ingredients=product.ingredients,
        usage_instructions=product.usage_instructions,
        specifications=product.specifications or {},
        images=image_out,
        seo_title=product.seo_title,
        seo_description=product.seo_description,
    )
