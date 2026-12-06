"""Guest checkout: check the request, recalculate everything from the database, write the order.

Nothing the browser sends about money is trusted: prices come from product_variants, the delivery charge from
delivery_zones, the advance from the rules module. Stock is CHECKED here but never reserved or deducted
(docs/MVP_SCOPE.md 4.5): the admin confirmation, a later module, re-checks and locks it.
All writes (checkout session, order, items, advance payment, events) happen in ONE transaction.
"""
import hashlib
import logging
import re
import secrets
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.checkout import rules
from app.checkout.phone import mask_phone
from app.checkout.schemas import (
    CheckoutOptions,
    CheckoutRequest,
    ConfirmationDelivery,
    ConfirmationItem,
    ConfirmationPayment,
    OrderConfirmation,
    PaymentNumbersOut,
    ZoneOut,
)
from app.errors import CheckoutError
from app.models.catalog import Category, Product, ProductVariant
from app.models.checkout import CheckoutSession, StockHold, StockReservation
from app.models.inventory import StockLevel
from app.models.orders import DeliveryZone, DeliveryZoneArea, Order, OrderEvent, OrderItem, Payment

logger = logging.getLogger("asala.checkout")

_PUBLIC_NUMBER = re.compile(r"^[0-9+][0-9+\- ]{5,19}$")
_IDEMPOTENCY_CONSTRAINT = "uq_orders_idempotency_key"
_TRX_CONSTRAINT = "uq_payments_method_txn"


def _money(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def public_number(raw: str | None) -> str | None:
    """A bKash/Nagad receiving number from the settings, only if it looks like a phone number."""
    if raw is None:
        return None
    value = raw.strip()
    return value if _PUBLIC_NUMBER.match(value) else None


# ---------------------------------------------------------------- options

def get_options(session: Session, bkash_number: str | None, nagad_number: str | None) -> CheckoutOptions:
    """Delivery zones the customer can choose from, and where to send the advance payment."""
    zones = session.scalars(
        select(DeliveryZone).where(DeliveryZone.is_active.is_(True)).order_by(DeliveryZone.sort_order, DeliveryZone.name)
    ).all()
    return CheckoutOptions(
        zones=[
            ZoneOut(
                code=z.code,
                name=z.name,
                charge=float(z.charge),
                min_order_amount=_money(z.min_order_amount),
                free_delivery_min_order=_money(z.free_delivery_min_order),
            )
            for z in zones
        ],
        payment_numbers=PaymentNumbersOut(bkash=public_number(bkash_number), nagad=public_number(nagad_number)),
    )


# ---------------------------------------------------------------- place an order

def place_order(session: Session, request: CheckoutRequest) -> tuple[OrderConfirmation, bool]:
    """Returns (confirmation, created). created is False when this was a retry of an order that already exists."""
    try:
        return _place_order(session, request)
    except Exception:
        session.rollback()  # nothing of a failed checkout may stay behind
        raise


def _fingerprint(request: CheckoutRequest) -> str:
    return rules.request_fingerprint(
        {
            "items": sorted([str(line.variant_id), line.quantity] for line in request.items),
            "name": request.customer_name,
            "phone": request.phone,
            "zone": request.delivery_zone,
            "district": request.district,
            "area": request.area,
            "address": request.address_line,
            "notes": request.delivery_notes,
            "payment": request.payment_method,
            "advance": request.advance_method,
            "trx": request.trx_id,
            "last4": request.payer_last4,
            "expected": format(request.expected_total, ".2f") if request.expected_total is not None else None,
        }
    )


def _place_order(session: Session, request: CheckoutRequest) -> tuple[OrderConfirmation, bool]:
    fingerprint = _fingerprint(request)

    # Two requests with the same key wait for each other here; the second then finds the first one's order.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"checkout:{request.idempotency_key}"}
    )
    existing = session.scalar(select(Order).where(Order.idempotency_key == request.idempotency_key))
    if existing is not None:
        return _replay(session, existing, fingerprint), False

    lines = _load_sellable_lines(session, request)
    subtotal = sum((variant.price * quantity for variant, _product, quantity in lines), Decimal("0.00"))

    zone = session.scalar(
        select(DeliveryZone).where(DeliveryZone.code == request.delivery_zone, DeliveryZone.is_active.is_(True))
    )
    if zone is None:
        raise CheckoutError("zone_unavailable", "This delivery zone is not available.", 422)
    _check_zone_matches_address(session, zone, request.district, request.area)
    if zone.min_order_amount is not None and subtotal < zone.min_order_amount:
        raise CheckoutError(
            "below_minimum_order", "The order is below the minimum amount for this zone.", 422, minimumAmount=float(zone.min_order_amount)
        )

    charge = rules.delivery_charge(zone.charge, zone.free_delivery_min_order, subtotal)
    try:
        plan = rules.plan_advance(
            payment_method=request.payment_method,
            advance_method=request.advance_method,
            trx_id=request.trx_id,
            payer_last4=request.payer_last4,
            delivery_charge_amount=charge,
        )
    except rules.PaymentRuleError as exc:
        raise CheckoutError(exc.code, exc.message, 422) from exc

    total = subtotal + charge
    if request.expected_total is not None and request.expected_total != total:
        raise CheckoutError(
            "price_changed",
            "Prices or the delivery charge changed. Please review the order again.",
            409,
            total=float(total),
            subtotal=float(subtotal),
            deliveryCharge=float(charge),
            items=[{"variantId": str(variant.id), "unitPrice": float(variant.price)} for variant, _p, _q in lines],
        )

    shortages = _stock_shortages(session, lines)
    if shortages:
        raise CheckoutError("insufficient_stock", "Not enough stock for some items.", 409, items=shortages)

    try:
        order, payment = _write_order(session, request, zone, lines, subtotal, charge, plan, fingerprint)
        confirmation = _confirmation(session, order, payment, replayed=False)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        constraint = _constraint_name(exc)
        if constraint == _TRX_CONSTRAINT:
            raise CheckoutError("trxid_in_use", "This TrxID has already been used for another order.", 409) from exc
        if constraint == _IDEMPOTENCY_CONSTRAINT:  # a race the lock should prevent; handled anyway
            winner = session.scalar(select(Order).where(Order.idempotency_key == request.idempotency_key))
            if winner is not None:
                return _replay(session, winner, fingerprint), False
        raise
    return confirmation, True


