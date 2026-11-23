"""Sales, cost allocations, returns and the ledger (designed in docs section 7).

Three money streams are kept apart: product sales revenue, delivery charges collected
(its own ledger account) and courier expenses (shipment_courier_costs). Never summed together.
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from migrations.snapshots.v0001.base import Base, CreatedAtMixin, fk, one_of, uuid_pk


class Sale(CreatedAtMixin, Base):
    """One sale per order (UNIQUE order_id, NULL for offline sales). Never edited or deleted."""

    __tablename__ = "sales"
    id: Mapped[uuid.UUID] = uuid_pk()
    sale_number: Mapped[str] = mapped_column(unique=True)
    source: Mapped[str]
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, unique=True)
    customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True)
    sold_at: Mapped[datetime] = mapped_column(server_default=func.now())
    product_gross_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # = orders.subtotal
    product_discount_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), server_default=text("0"))
    product_net_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    delivery_charge_collected: Mapped[Decimal] = mapped_column(Numeric(12, 2), server_default=text("0"))
    status: Mapped[str] = mapped_column(server_default=text("'completed'"))
    recorded_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)
    payment_method: Mapped[str | None]
    notes: Mapped[str | None]

    __table_args__ = (
        one_of("source", ("online", "offline"), "source_valid"),
        one_of("status", ("completed", "reversed"), "status_valid"),
        CheckConstraint("(source = 'online') = (order_id IS NOT NULL)", name="online_sale_has_order"),
        CheckConstraint(
            "product_gross_amount >= 0 AND product_discount_amount >= 0 AND product_net_amount >= 0"
            " AND delivery_charge_collected >= 0",
            name="amounts_nonnegative",
        ),
        CheckConstraint(
            "product_net_amount = product_gross_amount - product_discount_amount", name="net_equals_gross_minus_discount"
        ),
        Index("ix_sales_sold_at", "sold_at"),
    )


class SaleItem(Base):
    __tablename__ = "sale_items"
    id: Mapped[uuid.UUID] = uuid_pk()
    sale_id: Mapped[uuid.UUID] = fk("sales.id")
    variant_id: Mapped[uuid.UUID] = fk("product_variants.id")
    quantity: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), server_default=text("0"))
    net_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    cogs_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "unit_price >= 0 AND discount >= 0 AND net_amount >= 0 AND cogs_amount >= 0", name="amounts_nonnegative"
        ),
        Index("ix_sale_items_sale", "sale_id"),
    )


class SaleCostAllocation(Base):
    """Which FIFO lots a sale consumed, in FIFO order, at exact-to-the-cent cost."""

    __tablename__ = "sale_cost_allocations"
    id: Mapped[uuid.UUID] = uuid_pk()
    sale_item_id: Mapped[uuid.UUID] = fk("sale_items.id")
    lot_id: Mapped[uuid.UUID] = fk("inventory_lots.id")
    quantity: Mapped[int]
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    cost_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    __table_args__ = (
        UniqueConstraint("sale_item_id", "lot_id", name="uq_sale_cost_allocations_item_lot"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_cost >= 0 AND cost_amount >= 0", name="costs_nonnegative"),
    )


class SalesReturn(Base):
    """Returns after delivery. Partial returns are tracked here; the order stays 'delivered'
    until every delivered quantity has been returned."""

    __tablename__ = "sales_returns"
    id: Mapped[uuid.UUID] = uuid_pk()
    return_number: Mapped[str] = mapped_column(unique=True)
    sale_id: Mapped[uuid.UUID] = fk("sales.id")
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True)
    returned_at: Mapped[datetime] = mapped_column(server_default=func.now())
    reason: Mapped[str]
    recorded_by_staff_id: Mapped[uuid.UUID] = fk("staff_users.id")

    __table_args__ = (
        CheckConstraint("length(reason) > 0", name="reason_present"),
        Index("ix_sales_returns_sale", "sale_id"),
    )


class SalesReturnItem(Base):
    __tablename__ = "sales_return_items"
    id: Mapped[uuid.UUID] = uuid_pk()
    sales_return_id: Mapped[uuid.UUID] = fk("sales_returns.id")
    sale_item_id: Mapped[uuid.UUID] = fk("sale_items.id")
    quantity: Mapped[int]
    disposition: Mapped[str]
    net_amount_reversed: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    cost_returned: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    __table_args__ = (
        one_of("disposition", ("restock", "write_off"), "disposition_valid"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("net_amount_reversed >= 0 AND cost_returned >= 0", name="amounts_nonnegative"),
        Index("ix_sales_return_items_sale_item", "sale_item_id"),
    )


class SalesReturnItemAllocation(Base):
    """What the cumulative 'cost already returned' cap reads."""

    __tablename__ = "sales_return_item_allocations"
    return_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sales_return_items.id", ondelete="RESTRICT"), primary_key=True
    )
    allocation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sale_cost_allocations.id", ondelete="RESTRICT"), primary_key=True
    )
    quantity: Mapped[int]
    cost_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    return_lot_id: Mapped[uuid.UUID | None] = fk("inventory_lots.id", nullable=True)

    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("cost_amount >= 0", name="cost_nonnegative"),
    )


class LedgerAccount(Base):
    """Seeded later: product_sales_revenue, delivery_charges_collected, courier_expense, cogs, inventory, ..."""

    __tablename__ = "ledger_accounts"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    type: Mapped[str]

    __table_args__ = (CheckConstraint("length(type) > 0", name="type_present"),)


class LedgerAccountClassification(CreatedAtMixin, Base):
    """Effective-dated and append-only: a change applies from its date and never rewrites past entries."""

    __tablename__ = "ledger_account_classifications"
    id: Mapped[uuid.UUID] = uuid_pk()
    account_id: Mapped[uuid.UUID] = fk("ledger_accounts.id")
    accounting_class: Mapped[str] = mapped_column(server_default=text("'unclassified'"))
    effective_from: Mapped[datetime]
    set_by_staff_id: Mapped[uuid.UUID] = fk("staff_users.id")

    __table_args__ = (
        one_of("accounting_class", ("unclassified", "income", "pass_through"), "class_valid"),
        UniqueConstraint("account_id", "effective_from", name="uq_ledger_account_classifications_effective"),
    )


class LedgerEntry(Base):
    """Append-only. Each entry_group_id must balance (checked by service, tests and a nightly query)."""

    __tablename__ = "ledger_entries"
    id: Mapped[uuid.UUID] = uuid_pk()
    entry_group_id: Mapped[uuid.UUID]
    account_id: Mapped[uuid.UUID] = fk("ledger_accounts.id")
    debit: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    credit: Mapped[Decimal] = mapped_column(Numeric(14, 2), server_default=text("0"))
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    reference_type: Mapped[str | None]
    reference_id: Mapped[uuid.UUID | None]
    created_by_staff_id: Mapped[uuid.UUID | None] = fk("staff_users.id", nullable=True)

    __table_args__ = (
        CheckConstraint(
            "debit >= 0 AND credit >= 0 AND (debit > 0) <> (credit > 0)", name="exactly_one_side"
        ),
        Index("ix_ledger_entries_group", "entry_group_id"),
        Index("ix_ledger_entries_account_time", "account_id", "occurred_at"),
    )
