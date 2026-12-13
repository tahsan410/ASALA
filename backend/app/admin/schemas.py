"""JSON shapes of the admin API. camelCase on the wire, like the catalogue API."""
import uuid
from datetime import datetime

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
    # The permission codes this account may use. The Owner has all of them;
    # everybody else has exactly what was granted to that account.
    permissions: list[str] = Field(default_factory=list)
    # True for the one designated Owner. The Owner holds every permission.
    is_owner: bool = False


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


class StaffCreateRequest(ApiModel):
    """A new Admin or Staff account.

    There is no `role` field on purpose: a super_admin is never created
    through this API, and the permissions are granted separately.
    """

    email: str = Field(min_length=3, max_length=255)
    full_name: str = Field(min_length=1, max_length=255)
    # The permissions the account starts with. Every code must be in the
    # catalogue, and an owner-only code is refused.
    permissions: list[str] = Field(default_factory=list)


class StaffUpdateRequest(ApiModel):
    """A change to a staff member's details. The status is not changed here."""

    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    email: str | None = Field(default=None, min_length=3, max_length=255)


class StaffSuspendRequest(ApiModel):
    """Why the account is suspended or lifted again."""

    reason: str = Field(min_length=1, max_length=500)


class PermissionGrantRequest(ApiModel):
    """The whole set of permissions one account holds.

    An empty list takes every permission away. Unknown codes are refused.
    """

    permissions: list[str] = Field(default_factory=list)


class StaffPermissionOut(ApiModel):
    """One staff member, as the Owner sees them."""

    id: uuid.UUID
    email: str
    full_name: str
    status: str
    role_codes: list[str]
    permissions: list[str]
    is_owner: bool
    created_at: datetime
    last_login_at: datetime | None


class StaffList(ApiModel):
    items: list[StaffPermissionOut]


class PermissionDefinitionOut(ApiModel):
    """One permission of the catalogue, for the Owner's picker."""

    code: str
    description: str
    owner_only: bool
    # True for the codes that are held for a later milestone. They are in the
    # catalogue, so the Owner can see them, but they may not be granted yet.
    reserved: bool = False


class PermissionGroupOut(ApiModel):
    """A convenience preset. It expands to plain codes; it is never stored."""

    code: str
    name: str
    permissions: list[str]


class PermissionCatalogue(ApiModel):
    """Everything the Owner's permission picker needs."""

    permissions: list[PermissionDefinitionOut]
    groups: list[PermissionGroupOut]


class StaffPermissionUpdateResponse(ApiModel):
    """The new set of permissions of one account."""

    staff_id: uuid.UUID
    permissions: list[str]
    added: list[str]
    removed: list[str]
