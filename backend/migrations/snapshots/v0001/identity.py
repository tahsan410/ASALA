"""Module 1: customers, staff, roles, permissions, addresses, authentication support."""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001.base import ArchivableMixin, Base, CreatedAtMixin, TimestampMixin, fk, one_of, uuid_pk

CUSTOMER_STATUSES = ("active", "blocked", "erased")
STAFF_STATUSES = ("active", "disabled")


class Customer(TimestampMixin, Base):
    """A row with password_hash NULL is a contact-only record (e.g. an offline customer)."""

    __tablename__ = "customers"
    id: Mapped[uuid.UUID] = uuid_pk()
    phone: Mapped[str | None] = mapped_column(unique=True)  # NULL only for erased customers
    email: Mapped[str | None]
    full_name: Mapped[str]
    password_hash: Mapped[str | None]  # Argon2id
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    phone_verified_at: Mapped[datetime | None]
    email_verified_at: Mapped[datetime | None]
    privacy_consent_at: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    erased_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("status", CUSTOMER_STATUSES, "status_valid"),
        CheckConstraint(
            "(status = 'erased' AND phone IS NULL AND email IS NULL AND password_hash IS NULL)"
            " OR (status <> 'erased' AND phone IS NOT NULL)",
            name="erased_consistency",
        ),
        CheckConstraint("phone IS NULL OR phone ~ '^\\+[0-9]{8,15}$'", name="phone_format"),
    )


Index(
    "uq_customers_email_lower",
    func.lower(Customer.email),
    unique=True,
    postgresql_where=Customer.email.is_not(None),
)


class CustomerAddress(TimestampMixin, ArchivableMixin, Base):
    __tablename__ = "customer_addresses"
    id: Mapped[uuid.UUID] = uuid_pk()
    customer_id: Mapped[uuid.UUID] = fk("customers.id", ondelete="CASCADE")
    label: Mapped[str | None]
    recipient_name: Mapped[str]
    phone: Mapped[str]
    district: Mapped[str]
    area: Mapped[str | None]
    address_line: Mapped[str]
    notes: Mapped[str | None]
    is_default: Mapped[bool] = mapped_column(server_default=text("false"))

    __table_args__ = (
        Index("ix_customer_addresses_customer", "customer_id"),
        Index(
            "uq_customer_addresses_one_default",
            "customer_id",
            unique=True,
            postgresql_where=text("is_default AND deleted_at IS NULL"),
        ),
    )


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
        one_of("status", STAFF_STATUSES, "status_valid"),
        CheckConstraint("failed_login_count >= 0", name="failed_login_count_nonnegative"),
    )


Index("uq_staff_users_email_lower", func.lower(StaffUser.email), unique=True)


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    is_system: Mapped[bool] = mapped_column(server_default=text("false"))


class Permission(Base):
    __tablename__ = "permissions"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(unique=True)
    description: Mapped[str | None]


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True
    )


class StaffUserRole(Base):
    __tablename__ = "staff_user_roles"
    staff_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("staff_users.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)


class StaffMfaCredential(Base):
    __tablename__ = "staff_mfa_credentials"
    staff_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("staff_users.id", ondelete="RESTRICT"), primary_key=True
    )
    totp_secret_encrypted: Mapped[bytes] = mapped_column(LargeBinary)  # encrypted with a server-side key
    enabled_at: Mapped[datetime | None]


class StaffRecoveryCode(Base):
    __tablename__ = "staff_recovery_codes"
    id: Mapped[uuid.UUID] = uuid_pk()
    staff_user_id: Mapped[uuid.UUID] = fk("staff_users.id")
    code_hash: Mapped[str]
    used_at: Mapped[datetime | None]


class AuthSession(CreatedAtMixin, Base):
    """Only a hash of the refresh token is stored."""

    __tablename__ = "auth_sessions"
    id: Mapped[uuid.UUID] = uuid_pk()
    customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True)
    staff_user_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    refresh_token_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    user_agent: Mapped[str | None]

    __table_args__ = (
        CheckConstraint("num_nonnulls(customer_id, staff_user_id) = 1", name="exactly_one_subject"),
    )


class OneTimeToken(CreatedAtMixin, Base):
    """Single use: UPDATE ... SET used_at = now() WHERE used_at IS NULL AND expires_at > now()."""

    __tablename__ = "one_time_tokens"
    id: Mapped[uuid.UUID] = uuid_pk()
    purpose: Mapped[str]
    customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True)
    staff_user_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    token_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("purpose", ("password_reset", "verification"), "purpose_valid"),
        CheckConstraint("num_nonnulls(customer_id, staff_user_id) = 1", name="exactly_one_subject"),
    )


class LoginAttempt(CreatedAtMixin, Base):
    """Retention: 90 days. Used for rate limiting without Redis."""

    __tablename__ = "login_attempts"
    id: Mapped[uuid.UUID] = uuid_pk()
    subject_kind: Mapped[str]
    identifier_hash: Mapped[str]
    ip: Mapped[str | None] = mapped_column(INET)
    succeeded: Mapped[bool]

    __table_args__ = (
        one_of("subject_kind", ("customer", "staff"), "subject_kind_valid"),
        Index("ix_login_attempts_identifier_time", "identifier_hash", "created_at"),
    )
