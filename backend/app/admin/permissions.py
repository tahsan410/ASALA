"""The permission catalogue: the one place where a permission code is defined.

The access to the admin area is decided by these codes and by nothing else. A
permission is granted to one staff member at a time and stored in
`staff_permissions`; a role may carry a bundle of them (`role_permissions`),
but a role is never the thing that is checked at request time.

Two rules make this safe:

* **The catalogue is closed.** A code that is not in `ALL_PERMISSIONS` does not
  exist. The API never accepts a permission string from the browser, so there is
  no way to invent one.
* **Owner-only permissions are not grantable.** `OWNER_ONLY_PERMISSION_CODES`
  may only sit on the Owner's account. A regular Admin can never be given
  `staff.create`, so a regular Admin can never create an account, never grant a
  permission and never change anybody's access.

The permission groups at the bottom are a convenience only. They are expanded
into plain permission codes at the moment they are used and the plain codes are
what gets stored, so changing a group later never changes anybody's access
silently (docs/ADMIN.md).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class PermissionDef:
    """One permission: its stable code, a short description and who may hold it."""

    code: str
    description: str
    owner_only: bool = False


def _p(code: str, description: str, owner_only: bool = False) -> PermissionDef:
    return PermissionDef(code=code, description=description, owner_only=owner_only)


# The catalogue. The order is the order the Owner sees in the picker.
ALL_PERMISSIONS: tuple[PermissionDef, ...] = (
    # --- products (M6) ---
    _p("products.view", "পণ্য দেখা (Products: read)"),
    _p("products.create", "নতুন পণ্য ও ভ্যারিয়েন্ট তৈরি (Products and variants: create)"),
    _p("products.update", "পণ্য ও ভ্যারিয়েন্ট সম্পাদনা, দাম বদলানো (Products and variants: edit)"),
    _p("products.archive", "পণ্য ও ভ্যারিয়েন্ট আর্কাইভ (Products and variants: archive)"),
    # --- categories (M6) ---
    _p("categories.view", "ক্যাটাগরি দেখা (Categories: read)"),
    _p("categories.manage", "ক্যাটাগরি তৈরি ও সম্পাদনা (Categories: create and edit)"),
    # --- inventory (M6) ---
    _p("inventory.view", "স্টক দেখা (Stock: read)"),
    _p("inventory.adjust", "স্টক পরিবর্তন (Stock: adjust)"),
    # --- media (M6) ---
    _p("media.view", "ছবি দেখা (Pictures: read)"),
    _p("media.upload", "ছবি আপলোড (Pictures: upload)"),
    _p("media.update", "ছবির বিবরণ ও প্রধান ছবি বদলানো (Pictures: edit)"),
    _p("media.delete", "ছবি মুছে ফেলা (Pictures: delete)"),
    # --- staff (Owner only) ---
    _p("staff.view", "কর্মীদের তালিকা দেখা (Staff: read)", owner_only=True),
    _p("staff.create", "কর্মী তৈরি ও অনুমতি বণ্টন (Staff: create and grant permissions)", owner_only=True),
    _p("staff.update", "কর্মীর তথ্য সম্পাদনা (Staff: edit)", owner_only=True),
    _p("staff.suspend", "কর্মী স্থগিত ও পুনরায় চালু (Staff: suspend and reactivate)", owner_only=True),
    # --- reserved for later milestones ---
    _p("orders.view", "অর্ডার দেখা (Orders: read)"),
    _p("orders.update", "অর্ডারের অবস্থা বদলানো (Orders: update)"),
    _p("orders.cancel", "অর্ডার বাতিল (Orders: cancel)"),
    _p("shipments.manage", "ডেলিভারি ও শিপমেন্ট ব্যবস্থাপনা (Shipments and delivery: manage)"),
    _p("payments.view", "পেমেন্ট দেখা (Payments: read)"),
    _p("payments.verify", "পেমেন্ট যাচাই (Payments: verify)"),
    _p("settings.manage", "সেটিংস বদলানো (Settings: manage)", owner_only=True),
    _p("audit.view", "অডিট লগ দেখা (Audit log: read)", owner_only=True),
)

# The codes that exist, for a fast membership test.
PERMISSION_CODES: frozenset[str] = frozenset(permission.code for permission in ALL_PERMISSIONS)

# The codes only the Owner may hold.
OWNER_ONLY_PERMISSION_CODES: frozenset[str] = frozenset(
    permission.code for permission in ALL_PERMISSIONS if permission.owner_only
)

# The codes an ordinary staff member may hold. These are the ones the Owner may
# grant; the owner-only codes are never in this set, because a regular Admin can
# never hold one.
#
# The name is milestone-neutral on purpose: the set grows as the milestones
# arrive, so a name like "M6_PERMISSION_CODES" would be a lie after M7 and M8.
# It was renamed when M8 activated the order and payment codes.
GRANTABLE_STAFF_PERMISSION_CODES: frozenset[str] = frozenset(
    {
        # --- products (M6) ---
        "products.view",
        "products.create",
        "products.update",
        "products.archive",
        # --- categories (M6) ---
        "categories.view",
        "categories.manage",
        # --- inventory (M6) ---
        "inventory.view",
        "inventory.adjust",
        # --- media (M6) ---
        "media.view",
        "media.upload",
        "media.update",
        "media.delete",
        # --- orders (M8) ---
        "orders.view",
        "orders.update",
        "orders.cancel",
        # --- payments (M8) ---
        "payments.view",
        "payments.verify",
    }
)

# The codes that exist in the catalogue but are held back for a later
# milestone. They are real codes: the catalogue is closed at 24, and the
# migration seeds every one of them, so the codes are stable and the Owner can
# see what is coming.
#
# They are NOT grantable yet. The staff manager does not offer them, and the
# API refuses them as well, so a reserved code cannot be granted by calling
# the API directly with a valid Owner session. Without the server-side
# refusal the UI would be the only thing standing between the catalogue and a
# grant, and that is not a boundary: it is a suggestion.
#
# When a milestone arrives, the code moves into
# GRANTABLE_STAFF_PERMISSION_CODES and it becomes grantable. Nothing else has
# to change: the read path reads the same set, so a code that may not be
# granted may not be used either.
RESERVED_FUTURE_PERMISSION_CODES: frozenset[str] = frozenset(
    {
        # --- shipments: not in M8 ---
        "shipments.manage",
    }
)

# The codes that are held for a later milestone, plus the owner-only codes.
RESERVED_PERMISSION_CODES: frozenset[str] = PERMISSION_CODES - GRANTABLE_STAFF_PERMISSION_CODES

# The codes that may be granted to a staff member through the API. This is the
# staff set plus the owner-only codes: the Owner holds the owner-only codes
# implicitly, and they are the ones a regular account may never be given.
GRANTABLE_PERMISSION_CODES: frozenset[str] = (
    GRANTABLE_STAFF_PERMISSION_CODES | OWNER_ONLY_PERMISSION_CODES
)

# The codes the catalogue holds that no grant may name yet.
UNGRANTABLE_PERMISSION_CODES: frozenset[str] = RESERVED_FUTURE_PERMISSION_CODES

# The description of one permission, for the Owner when a code is not known.
PERMISSION_DESCRIPTIONS: dict[str, str] = {permission.code: permission.description for permission in ALL_PERMISSIONS}


def is_known_permission(code: str) -> bool:
    """True when the code is one of ours. An unknown code is refused, never ignored."""
    return code in PERMISSION_CODES


def is_owner_only(code: str) -> bool:
    """True when only the Owner may hold this permission."""
    return code in OWNER_ONLY_PERMISSION_CODES


def unknown_permissions(codes: object) -> list[str]:
    """The codes in the input that are not in the catalogue."""
    if not isinstance(codes, (list, tuple, set, frozenset)):
        return []
    return sorted({str(code) for code in codes if str(code) not in PERMISSION_CODES})


def reserved_permissions(codes: object) -> list[str]:
    """The codes in the input that exist but may not be granted yet.

    A reserved code is a real code that the catalogue holds for a later
    milestone. The staff manager does not offer it, so it must not be
    grantable through the API either: otherwise the interface is the only
    thing refusing it, and an interface is not a boundary.
    """
    if not isinstance(codes, (list, tuple, set, frozenset)):
        return []
    return sorted({str(code) for code in codes if str(code) in UNGRANTABLE_PERMISSION_CODES})


def is_reserved(code: str) -> bool:
    """True when the code exists but may not be granted yet."""
    return code in UNGRANTABLE_PERMISSION_CODES


# ------------------------------------------------------------------ permission groups

@dataclass(frozen=True)
class PermissionGroup:
    """A convenience preset. It expands to plain codes; it is never stored."""

    code: str
    name: str
    permissions: tuple[str, ...]


# The presets the Owner may pick in the staff manager. None of them carries a
# `staff.*` permission: only the Owner creates staff and grants permissions.
PERMISSION_GROUPS: tuple[PermissionGroup, ...] = (
    PermissionGroup(
        code="catalogue_manager",
        name="ক্যাটালগ ম্যানেজার (Catalogue manager)",
        permissions=("products.view", "products.update", "categories.view"),
    ),
    PermissionGroup(
        code="inventory_manager",
        name="ইনভেন্টরি ম্যানেজার (Inventory manager)",
        permissions=("products.view", "inventory.view", "inventory.adjust"),
    ),
    PermissionGroup(
        code="catalogue_and_inventory",
        name="ক্যাটালগ ও ইনভেন্টরি (Catalogue and inventory)",
        permissions=(
            "products.view",
            "products.create",
            "products.update",
            "products.archive",
            "categories.view",
            "inventory.view",
            "inventory.adjust",
        ),
    ),
    PermissionGroup(
        code="media_manager",
        name="মিডিয়া ম্যানেজার (Media manager)",
        permissions=("products.view", "media.view", "media.upload", "media.update"),
    ),
    PermissionGroup(
        code="order_manager",
        name="অর্ডার ম্যানেজার (Order manager)",
        permissions=("orders.view", "orders.update", "orders.cancel", "payments.view", "payments.verify"),
    ),
    PermissionGroup(
        code="payment_manager",
        name="পেমেন্ট ম্যানেজার (Payment manager)",
        permissions=("orders.view", "payments.view", "payments.verify"),
    ),
    PermissionGroup(
        code="read_only",
        name="শুধু দেখা (Read only)",
        permissions=(
            "products.view",
            "categories.view",
            "inventory.view",
            "media.view",
            "orders.view",
            "payments.view",
        ),
    ),
)

# The groups by code, for a fast lookup.
PERMISSION_GROUPS_BY_CODE: dict[str, PermissionGroup] = {group.code: group for group in PERMISSION_GROUPS}


def group_permissions(group_code: str) -> tuple[str, ...]:
    """The plain permission codes of one group. Unknown group -> no permissions."""
    group = PERMISSION_GROUPS_BY_CODE.get(group_code)
    return group.permissions if group is not None else ()


__all__ = [
    "ALL_PERMISSIONS",
    "GRANTABLE_PERMISSION_CODES",
    "GRANTABLE_STAFF_PERMISSION_CODES",
    "OWNER_ONLY_PERMISSION_CODES",
    "PERMISSION_CODES",
    "PERMISSION_DESCRIPTIONS",
    "PERMISSION_GROUPS",
    "PERMISSION_GROUPS_BY_CODE",
    "RESERVED_FUTURE_PERMISSION_CODES",
    "RESERVED_PERMISSION_CODES",
    "PermissionDef",
    "PermissionGroup",
    "group_permissions",
    "is_known_permission",
    "is_owner_only",
    "unknown_permissions",
]
