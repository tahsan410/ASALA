"""JSON shapes of the public catalogue API. Field names are camelCase on the wire, like the storefront code."""
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class CategoryOut(ApiModel):
    id: uuid.UUID
    slug: str
    name: str
    name_en: str | None
    sort_order: int
    product_count: int
    image: str | None  # photo of the category's first product, or null


class CategoryList(ApiModel):
    items: list[CategoryOut]


class CategoryRef(ApiModel):
    slug: str
    name: str


class VariantOut(ApiModel):
    id: uuid.UUID
    sku: str
    label: str
    net_weight_g: int
    price: float  # BDT
    compare_at_price: float | None  # previous price, BDT
    discount_percent: int


class ProductListItem(ApiModel):
    id: uuid.UUID
    slug: str
    name: str
    name_en: str | None
    short_description: str | None
    category: CategoryRef
    price: float  # price of the cheapest sellable variant, BDT
    compare_at_price: float | None
    discount_percent: int
    image: str | None
    image_alt: str | None
    is_featured: bool
    variants: list[VariantOut]


class ImageOut(ApiModel):
    url: str
    alt: str | None
    is_primary: bool


class ProductDetail(ProductListItem):
    description: str | None
    ingredients: str | None
    usage_instructions: str | None
    specifications: dict[str, Any]
    images: list[ImageOut]
    seo_title: str | None
    seo_description: str | None


class ProductPage(ApiModel):
    items: list[ProductListItem]
    total: int
    limit: int
    offset: int
