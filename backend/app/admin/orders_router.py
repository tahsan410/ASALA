"""The admin order endpoints: the read side and the write side.

The read routes:

* `GET /api/admin/orders` — the list, with a search and the filters;
* `GET /api/admin/orders/{order_id}` — one order in full.

The write routes:

* `POST /api/admin/orders/{order_id}/confirm` — confirm a pending order;
* `POST /api/admin/orders/{order_id}/status` — move it one step along;
* `POST /api/admin/orders/{order_id}/cancel` — cancel it;
* `POST /api/admin/orders/{order_id}/notes` — add an internal note;
* `POST /api/admin/orders/{order_id}/deliver` — deliver it and take the stock;
* `POST /api/admin/payments/{payment_id}/verify` — verify a payment;
* `POST /api/admin/payments/{payment_id}/reject` — reject a payment.

**Each write has its own permission**, and the code is a literal in this
source file, never a value that came in with the request. `require_permission`
refuses an unknown code at import time, so a typo cannot become an open door.

| The action | The permission it needs |
|---|---|
| Reading the list and the detail | `orders.view` |
| Confirming, moving, adding a note, delivering | `orders.update` |
| Cancelling | `orders.cancel` |
| Verifying and rejecting a payment | `payments.verify` |

**These routes show the sensitive parts of an order.** The customer's name,
phone, address and the payment details are exactly what an admin needs and
exactly what must never reach the public tracking endpoint. The separation
between this router and the public one is deliberate: the public projection
has its own allow-list in `app/tracking_rules.py` and no way to ask for the
full order.

The list and the detail carry `Cache-Control: no-store`. An order page holds
personal data and must not sit in a shared cache.
"""
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.admin import orders_service
from app.admin import orders_write_service
from app.admin.deps import WriteSession, require_permission
from app.admin.orders_schemas import (
    AddOrderNoteRequest,
    CancelOrderRequest,
    ChangeOrderStatusRequest,
    ConfirmOrderRequest,
    OrderActionOut,
    OrderDetailOut,
    OrderListOut,
    RejectPaymentRequest,
    VerifyPaymentRequest,
)
from app.admin.service import StaffUser
from app.admin.orders_schemas import OrderStatus

router = APIRouter(prefix="/api/admin/orders", tags=["admin-orders"])

NO_STORE = "no-store"

OrderId = Annotated[uuid.UUID, "The order"]
PaymentId = Annotated[uuid.UUID, "The payment"]


@router.get("", response_model=OrderListOut)
def list_orders(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("orders.view"))],
    search: Annotated[str | None, Query(max_length=100)] = None,
    status: Annotated[OrderStatus | None, Query()] = None,
    zone_id: Annotated[uuid.UUID | None, Query()] = None,
    payment_method: Annotated[str | None, Query(max_length=50)] = None,
    placed_from: Annotated[datetime | None, Query()] = None,
    placed_to: Annotated[datetime | None, Query()] = None,
    attention_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = orders_service.DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> OrderListOut:
    """Every order, newest first.

    The filters narrow the list; the search looks at the order number, the
    customer name, the phone and the district and area.

    The query names are snake_case, the same as the other admin lists:
    `zone_id`, `payment_method`, `placed_from`, `placed_to`, `attention_only`.

    The money in the result is the snapshot that was written when the order
    was placed. It is never recomputed from today's prices, so a price change
    does not rewrite the history of an order.
    """
    result = orders_service.list_orders(
        session,
        search=search,
        status=status,
        zone_id=zone_id,
        payment_method=payment_method,
        placed_from=placed_from,
        placed_to=placed_to,
        attention_only=attention_only,
        limit=limit,
        offset=offset,
    )
    response.headers["Cache-Control"] = NO_STORE
    return result


@router.get("/{order_id}", response_model=OrderDetailOut)
def get_order(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("orders.view"))],
    order_id: OrderId,
) -> OrderDetailOut:
    """One order in full.

    The customer, the delivery address, the items, the payments, the events
    and the internal notes. An order that does not exist gives the same 404
    as one that was never there.
    """
    result = orders_service.get_order(session, order_id)
    response.headers["Cache-Control"] = NO_STORE
    return result


# ---------------------------------------------------------------- the writes


