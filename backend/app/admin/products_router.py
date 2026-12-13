"""The admin product endpoints.

Every route needs a signed-in staff member that holds the permission it
needs:

* `products.view` to look at the list and at one product;
* `products.create` to create a product or a variant;
* `products.update` to edit a product or a variant, and to change the
  stock;
* `products.archive` to archive a product or a variant;
* `inventory.adjust` to change the stock of a variant.

The permission code is a literal in the source file, never a value that came
in with the request. `require_permission` refuses an unknown code at import
time, so a typo cannot become an open door.

These routes sit under `/api/admin/products`, the same prefix the picture
routes already use (`/api/admin/products/{product_id}/images`), so the two
live together and cannot collide.
"""
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.admin import products_service, stock_service
from app.admin.deps import WriteSession, require_permission
from app.admin.product_schemas import (
    CategoryListOut,
    CategoryOptionOut,
    ProductCreateRequest,
    ProductListOut,
    ProductListItemOut,
    ProductOut,
    ProductStateResponse,
    ProductUpdateRequest,
    StockAdjustmentOut,
    StockAdjustmentRequest,
    VariantCreateRequest,
    VariantOut,
    VariantUpdateRequest,
)
from app.admin.service import StaffUser
from app.catalog.util import cloudinary_image_url
from app.config import get_settings

router = APIRouter(prefix="/api/admin/products", tags=["admin-products"])

NO_STORE = "no-store"

ProductId = Annotated[uuid.UUID, "The product"]
VariantId = Annotated[uuid.UUID, "The variant"]


def _variant_out(view: products_service.VariantView) -> VariantOut:
    return VariantOut(
        id=view.id,
        product_id=view.product_id,
        sku=view.sku,
        label=view.label,
        net_weight_g=view.net_weight_g,
        price=float(view.price),
        compare_at_price=float(view.compare_at_price) if view.compare_at_price is not None else None,
        is_active=view.is_active,
        sort_order=view.sort_order,
        is_archived=view.is_archived,
        stock=(
            {
                "on_hand_qty": view.on_hand_qty,
                "available_qty": view.available_qty,
                "low_stock_threshold": view.low_stock_threshold,
            }
            if view.on_hand_qty or view.available_qty or view.low_stock_threshold is not None
            else None
        ),
    )


def _to_out(view: products_service.ProductView, cloud_name: str | None) -> ProductOut:
    from app.admin.product_schemas import ProductImageRefOut

    return ProductOut(
        id=view.id,
        slug=view.slug,
        name_bn=view.name_bn,
        name_en=view.name_en,
        category_id=view.category_id,
        category_name=view.category_name,
        short_description=view.short_description,
        description=view.description,
        ingredients=view.ingredients,
        usage_instructions=view.usage_instructions,
        specifications=view.specifications,
        is_active=view.is_active,
        is_archived=view.is_archived,
        is_featured=view.is_featured,
        is_public=view.is_public,
        seo_title=view.seo_title,
        seo_description=view.seo_description,
        variants=[_variant_out(variant) for variant in view.variants],
        images=[
            ProductImageRefOut(
                id=image.id,
                url=cloudinary_image_url(cloud_name, image.cloudinary_public_id, 400) or "",
                alt_text=image.alt_text,
                sort_order=image.sort_order,
                is_primary=image.is_primary,
            )
            for image in view.images
        ],
        created_at=view.created_at,
        updated_at=view.updated_at,
    )


@router.get("", response_model=ProductListOut)
def list_products(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.view"))],
    search: Annotated[str | None, Query(max_length=255)] = None,
    category_id: Annotated[uuid.UUID | None, Query()] = None,
    include_archived: Annotated[bool, Query()] = True,
    only_active: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProductListOut:
    """Every product, in every state.

    This is not the public catalogue list. The catalogue only shows products
    that are already public, so an admin could never see a draft, an inactive
    product or an archived one with it.
    """
    views, total = products_service.list_products(
        session,
        search=search,
        category_id=category_id,
        include_archived=include_archived,
        only_active=only_active,
        limit=limit,
        offset=offset,
        cloud_name=get_settings().cloudinary_cloud_name,
    )
    response.headers["Cache-Control"] = NO_STORE
    return ProductListOut(
        items=[
            ProductListItemOut(
                id=view.id,
                slug=view.slug,
                name_bn=view.name_bn,
                name_en=view.name_en,
                category_name=view.category_name,
                is_active=view.is_active,
                is_archived=view.is_archived,
                is_featured=view.is_featured,
                is_public=view.is_public,
                variant_count=view.variant_count,
                active_variant_count=view.active_variant_count,
                total_stock=view.total_stock,
                min_price=view.min_price,
                primary_image_url=view.primary_image_url,
                updated_at=view.updated_at,
            )
            for view in views
        ],
        total=total,
    )


@router.get("/categories", response_model=CategoryListOut)
def list_categories(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.view"))],
) -> CategoryListOut:
    """The categories a product may be put in."""
    categories = products_service.list_categories(session)
    response.headers["Cache-Control"] = NO_STORE
    return CategoryListOut(
        items=[
            CategoryOptionOut(
                id=category.id,
                slug=category.slug,
                name_bn=category.name_bn,
                name_en=category.name_en,
            )
            for category in categories
        ]
    )


@router.post("", response_model=ProductOut, status_code=201)
def create_product(
    payload: ProductCreateRequest,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.create"))],
) -> ProductOut:
    """Create one product.

    The product starts inactive. It becomes visible on the storefront when
    it is activated and has at least one active variant.
    """
    view = products_service.create_product(session, actor_staff_id=staff.id, payload=payload)
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view, get_settings().cloudinary_cloud_name)


