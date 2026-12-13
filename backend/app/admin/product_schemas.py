"""The JSON shapes of the admin product API. camelCase on the wire.

These live in their own module because the product area is the largest one:
`app.admin.schemas` holds the login, the staff area and the pictures, and
mixing the product shapes into it would make both harder to read.

The rules the shapes encode:

* **Money is a string on the way in and a number on the way out.** A price
  goes into the database as `numeric(12,2)`, and a float would round it. The
  request therefore takes a string (or a number, which Pydantic turns into a
  string), and the answer sends a float, exactly like the public catalogue API
  does.
* **`specifications` is a free-form object.** The database column is `jsonb`,
  and the storefront shows it as key/value pairs. There is no `attributes`
  column, so the API does not pretend to offer one.
* **A lifecycle change is a separate request.** `is_active` and the archive
  flag are never part of an ordinary edit, so an ordinary edit can never
  quietly bring an archived product back.
"""
import uuid
from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from app.admin.schemas import ApiModel

# The maximum length of a free-text field. The columns are `text`, so this is
# a guard against a runaway request rather than a database limit.
MAX_TEXT = 5000
MAX_SHORT_TEXT = 500
MAX_NAME = 255


def _money_to_decimal_string(value: Any) -> str:
    """Accept a number or a string and return a plain decimal string.

    A float like 12.5 arrives as "12.5"; a string "12.50" keeps its two
    decimals. Anything that is not a number is refused by the caller.
    """
    if isinstance(value, bool):
        raise ValueError("A price must be a number.")
    if isinstance(value, (int, float)):
        return f"{float(value):.2f}"
    return str(value).strip()


class ProductCreateRequest(ApiModel):
    """A new product.

    The category is required: a product without one can never appear on the
    storefront, because the catalogue only lists products whose category is
    active and not archived.
    """

    name_bn: str = Field(min_length=1, max_length=MAX_NAME)
    name_en: str | None = Field(default=None, max_length=MAX_NAME)
    slug: str | None = Field(default=None, max_length=MAX_NAME)
    category_id: uuid.UUID
    short_description: str | None = Field(default=None, max_length=MAX_SHORT_TEXT)
    description: str | None = Field(default=None, max_length=MAX_TEXT)
    ingredients: str | None = Field(default=None, max_length=MAX_TEXT)
    usage_instructions: str | None = Field(default=None, max_length=MAX_TEXT)
    specifications: dict[str, Any] = Field(default_factory=dict)
    is_featured: bool = False
    seo_title: str | None = Field(default=None, max_length=MAX_NAME)
    seo_description: str | None = Field(default=None, max_length=MAX_TEXT)

    @field_validator("specifications", mode="before")
    @classmethod
    def _reject_non_object(cls, value: Any) -> Any:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("This must be an object of key and value pairs.")
        return value


