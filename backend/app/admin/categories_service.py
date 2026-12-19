"""Managing the categories and their lifecycle.

The rules this module follows, and why:

* **Nothing is ever deleted.** A category is archived, never deleted. Products
  point at these rows with `ON DELETE RESTRICT`, so a hard delete would fail
  the moment a product had been put in the category. Archiving keeps that
  history intact and keeps the storefront from showing the row.

* **A category that still holds products cannot be archived.** Archiving one
  would leave its products pointing at a category the storefront never shows,
  so the products would disappear from the catalogue without anyone deciding
  that. The archive is refused with a 409 and the products have to be moved
  to another category first. Nothing is moved automatically, because the shop
  owner is the one who decides where a product belongs.

* **An archived category stays archived.** `is_active` and the archive flag
  are changed by their own functions, never by an ordinary edit. An edit that
  tried to bring an archived category back would be a way to undo an
  intentional decision by accident, so it is refused.

* **The catalogue decides what is public.** The public catalogue shows a
  category only when it is active and not archived. This module never writes
  to the catalogue and never decides what is public: it writes the rows, and
  the catalogue reads them.

* **Every change is written to the audit log.** `audit_logs` is append-only.
  The `before` and `after` payloads hold only public category data.

* **The categories are flat.** `parent_id` exists in the schema, but no
  milestone uses a tree yet, so the category list is a flat list and nothing
  in this module builds a hierarchy.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.category_schemas import CategoryCreateRequest, CategoryUpdateRequest
from app.admin.products_service import slugify
from app.errors import AdminError
from app.models.catalog import Category, Product

# The slug is part of the public URL, so it stays short, lowercase and boring.
MAX_SLUG_LENGTH = 255

ACTION_CREATE = "category.create"
ACTION_UPDATE = "category.update"
ACTION_ACTIVATE = "category.activate"
ACTION_DEACTIVATE = "category.deactivate"
ACTION_ARCHIVE = "category.archive"


@dataclass
class CategoryView:
    """One category as the admin sees it."""

    id: uuid.UUID
    slug: str
    name_bn: str
    name_en: str | None
    parent_id: uuid.UUID | None
    sort_order: int
    is_active: bool
    is_archived: bool
    product_count: int
    created_at: datetime
    updated_at: datetime


# ------------------------------------------------------------------ reading


def _product_counts(session: Session) -> dict[uuid.UUID, int]:
    """How many products point at each category.

    Only the products that are still alive are counted: an archived product
    does not keep a category in use.
    """
    rows = session.execute(
        select(Product.category_id, func.count())
        .where(Product.deleted_at.is_(None))
        .group_by(Product.category_id)
    ).all()
    return {row[0]: int(row[1]) for row in rows}


def list_categories(
    session: Session,
    *,
    include_archived: bool = True,
) -> list[CategoryView]:
    """Every category, in display order.

    This is the admin list, so it shows archived categories too: an admin must
    always be able to find a category again. The product dropdown uses a
    different list (`app.admin.products_service.list_categories`), which holds
    only the active, unarchived ones.
    """
    query = select(Category).order_by(Category.sort_order, Category.name_bn, Category.id)
    if not include_archived:
        query = query.where(Category.deleted_at.is_(None))
    categories = session.scalars(query).all()

    counts = _product_counts(session)

    return [
        CategoryView(
            id=category.id,
            slug=category.slug,
            name_bn=category.name_bn,
            name_en=category.name_en,
            parent_id=category.parent_id,
            sort_order=category.sort_order,
            is_active=category.is_active,
            is_archived=category.deleted_at is not None,
            product_count=counts.get(category.id, 0),
            created_at=category.created_at,
            updated_at=category.updated_at,
        )
        for category in categories
    ]


def get_category(session: Session, category_id: uuid.UUID) -> CategoryView:
    """One category, by id."""
    category = _category_or_404(session, category_id)
    counts = _product_counts(session)
    return CategoryView(
        id=category.id,
        slug=category.slug,
        name_bn=category.name_bn,
        name_en=category.name_en,
        parent_id=category.parent_id,
        sort_order=category.sort_order,
        is_active=category.is_active,
        is_archived=category.deleted_at is not None,
        product_count=counts.get(category.id, 0),
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


# ------------------------------------------------------------------ helpers


def _category_or_404(session: Session, category_id: uuid.UUID) -> Category:
    category = session.get(Category, category_id)
    if category is None:
        raise AdminError("category_not_found", "That category does not exist.", 404)
    return category


def _unique_slug(session: Session, base: str, *, exclude_id: uuid.UUID | None = None) -> str:
    """A slug that is not taken yet.

    The slug is the public URL of the category, so it has to be unique. A
    second category with the same name gets a numeric suffix instead of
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
        query = select(Category.id).where(Category.slug == candidate)
        if exclude_id is not None:
            query = query.where(Category.id != exclude_id)
        taken = session.scalar(query.limit(1))
        if taken is None:
            return candidate
        candidate = f"{base[: MAX_SLUG_LENGTH - 4]}-{suffix}"
        suffix += 1


