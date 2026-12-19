"""The JSON shapes of the admin category API. camelCase on the wire.

These live in their own module because the category area is small and has its
own rules, and because `app.admin.schemas` holds the login, the staff area and
the pictures. Mixing the category shapes into it would make both harder to
read.

The rules the shapes encode:

* **A lifecycle change is a separate request.** `is_active` and the archive
  flag are never part of an ordinary edit, so an ordinary edit can never
  quietly bring an archived category back. Archiving has its own endpoint.
* **Only the fields that are present are changed.** An update request with
  one field changes one field. A field that is absent and a field that is
  `null` mean the same thing for the optional text fields: the field is set
  to nothing.
* **The name is required.** A category without a Bangla name has nothing to
  show on the storefront, so `name_bn` is required and may not be blank.
* **The slug is optional on the way in.** It is derived from the name when it
  is not given, exactly like a product. A Bangla-only name holds no Latin
  letters and therefore cannot become a web address on its own, so in that
  case a slug has to be given.
"""
import uuid
from datetime import datetime

from pydantic import Field

from app.admin.schemas import ApiModel

# The maximum length of a free-text field. The columns are `text`, so this is
# a guard against a runaway request rather than a database limit.
MAX_NAME = 255


class CategoryCreateRequest(ApiModel):
    """A new category.

    The category starts ACTIVE and unarchived. A new category is meant to be
    used straight away, and the admin can deactivate or archive it afterwards.
    """

    name_bn: str = Field(min_length=1, max_length=MAX_NAME)
    name_en: str | None = Field(default=None, max_length=MAX_NAME)
    slug: str | None = Field(default=None, max_length=MAX_NAME)
    parent_id: uuid.UUID | None = None
    sort_order: int = 0


class CategoryUpdateRequest(ApiModel):
    """A change to a category.

    Only the fields that are present are changed. `is_active` and the archive
    flag are NOT here on purpose: they have their own endpoints, so an
    ordinary edit can never bring an archived category back or deactivate one
    by accident.
    """

    name_bn: str | None = Field(default=None, min_length=1, max_length=MAX_NAME)
    name_en: str | None = Field(default=None, max_length=MAX_NAME)
    slug: str | None = Field(default=None, max_length=MAX_NAME)
    parent_id: uuid.UUID | None = None
    sort_order: int | None = None


class CategoryOut(ApiModel):
    """One category as the admin sees it.

    `is_archived` says whether the row is archived. `product_count` is the
    number of products that still point at this category, so the admin can see
    before trying to archive one that is still in use.
    """

    id: uuid.UUID
    slug: str
    name_bn: str
    name_en: str | None = None
    parent_id: uuid.UUID | None = None
    sort_order: int
    is_active: bool
    is_archived: bool
    product_count: int
    created_at: datetime
    updated_at: datetime


class CategoryListOut(ApiModel):
    """A list of categories, in the full manager shape.

    This is the category manager list. The product dropdown has its own
    shape (`app.admin.product_schemas.CategoryListOut`), which holds only the
    id, the slug and the names, because that is all the dropdown needs.
    """

    items: list[CategoryOut]


class CategoryStateResponse(ApiModel):
    """The answer to a lifecycle change: the category as it is now."""

    category: CategoryOut
