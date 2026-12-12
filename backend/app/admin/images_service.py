"""Managing the product images.

Two orderings matter here, and both are deliberate:

* **Upload**: the file goes to Cloudinary first, because the database row needs
  the public ID that Cloudinary hands back. If the database write then fails,
  the freshly uploaded asset is destroyed again, so nothing is left behind.

* **Delete**: the database row is deleted and committed **first**, and only then
  is the Cloudinary asset destroyed. The asset is never destroyed while the row
  still points at it, so a storefront image can never break. If the destroy
  fails, the row is already gone and the asset is recorded as an orphan in
  `audit_logs`, where it can be found and cleaned up later
  (see `app.admin.orphan_assets`).

`audit_logs` is append-only, so a failure is recorded by adding a new row, never
by changing an old one.
"""
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.image_validation import ValidatedImage
from app.catalog.util import cloudinary_image_url
from app.cloudinary_client import CloudinaryFailed, destroy_image, upload_image
from app.errors import AdminError
from app.models.catalog import Product, ProductImage

# The width used for the admin preview.
PREVIEW_WIDTH = 400

ACTION_UPLOAD = "product_image.upload"
ACTION_UPDATE = "product_image.update"
ACTION_SET_PRIMARY = "product_image.set_primary"
ACTION_DELETE = "product_image.delete"
ACTION_DESTROY_FAILED = "product_image.asset_destroy_failed"
ACTION_DESTROY_RECOVERED = "product_image.asset_destroy_recovered"
ACTION_UPLOAD_COMPENSATION_FAILED = "product_image.upload_compensation_failed"


@dataclass(frozen=True)
class ImageView:
    """One image as the admin sees it."""

    id: uuid.UUID
    product_id: uuid.UUID
    cloudinary_public_id: str
    url: str | None
    alt_text: str | None
    sort_order: int
    is_primary: bool


def _view(image: ProductImage, cloud_name: str | None) -> ImageView:
    return ImageView(
        id=image.id,
        product_id=image.product_id,
        cloudinary_public_id=image.cloudinary_public_id,
        url=cloudinary_image_url(cloud_name, image.cloudinary_public_id, PREVIEW_WIDTH),
        alt_text=image.alt_text,
        sort_order=image.sort_order,
        is_primary=image.is_primary,
    )


def _get_product(session: Session, product_id: uuid.UUID) -> Product:
    product = session.get(Product, product_id)
    if product is None:
        raise AdminError("product_not_found", "That product does not exist.", 404)
    return product


def _public_id_for(product_id: uuid.UUID) -> str:
    """A public ID made by the server. The uploaded file name is never used."""
    return f"{product_id.hex}_{uuid.uuid4().hex[:12]}"


def list_images(session: Session, product_id: uuid.UUID, cloud_name: str | None) -> list[ImageView]:
    """All images of one product, the primary one first."""
    _get_product(session, product_id)
    rows = session.scalars(
        select(ProductImage)
        .where(ProductImage.product_id == product_id)
        .order_by(ProductImage.is_primary.desc(), ProductImage.sort_order, ProductImage.id)
    ).all()
    return [_view(row, cloud_name) for row in rows]


def _demote_other_primaries(session: Session, product_id: uuid.UUID, keep_id: uuid.UUID) -> None:
    """Only one image may be the primary one (uq_product_images_one_primary).

    The demotion is written to the database before the new primary image is
    marked, because the unique index is checked after every statement. If both
    changes were written at once, the promotion would be applied first and the
    index would refuse it.
    """
    others = session.scalars(
        select(ProductImage).where(
            ProductImage.product_id == product_id,
            ProductImage.is_primary.is_(True),
            ProductImage.id != keep_id,
        )
    ).all()
    for row in others:
        row.is_primary = False
    if others:
        session.flush()


def _record_failed_compensation(
    *,
    public_id: str,
    reason: str,
    actor_staff_id: uuid.UUID | None,
) -> None:
    """Record a compensating destroy that did not work.

    The transaction that held the failed upload has already been rolled back, so
    this audit row is written in a session of its own. If that fails too, the
    error is printed: the orphan is then only known to Cloudinary and
    `find_orphan_assets` cannot see it. Losing the row is still better than
    losing the original error.
    """
    from app.deps import get_session_factory

    try:
        with get_session_factory()() as audit_session:  # a fresh session of its own
            write_audit_log(
                audit_session,
                action=ACTION_UPLOAD_COMPENSATION_FAILED,
                entity_type="product_image",
                actor_staff_id=actor_staff_id,
                actor_type="staff" if actor_staff_id is not None else "system",
                before={"cloudinary_public_id": public_id, "reason": reason},
            )
            audit_session.commit()
    except Exception as exc:  # noqa: BLE001 - the original error must not be masked
        print(f"WARNING: could not write the audit row for the orphan {public_id}: {exc}")


