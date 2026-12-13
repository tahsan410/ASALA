"""Admin product-image endpoints.

Every route needs a signed-in staff member that holds the permission it needs:
`media.view` to look, `media.upload` to add, `media.update` to change and
`media.delete` to remove. There is no public upload or delete endpoint
anywhere in this application.
"""
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile

from app.admin import images_service
from app.admin.deps import WriteSession, require_permission
from app.admin.service import StaffUser
from app.admin.image_validation import ImageRejected, validate_image
from app.admin.schemas import AdminImageList, AdminImageOut, ImageDeleteResponse, ImageUpdateRequest
from app.config import get_settings
from app.errors import AdminError

router = APIRouter(prefix="/api/admin/products", tags=["admin-images"])

NO_STORE = "no-store"

ProductId = Annotated[uuid.UUID, "The product the images belong to"]
ImageId = Annotated[uuid.UUID, "The image to change"]


def _to_out(view: images_service.ImageView) -> AdminImageOut:
    return AdminImageOut(
        id=view.id,
        product_id=view.product_id,
        cloudinary_public_id=view.cloudinary_public_id,
        url=view.url or "",
        alt_text=view.alt_text,
        sort_order=view.sort_order,
        is_primary=view.is_primary,
    )


@router.get("/{product_id}/images", response_model=AdminImageList)
def list_images(
    product_id: ProductId,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("media.view"))],
) -> AdminImageList:
    """The images of one product."""
    views = images_service.list_images(session, product_id, get_settings().cloudinary_cloud_name)
    response.headers["Cache-Control"] = NO_STORE
    return AdminImageList(items=[_to_out(view) for view in views])


@router.post("/{product_id}/images", response_model=AdminImageOut, status_code=201)
async def upload_image(
    product_id: ProductId,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("media.upload"))],
    file: Annotated[UploadFile, File(description="The product picture (JPEG, PNG or WEBP)")],
    alt_text: Annotated[str | None, Form(max_length=500)] = None,
) -> AdminImageOut:
    """Upload one product picture."""
    data = await file.read()
    try:
        validated = validate_image(data)
    except ImageRejected as exc:
        raise AdminError(exc.code, exc.message, 415) from None

    view = images_service.upload_image_for_product(
        session,
        product_id=product_id,
        validated=validated,
        alt_text=alt_text,
        actor_staff_id=staff.id,
        cloud_name=get_settings().cloudinary_cloud_name,
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view)


@router.patch("/{product_id}/images/{image_id}", response_model=AdminImageOut)
def update_image(
    product_id: ProductId,
    image_id: ImageId,
    payload: ImageUpdateRequest,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("media.update"))],
) -> AdminImageOut:
    """Change the alt text, the order or the primary flag of one image."""
    view = images_service.update_image(
        session,
        product_id=product_id,
        image_id=image_id,
        alt_text=payload.alt_text,
        sort_order=payload.sort_order,
        is_primary=payload.is_primary,
        actor_staff_id=staff.id,
        cloud_name=get_settings().cloudinary_cloud_name,
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view)


@router.delete("/{product_id}/images/{image_id}", response_model=ImageDeleteResponse)
def delete_image(
    product_id: ProductId,
    image_id: ImageId,
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("media.delete"))],
) -> ImageDeleteResponse:
    """Delete one image.

    The database row is removed first and committed; only then is the Cloudinary
    asset destroyed. If Cloudinary refuses, the asset is recorded as an orphan.
    """
    deleted = images_service.delete_image(
        session,
        product_id=product_id,
        image_id=image_id,
        actor_staff_id=staff.id,
    )
    response.headers["Cache-Control"] = NO_STORE
    return ImageDeleteResponse(ok=True, deleted_image_id=deleted)