@router.get("/{product_id}", response_model=ProductOut)
def get_product(
    product_id: ProductId,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.view"))],
) -> ProductOut:
    """One product, with its variants and its pictures."""
    view = products_service.get_product(session, product_id)
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view, get_settings().cloudinary_cloud_name)


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(
    product_id: ProductId,
    payload: ProductUpdateRequest,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.update"))],
) -> ProductOut:
    """Change the editable fields of one product.

    The lifecycle is not touched here: an archived product refuses an
    ordinary edit, so an edit can never bring it back.
    """
    view = products_service.update_product(
        session,
        actor_staff_id=staff.id,
        product_id=product_id,
        payload=payload,
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view, get_settings().cloudinary_cloud_name)


@router.post("/{product_id}/activate", response_model=ProductStateResponse)
def activate_product(
    product_id: ProductId,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.update"))],
) -> ProductStateResponse:
    """Make one product visible on the storefront (if it has an active variant)."""
    view = products_service.set_product_active(
        session,
        actor_staff_id=staff.id,
        product_id=product_id,
        active=True,
    )
    response.headers["Cache-Control"] = NO_STORE
    return ProductStateResponse(product=_to_out(view, get_settings().cloudinary_cloud_name))


@router.post("/{product_id}/deactivate", response_model=ProductStateResponse)
def deactivate_product(
    product_id: ProductId,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.update"))],
) -> ProductStateResponse:
    """Hide one product from the storefront. It stays in the admin."""
    view = products_service.set_product_active(
        session,
        actor_staff_id=staff.id,
        product_id=product_id,
        active=False,
    )
    response.headers["Cache-Control"] = NO_STORE
    return ProductStateResponse(product=_to_out(view, get_settings().cloudinary_cloud_name))


@router.post("/{product_id}/archive", response_model=ProductStateResponse)
def archive_product(
    product_id: ProductId,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.archive"))],
) -> ProductStateResponse:
    """Archive one product and all of its variants.

    Nothing is deleted: orders, lots and movements point at these rows.
    """
    view = products_service.archive_product(session, actor_staff_id=staff.id, product_id=product_id)
    response.headers["Cache-Control"] = NO_STORE
    return ProductStateResponse(product=_to_out(view, get_settings().cloudinary_cloud_name))


@router.post("/{product_id}/variants", response_model=ProductOut, status_code=201)
def create_variant(
    product_id: ProductId,
    payload: VariantCreateRequest,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.create"))],
) -> ProductOut:
    """Add one sellable variant to a product."""
    view = products_service.create_variant(
        session,
        actor_staff_id=staff.id,
        product_id=product_id,
        payload=payload,
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view, get_settings().cloudinary_cloud_name)


@router.patch("/{product_id}/variants/{variant_id}", response_model=ProductOut)
def update_variant(
    product_id: ProductId,
    variant_id: VariantId,
    payload: VariantUpdateRequest,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.update"))],
) -> ProductOut:
    """Change one variant. A price change is written to the price history."""
    view = products_service.update_variant(
        session,
        actor_staff_id=staff.id,
        product_id=product_id,
        variant_id=variant_id,
        payload=payload,
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view, get_settings().cloudinary_cloud_name)


@router.delete("/{product_id}/variants/{variant_id}", response_model=ProductStateResponse)
def archive_variant(
    product_id: ProductId,
    variant_id: VariantId,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("products.archive"))],
) -> ProductStateResponse:
    """Archive one variant. The row is never deleted."""
    view = products_service.archive_variant(
        session,
        actor_staff_id=staff.id,
        product_id=product_id,
        variant_id=variant_id,
    )
    response.headers["Cache-Control"] = NO_STORE
    return ProductStateResponse(product=_to_out(view, get_settings().cloudinary_cloud_name))


@router.post("/{product_id}/variants/{variant_id}/stock-adjustments", response_model=StockAdjustmentOut, status_code=201)
def adjust_stock(
    product_id: ProductId,
    variant_id: VariantId,
    payload: StockAdjustmentRequest,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("inventory.adjust"))],
) -> StockAdjustmentOut:
    """Change the stock of one variant.

    The stock is a FIFO ledger, not a number that can be typed in. Stock
    going in creates a lot; stock going out takes the oldest lots first.
    Every change is written to the ledger with a reason.
    """
    from decimal import Decimal, InvalidOperation

    unit_cost = None
    if payload.unit_cost is not None:
        try:
            unit_cost = Decimal(payload.unit_cost)
        except (InvalidOperation, ValueError) as exc:
            from app.errors import AdminError

            raise AdminError("invalid_price", "The unit cost is not a number.", 422) from exc

    result = stock_service.adjust_stock(
        session,
        actor_staff_id=staff.id,
        variant_id=variant_id,
        quantity=payload.quantity_delta,
        direction=payload.direction,
        reason=payload.reason,
        unit_cost=unit_cost,
    )
    response.headers["Cache-Control"] = NO_STORE
    return StockAdjustmentOut(
        adjustment_id=result.adjustment_id,
        variant_id=result.variant_id,
        quantity_delta=result.quantity_delta,
        on_hand_qty=result.on_hand_qty,
        reason=result.reason,
    )
