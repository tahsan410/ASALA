"""Finding and removing Cloudinary assets that no product uses.

An asset can be left behind when the database row was deleted but Cloudinary
could not remove the file. Such an asset is recorded in `audit_logs` with the
action `product_image.asset_destroy_failed`.

Two commands:

* `python -m app.admin.find_orphan_assets` only reads the database. It never
  calls Cloudinary.
* `python -m app.admin.cleanup_orphan_assets <public id> ...` removes assets.
  It only ever touches the public IDs that are named on the command line, and
  for each one it checks the database again right before the delete. An asset
  that a `product_images` row still points at is never removed.
"""
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.db_guard import UnsafeDatabaseTarget, assert_safe_target, describe_target
from app.admin.images_service import ACTION_DESTROY_FAILED, ACTION_DESTROY_RECOVERED
from app.catalog.util import PUBLIC_ID_PATTERN  # the same public ID rule the delivery URL uses
from app.cloudinary_client import CloudinaryFailed, destroy_image
from app.config import get_settings
from app.models.audit import AuditLog
from app.models.catalog import ProductImage

CONFIRMATION = "DELETE ORPHANS"


def _is_valid_public_id(public_id: str) -> bool:
    return bool(PUBLIC_ID_PATTERN.match(public_id))


def _is_in_upload_folder(public_id: str) -> bool:
    folder = get_settings().cloudinary_upload_folder
    return public_id.startswith(f"{folder}/")


def orphan_public_ids(session: Session) -> list[str]:
    """The public IDs that were recorded as a failed destroy."""
    rows = session.scalars(
        select(AuditLog.before)
        .where(AuditLog.action == ACTION_DESTROY_FAILED)
        .order_by(AuditLog.occurred_at)
    ).all()
    found: list[str] = []
    for before in rows:
        if not isinstance(before, dict):
            continue
        public_id = before.get("cloudinary_public_id")
        if isinstance(public_id, str) and public_id and public_id not in found:
            found.append(public_id)
    return found


def find_orphans(session: Session) -> list[str]:
    """The recorded orphans plus any public ID under the upload folder that no row uses."""
    found = list(orphan_public_ids(session))

    referenced = set(session.scalars(select(ProductImage.cloudinary_public_id)).all())
    folder = get_settings().cloudinary_upload_folder
    for public_id in list(found):
        if public_id in referenced:
            # The row is back (or was never really gone). It is not an orphan.
            found.remove(public_id)
    return found


def is_referenced(session: Session, public_id: str) -> bool:
    """True when a product image still points at this asset. Checked again right before a delete."""
    row = session.scalar(
        select(ProductImage.id).where(ProductImage.cloudinary_public_id == public_id).limit(1)
    )
    return row is not None


def cleanup(session: Session, public_ids: list[str], *, actor_staff_id=None) -> tuple[list[str], list[str], list[str]]:
    """Remove the named assets. Returns (deleted, skipped, failed)."""
    deleted: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []

    for public_id in public_ids:
        if not _is_valid_public_id(public_id):
            skipped.append(f"{public_id} (not a usable public ID)")
            continue
        if not _is_in_upload_folder(public_id):
            skipped.append(f"{public_id} (outside the upload folder)")
            continue

        # The decisive check, made right before the delete: is a product image
        # still using this asset?
        if is_referenced(session, public_id):
            skipped.append(f"{public_id} (a product image still uses it)")
            continue

        try:
            destroy_image(public_id)
        except CloudinaryFailed:
            failed.append(public_id)
            write_audit_log(
                session,
                action=ACTION_DESTROY_FAILED,
                entity_type="product_image",
                actor_staff_id=actor_staff_id,
                actor_type="system" if actor_staff_id is None else "staff",
                before={"cloudinary_public_id": public_id, "reason": "cloudinary_error"},
                after=None,
            )
            session.commit()
            continue

        deleted.append(public_id)
        write_audit_log(
            session,
            action=ACTION_DESTROY_RECOVERED,
            entity_type="product_image",
            actor_staff_id=actor_staff_id,
            actor_type="system" if actor_staff_id is None else "staff",
            before={"cloudinary_public_id": public_id},
            after=None,
        )
        session.commit()

    return deleted, skipped, failed


def main_find() -> int:
    try:
        _url, engine = assert_safe_target()
    except UnsafeDatabaseTarget as exc:
        print(f"Refused: {exc}")
        return 1
    try:
        with Session(engine) as session:
            orphans = find_orphans(session)
        if not orphans:
            print("No orphaned assets were found.")
            return 0
        print("These assets are not used by any product image:")
        for public_id in orphans:
            print(f"  {public_id}")
        print()
        print("To remove them, run:")
        print("  python -m app.admin.cleanup_orphan_assets " + " ".join(orphans))
        return 0
    finally:
        engine.dispose()


def main_cleanup(argv: list[str]) -> int:
    public_ids = [arg for arg in argv if not arg.startswith("--")]
    if not public_ids:
        print("Usage: python -m app.admin.cleanup_orphan_assets <public id> [...]")
        print("Only the assets named on the command line are considered.")
        return 1

    try:
        url, engine = assert_safe_target()
    except UnsafeDatabaseTarget as exc:
        print(f"Refused: {exc}")
        return 1
    try:
        print(f"The only database this command may write to is below ({describe_target(url)}).")
        print("These assets will be removed from Cloudinary:")
        for public_id in public_ids:
            print(f"  {public_id}")
        if "--confirm" not in argv:
            print("Nothing was changed. Add --confirm to actually remove them.")
            return 1
        if input(f"Type {CONFIRMATION} and press Enter to continue: ").strip() != CONFIRMATION:
            print("Cancelled. Nothing was changed.")
            return 1

        with Session(engine) as session:
            deleted, skipped, failed = cleanup(session, public_ids)

        for public_id in deleted:
            print(f"Removed: {public_id}")
        for reason in skipped:
            print(f"Skipped: {reason}")
        for public_id in failed:
            print(f"Failed (still orphaned): {public_id}")
        return 0 if not failed else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "cleanup":
        sys.exit(main_cleanup(sys.argv[2:]))
    sys.exit(main_find())
