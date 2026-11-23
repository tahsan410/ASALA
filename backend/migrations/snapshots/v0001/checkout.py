"""Checkout sessions, temporary stock holds and confirmed reservations (docs section 5.3).

Holds expire (expires_at NOT NULL). Reservations have NO expiry column on purpose:
a confirmed reservation can never expire automatically.
"""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, func, text
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001.base import Base, fk, one_of, uuid_pk

CHECKOUT_STATUSES = ("open", "submitted", "expired", "abandoned")
HOLD_PHASES = ("checkout", "review")
HOLD_STATUSES = ("active", "converted", "released", "expired")
RESERVATION_STATUSES = ("active", "consumed", "released")


class CheckoutSession(Base):
    __tablename__ = "checkout_sessions"
    id: Mapped[uuid.UUID] = uuid_pk()
    customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True)
    session_token_hash: Mapped[str] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    submitted_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("status", CHECKOUT_STATUSES, "status_valid"),
        CheckConstraint("status <> 'submitted' OR submitted_at IS NOT NULL", name="submitted_has_time"),
        Index("ix_checkout_sessions_created", "created_at"),
    )


class StockHold(Base):
    """Checkout phase: 30 minutes, before submission. Review phase: 12 hours, after submission."""

    __tablename__ = "stock_holds"
    id: Mapped[uuid.UUID] = uuid_pk()
    checkout_session_id: Mapped[uuid.UUID] = fk("checkout_sessions.id")
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    quantity: Mapped[int]
    phase: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    expires_at: Mapped[datetime]  # NOT NULL: holds always expire
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True)
    order_item_id: Mapped[uuid.UUID | None] = fk("order_items.id", nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    submitted_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("phase", HOLD_PHASES, "phase_valid"),
        one_of("status", HOLD_STATUSES, "status_valid"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "(phase = 'checkout' AND order_id IS NULL AND order_item_id IS NULL AND submitted_at IS NULL)"
            " OR (phase = 'review' AND order_id IS NOT NULL AND order_item_id IS NOT NULL"
            " AND submitted_at IS NOT NULL)",
            name="phase_consistent",
        ),
        CheckConstraint("status <> 'converted' OR phase = 'review'", name="converted_is_review"),
        # one ACTIVE hold per session and variant; expired rows stay as history so a fresh hold can be inserted
        Index(
            "uq_stock_holds_active_session_variant",
            "checkout_session_id",
            "variant_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "uq_stock_holds_order_item",
            "order_item_id",
            unique=True,
            postgresql_where=text("order_item_id IS NOT NULL"),
        ),
        Index("ix_stock_holds_availability", "variant_id", postgresql_where=text("status = 'active'")),
        Index("ix_stock_holds_sweep", "expires_at", postgresql_where=text("status = 'active'")),
        Index("ix_stock_holds_session", "checkout_session_id"),
    )


class StockReservation(Base):
    """Created when an admin confirms an order. No expiry column by design."""

    __tablename__ = "stock_reservations"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    order_item_id: Mapped[uuid.UUID] = fk("order_items.id", unique=True)
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    quantity: Mapped[int]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    ended_at: Mapped[datetime | None]
    release_reason: Mapped[str | None]

    __table_args__ = (
        one_of("status", RESERVATION_STATUSES, "status_valid"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        Index("ix_stock_reservations_availability", "variant_id", postgresql_where=text("status = 'active'")),
        Index("ix_stock_reservations_order", "order_id"),
    )