def _constraint_name(exc: IntegrityError) -> str | None:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def _load_sellable_lines(session: Session, request: CheckoutRequest) -> list[tuple[ProductVariant, Product, int]]:
    """The requested variants, each only if it is on sale (same visibility rules as the public catalogue)."""
    wanted = [line.variant_id for line in request.items]
    rows = session.execute(
        select(ProductVariant, Product)
        .join(Product, Product.id == ProductVariant.product_id)
        .join(Category, Category.id == Product.category_id)
        .where(
            ProductVariant.id.in_(wanted),
            ProductVariant.is_active.is_(True),
            ProductVariant.deleted_at.is_(None),
            Product.is_active.is_(True),
            Product.deleted_at.is_(None),
            Category.is_active.is_(True),
            Category.deleted_at.is_(None),
        )
    ).all()
    found = {variant.id: (variant, product) for variant, product in rows}
    missing = [str(variant_id) for variant_id in wanted if variant_id not in found]
    if missing:
        raise CheckoutError(
            "variant_unavailable", "Some items are no longer available.", 409, variantIds=missing
        )
    return [(found[line.variant_id][0], found[line.variant_id][1], line.quantity) for line in request.items]


def _check_zone_matches_address(session: Session, zone: DeliveryZone, district: str, area: str | None) -> None:
    """If the area table says this district/area belongs to ANOTHER zone, refuse. The backend never picks a
    zone itself: the customer chose one, and an unmapped address is accepted as chosen (the mapping is an
    open decision, so the table may be empty)."""
    rows = session.scalars(
        select(DeliveryZoneArea).where(func.lower(func.trim(DeliveryZoneArea.district)) == district.strip().lower())
    ).all()
    area_key = area.strip().lower() if area else None
    exact = next((r for r in rows if r.area is not None and area_key is not None and r.area.strip().lower() == area_key), None)
    district_wide = next((r for r in rows if r.area is None), None)
    mapped = exact or district_wide
    if mapped is not None and mapped.zone_id != zone.id:
        raise CheckoutError("zone_mismatch", "The chosen delivery zone does not match this address.", 422)


def _stock_shortages(session: Session, lines: list[tuple[ProductVariant, Product, int]]) -> list[dict[str, Any]]:
    """available = on_hand - active reservations - active unexpired holds (docs/DB_SCHEMA.md 5.3).
    A variant without a stock row counts as 0. Nothing is locked, reserved or deducted here."""
    reserved = (
        select(func.coalesce(func.sum(StockReservation.quantity), 0))
        .where(StockReservation.variant_id == StockLevel.variant_id, StockReservation.status == "active")
        .scalar_subquery()
    )
    held = (
        select(func.coalesce(func.sum(StockHold.quantity), 0))
        .where(StockHold.variant_id == StockLevel.variant_id, StockHold.status == "active", StockHold.expires_at > func.now())
        .scalar_subquery()
    )
    rows = session.execute(
        select(StockLevel.variant_id, (StockLevel.on_hand_qty - reserved - held).label("available")).where(
            StockLevel.variant_id.in_([variant.id for variant, _p, _q in lines])
        )
    ).all()
    available = {row[0]: int(row[1]) for row in rows}
    shortages: list[dict[str, Any]] = []
    for variant, product, quantity in lines:
        have = max(available.get(variant.id, 0), 0)
        if have < quantity:
            shortages.append(
                {"variantId": str(variant.id), "name": product.name_bn, "variantLabel": variant.label, "requested": quantity, "available": have}
            )
    return shortages


