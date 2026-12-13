"""Module 1 as of revision 0004_rbac: staff, roles, permissions, the single Owner.

This is the v0001 identity module with two changes, and nothing else:

1. `staff_users.status` may also be 'suspended'. The check grows; the existing
   'active' and 'disabled' rows are untouched.
2. Two tables are added: `staff_permissions` (the explicit per-staff grants)
   and `asala_owner_holder` (the one row that names the Owner).

Everything else is the v0001 table, copied as it is, so the frozen snapshot
stays in step with the reviewed migration by construction.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001 import metadata as v0001_metadata
from migrations.snapshots.v0004.base import Base, TimestampMixin, fk, uuid_pk

STAFF_STATUSES = ("active", "suspended", "disabled")


def _copy_unchanged_v0001_tables() -> None:
    """Copy every v0001 table into this snapshot's own MetaData.

    The copy keeps the reviewed columns, constraints and indexes. `staff_users`
    is the one table that changed, so it is left out here and declared below.
    """
    for name, table in v0001_metadata.tables.items():
        if name == "staff_users":
            continue
        table.to_metadata(Base.metadata)


_copy_unchanged_v0001_tables()


class StaffUser(TimestampMixin, Base):
    """Staff are disabled, never deleted."""

    __tablename__ = "staff_users"
    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str]
    full_name: Mapped[str]
    password_hash: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    failed_login_count: Mapped[int] = mapped_column(server_default=text("0"))
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    created_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('active', 'suspended', 'disabled')", name="status_valid"),
        CheckConstraint("failed_login_count >= 0", name="failed_login_count_nonnegative"),
    )


Index("uq_staff_users_email_lower", func.lower(StaffUser.email), unique=True)


class StaffPermission(Base):
    """One explicit permission, granted to one staff member.

    `permission_id` is ON DELETE RESTRICT: a permission that is in use cannot be
    deleted, so a granted access can never disappear silently.
    """

    __tablename__ = "staff_permissions"
    staff_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("staff_users.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("permissions.id", ondelete="RESTRICT"), primary_key=True
    )
    granted_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    granted_at: Mapped[datetime] = mapped_column(server_default=func.now())


class OwnerHolder(Base):
    """The one row that names the Owner.

    The primary key is a constant boolean with a CHECK, so a second row cannot
    be inserted.
    """

    __tablename__ = "asala_owner_holder"
    id: Mapped[bool] = mapped_column(primary_key=True, server_default=text("true"), default=True)
    staff_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("staff_users.id", ondelete="RESTRICT"), unique=True, nullable=False
    )
    designated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    designated_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)

    __table_args__ = (CheckConstraint("id", name="single_row"),)
