"""Module 2: categories, products, variants, price history, images."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Index, Numeric, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001.base import ArchivableMixin, Base, TimestampMixin, fk, uuid_pk


class Category(TimestampMixin, ArchivableMixin, Base):
    __tablename__ = "categories"
    id: Mapped[uuid.UUID] = uuid_pk()
    parent_id: Mapped[uuid.UUID | None] = fk("categories.id", nullable=True)
    slug: Mapped[str] = mapped_column(unique=True)
    name_bn: Mapped[str]
    name_en: Mapped[str | None]
    sort_order: Mapped[int] = mapped_column(server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))


class Product(TimestampMixin, ArchivableMixin, Base):
    __tablename__ = "products"
    id: Mapped[uuid.UUID] = uuid_pk()
    slug: Mapped[str] = mapped_column(unique=True)
    name_bn: Mapped[str]
    name_en: Mapped[str | None]
    category_id: Mapped[uuid.UUID] = fk("categories.id")
    short_description: Mapped[str | None]
    description: Mapped[str | None]
    ingredients: Mapped[str | None]
    usage_instructions: Mapped[str | None]
    specifications: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'"))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    is_featured: Mapped[bool] = mapped_column(server_default=text("false"))
    seo_title: Mapped[str | None]
    seo_description: Mapped[str | None]

    __table_args__ = (
        Index(
            "ix_products_category_active",
            "category_id",
            postgresql_where=text("deleted_at IS NULL AND is_active"),
        ),
    )


class ProductVariant(TimestampMixin, ArchivableMixin, Base):
    """The sellable unit: stock, price and orders all point here."""

    __tablename__ = "product_variants"
    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = fk("products.id")
    sku: Mapped[str] = mapped_column(unique=True)
    label: Mapped[str]
    net_weight_g: Mapped[int]
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    compare_at_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # previous price
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(server_default=text("0"))

    __table_args__ = (
        UniqueConstraint("product_id", "label", name="uq_product_variants_product_label"),
        CheckConstraint("net_weight_g > 0", name="weight_positive"),
        CheckConstraint("price >= 0", name="price_nonnegative"),
        CheckConstraint("compare_at_price IS NULL OR compare_at_price >= price", name="compare_at_not_below_price"),
        Index("ix_product_variants_product", "product_id"),
    )


class VariantPriceHistory(Base):
    """Append-only."""

    __tablename__ = "variant_price_history"
    id: Mapped[uuid.UUID] = uuid_pk()
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    compare_at_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    changed_by_staff_id: Mapped[uuid.UUID] = fk("staff_users.id")
    changed_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("price >= 0", name="price_nonnegative"),
        Index("ix_variant_price_history_variant", "variant_id", "changed_at"),
    )


class ProductImage(Base):
    __tablename__ = "product_images"
    id: Mapped[uuid.UUID] = uuid_pk()
    product_id: Mapped[uuid.UUID] = fk("products.id")
    variant_id: Mapped[uuid.UUID | None] = fk("product_variants.id", nullable=True)
    cloudinary_public_id: Mapped[str]  # the ID only, never a URL
    alt_text: Mapped[str | None]
    sort_order: Mapped[int] = mapped_column(server_default=text("0"))
    is_primary: Mapped[bool] = mapped_column(server_default=text("false"))

    __table_args__ = (
        Index("ix_product_images_product", "product_id"),
        Index("uq_product_images_one_primary", "product_id", unique=True, postgresql_where=text("is_primary")),
    )