def _category_snapshot(category: Category) -> dict[str, Any]:
    """The public fields of a category, for the audit log."""
    return {
        "slug": category.slug,
        "name_bn": category.name_bn,
        "name_en": category.name_en,
        "parent_id": str(category.parent_id) if category.parent_id is not None else None,
        "sort_order": category.sort_order,
        "is_active": category.is_active,
    }


# ------------------------------------------------------------------ writing


def create_category(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    payload: CategoryCreateRequest,
) -> CategoryView:
    """Create one category.

    The category starts ACTIVE and unarchived: a new category is meant to be
    used straight away, and the admin can deactivate or archive it afterwards.
    """
    base_slug = slugify(payload.slug or payload.name_en or payload.name_bn)
    slug = _unique_slug(session, base_slug)

    category = Category(
        slug=slug,
        name_bn=payload.name_bn.strip(),
        name_en=(payload.name_en or "").strip() or None,
        parent_id=payload.parent_id,
        sort_order=payload.sort_order,
        is_active=True,
    )
    session.add(category)
    session.flush()

    write_audit_log(
        session,
        action=ACTION_CREATE,
        entity_type="category",
        actor_staff_id=actor_staff_id,
        entity_id=category.id,
        after=_category_snapshot(category),
    )
    session.commit()
    return get_category(session, category.id)


def update_category(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    category_id: uuid.UUID,
    payload: CategoryUpdateRequest,
) -> CategoryView:
    """Change the editable fields of one category.

    The lifecycle is not touched here. An archived category refuses every
    ordinary edit, so an edit can never bring it back: only an explicit
    restore could, and that is not part of this milestone.
    """
    category = _category_or_404(session, category_id)
    if category.deleted_at is not None:
        raise AdminError(
            "category_archived",
            "This category is archived. It cannot be edited.",
            409,
        )

    before = _category_snapshot(category)

    if payload.name_bn is not None:
        category.name_bn = payload.name_bn.strip()
    if payload.name_en is not None:
        category.name_en = payload.name_en.strip() or None
    if payload.slug is not None:
        wanted = slugify(payload.slug)
        if wanted and wanted != category.slug:
            category.slug = _unique_slug(session, wanted, exclude_id=category.id)
    if payload.parent_id is not None:
        category.parent_id = payload.parent_id
    if payload.sort_order is not None:
        category.sort_order = payload.sort_order

    session.flush()
    write_audit_log(
        session,
        action=ACTION_UPDATE,
        entity_type="category",
        actor_staff_id=actor_staff_id,
        entity_id=category.id,
        before=before,
        after=_category_snapshot(category),
    )
    session.commit()
    return get_category(session, category.id)


def set_category_active(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    category_id: uuid.UUID,
    active: bool,
) -> CategoryView:
    """Show a category on the storefront, or hide it from there.

    This does not archive anything: the row stays in the admin and can be
    shown again. An archived category refuses this, because an archived
    category is out of the shop for good.
    """
    category = _category_or_404(session, category_id)
    if category.deleted_at is not None:
        raise AdminError(
            "category_archived",
            "This category is archived. It cannot be activated or deactivated.",
            409,
        )
    if category.is_active == active:
        return get_category(session, category.id)

    before = _category_snapshot(category)
    category.is_active = active

    session.flush()
    write_audit_log(
        session,
        action=ACTION_ACTIVATE if active else ACTION_DEACTIVATE,
        entity_type="category",
        actor_staff_id=actor_staff_id,
        entity_id=category.id,
        before=before,
        after=_category_snapshot(category),
    )
    session.commit()
    return get_category(session, category.id)


def archive_category(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    category_id: uuid.UUID,
) -> CategoryView:
    """Archive one category.

    The row is never deleted: products point at it. The category leaves the
    storefront and the admin list keeps it, marked as archived.

    A category that still holds products is refused. Archiving it would leave
    those products pointing at a category the storefront never shows, so they
    would disappear from the catalogue without anyone deciding that. The
    products have to be moved to another category first.
    """
    category = _category_or_404(session, category_id)
    if category.deleted_at is not None:
        raise AdminError("category_archived", "This category is already archived.", 409)

    counts = _product_counts(session)
    product_count = counts.get(category.id, 0)
    if product_count > 0:
        raise AdminError(
            "category_in_use",
            "This category still holds products. Move them to another category before archiving it.",
            409,
        )

    before = _category_snapshot(category)
    now = datetime.now(timezone.utc)

    category.is_active = False
    category.deleted_at = now

    session.flush()
    write_audit_log(
        session,
        action=ACTION_ARCHIVE,
        entity_type="category",
        actor_staff_id=actor_staff_id,
        entity_id=category.id,
        before=before,
        after=_category_snapshot(category),
    )
    session.commit()
    return get_category(session, category.id)