def _write_order(
    session: Session,
    request: CheckoutRequest,
    zone: DeliveryZone,
    lines: list[tuple[ProductVariant, Product, int]],
    subtotal: Decimal,
    charge: Decimal,
    plan: rules.AdvancePlan,
    fingerprint: str,
) -> tuple[Order, Payment | None]:
    checkout = CheckoutSession(
        session_token_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
        status="submitted",
        submitted_at=func.now(),
    )
    session.add(checkout)
    session.flush()

    order = Order(
        checkout_session_id=checkout.id,
        status="pending",  # an admin confirms it later; checkout never does
        contact_name=request.customer_name,
        contact_phone=request.phone,
        ship_recipient_name=request.customer_name,
        ship_phone=request.phone,
        ship_district=request.district,
        ship_area=request.area,
        ship_address_line=request.address_line,
        ship_notes=request.delivery_notes,
        delivery_zone_id=zone.id,
        delivery_zone_name=zone.name,
        subtotal=subtotal,
        discount_total=Decimal("0.00"),
        delivery_charge=charge,
        payment_method=request.payment_method,
        advance_required=plan.advance_required,
        idempotency_key=request.idempotency_key,
        request_hash=fingerprint,
    )
    session.add(order)
    session.flush()

    for variant, product, quantity in lines:
        session.add(
            OrderItem(
                order_id=order.id,
                variant_id=variant.id,
                product_name=product.name_bn,
                variant_label=variant.label,
                sku=variant.sku,
                net_weight_g=variant.net_weight_g,
                unit_price=variant.price,
                quantity=quantity,
            )
        )
    session.flush()

    payment: Payment | None = None
    if plan.needs_payment_record and plan.advance_method is not None:
        payment = Payment(
            order_id=order.id,
            kind="payment",
            purpose="delivery_charge_advance",
            method=plan.advance_method,
            amount=plan.advance_required,
            status="awaiting_verification",  # only an admin can verify it, in a later module
            gateway_txn_id=plan.trx_id,
            payer_number_last4=plan.payer_last4,
        )
        session.add(payment)
        session.flush()

    _insert_events(session, order, payment)
    session.flush()
    session.refresh(order)
    return order, payment


def _insert_events(session: Session, order: Order, payment: Payment | None) -> None:
    session.add(OrderEvent(order_id=order.id, event_type="placed", from_status=None, to_status="pending", actor_system="checkout"))
    if payment is not None:
        session.add(OrderEvent(order_id=order.id, event_type="payment_submitted", payment_id=payment.id, actor_system="checkout"))


# ---------------------------------------------------------------- reading an order back

def _replay(session: Session, order: Order, fingerprint: str) -> OrderConfirmation:
    """A retry of the same checkout attempt: the same order again, never a second one."""
    if order.request_hash != fingerprint:
        raise CheckoutError(
            "idempotency_conflict", "This checkout attempt was already used with different details.", 409
        )
    confirmation = _confirmation(session, order, None, replayed=True)
    session.rollback()  # read only: end the transaction (releases the advisory lock)
    return confirmation


def _confirmation(session: Session, order: Order, payment: Payment | None, *, replayed: bool) -> OrderConfirmation:
    items = session.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.product_name, OrderItem.sku)).all()
    if payment is None:
        payment = session.scalar(
            select(Payment).where(Payment.order_id == order.id, Payment.kind == "payment").order_by(Payment.created_at).limit(1)
        )
    if order.advance_required == 0 or payment is None:
        advance_status = "not_required" if order.advance_required == 0 else "awaiting_verification"
    else:
        advance_status = payment.status

    return OrderConfirmation(
        order_number=rules.format_order_number(order.order_number),
        status=order.status,
        placed_at=order.placed_at,
        replayed=replayed,
        customer_name=order.contact_name or "",
        phone_masked=mask_phone(order.contact_phone or ""),
        delivery=ConfirmationDelivery(zone_name=order.delivery_zone_name, district=order.ship_district or "", area=order.ship_area),
        items=[
            ConfirmationItem(
                name=item.product_name,
                variant_label=item.variant_label,
                quantity=item.quantity,
                unit_price=float(item.unit_price),
                line_total=float(item.unit_price * item.quantity - item.line_discount),
            )
            for item in items
        ],
        subtotal=float(order.subtotal),
        delivery_charge=float(order.delivery_charge),
        total=float(order.total),
        payment_method=order.payment_method,  # type: ignore[arg-type]
        advance_required=float(order.advance_required),
        balance_due_on_delivery=float(order.balance_due_on_delivery),
        advance_status=advance_status,
        payment=(
            ConfirmationPayment(
                method=payment.method,  # type: ignore[arg-type]
                amount=float(payment.amount),
                status=payment.status,
                trx_id_masked=rules.mask_trx_id(payment.gateway_txn_id or ""),
            )
            if payment is not None
            else None
        ),
    )
