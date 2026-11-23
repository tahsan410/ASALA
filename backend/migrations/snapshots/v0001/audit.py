"""Audit logs and settings."""
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Index, func
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001.base import Base, fk, one_of, uuid_pk


class AuditLog(Base):
    """Append-only. Never log passwords, hashes, tokens or MFA secrets; mask phone numbers.
    Retention: 2 years, removed only by the guarded retention function."""

    __tablename__ = "audit_logs"
    id: Mapped[uuid.UUID] = uuid_pk()
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    actor_type: Mapped[str]
    actor_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    actor_customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True)
    action: Mapped[str]
    entity_type: Mapped[str]
    entity_id: Mapped[uuid.UUID | None]
    before: Mapped[dict[str, Any] | None]
    after: Mapped[dict[str, Any] | None]
    request_id: Mapped[str | None]
    ip: Mapped[str | None] = mapped_column(INET)

    __table_args__ = (
        one_of("actor_type", ("staff", "customer", "system"), "actor_type_valid"),
        Index("ix_audit_logs_time", "occurred_at"),
        Index("ix_audit_logs_entity", "entity_type", "entity_id"),
        Index("ix_audit_logs_actor_staff_time", "actor_staff_id", "occurred_at"),
    )


class AppSetting(Base):
    """Configurable values only; never secrets. Seeded later (checkout_hold_minutes = 30,
    order_review_hold_minutes = 720, reward_expiry_days = 90, reward_min_margin_percent = 15, ...)."""

    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
