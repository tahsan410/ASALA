"""Module 3: production costing, FIFO lots, stock levels, adjustments and movements."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Numeric, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001.base import Base, CreatedAtMixin, TimestampMixin, fk, one_of, uuid_pk

BATCH_STATUSES = ("draft", "approved", "cancelled")
LOT_SOURCES = ("production", "opening_balance", "adjustment_in", "return")
MOVEMENT_TYPES = (
    "production_in",
    "opening_balance",
    "sale_out",
    "return_in",
    "damage_out",
    "write_off",
    "adjustment_in",
    "adjustment_out",
)


class ProductionBatch(TimestampMixin, Base):
    __tablename__ = "production_batches"
    id: Mapped[uuid.UUID] = uuid_pk()
    batch_code: Mapped[str] = mapped_column(unique=True)
    product_id: Mapped[uuid.UUID] = fk("products.id")
    produced_on: Mapped[date]
    status: Mapped[str] = mapped_column(server_default=text("'draft'"))
    cost_allocation_method: Mapped[str] = mapped_column(server_default=text("'by_weight'"))
    total_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # frozen at approval
    total_weight_g: Mapped[int | None] = mapped_column(BigInteger)  # frozen at approval
    notes: Mapped[str | None]
    created_by_staff_id: Mapped[uuid.UUID] = fk("staff_users.id")
    approved_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    approved_at: Mapped[datetime | None]

    __table_args__ = (
        one_of("status", BATCH_STATUSES, "status_valid"),
        one_of("cost_allocation_method", ("by_weight",), "allocation_method_valid"),
        CheckConstraint(
            "status <> 'approved' OR (total_cost IS NOT NULL AND total_weight_g IS NOT NULL"
            " AND approved_by_staff_id IS NOT NULL AND approved_at IS NOT NULL)",
            name="approved_is_frozen",
        ),
        CheckConstraint(
            "(total_cost IS NULL OR total_cost >= 0) AND (total_weight_g IS NULL OR total_weight_g > 0)",
            name="totals_valid",
        ),
    )


class ProductionExpenseCategory(Base):
    __tablename__ = "production_expense_categories"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(unique=True)
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))


class ProductionBatchExpense(CreatedAtMixin, Base):
    """Locked once the batch is approved (service rule)."""

    __tablename__ = "production_batch_expenses"
    id: Mapped[uuid.UUID] = uuid_pk()
    batch_id: Mapped[uuid.UUID] = fk("production_batches.id")
    category_id: Mapped[uuid.UUID] = fk("production_expense_categories.id")
    description: Mapped[str | None]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    incurred_on: Mapped[date]
    recorded_by_staff_id: Mapped[uuid.UUID] = fk("staff_users.id")

    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount_nonnegative"),
        Index("ix_production_batch_expenses_batch", "batch_id"),
    )


class ProductionBatchOutput(Base):
    """Allocated costs are filled at approval: last output (by SKU) takes the cent remainder."""

    __tablename__ = "production_batch_outputs"
    id: Mapped[uuid.UUID] = uuid_pk()
    batch_id: Mapped[uuid.UUID] = fk("production_batches.id")
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    quantity_produced: Mapped[int]
    unit_weight_g: Mapped[int]
    allocated_unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    allocated_total_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

    __table_args__ = (
        UniqueConstraint("batch_id", "variant_id", name="uq_production_batch_outputs_batch_variant"),
        CheckConstraint("quantity_produced > 0", name="quantity_positive"),
        CheckConstraint("unit_weight_g > 0", name="unit_weight_positive"),
        CheckConstraint(
            "(allocated_unit_cost IS NULL OR allocated_unit_cost >= 0)"
            " AND (allocated_total_cost IS NULL OR allocated_total_cost >= 0)",
            name="allocated_costs_nonnegative",
        ),
        CheckConstraint(
            "(allocated_unit_cost IS NULL) = (allocated_total_cost IS NULL)", name="allocated_costs_together"
        ),
    )


class InventoryLot(Base):
    """One lot = one batch output (or return) of one variant, with its own exact cost."""

    __tablename__ = "inventory_lots"
    id: Mapped[uuid.UUID] = uuid_pk()
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    production_batch_output_id: Mapped[uuid.UUID | None] = fk(
        "production_batch_outputs.id", nullable=True, unique=True  # a batch output creates stock once
    )
    source_type: Mapped[str]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())  # FIFO key
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    total_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # authoritative figure
    cost_remaining: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    quantity_received: Mapped[int]
    quantity_remaining: Mapped[int]
    expires_on: Mapped[date | None]

    __table_args__ = (
        one_of("source_type", LOT_SOURCES, "source_type_valid"),
        CheckConstraint("quantity_received > 0", name="quantity_received_positive"),
        CheckConstraint("unit_cost >= 0 AND total_cost >= 0", name="costs_nonnegative"),
        CheckConstraint(
            "quantity_remaining >= 0 AND quantity_remaining <= quantity_received", name="quantity_remaining_range"
        ),
        CheckConstraint("cost_remaining >= 0 AND cost_remaining <= total_cost", name="cost_remaining_range"),
        CheckConstraint("quantity_remaining > 0 OR cost_remaining = 0", name="empty_lot_holds_no_cost"),
        CheckConstraint(
            "quantity_remaining < quantity_received OR cost_remaining = total_cost",
            name="untouched_lot_holds_full_cost",
        ),
        CheckConstraint(
            "ABS(total_cost - unit_cost * quantity_received) <= quantity_received * 0.00005 + 0.005",
            name="unit_and_total_cost_agree",
        ),
        CheckConstraint(
            "(source_type = 'production') = (production_batch_output_id IS NOT NULL)",
            name="production_lot_has_output",
        ),
        Index("ix_inventory_lots_fifo", "variant_id", "received_at", "id", postgresql_where=text("quantity_remaining > 0")),
    )


class StockLevel(Base):
    """Lock anchor and counter: on_hand_qty always equals SUM(inventory_lots.quantity_remaining)."""

    __tablename__ = "stock_levels"
    variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_variants.id", ondelete="RESTRICT"), primary_key=True
    )
    on_hand_qty: Mapped[int] = mapped_column(server_default=text("0"))
    low_stock_threshold: Mapped[int | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("on_hand_qty >= 0", name="on_hand_nonnegative"),
        CheckConstraint("low_stock_threshold IS NULL OR low_stock_threshold >= 0", name="threshold_nonnegative"),
    )


class StockAdjustment(CreatedAtMixin, Base):
    """Every adjustment has a reason and a reference for its stock movement."""

    __tablename__ = "stock_adjustments"
    id: Mapped[uuid.UUID] = uuid_pk()
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    lot_id: Mapped[uuid.UUID | None] = fk("inventory_lots.id", nullable=True)
    quantity_delta: Mapped[int]
    reason: Mapped[str]
    requested_by_staff_id: Mapped[uuid.UUID] = fk("staff_users.id")
    approved_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)

    __table_args__ = (
        CheckConstraint("quantity_delta <> 0", name="delta_nonzero"),
        CheckConstraint("length(reason) > 0", name="reason_present"),
    )


class StockMovement(CreatedAtMixin, Base):
    """Append-only ledger. Nothing silently overwrites stock."""

    __tablename__ = "stock_movements"
    id: Mapped[uuid.UUID] = uuid_pk()
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    lot_id: Mapped[uuid.UUID | None] = fk("inventory_lots.id", nullable=True)
    movement_type: Mapped[str]
    quantity_delta: Mapped[int]
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    reference_type: Mapped[str]  # NOT NULL: part of the duplicate-protection keys
    reference_id: Mapped[uuid.UUID]  # NOT NULL
    reason: Mapped[str | None]
    actor_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    actor_system: Mapped[str | None]

    __table_args__ = (
        one_of("movement_type", MOVEMENT_TYPES, "movement_type_valid"),
        CheckConstraint("quantity_delta <> 0", name="delta_nonzero"),
        CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="unit_cost_nonnegative"),
        CheckConstraint("num_nonnulls(actor_staff_id, actor_system) = 1", name="exactly_one_actor"),
        # NULL-safe duplicate protection: two partial unique indexes instead of one composite key.
        Index(
            "uq_stock_movements_ref_lot",
            "movement_type",
            "reference_type",
            "reference_id",
            "lot_id",
            unique=True,
            postgresql_where=text("lot_id IS NOT NULL"),
        ),
        Index(
            "uq_stock_movements_ref_nolot",
            "movement_type",
            "reference_type",
            "reference_id",
            unique=True,
            postgresql_where=text("lot_id IS NULL"),
        ),
        Index("ix_stock_movements_variant_time", "variant_id", "created_at"),
    )