@router.post("/{order_id}/confirm", response_model=OrderActionOut)
def confirm_order(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("orders.update"))],
    order_id: OrderId,
    payload: ConfirmOrderRequest,
) -> OrderActionOut:
    """Confirm a pending order.

    The advance must already be met. Verifying the payment does **not** do
    this: the confirmation is a separate action with its own permission.
    """
    result = orders_write_service.confirm_order(
        session,
        order_id=order_id,
        actor_staff_id=staff.id,
        note=payload.note,
    )
    response.headers["Cache-Control"] = NO_STORE
    return result.to_schema()


@router.post("/{order_id}/status", response_model=OrderActionOut)
def change_order_status(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("orders.update"))],
    order_id: OrderId,
    payload: ChangeOrderStatusRequest,
) -> OrderActionOut:
    """Move an order one step along the fulfilment chain.

    Only the next state is accepted. A jump and a move backwards are both
    refused.
    """
    result = orders_write_service.change_order_status(
        session,
        order_id=order_id,
        target_status=payload.status,
        actor_staff_id=staff.id,
        note=payload.note,
    )
    response.headers["Cache-Control"] = NO_STORE
    return result.to_schema()


@router.post("/{order_id}/cancel", response_model=OrderActionOut)
def cancel_order(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("orders.cancel"))],
    order_id: OrderId,
    payload: CancelOrderRequest,
) -> OrderActionOut:
    """Cancel an order and release its reservations.

    Allowed up to `ready_for_dispatch` and never after the parcel has left.
    """
    result = orders_write_service.cancel_order(
        session,
        order_id=order_id,
        reason_code=payload.reason_code,
        actor_staff_id=staff.id,
        note=payload.note,
    )
    response.headers["Cache-Control"] = NO_STORE
    return result.to_schema()


@router.post("/{order_id}/notes", response_model=OrderActionOut, status_code=201)
def add_internal_note(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("orders.update"))],
    order_id: OrderId,
    payload: AddOrderNoteRequest,
) -> OrderActionOut:
    """Add an internal note. Only the staff can read it."""
    result = orders_write_service.add_internal_note(
        session,
        order_id=order_id,
        staff_user_id=staff.id,
        note=payload.note,
    )
    response.headers["Cache-Control"] = NO_STORE
    return result.to_schema()


@router.post("/{order_id}/deliver", response_model=OrderActionOut)
def deliver_order(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("orders.update"))],
    order_id: OrderId,
    payload: ConfirmOrderRequest,
) -> OrderActionOut:
    """Deliver an order: consume its reservations and take the stock.

    A repeated delivery is refused, so the stock can never be taken twice.
    """
    result = orders_write_service.deliver_order(
        session,
        order_id=order_id,
        actor_staff_id=staff.id,
        note=payload.note,
    )
    response.headers["Cache-Control"] = NO_STORE
    return result.to_schema()


# ---------------------------------------------------------------- the payments


@router.post("/payments/{payment_id}/verify", response_model=OrderActionOut)
def verify_payment(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("payments.verify"))],
    payment_id: PaymentId,
    payload: VerifyPaymentRequest,
) -> OrderActionOut:
    """Verify a payment that is awaiting verification.

    **This never confirms the order.** The advance being covered does not
    move the order on its own; the confirmation is a separate action.
    """
    result = orders_write_service.verify_payment(
        session,
        payment_id=payment_id,
        actor_staff_id=staff.id,
        note=payload.note,
    )
    response.headers["Cache-Control"] = NO_STORE
    return result.to_schema()


@router.post("/payments/{payment_id}/reject", response_model=OrderActionOut)
def reject_payment(
    response: Response,
    session: WriteSession,
    staff: Annotated[StaffUser, Depends(require_permission("payments.verify"))],
    payment_id: PaymentId,
    payload: RejectPaymentRequest,
) -> OrderActionOut:
    """Reject a payment that has not been verified.

    A payment that is already verified cannot be rejected: reversing that is
    a refund, not a rejection.
    """
    result = orders_write_service.reject_payment(
        session,
        payment_id=payment_id,
        actor_staff_id=staff.id,
        reason=payload.reason,
    )
    response.headers["Cache-Control"] = NO_STORE
    return result.to_schema()