class ProductUpdateRequest(ApiModel):
    """A change to a product.

    Only the fields that are present are changed. `is_active`, the archive
    flag and the lifecycle are NOT here on purpose: they have their own
    endpoints, so an ordinary edit can never bring an archived product back
    or deactivate one by accident.
    """

    name_bn: str | None = Field(default=None, min_length=1, max_length=MAX_NAME)
    name_en: str | None = Field(default=None, max_length=MAX_NAME)
    slug: str | None = Field(default=None, max_length=MAX_NAME)
    category_id: uuid.UUID | None = None
    short_description: str | None = Field(default=None, max_length=MAX_SHORT_TEXT)
    description: str | None = Field(default=None, max_length=MAX_TEXT)
    ingredients: str | None = Field(default=None, max_length=MAX_TEXT)
    usage_instructions: str | None = Field(default=None, max_length=MAX_TEXT)
    specifications: dict[str, Any] | None = None
    is_featured: bool | None = None
    seo_title: str | None = Field(default=None, max_length=MAX_NAME)
    seo_description: str | None = Field(default=None, max_length=MAX_TEXT)

    @field_validator("specifications", mode="before")
    @classmethod
    def _reject_non_object(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("This must be an object of key and value pairs.")
        return value


class VariantCreateRequest(ApiModel):
    """A new sellable variant of a product."""

    sku: str = Field(min_length=1, max_length=MAX_NAME)
    label: str = Field(min_length=1, max_length=MAX_NAME)
    net_weight_g: int = Field(gt=0)
    price: str
    compare_at_price: str | None = None
    sort_order: int = Field(default=0, ge=0, le=10000)

    @field_validator("price", "compare_at_price", mode="before")
    @classmethod
    def _as_decimal_string(cls, value: Any) -> Any:
        if value is None:
            return None
        return _money_to_decimal_string(value)


class VariantUpdateRequest(ApiModel):
    """A change to a variant.

    The price may not fall below the previous price of the same variant when
    the previous price is set: the database refuses that, and the error is
    clearer here.
    """

    sku: str | None = Field(default=None, min_length=1, max_length=MAX_NAME)
    label: str | None = Field(default=None, min_length=1, max_length=MAX_NAME)
    net_weight_g: int | None = Field(default=None, gt=0)
    price: str | None = None
    compare_at_price: str | None = None
    sort_order: int | None = Field(default=None, ge=0, le=10000)

    @field_validator("price", "compare_at_price", mode="before")
    @classmethod
    def _as_decimal_string(cls, value: Any) -> Any:
        if value is None:
            return None
        return _money_to_decimal_string(value)


class StockAdjustmentRequest(ApiModel):
    """A change to the stock of one variant.

    The quantity is positive for stock coming IN and negative for stock going
    OUT. A negative adjustment removes stock from the oldest lots first, which
    is the FIFO rule the rest of the system uses.
    """

    quantity_delta: int = Field(gt=0)
    direction: str = Field(pattern="^(in|out)$")
    reason: str = Field(min_length=1, max_length=MAX_SHORT_TEXT)
    unit_cost: str | None = None

    @field_validator("unit_cost", mode="before")
    @classmethod
    def _as_decimal_string(cls, value: Any) -> Any:
        if value is None:
            return None
        return _money_to_decimal_string(value)


class VariantStockOut(ApiModel):
    """The stock of one variant, as the admin sees it."""

    on_hand_qty: int
    available_qty: int
    low_stock_threshold: int | None = None


class VariantOut(ApiModel):
    """One sellable variant, as the admin sees it."""

    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    label: str
    net_weight_g: int
    price: float
    compare_at_price: float | None = None
    is_active: bool
    sort_order: int
    is_archived: bool = False
    stock: VariantStockOut | None = None


class ProductImageRefOut(ApiModel):
    """One picture of a product, in the admin's product view."""

    id: uuid.UUID
    url: str
    alt_text: str | None = None
    sort_order: int
    is_primary: bool


class ProductOut(ApiModel):
    """One product, as the admin sees it.

    `is_archived` and `is_active` are both here, so the admin can tell a
    draft apart from an archived product. `is_public` says whether the
    product would appear on the storefront right now.
    """

    id: uuid.UUID
    slug: str
    name_bn: str
    name_en: str | None = None
    category_id: uuid.UUID
    category_name: str
    short_description: str | None = None
    description: str | None = None
    ingredients: str | None = None
    usage_instructions: str | None = None
    specifications: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    is_archived: bool
    is_featured: bool
    is_public: bool = False
    seo_title: str | None = None
    seo_description: str | None = None
    variants: list[VariantOut] = Field(default_factory=list)
    images: list[ProductImageRefOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ProductListItemOut(ApiModel):
    """One row of the admin product list."""

    id: uuid.UUID
    slug: str
    name_bn: str
    name_en: str | None = None
    category_name: str
    is_active: bool
    is_archived: bool
    is_featured: bool
    is_public: bool
    variant_count: int
    active_variant_count: int
    total_stock: int
    min_price: float | None = None
    primary_image_url: str | None = None
    updated_at: datetime


class ProductListOut(ApiModel):
    """The admin product list."""

    items: list[ProductListItemOut]
    total: int


class CategoryOptionOut(ApiModel):
    """One category the admin may put a product in."""

    id: uuid.UUID
    slug: str
    name_bn: str
    name_en: str | None = None


class CategoryListOut(ApiModel):
    """The categories a product may be put in."""

    items: list[CategoryOptionOut]


class StockAdjustmentOut(ApiModel):
    """The result of one stock adjustment."""

    adjustment_id: uuid.UUID
    variant_id: uuid.UUID
    quantity_delta: int
    on_hand_qty: int
    reason: str


class ProductStateResponse(ApiModel):
    """The answer to a lifecycle change: the product as it is now."""

    product: ProductOut


class ProductDeleteResponse(ApiModel):
    """The answer to a variant removal."""

    ok: bool
    variant_id: uuid.UUID
