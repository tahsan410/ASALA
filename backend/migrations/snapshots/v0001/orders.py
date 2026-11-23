"""Module 4: delivery zones, orders, order items, events, payments, shipments, courier costs."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Computed, Index, Numeric, Sequence, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001.base import Base, CreatedAtMixin, TimestampMixin, fk, one_of, uuid_pk

ORDER_STATUSES = (
    "pending",
    "confirmed",
    "processing",
    "ready_for_dispatch",
    "shipped",
    "out_for_delivery",
    "delivered",
    "cancelled",
    "returned",
    "refunded",
)
PAYMENT_METHODS = ("cod", "bkash", "nagad")
CANCEL_REASONS = (
    "review_expired",
    "customer_request",
    "payment_rejected",
    "out_of_stock",
    "fraud_suspected",
    "other",
)
ORDER_EVENT_TYPES = (
    "placed",
    "payment_submitted",
    "payment_verified",
    "payment_rejected",
    "confirmed",
    "status_changed",
    "hold_expired",
    "attention_flagged",
    "cancelled",
    "reward_released",
    "partial_return_recorded",
    "return_completed",
    "refund_recorded",
)
DISCOUNT_SOURCES = ("reward", "coupon", "benefit", "manual")
PAYMENT_STATUSES = ("awaiting_verification", "verified", "rejected", "expired")
SHIPMENT_STATUSES = ("pending", "assigned", "out_for_delivery", "delivered", "failed", "returned")
OPEN_SHIPMENT_STATUSES = ("pending", "assigned", "out_for_delivery")

order_number_seq = Sequence("order_number_seq", metadata=Base.metadata)


class DeliveryZone(TimestampMixin, Base):
    """Seed (confirmed): BPATC 0, Dhaka City 60, Outside Dhaka 110. All editable by admin."""

    __tablename__ = "delivery_zones"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    charge: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    free_delivery_min_order: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    min_order_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(server_default=text("0"))

    __table_args__ = (CheckConstraint("charge >= 0", name="charge_nonnegative"),)


class DeliveryZoneArea(Base):
    """area NULL means the whole district. An exact (district, area) row wins over the district row."""

    __tablename__ = "delivery_zone_areas"
    id: Mapped[uuid.UUID] = uuid_pk()
    zone_id: Mapped[uuid.UUID] = fk("delivery_zones.id")
    district: Mapped[str]
    area: Mapped[str | None]

    __table_args__ = (
        # NULL-safe uniqueness: a plain UNIQUE (district, area) would allow duplicate district-wide rows
        Index("uq_delivery_zone_areas_area", "district", "area", unique=True, postgresql_where=text("area IS NOT NULL")),
        Index("uq_delivery_zone_areas_district", "district", unique=True, postgresql_where=text("area IS NULL")),
        Index("ix_delivery_zone_areas_zone", "zone_id"),
    )


class Order(TimestampMixin, Base):
    __tablename__ = "orders"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_number: Mapped[str] = mapped_column(unique=True, server_default=text("nextval('order_number_seq')::text"))
    checkout_session_id: Mapped[uuid.UUID] = fk("checkout_sessions.id", unique=True)  # one order per session
    placed_at: Mapped[datetime] = mapped_column(server_default=func.now())  # submission time
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True)

    # contact and shipping snapshots (nullable only after scrubbing)
    contact_name: Mapped[str | None]
    contact_phone: Mapped[str | None]
    contact_email: Mapped[str | None]
    ship_recipient_name: Mapped[str | None]
    ship_phone: Mapped[str | None]
    ship_district: Mapped[str | None]
    ship_area: Mapped[str | None]
    ship_address_line: Mapped[str | None]
    ship_notes: Mapped[str | None]
    contact_scrub_after: Mapped[datetime | None]
    contact_scrubbed_at: Mapped[datetime | None]

    delivery_zone_id: Mapped[uuid.UUID] = fk("delivery_zones.id")
    delivery_zone_name: Mapped[str]

    # money: subtotal is the GROSS product amount before discounts
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    discount_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), server_default=text("0"))
    delivery_charge: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    total: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), Computed("subtotal - discount_total + delivery_charge", persisted=True)
    )
    payment_method: Mapped[str]
    advance_required: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # COD: equals delivery_charge
    balance_due_on_delivery: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), Computed("subtotal - discount_total + delivery_charge - advance_required", persisted=True)
    )

    idempotency_key: Mapped[str] = mapped_column(unique=True)
    request_hash: Mapped[str]
    tracking_token_hash: Mapped[str | None] = mapped_column(unique=True)

    confirmed_at: Mapped[datetime | None]
    confirmed_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    confirmed_via: Mapped[str | None]
    attention_flagged_at: Mapped[datetime | None]
    attention_reason: Mapped[str | None]
    cancelled_at: Mapped[datetime | None]
    cancel_reason_code: Mapped[str | None]
    cancel_note: Mapped[str | None]
    applied_reward_id: Mapped[uuid.UUID | None] = fk("customer_rewards.id", nullable=True)

    __table_args__ = (
        one_of("status", ORDER_STATUSES, "status_valid"),
        one_of("payment_method", PAYMENT_METHODS, "payment_method_valid"),
        CheckConstraint(
            "subtotal >= 0 AND discount_total >= 0 AND delivery_charge >= 0 AND discount_total <= subtotal",
            name="amounts_valid",
        ),
        CheckConstraint(
            "advance_required >= 0 AND advance_required <= subtotal - discount_total + delivery_charge",
            name="advance_within_total",
        ),
        CheckConstraint(
            "contact_scrubbed_at IS NOT NULL OR (contact_name IS NOT NULL AND contact_phone IS NOT NULL"
            " AND ship_recipient_name IS NOT NULL AND ship_phone IS NOT NULL AND ship_address_line IS NOT NULL)",
            name="contact_present_unless_scrubbed",
        ),
        # no order passes 'pending' without a named admin confirming it
        CheckConstraint(
            "status IN ('pending', 'cancelled') OR (confirmed_at IS NOT NULL"
            " AND confirmed_by_staff_id IS NOT NULL AND confirmed_via IS NOT NULL)",
            name="confirmed_by_admin",
        ),
        CheckConstraint("confirmed_via IS NULL OR confirmed_via IN ('hold', 'recheck')", name="confirmed_via_valid"),
        CheckConstraint(
            "attention_reason IS NULL OR attention_reason IN ('review_window_expired')", name="attention_reason_valid"
        ),
        CheckConstraint("attention_flagged_at IS NULL OR status = 'pending'", name="attention_only_while_pending"),
        CheckConstraint(
            "cancel_reason_code IS NULL OR cancel_reason_code IN ("
            + ", ".join(f"'{r}'" for r in CANCEL_REASONS)
            + ")",
            name="cancel_reason_valid",
        ),
        # a zero-advance order (for example BPATC COD) can never be cancelled by review expiry
        CheckConstraint(
            "cancel_reason_code <> 'review_expired' OR advance_required > 0", name="review_expiry_needs_advance"
        ),
        Index("ix_orders_customer_placed", "customer_id", "placed_at"),
        Index("ix_orders_status_placed", "status", "placed_at"),
        Index("ix_orders_contact_phone", "contact_phone"),
        Index("ix_orders_attention", "attention_flagged_at", postgresql_where=text("attention_flagged_at IS NOT NULL")),
    )


class OrderItem(Base):
    """Immutable after submission. Free reward items: normal price plus a FULL discount (source 'reward')."""

    __tablename__ = "order_items"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    product_name: Mapped[str]
    variant_label: Mapped[str]
    sku: Mapped[str]
    net_weight_g: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    quantity: Mapped[int]
    line_discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), server_default=text("0"))
    discount_source: Mapped[str | None]
    line_total: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), Computed("unit_price * quantity - line_discount", persisted=True)
    )

    __table_args__ = (
        UniqueConstraint("order_id", "variant_id", name="uq_order_items_order_variant"),
        CheckConstraint("discount_source IS NULL OR discount_source IN ('reward', 'coupon', 'benefit', 'manual')", name="discount_source_valid"),
        CheckConstraint("unit_price >= 0", name="unit_price_nonnegative"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("line_discount >= 0 AND line_discount <= unit_price * quantity", name="discount_within_gross"),
        CheckConstraint("line_total >= 0", name="line_total_nonnegative"),
        # every discount names exactly one source, so nothing stacks on a line
        CheckConstraint("(line_discount = 0) = (discount_source IS NULL)", name="discount_has_one_source"),
        Index("ix_order_items_order", "order_id"),
    )


class OrderEvent(CreatedAtMixin, Base):
    """Append-only. Payment verification and admin confirmation are separate events."""

    __tablename__ = "order_events"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    event_type: Mapped[str]
    from_status: Mapped[str | None]
    to_status: Mapped[str | None]
    payment_id: Mapped[uuid.UUID | None] = fk("payments.id", nullable=True)
    actor_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    actor_system: Mapped[str | None]
    note: Mapped[str | None]

    __table_args__ = (
        one_of("event_type", ORDER_EVENT_TYPES, "event_type_valid"),
        CheckConstraint("num_nonnulls(actor_staff_id, actor_system) = 1", name="exactly_one_actor"),
        Index("ix_order_events_order_time", "order_id", "created_at"),
    )


class OrderInternalNote(CreatedAtMixin, Base):
    __tablename__ = "order_internal_notes"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    staff_user_id: Mapped[uuid.UUID] = fk("staff_users.id")
    note: Mapped[str]


class Payment(CreatedAtMixin, Base):
    """Only verified payments count. No card data, PINs or secrets are ever stored."""

    __tablename__ = "payments"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    kind: Mapped[str]
    purpose: Mapped[str]
    method: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    status: Mapped[str] = mapped_column(server_default=text("'awaiting_verification'"))
    gateway_txn_id: Mapped[str | None]  # the public TrxID, not a credential
    payer_number_last4: Mapped[str | None]
    verified_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    verified_at: Mapped[datetime | None]
    rejected_reason: Mapped[str | None]
    sales_return_id: Mapped[uuid.UUID | None] = fk("sales_returns.id", nullable=True)  # set on refunds

    __table_args__ = (
        one_of("kind", ("payment", "refund"), "kind_valid"),
        one_of("purpose", ("delivery_charge_advance", "order_total", "cod_balance"), "purpose_valid"),
        one_of("method", PAYMENT_METHODS, "method_valid"),
        one_of("status", PAYMENT_STATUSES, "status_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("payer_number_last4 IS NULL OR length(payer_number_last4) = 4", name="last4_length"),
        # one TrxID can pay only one order
        Index(
            "uq_payments_method_txn",
            "method",
            "gateway_txn_id",
            unique=True,
            postgresql_where=text("gateway_txn_id IS NOT NULL"),
        ),
        Index("ix_payments_order", "order_id"),
    )


class Shipment(TimestampMixin, Base):
    __tablename__ = "shipments"
    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = fk("orders.id")
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    assigned_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    courier_name: Mapped[str | None]
    tracking_ref: Mapped[str | None]
    cod_amount_to_collect: Mapped[Decimal] = mapped_column(Numeric(12, 2), server_default=text("0"))
    cod_collected_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    assigned_at: Mapped[datetime | None]
    delivered_at: Mapped[datetime | None]
    failed_reason: Mapped[str | None]

    __table_args__ = (
        one_of("status", SHIPMENT_STATUSES, "status_valid"),
        CheckConstraint("cod_amount_to_collect >= 0", name="cod_amount_nonnegative"),
        CheckConstraint("cod_collected_amount IS NULL OR cod_collected_amount >= 0", name="cod_collected_nonnegative"),
        # one open shipment per order
        Index(
            "uq_shipments_one_open",
            "order_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'assigned', 'out_for_delivery')"),
        ),
    )


class ShipmentCourierCost(CreatedAtMixin, Base):
    """Courier expenses are tracked separately from product revenue and delivery charges. Append-only."""

    __tablename__ = "shipment_courier_costs"
    id: Mapped[uuid.UUID] = uuid_pk()
    shipment_id: Mapped[uuid.UUID] = fk("shipments.id")
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    paid_on: Mapped[date]
    paid_to: Mapped[str | None]
    payment_method: Mapped[str | None]
    recorded_by_staff_id: Mapped[uuid.UUID] = fk("staff_users.id")
    notes: Mapped[str | None]

    __table_args__ = (CheckConstraint("amount > 0", name="amount_positive"),)
