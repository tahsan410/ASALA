"""JSON shapes of the checkout API (camelCase on the wire). Requests reject unknown fields, so a browser cannot
send a price, a delivery charge or a total of its own: those are always calculated from the database."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.checkout.phone import normalize_bd_phone
from app.checkout.rules import clean_text, normalize_trx_id

PaymentMethod = Literal["cod", "bkash", "nagad"]
AdvanceMethod = Literal["bkash", "nagad"]


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class StrictRequest(ApiModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------- request

class OrderLineIn(StrictRequest):
    variant_id: uuid.UUID
    quantity: int = Field(ge=1, le=99)


class CheckoutRequest(StrictRequest):
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")
    items: list[OrderLineIn] = Field(min_length=1, max_length=30)
    customer_name: str = Field(min_length=2, max_length=80)
    phone: str = Field(min_length=6, max_length=32)
    delivery_zone: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    district: str = Field(min_length=2, max_length=60)
    area: str | None = Field(default=None, max_length=80)
    address_line: str = Field(min_length=10, max_length=300)
    delivery_notes: str | None = Field(default=None, max_length=300)
    payment_method: PaymentMethod
    advance_method: AdvanceMethod | None = None
    trx_id: str | None = Field(default=None, max_length=40)
    payer_last4: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    # What the customer saw as the total. It is only compared with the real total, never used as a price.
    expected_total: Decimal | None = Field(default=None, ge=0, le=Decimal("10000000"), max_digits=12, decimal_places=2)

    @field_validator("customer_name", "district", "address_line", mode="after")
    @classmethod
    def _tidy_required_text(cls, value: str, info) -> str:  # type: ignore[no-untyped-def]
        cleaned = clean_text(value)
        minimum = {"customer_name": 2, "district": 2, "address_line": 10}[info.field_name]
        if cleaned is None or len(cleaned) < minimum:
            raise ValueError(f"must have at least {minimum} characters")
        return cleaned

    @field_validator("area", "delivery_notes", mode="after")
    @classmethod
    def _tidy_optional_text(cls, value: str | None) -> str | None:
        return clean_text(value)

    @field_validator("phone", mode="after")
    @classmethod
    def _normalise_phone(cls, value: str) -> str:
        normalised = normalize_bd_phone(value)
        if normalised is None:
            raise ValueError("must be a valid Bangladeshi mobile number")
        return normalised

    @field_validator("trx_id", mode="after")
    @classmethod
    def _normalise_trx_id(cls, value: str | None) -> str | None:
        if value is None or value.strip() == "":
            return None
        normalised = normalize_trx_id(value)
        if normalised is None:
            raise ValueError("must be 6 to 20 letters or digits")
        return normalised

    @field_validator("items", mode="after")
    @classmethod
    def _no_duplicate_variants(cls, value: list[OrderLineIn]) -> list[OrderLineIn]:
        if len({line.variant_id for line in value}) != len(value):
            raise ValueError("the same product variant appears twice")
        return value


# ---------------------------------------------------------------- options

class ZoneOut(ApiModel):
    code: str
    name: str
    charge: float  # BDT
    min_order_amount: float | None
    free_delivery_min_order: float | None


class PaymentNumbersOut(ApiModel):
    bkash: str | None
    nagad: str | None


class CheckoutOptions(ApiModel):
    zones: list[ZoneOut]
    payment_numbers: PaymentNumbersOut


# ---------------------------------------------------------------- response (no internal ids)

class ConfirmationItem(ApiModel):
    name: str
    variant_label: str
    quantity: int
    unit_price: float
    line_total: float


class ConfirmationDelivery(ApiModel):
    zone_name: str
    district: str
    area: str | None


class ConfirmationPayment(ApiModel):
    method: AdvanceMethod
    amount: float
    status: str  # "awaiting_verification" right after checkout: a submitted TrxID is never "verified" by checkout
    trx_id_masked: str


class OrderConfirmation(ApiModel):
    order_number: str
    status: str  # "pending" right after checkout; an admin confirms it later
    placed_at: datetime
    replayed: bool
    customer_name: str
    phone_masked: str
    delivery: ConfirmationDelivery
    items: list[ConfirmationItem]
    subtotal: float
    delivery_charge: float
    total: float
    payment_method: PaymentMethod
    advance_required: float
    balance_due_on_delivery: float
    advance_status: str  # "not_required" or the status of the advance payment ("awaiting_verification" after checkout)
    payment: ConfirmationPayment | None
