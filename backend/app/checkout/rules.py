"""Checkout business rules as pure functions (no database, no framework), so each rule is easy to test.

Rules (docs/MVP_SCOPE.md section 4):
  * advance required = delivery charge, always;
  * a zero advance (for example BPATC) needs no payment record;
  * an advance needs a bKash or Nagad TrxID; a TrxID that was submitted is NOT a verified payment.
"""
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

PAYMENT_METHODS = ("cod", "bkash", "nagad")
ADVANCE_METHODS = ("bkash", "nagad")

_TRXID = re.compile(r"^[A-Z0-9]{6,20}$")
_ORDER_NUMBER = re.compile(r"^ASALA-([0-9]{6,})$")


class PaymentRuleError(ValueError):
    """A payment field is missing or does not fit the order. `code` is stable and shown to the browser."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class AdvancePlan:
    advance_required: Decimal
    advance_method: str | None  # None when no advance is needed
    trx_id: str | None
    payer_last4: str | None

    @property
    def needs_payment_record(self) -> bool:
        return self.advance_required > 0


def clean_text(raw: str | None) -> str | None:
    """Collapse whitespace, drop control characters, normalise Unicode. None when nothing is left."""
    if raw is None:
        return None
    text = unicodedata.normalize("NFC", raw)
    kept = [" " if ch.isspace() else ch for ch in text if ch.isspace() or unicodedata.category(ch) not in ("Cc", "Cs")]
    result = " ".join("".join(kept).split())
    return result or None


def normalize_trx_id(raw: str | None) -> str | None:
    """Upper-case TrxID of 6 to 20 letters or digits, or None when it does not look like one."""
    if raw is None:
        return None
    value = raw.strip().upper()
    return value if _TRXID.match(value) else None


def delivery_charge(zone_charge: Decimal, free_delivery_min_order: Decimal | None, subtotal: Decimal) -> Decimal:
    """The zone's charge, or 0 when the zone has a free-delivery threshold that the subtotal reaches."""
    if free_delivery_min_order is not None and subtotal >= free_delivery_min_order:
        return Decimal("0.00")
    return zone_charge


def plan_advance(
    *,
    payment_method: str,
    advance_method: str | None,
    trx_id: str | None,
    payer_last4: str | None,
    delivery_charge_amount: Decimal,
) -> AdvancePlan:
    """Decide what has to be paid in advance and which payment fields are needed. Raises PaymentRuleError."""
    if payment_method not in PAYMENT_METHODS:
        raise PaymentRuleError("payment_method_invalid", "Unknown payment method.")
    advance = delivery_charge_amount

    if advance <= 0:
        if advance_method or trx_id or payer_last4:
            raise PaymentRuleError("payment_not_required", "No advance payment is needed for this order.")
        return AdvancePlan(Decimal("0.00"), None, None, None)

    if payment_method in ADVANCE_METHODS:
        if advance_method not in (None, payment_method):
            raise PaymentRuleError("payment_details_invalid", "The advance payment method does not match the chosen payment method.")
        method = payment_method
    else:  # cash on delivery: the advance is sent by bKash or Nagad
        if advance_method not in ADVANCE_METHODS:
            raise PaymentRuleError("payment_details_required", "Choose bKash or Nagad for the advance payment.")
        method = advance_method

    if trx_id is None:
        raise PaymentRuleError("payment_details_required", "The TrxID of the advance payment is required.")
    return AdvancePlan(advance, method, trx_id, payer_last4)


def request_fingerprint(payload: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON of an already normalised request (never includes the idempotency key)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def format_order_number(sequence_value: str) -> str:
    """'123' -> 'ASALA-000123'. The database stores only the sequence number."""
    if not sequence_value.isdigit():
        raise ValueError("order number must be digits")
    return f"ASALA-{int(sequence_value):06d}"


def parse_order_number(text: str) -> str | None:
    """'ASALA-000123' -> '123' (used by order tracking later), or None."""
    match = _ORDER_NUMBER.match(text.strip().upper())
    return str(int(match.group(1))) if match else None


def mask_trx_id(trx_id: str) -> str:
    """ABCD123456 -> ••••••3456: the customer can recognise it, a screenshot does not leak it."""
    return "•" * max(len(trx_id) - 4, 0) + trx_id[-4:]
