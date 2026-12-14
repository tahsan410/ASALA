"""The wire shapes of the public order tracking.

Two rules shape everything in this file:

* **The answer is a projection.** The response model names the fields a guest
  may see. A field that is not named here does not exist in the answer, so a
  phone number, an address, a TrxID or a payment detail cannot leak into it
  even by accident.

* **A failure never says why.** A wrong order number, a wrong phone and an
  order that does not exist all get the same generic answer, so an order
  cannot be guessed by comparing the answers.
"""
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.checkout.phone import normalize_bd_phone
from app.tracking_rules import normalize_tracking_phone


class ApiModel(BaseModel):
    """The base of the public tracking shapes: camelCase, like every other API."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class TrackingRequest(ApiModel):
    """What a guest sends to look up an order."""

    #: The order number the customer was given: "ASALA-000123".
    order_number: str = Field(min_length=1, max_length=32)
    #: The phone number that was used on the order.
    phone: str = Field(min_length=1, max_length=64)

    @field_validator("phone")
    @classmethod
    def _normalise_phone(cls, value: str) -> str:
        """The phone is normalised the way the checkout normalises it.

        The normalised form is what the hash is computed over, so
        `01712345678`, `+8801712345678` and the Bengali digits are one phone
        and not three. The raw text is never stored and never hashed.
        """
        return normalize_bd_phone(value.strip()) or value.strip()

    @model_validator(mode="after")
    def _must_be_a_usable_phone(self) -> "TrackingRequest":
        """The phone has to be one the shop would recognise.

        A phone that cannot be normalised is refused at the edge, so a
        malformed attempt never reaches the rate-limit table. It cannot match
        an order either way, so refusing it early leaks nothing.
        """
        if normalize_tracking_phone(self.phone) is None:
            raise ValueError("The phone number is not a valid number.")
        return self


class TrackingItemOut(ApiModel):
    """One line of the order, as a guest may see it."""

    product_name: str
    variant_label: str
    quantity: int
    unit_price: float
    line_total: float


class TrackingOrderOut(ApiModel):
    """What a guest sees after a successful lookup.

    **Nothing private is in this model.** There is no contact name, no
    contact phone, no e-mail, no shipping address, no TrxID, no payer's last
    four digits and no internal hash. The model itself is the boundary: a
    field that is not here cannot be sent.
    """

    order_number: str
    status: str
    placed_at: str
    delivery_zone_name: str
    ship_district: str
    ship_area: str
    items: list[TrackingItemOut]
    subtotal: float
    discount_total: float
    delivery_charge: float
    total: float
    advance_required: float
    balance_due_on_delivery: float
    advance_status: str


class TrackingNotFoundOut(ApiModel):
    """The one answer a guest gets when the details do not match."""

    code: str
    message: str


class TrackingRateLimitedOut(ApiModel):
    """The answer when the per-identifier limit has been reached."""

    code: str
    message: str
    retry_after_seconds: int


__all__ = [
    "TrackingItemOut",
    "TrackingNotFoundOut",
    "TrackingOrderOut",
    "TrackingRateLimitedOut",
    "TrackingRequest",
]
