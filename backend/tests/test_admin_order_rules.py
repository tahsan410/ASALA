"""The plain rules of the order lifecycle, proved without a database.

What this file proves:

* the status machine allows exactly the next state and nothing else;
* an order can only be confirmed when the advance is met, and the advance is
  met by **verified** payments only;
* verifying a payment never advances the order;
* a delivered order cannot be delivered twice, so the stock is never deducted
  twice;
* a cancellation is allowed only up to `ready_for_dispatch`, and never with the
  sweep's reason;
* the public projection never carries an address, a phone or a TrxID.
"""
from decimal import Decimal

import pytest

from app.admin.orders_rules import (
    ADMIN_CANCEL_REASONS,
    CANCELLABLE_STATUSES,
    CANCELLED,
    CONFIRMED,
    DELIVERED,
    DISPATCHED_STATUSES,
    FULFILMENT_CHAIN,
    FORBIDDEN_PUBLIC_FIELDS,
    ORDER_STATUSES,
    OUT_FOR_DELIVERY,
    PENDING,
    PROCESSING,
    PUBLIC_TRACKING_FIELDS,
    READY_FOR_DISPATCH,
    RETURNED,
    SHIPPED,
    OrderSnapshot,
    PaymentSnapshot,
    advance_shortfall,
    can_advance,
    can_cancel,
    can_confirm,
    can_deliver,
    can_reject_payment,
    can_verify_payment,
    cancellation_blocker,
    cancellation_releases_reservations,
    confirmation_blocker,
    delivery_blocker,
    delivery_consumes_reservations,
    is_cancellable,
    is_publicly_visible_field,
    is_terminal,
    is_valid_status,
    next_status,
    note_permission_required,
    payment_rejection_blocker,
    payment_verification_blocker,
    public_projection,
)

D = Decimal


def _order(status=PENDING, *, method="cod", advance="0.00", verified="0.00", active=False, consumed=False):
    return OrderSnapshot(
        status=status,
        payment_method=method,
        advance_required=D(advance),
        verified_payment_amount=D(verified),
        has_active_payment=active,
        stock_consumed=consumed,
    )


# ---- the status machine --------------------------------------------------------------------------


