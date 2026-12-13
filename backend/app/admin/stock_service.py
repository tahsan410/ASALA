"""Changing the stock of one variant, the way the ledger says it must be done.

The stock is not a number that can be typed into a field. `stock_levels.on_hand_qty`
is a counter that must always equal `SUM(inventory_lots.quantity_remaining)`
(docs/DB_SCHEMA.md 5.3). A product page that set the counter directly would
break that invariant, and the next checkout would then sell stock that does
not exist.

So the only way in is an **adjustment**, and an adjustment is three rows:

* a **lot** for stock coming IN, so the stock has a cost and a FIFO place;
* a **movement** for every change, positive or negative. `stock_movements` is
  append-only: nothing silently overwrites stock;
* an **adjustment** row that ties the movement to a reason and to the staff
  member who asked for it.

Stock going OUT takes the oldest lots first, which is the FIFO rule the
checkout uses as well, and each lot it touches gets its own movement.

Every write takes the same locks the checkout takes (`stock_levels` then the
lots, in that order), so an adjustment and a checkout cannot interleave and
lose stock.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.errors import AdminError
from app.models.catalog import ProductVariant
from app.models.inventory import InventoryLot, StockAdjustment, StockLevel, StockMovement

# The movement types the ledger already knows.
MOVEMENT_ADJUSTMENT_IN = "adjustment_in"
MOVEMENT_ADJUSTMENT_OUT = "adjustment_out"

# The lot sources the ledger already knows.
LOT_SOURCE_ADJUSTMENT_IN = "adjustment_in"

# The reference of a movement that comes from an adjustment. Together with the
# movement type and the lot id it forms the duplicate-protection key, so the
# same adjustment can never be counted twice.
REFERENCE_TYPE_ADJUSTMENT = "stock_adjustment"

ACTION_ADJUST = "stock.adjust"


@dataclass(frozen=True)
class AdjustmentResult:
    """What one adjustment did."""

    adjustment_id: uuid.UUID
    variant_id: uuid.UUID
    quantity_delta: int
    on_hand_qty: int
    reason: str


def _variant_or_404(session: Session, variant_id: uuid.UUID) -> ProductVariant:
    variant = session.get(ProductVariant, variant_id)
    if variant is None:
        raise AdminError("variant_not_found", "That variant does not exist.", 404)
    if variant.deleted_at is not None:
        raise AdminError("variant_archived", "This variant is archived.", 409)
    return variant


def _lock_stock_level(session: Session, variant_id: uuid.UUID) -> StockLevel:
    """The stock row of one variant, locked for update.

    The lock is taken in the same order as the checkout takes it, so the two
    cannot deadlock against each other.
    """
    level = session.scalar(
        select(StockLevel).where(StockLevel.variant_id == variant_id).with_for_update()
    )
    if level is None:
        # A variant always gets its stock row when it is created. A missing
        # one means the row was removed behind our back.
        level = StockLevel(variant_id=variant_id, on_hand_qty=0)
        session.add(level)
        session.flush()
    return level


def _lock_lots(session: Session, variant_id: uuid.UUID) -> list[InventoryLot]:
    """The lots that still hold stock, oldest first, locked for update."""
    return list(
        session.scalars(
            select(InventoryLot)
            .where(InventoryLot.variant_id == variant_id, InventoryLot.quantity_remaining > 0)
            .order_by(InventoryLot.received_at, InventoryLot.id)
            .with_for_update()
        ).all()
    )


def _remaining_in_lots(session: Session, variant_id: uuid.UUID) -> int:
    """How much stock the lots hold. The counter must match this."""
    from sqlalchemy import func

    total = session.scalar(
        select(func.coalesce(func.sum(InventoryLot.quantity_remaining), 0)).where(
            InventoryLot.variant_id == variant_id
        )
    )
    return int(total or 0)


def adjust_stock(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    variant_id: uuid.UUID,
    quantity: int,
    direction: str,
    reason: str,
    unit_cost: Decimal | None = None,
) -> AdjustmentResult:
    """Change the stock of one variant by a signed quantity.

    `direction` is "in" or "out". Stock going in creates a lot, so the stock
    has a cost and a FIFO place. Stock going out takes the oldest lots
    first.
    """
    if quantity <= 0:
        raise AdminError("invalid_quantity", "The quantity must be greater than zero.", 422)
    if direction not in ("in", "out"):
        raise AdminError("invalid_direction", "The direction must be 'in' or 'out'.", 422)
    if not reason.strip():
        raise AdminError("reason_required", "A reason is required for every stock adjustment.", 422)

    variant = _variant_or_404(session, variant_id)

    # The locks are taken in the checkout's order: the counter first, then the
    # lots. The variant is locked first here only to find out whether it
    # exists, and it is locked again in the same order as the checkout does
    # it (stock level, then lots).
    level = _lock_stock_level(session, variant.id)

    delta = quantity if direction == "in" else -quantity

    if delta < 0:
        lots = _lock_lots(session, variant.id)
        available = sum(lot.quantity_remaining for lot in lots)
        if available < quantity:
            raise AdminError(
                "insufficient_stock",
                f"There is not enough stock. {available} is available and {quantity} was asked for.",
                422,
            )

    adjustment = StockAdjustment(
        variant_id=variant.id,
        lot_id=None,
        quantity_delta=delta,
        reason=reason.strip(),
        requested_by_staff_id=actor_staff_id,
        approved_by_staff_id=actor_staff_id,
    )
    session.add(adjustment)
    session.flush()

    if delta > 0:
        cost = unit_cost if unit_cost is not None else Decimal("0.00")
        lot = InventoryLot(
            variant_id=variant.id,
            production_batch_output_id=None,
            source_type=LOT_SOURCE_ADJUSTMENT_IN,
            received_at=datetime.now(timezone.utc),
            unit_cost=cost,
            total_cost=(cost * quantity).quantize(Decimal("0.01")),
            cost_remaining=(cost * quantity).quantize(Decimal("0.01")),
            quantity_received=quantity,
            quantity_remaining=quantity,
            expires_on=None,
        )
        session.add(lot)
        session.flush()

        adjustment.lot_id = lot.id

        session.add(
            StockMovement(
                variant_id=variant.id,
                lot_id=lot.id,
                movement_type=MOVEMENT_ADJUSTMENT_IN,
                quantity_delta=delta,
                unit_cost=cost,
                reference_type=REFERENCE_TYPE_ADJUSTMENT,
                reference_id=adjustment.id,
                reason=reason.strip(),
                actor_staff_id=actor_staff_id,
                actor_system=None,
            )
        )
    else:
        # Stock going out: the oldest lots first.
        remaining = quantity
        for lot in _lock_lots(session, variant.id):
            if remaining <= 0:
                break
            taken = min(lot.quantity_remaining, remaining)
            lot.quantity_remaining -= taken
            lot.cost_remaining = (lot.cost_remaining - (lot.unit_cost * taken)).quantize(Decimal("0.01"))
            if lot.cost_remaining < 0:
                lot.cost_remaining = Decimal("0.00")
            remaining -= taken

            session.add(
                StockMovement(
                    variant_id=variant.id,
                    lot_id=lot.id,
                    movement_type=MOVEMENT_ADJUSTMENT_OUT,
                    quantity_delta=-taken,
                    unit_cost=lot.unit_cost,
                    reference_type=REFERENCE_TYPE_ADJUSTMENT,
                    reference_id=adjustment.id,
                    reason=reason.strip(),
                    actor_staff_id=actor_staff_id,
                    actor_system=None,
                )
            )
        if remaining > 0:  # pragma: no cover - the check above prevents this
            raise AdminError("insufficient_stock", "There is not enough stock.", 422)

    session.flush()

    # The counter follows the lots. It is never set to a number that came in
    # from the browser.
    level.on_hand_qty = _remaining_in_lots(session, variant.id)
    session.flush()

    write_audit_log(
        session,
        action=ACTION_ADJUST,
        entity_type="stock_level",
        actor_staff_id=actor_staff_id,
        entity_id=variant.id,
        after={
            "variant_id": str(variant.id),
            "quantity_delta": delta,
            "on_hand_qty": level.on_hand_qty,
            "reason": reason.strip(),
            "adjustment_id": str(adjustment.id),
        },
    )
    session.commit()

    return AdjustmentResult(
        adjustment_id=adjustment.id,
        variant_id=variant.id,
        quantity_delta=delta,
        on_hand_qty=int(level.on_hand_qty),
        reason=reason.strip(),
    )