def upload_image_for_product(
    session: Session,
    *,
    product_id: uuid.UUID,
    validated: ValidatedImage,
    alt_text: str | None,
    actor_staff_id: uuid.UUID | None,
    cloud_name: str | None,
) -> ImageView:
    """Upload one image and attach it to the product."""
    product = _get_product(session, product_id)

    public_id = _public_id_for(product.id)
    asset = upload_image(
        validated.data,
        public_id=public_id,
        allowed_formats=[validated.cloudinary_format],
    )

    try:
        next_sort = session.scalar(
            select(ProductImage.sort_order)
            .where(ProductImage.product_id == product.id)
            .order_by(ProductImage.sort_order.desc())
            .limit(1)
        )
        sort_order = 0 if next_sort is None else int(next_sort) + 1

        has_primary = session.scalar(
            select(ProductImage.id).where(
                ProductImage.product_id == product.id, ProductImage.is_primary.is_(True)
            ).limit(1)
        )
        is_primary = has_primary is None

        image = ProductImage(
            product_id=product.id,
            variant_id=None,
            cloudinary_public_id=asset.public_id,
            alt_text=alt_text,
            sort_order=sort_order,
            is_primary=is_primary,
        )
        session.add(image)
        session.flush()

        write_audit_log(
            session,
            action=ACTION_UPLOAD,
            entity_type="product_image",
            actor_staff_id=actor_staff_id,
            entity_id=image.id,
            after={
                "product_id": str(product.id),
                "cloudinary_public_id": asset.public_id,
                "alt_text": alt_text,
                "sort_order": sort_order,
                "is_primary": is_primary,
                "width": asset.width,
                "height": asset.height,
                "bytes": asset.bytes,
            },
        )
        session.commit()
    except Exception:
        session.rollback()
        # The asset exists but the row does not. Remove the asset so nothing is
        # left behind in Cloudinary.
        try:
            destroy_image(asset.public_id)
        except CloudinaryFailed as exc:
            # The asset is now an orphan. It must be written down, or it can never
            # be found by the orphan cleanup.
            _record_failed_compensation(
                public_id=asset.public_id,
                reason=f"cloudinary_error: {type(exc).__name__}",
                actor_staff_id=actor_staff_id,
            )
        raise

    return _view(image, cloud_name)


def update_image(
    session: Session,
    *,
    product_id: uuid.UUID,
    image_id: uuid.UUID,
    alt_text: str | None = None,
    sort_order: int | None = None,
    is_primary: bool | None = None,
    actor_staff_id: uuid.UUID | None,
    cloud_name: str | None,
) -> ImageView:
    """Change the alt text, the order or the primary flag of one image."""
    _get_product(session, product_id)
    image = session.get(ProductImage, image_id)
    if image is None or image.product_id != product_id:
        raise AdminError("image_not_found", "That image does not exist.", 404)

    before = {
        "cloudinary_public_id": image.cloudinary_public_id,
        "alt_text": image.alt_text,
        "sort_order": image.sort_order,
        "is_primary": image.is_primary,
    }
    after = dict(before)
    action = ACTION_UPDATE

    if alt_text is not None:
        image.alt_text = alt_text
        after["alt_text"] = alt_text
    if sort_order is not None:
        image.sort_order = sort_order
        after["sort_order"] = sort_order
    if is_primary is not None:
        if is_primary:
            _demote_other_primaries(session, product_id, image.id)
            image.is_primary = True
            after["is_primary"] = True
            action = ACTION_SET_PRIMARY
        else:
            # The primary image cannot be removed while it is the only one.
            others = session.scalar(
                select(ProductImage.id)
                .where(ProductImage.product_id == product_id, ProductImage.id != image.id)
                .limit(1)
            )
            if others is None:
                raise AdminError("image_is_last_primary", "The last primary image cannot be unset.")
            image.is_primary = False
            after["is_primary"] = False
            action = ACTION_SET_PRIMARY

    write_audit_log(
        session,
        action=action,
        entity_type="product_image",
        actor_staff_id=actor_staff_id,
        entity_id=image.id,
        before=before,
        after=after,
    )
    session.commit()
    return _view(image, cloud_name)


def delete_image(
    session: Session,
    *,
    product_id: uuid.UUID,
    image_id: uuid.UUID,
    actor_staff_id: uuid.UUID | None,
) -> uuid.UUID:
    """Delete the row, commit it, and only then remove the Cloudinary asset.

    Returns the deleted image id.
    """
    _get_product(session, product_id)
    image = session.get(ProductImage, image_id)
    if image is None or image.product_id != product_id:
        raise AdminError("image_not_found", "That image does not exist.", 404)

    public_id = image.cloudinary_public_id
    before = {
        "product_id": str(product_id),
        "cloudinary_public_id": public_id,
        "alt_text": image.alt_text,
        "sort_order": image.sort_order,
        "is_primary": image.is_primary,
    }

    session.delete(image)
    write_audit_log(
        session,
        action=ACTION_DELETE,
        entity_type="product_image",
        actor_staff_id=actor_staff_id,
        entity_id=image_id,
        before=before,
        after=None,
    )
    # The row is gone from the database before the asset is touched.
    session.commit()

    try:
        destroy_image(public_id)
    except CloudinaryFailed:
        # The row is gone but the asset is still in Cloudinary. Record it so it
        # can be found and cleaned up later.
        write_audit_log(
            session,
            action=ACTION_DESTROY_FAILED,
            entity_type="product_image",
            actor_staff_id=actor_staff_id,
            entity_id=image_id,
            before={"cloudinary_public_id": public_id, "reason": "cloudinary_error"},
            after=None,
        )
        session.commit()

    return image_id
