"""JSON shapes of the admin API. camelCase on the wire, like the catalogue API."""
import uuid

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class LoginRequest(ApiModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=256)
    totp_code: str = Field(min_length=1, max_length=32)


class StaffOut(ApiModel):
    id: uuid.UUID
    email: str
    full_name: str
    role_codes: list[str]


class LoginResponse(ApiModel):
    """The bearer token is returned once, here. It is never stored in plain text."""

    token: str
    expires_in_minutes: int
    staff: StaffOut


class LogoutResponse(ApiModel):
    ok: bool


class ProductRefOut(ApiModel):
    id: uuid.UUID
    slug: str
    name: str


class AdminImageOut(ApiModel):
    """One product image as the admin sees it."""

    id: uuid.UUID
    product_id: uuid.UUID
    cloudinary_public_id: str
    url: str
    alt_text: str | None
    sort_order: int
    is_primary: bool


class AdminImageList(ApiModel):
    items: list[AdminImageOut]


class ImageUpdateRequest(ApiModel):
    """Any subset of the changeable fields. Unknown fields are refused."""

    alt_text: str | None = Field(default=None, max_length=500)
    sort_order: int | None = Field(default=None, ge=0, le=10000)
    is_primary: bool | None = None


class ImageDeleteResponse(ApiModel):
    ok: bool
    deleted_image_id: uuid.UUID