def test_the_status_list_is_the_one_the_database_uses():
    assert ORDER_STATUSES == (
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


def test_the_fulfilment_chain_is_the_one_the_docs_give():
    assert FULFILMENT_CHAIN == (
        "pending",
        "confirmed",
        "processing",
        "ready_for_dispatch",
        "shipped",
        "out_for_delivery",
        "delivered",
    )


def test_the_next_state_is_the_next_one_in_the_chain():
    assert next_status(CONFIRMED) == PROCESSING
    assert next_status(PROCESSING) == READY_FOR_DISPATCH
    assert next_status(READY_FOR_DISPATCH) == SHIPPED
    assert next_status(SHIPPED) == OUT_FOR_DELIVERY
    assert next_status(OUT_FOR_DELIVERY) == DELIVERED


def test_there_is_nothing_after_delivered():
    assert next_status(DELIVERED) is None


def test_pending_cannot_be_left_by_a_plain_status_move():
    """An order leaves `pending` through the confirmation, not through a status move.

    The confirmation needs the advance to be met and takes the stock locks, so
    it has its own action and its own permission.
    """
    assert can_advance(PENDING, CONFIRMED) is False


def test_the_chain_says_confirmed_follows_pending():
    """The chain is the whole route, and the confirmation is its first step."""
    assert next_status(PENDING) == CONFIRMED


def test_a_cancelled_order_has_no_next_state():
    assert next_status(CANCELLED) is None


def test_only_the_next_state_may_be_reached():
    assert can_advance(CONFIRMED, PROCESSING) is True
    assert can_advance(CONFIRMED, SHIPPED) is False
    assert can_advance(CONFIRMED, CONFIRMED) is False


def test_a_move_backwards_is_refused():
    assert can_advance(PROCESSING, CONFIRMED) is False


def test_pending_is_never_a_legal_target():
    """The confirmation is its own action, so a status move to `pending` is refused."""
    assert can_advance(CONFIRMED, PENDING) is False


def test_a_cancelled_order_cannot_be_advanced():
    assert can_advance(CANCELLED, CONFIRMED) is False


def test_every_state_in_the_chain_is_a_valid_status():
    for status in FULFILMENT_CHAIN:
        assert is_valid_status(status) is True


def test_an_unknown_status_is_not_valid():
    assert is_valid_status("on_its_way") is False


def test_the_terminal_states_are_the_finished_ones():
    assert is_terminal(DELIVERED) is True
    assert is_terminal(CANCELLED) is True
    assert is_terminal(CONFIRMED) is False


# ---- confirmation ---------------------------------------------------------------------------------


def test_a_zero_advance_order_is_confirmable_without_any_payment():
    """BPATC COD: the charge is 0, so there is no advance and no payment record."""
    order = _order(PENDING, method="cod", advance="0.00", verified="0.00", active=False)
    assert confirmation_blocker(order) is None
    assert can_confirm(order) is True


def test_an_order_with_an_unmet_advance_is_not_confirmable():
    order = _order(PENDING, method="cod", advance="60.00", verified="0.00", active=True)
    assert confirmation_blocker(order) == "advance_not_met"
    assert can_confirm(order) is False


def test_a_payment_that_is_only_awaiting_verification_does_not_count():
    """The advance is not met by a submitted TrxID. Only a verified payment counts."""
    order = _order(PENDING, method="cod", advance="60.00", verified="0.00", active=True)
    assert order.has_active_payment is True
    assert order.advance_requirement_met is False
    assert can_confirm(order) is False


def test_a_verified_payment_that_covers_the_advance_makes_the_order_confirmable():
    order = _order(PENDING, method="cod", advance="60.00", verified="60.00", active=True)
    assert order.advance_requirement_met is True
    assert can_confirm(order) is True


def test_a_verified_payment_that_is_short_does_not_meet_the_advance():
    order = _order(PENDING, method="bkash", advance="60.00", verified="50.00", active=True)
    assert can_confirm(order) is False


def test_a_verified_payment_that_covers_more_than_the_advance_is_enough():
    order = _order(PENDING, method="bkash", advance="60.00", verified="100.00", active=True)
    assert can_confirm(order) is True


def test_the_shortfall_is_how_much_is_still_missing():
    order = _order(PENDING, advance="60.00", verified="50.00")
    assert advance_shortfall(order) == D("10.00")


def test_the_shortfall_of_a_zero_advance_order_is_zero():
    assert advance_shortfall(_order(PENDING, advance="0.00")) == D("0.00")


def test_the_shortfall_of_a_fully_paid_order_is_zero():
    assert advance_shortfall(_order(PENDING, advance="60.00", verified="60.00")) == D("0.00")


def test_an_order_that_is_not_pending_is_not_confirmable():
    for status in (CONFIRMED, PROCESSING, SHIPPED, DELIVERED, CANCELLED):
        order = _order(status, advance="0.00")
        assert confirmation_blocker(order) == "order_not_pending", status


def test_the_blocker_for_a_confirmed_order_is_the_state_not_the_advance():
    """A confirmed order with an unmet advance says the state, because it is not pending."""
    order = _order(CONFIRMED, advance="60.00", verified="0.00")
    assert confirmation_blocker(order) == "order_not_pending"


# ---- payment verification ------------------------------------------------------------------------


def _payment(status="awaiting_verification", method="bkash", amount="60.00", kind="payment"):
    return PaymentSnapshot(status=status, method=method, amount=D(amount), kind=kind)


def test_an_awaiting_payment_can_be_verified():
    assert payment_verification_blocker(_payment(), PENDING) is None
    assert can_verify_payment(_payment(), PENDING) is True


def test_a_verified_payment_cannot_be_verified_again():
    assert payment_verification_blocker(_payment(status="verified"), PENDING) == "payment_not_awaiting"


def test_a_rejected_payment_cannot_be_verified():
    assert payment_verification_blocker(_payment(status="rejected"), PENDING) == "payment_not_awaiting"


def test_an_expired_payment_cannot_be_verified():
    assert payment_verification_blocker(_payment(status="expired"), PENDING) == "payment_not_awaiting"


def test_a_payment_of_a_cancelled_order_is_not_verified():
    """A cancelled order's payment is handled as a refund, not as a verification."""
    assert payment_verification_blocker(_payment(), CANCELLED) == "order_cancelled"


def test_a_refund_row_is_not_verified_by_hand():
    assert payment_verification_blocker(_payment(kind="refund"), PENDING) == "not_an_advance_payment"


def test_a_verified_payment_may_not_be_rejected():
    """Reversing a verified payment is a refund, not a rejection."""
    assert payment_rejection_blocker(_payment(status="verified"), PENDING) == "payment_already_verified"


def test_an_already_rejected_payment_may_not_be_rejected_again():
    assert payment_rejection_blocker(_payment(status="rejected"), PENDING) == "payment_already_rejected"


def test_an_awaiting_payment_may_be_rejected():
    assert can_reject_payment(_payment(), PENDING) is True


def test_verifying_a_payment_does_not_change_the_order_status():
    """Payment verification and order confirmation are separate actions.

    The rule module has no function that verifies a payment *and* moves the
    order, so there is no way to do both in one step.
    """
    order = _order(PENDING, advance="60.00", verified="0.00")
    before = order.status
    # Verifying is a question about the payment, and it takes the order only to
    # read its state. It never returns a new status.
    assert payment_verification_blocker(_payment(), order.status) is None
    assert order.status == before == PENDING


# ---- delivery ------------------------------------------------------------------------------------


def test_an_order_out_for_delivery_can_be_delivered():
    assert delivery_blocker(_order(OUT_FOR_DELIVERY)) is None
    assert can_deliver(_order(OUT_FOR_DELIVERY)) is True


def test_an_order_that_is_not_out_for_delivery_cannot_be_delivered():
    for status in (PENDING, CONFIRMED, PROCESSING, READY_FOR_DISPATCH, SHIPPED):
        assert delivery_blocker(_order(status)) == "order_not_deliverable", status


def test_a_delivered_order_cannot_be_delivered_again():
    """The stock has already left the ledger, so a repeat must not deduct it twice."""
    order = _order(DELIVERED, consumed=True)
    assert delivery_blocker(order) == "stock_already_consumed"
    assert can_deliver(order) is False


def test_a_repeat_delivery_is_refused_even_when_the_state_says_out_for_delivery():
    """A request that was retried after a timeout must not deduct the stock twice."""
    order = _order(OUT_FOR_DELIVERY, consumed=True)
    assert delivery_blocker(order) == "stock_already_consumed"


def test_delivery_consumes_the_reservations():
    assert delivery_consumes_reservations(_order(OUT_FOR_DELIVERY)) is True


def test_a_repeat_delivery_consumes_nothing():
    assert delivery_consumes_reservations(_order(OUT_FOR_DELIVERY, consumed=True)) is False


def test_a_cancelled_order_cannot_be_delivered():
    assert delivery_blocker(_order(CANCELLED)) == "order_not_deliverable"


# ---- cancellation --------------------------------------------------------------------------------


def test_cancellation_is_allowed_from_pending_up_to_ready_for_dispatch():
    for status in (PENDING, CONFIRMED, PROCESSING, READY_FOR_DISPATCH):
        assert is_cancellable(status) is True, status
        assert cancellation_blocker(_order(status), "customer_request") is None, status


def test_cancellation_is_refused_once_the_parcel_has_left():
    for status in (SHIPPED, OUT_FOR_DELIVERY, DELIVERED):
        assert is_cancellable(status) is False, status
        assert cancellation_blocker(_order(status), "customer_request") == "order_not_cancellable"


def test_a_cancelled_order_cannot_be_cancelled_again():
    assert cancellation_blocker(_order(CANCELLED), "other") == "order_not_cancellable"


def test_the_cancellable_states_are_the_documented_ones():
    assert CANCELLABLE_STATUSES == {PENDING, CONFIRMED, PROCESSING, READY_FOR_DISPATCH}


def test_the_dispatched_states_are_the_ones_after_the_shop():
    assert DISPATCHED_STATUSES == {SHIPPED, OUT_FOR_DELIVERY, DELIVERED}


def test_an_unknown_cancel_reason_is_refused():
    assert cancellation_blocker(_order(PENDING), "because_i_said_so") == "invalid_cancel_reason"


def test_the_sweeps_reason_is_not_an_admins_reason():
    """`review_expired` belongs to the expiry sweep, so an admin may not use it."""
    assert cancellation_blocker(_order(PENDING), "review_expired") == "review_expired_not_allowed"


def test_every_admin_reason_is_allowed_while_pending():
    for reason in ADMIN_CANCEL_REASONS:
        assert can_cancel(_order(PENDING), reason) is True, reason


def test_cancelling_releases_the_reservations():
    assert cancellation_releases_reservations(_order(CONFIRMED)) is True


def test_a_cancellation_releases_nothing_once_the_parcel_has_left():
    assert cancellation_releases_reservations(_order(SHIPPED)) is False


# ---- internal notes ------------------------------------------------------------------------------


def test_writing_a_note_needs_the_write_permission():
    assert note_permission_required() == "orders.update"


# ---- the public projection -----------------------------------------------------------------------


def test_the_public_fields_do_not_include_the_address():
    for field in ("ship_address_line", "ship_notes", "contact_name", "contact_phone"):
        assert field not in PUBLIC_TRACKING_FIELDS, field


def test_the_public_fields_do_not_include_any_payment_credential():
    for field in ("gateway_txn_id", "payer_number_last4"):
        assert field not in PUBLIC_TRACKING_FIELDS, field


def test_a_field_that_is_not_public_is_never_visible():
    for field in FORBIDDEN_PUBLIC_FIELDS:
        assert is_publicly_visible_field(field) is False, field


def test_the_projection_keeps_only_the_allowed_fields():
    answer = {
        "order_number": "ASALA-000123",
        "status": "confirmed",
        "total": 760.00,
        "ship_address_line": "House 5, Road 2, Dhaka",
        "contact_phone": "+8801712345678",
        "gateway_txn_id": "ABC123456",
        "contact_name": "A Customer",
    }
    projected = public_projection(answer)
    assert projected == {"order_number": "ASALA-000123", "status": "confirmed", "total": 760.00}


def test_the_projection_drops_a_field_that_was_added_by_mistake():
    """A field that is not on the allow-list never leaves, even if it is not
    on the deny-list either. The allow-list is the real boundary."""
    answer = {"status": "confirmed", "some_new_private_field": "secret"}
    assert public_projection(answer) == {"status": "confirmed"}


def test_the_projection_of_an_empty_answer_is_empty():
    assert public_projection({}) == {}


def test_the_projection_keeps_the_money_the_customer_needs():
    answer = {
        "subtotal": 700.00,
        "delivery_charge": 60.00,
        "total": 760.00,
        "advance_required": 60.00,
        "balance_due_on_delivery": 700.00,
    }
    assert public_projection(answer) == answer
