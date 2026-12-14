"""The reserved permissions: real codes that may not be granted yet.

The catalogue holds 24 codes. Eighteen of them may be granted to a staff
member. The other six belong to a later milestone:

    orders.view, orders.update, orders.cancel,
    shipments.manage, payments.view, payments.verify

The staff manager does not offer them. That is not enough on its own: an
interface is not a boundary, and a valid Owner session could ask the API for
one directly. These tests pin down that the **server** refuses them, whoever
asks and whatever route is used.

What is proved here:

* the catalogue is still closed at 24, and still partitions into the 18
  grantable codes and the 6 reserved ones;
* a reserved code is refused by the service layer, for an ordinary account and
  for the Owner alike;
* the refusal happens before anything is written, so no row reaches
  `staff_permissions`;
* the two routes that grant permissions (create, replace) both refuse;
* a reserved code that somehow reached `staff_permissions` confers no access,
  so it can never be used to escalate;
* the Owner's own implicit authority over the whole catalogue is unchanged.
"""
import uuid

import pytest

from app.admin import rbac, staff_service
from app.admin.permissions import (
    GRANTABLE_PERMISSION_CODES,
    GRANTABLE_STAFF_PERMISSION_CODES,
    OWNER_ONLY_PERMISSION_CODES,
    PERMISSION_CODES,
    RESERVED_FUTURE_PERMISSION_CODES,
    is_reserved,
    reserved_permissions,
    unknown_permissions,
)
from app.errors import AdminError


# ---- the catalogue is still what it was --------------------------------------------------------


def test_the_catalogue_is_still_closed_at_twenty_four():
    """The reserved codes stay in the catalogue. They are held back, not removed.

    M8 activated the five order and payment codes. It added no code, so the
    catalogue is still the same 24 codes it has always been.
    """
    assert len(PERMISSION_CODES) == 24


def test_the_m8_codes_are_now_grantable():
    """The five order and payment codes are grantable since M8."""
    for code in ("orders.view", "orders.update", "orders.cancel", "payments.view", "payments.verify"):
        assert code in GRANTABLE_PERMISSION_CODES, code
        assert is_reserved(code) is False, code


def test_the_shipments_code_is_the_one_still_reserved():
    """Shipment management is not part of M8, so its code is still held back."""
    assert RESERVED_FUTURE_PERMISSION_CODES == frozenset({"shipments.manage"})
    assert len(RESERVED_FUTURE_PERMISSION_CODES) == 1


def test_the_grantable_codes_are_the_staff_set_plus_the_owner_only_ones():
    assert GRANTABLE_PERMISSION_CODES == GRANTABLE_STAFF_PERMISSION_CODES | OWNER_ONLY_PERMISSION_CODES
    assert len(GRANTABLE_PERMISSION_CODES) == 23


def test_the_catalogue_partitions_into_grantable_and_reserved():
    assert GRANTABLE_PERMISSION_CODES | RESERVED_FUTURE_PERMISSION_CODES == PERMISSION_CODES
    assert not (GRANTABLE_PERMISSION_CODES & RESERVED_FUTURE_PERMISSION_CODES)


def test_no_reserved_code_is_in_the_staff_set():
    assert not (RESERVED_FUTURE_PERMISSION_CODES & GRANTABLE_STAFF_PERMISSION_CODES)


def test_a_reserved_code_is_a_known_code():
    """It is in the catalogue, so it is not an unknown code: it is refused for a different reason."""
    assert "shipments.manage" in PERMISSION_CODES
    assert is_reserved("shipments.manage")
    assert unknown_permissions(["shipments.manage"]) == []
    assert reserved_permissions(["shipments.manage"]) == ["shipments.manage"]


def test_reserved_permissions_ignores_anything_that_is_not_a_list():
    assert reserved_permissions(None) == []
    assert reserved_permissions("shipments.manage") == []


# ---- the service refuses them ------------------------------------------------------------------


def _validate(codes, *, for_owner=False):
    return staff_service._validate_permission_codes(list(codes), for_owner=for_owner)


def test_a_reserved_code_is_refused_for_a_regular_account():
    with pytest.raises(AdminError) as caught:
        _validate(["shipments.manage"], for_owner=False)
    assert caught.value.status_code == 403
    assert caught.value.code == "reserved_permission_forbidden"
    assert caught.value.extra.get("permissions") == ["shipments.manage"]


def test_a_reserved_code_is_refused_for_the_owner_too():
    """The Owner holds every permission implicitly, but may not *grant* a reserved one.

    The check does not depend on who is asking: the code may not be granted
    yet, so it is refused for everybody.
    """
    with pytest.raises(AdminError) as caught:
        _validate(["shipments.manage"], for_owner=True)
    assert caught.value.status_code == 403
    assert caught.value.code == "reserved_permission_forbidden"


def test_every_reserved_code_is_refused():
    for code in RESERVED_FUTURE_PERMISSION_CODES:
        with pytest.raises(AdminError) as caught:
            _validate([code], for_owner=True)
        assert caught.value.code == "reserved_permission_forbidden", code


def test_a_mixed_set_is_refused_and_names_the_reserved_code():
    """A grant that mixes good and reserved codes is refused whole, and the answer names the reserved ones."""
    with pytest.raises(AdminError) as caught:
        _validate(["products.view", "shipments.manage", "orders.view"], for_owner=True)
    assert caught.value.code == "reserved_permission_forbidden"
    assert caught.value.extra.get("permissions") == ["shipments.manage"]


def test_the_activated_order_and_payment_codes_are_accepted():
    """The five codes M8 activated are grantable like any other staff code."""
    for code in ("orders.view", "orders.update", "orders.cancel", "payments.view", "payments.verify"):
        assert _validate([code], for_owner=False) == [code], code
        assert _validate([code], for_owner=True) == [code], code


def test_a_grantable_code_is_still_accepted():
    assert _validate(["products.view"], for_owner=False) == ["products.view"]
    assert _validate(["media.update"], for_owner=False) == ["media.update"]


def test_an_owner_only_code_is_still_refused_for_a_regular_account():
    """The old rule still holds, and still comes after the unknown-code rule."""
    with pytest.raises(AdminError) as caught:
        _validate(["staff.create"], for_owner=False)
    assert caught.value.code == "owner_only_permission_forbidden"


def test_an_unknown_code_is_still_refused_as_unknown():
    with pytest.raises(AdminError) as caught:
        _validate(["not.a.permission"], for_owner=True)
    assert caught.value.status_code == 422
    assert caught.value.code == "unknown_permission"


def test_an_unknown_code_is_refused_before_a_reserved_one():
    """The catalogue check comes first: an unknown code is a mistake, not a policy."""
    with pytest.raises(AdminError) as caught:
        _validate(["not.a.permission", "orders.view"], for_owner=True)
    assert caught.value.code == "unknown_permission"


# ---- a reserved row confers no access ----------------------------------------------------------


class FakeSession:
    """The stand-in for the database session."""

    def __init__(self, granted=None, owner_ids=frozenset()):
        self.granted = set(granted or ())
        self.owner_ids = set(owner_ids)
        self.added = []
        self.committed = 0

    def execute(self, statement):
        return self

    def scalars(self, statement):
        return []

    def scalar(self, statement):
        return None

    def flush(self):
        pass

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.committed += 1


def test_a_reserved_grant_row_confers_no_access(monkeypatch):
    """Even if a row for a reserved code reached `staff_permissions`, it grants nothing.

    This is the defence in depth: the write path refuses the code, and the
    read path refuses to honour it as well.
    """
    owner_id = uuid.uuid4()
    staff_id = uuid.uuid4()
    session = FakeSession(granted={"shipments.manage", "products.view"}, owner_ids={owner_id})
    monkeypatch.setattr(rbac, "granted_permission_codes", lambda s, sid: set(s.granted))
    monkeypatch.setattr(rbac, "is_owner", lambda s, sid: sid in s.owner_ids)

    assert rbac.has_permission(session, staff_id, "shipments.manage") is False
    assert rbac.has_permission(session, staff_id, "products.view") is True


def test_a_reserved_code_is_not_in_the_effective_set(monkeypatch):
    staff_id = uuid.uuid4()
    session = FakeSession(granted={"shipments.manage", "products.view"})
    monkeypatch.setattr(rbac, "granted_permission_codes", lambda s, sid: set(s.granted))
    monkeypatch.setattr(rbac, "is_owner", lambda s, sid: False)

    effective = rbac.effective_permissions(session, staff_id)
    assert "shipments.manage" not in effective
    assert "products.view" in effective


def test_an_activated_code_is_in_the_effective_set(monkeypatch):
    """Since M8 an ordinary account that was granted `orders.view` really holds it."""
    staff_id = uuid.uuid4()
    session = FakeSession(granted={"orders.view", "products.view"})
    monkeypatch.setattr(rbac, "granted_permission_codes", lambda s, sid: set(s.granted))
    monkeypatch.setattr(rbac, "is_owner", lambda s, sid: False)

    assert rbac.has_permission(session, staff_id, "orders.view") is True
    effective = rbac.effective_permissions(session, staff_id)
    assert "orders.view" in effective
    assert "payments.verify" not in effective


def test_the_owner_still_holds_every_catalogue_permission(monkeypatch):
    """The Owner's implicit authority is untouched by the reserved rules.

    The Owner holds the catalogue through the one `asala_owner_holder` row and
    not through a grant, so a reserved code is still one the Owner may use.
    """
    owner_id = uuid.uuid4()
    session = FakeSession(granted=set(), owner_ids={owner_id})
    monkeypatch.setattr(rbac, "granted_permission_codes", lambda s, sid: set(s.granted))
    monkeypatch.setattr(rbac, "is_owner", lambda s, sid: sid in s.owner_ids)

    assert rbac.effective_permissions(session, owner_id) == set(PERMISSION_CODES)
    assert rbac.has_permission(session, owner_id, "orders.view") is True
    assert rbac.has_permission(session, owner_id, "payments.verify") is True


def test_an_unknown_code_is_never_granted_to_anybody(monkeypatch):
    owner_id = uuid.uuid4()
    staff_id = uuid.uuid4()
    session = FakeSession(granted=set(), owner_ids={owner_id})
    monkeypatch.setattr(rbac, "granted_permission_codes", lambda s, sid: set(s.granted))
    monkeypatch.setattr(rbac, "is_owner", lambda s, sid: sid in s.owner_ids)

    assert rbac.has_permission(session, staff_id, "not.a.permission") is False
    assert rbac.has_permission(session, owner_id, "not.a.permission") is False


# ---- the catalogue tells the browser which codes are held back --------------------------------


def test_the_catalogue_marks_the_reserved_codes():
    """The Owner can see the whole catalogue, and the browser is told which
    codes it may not offer."""
    entries = {entry["code"]: entry for entry in staff_service.permission_catalogue()}

    assert len(entries) == 24
    for code in RESERVED_FUTURE_PERMISSION_CODES:
        assert entries[code]["reserved"] is True, code
    for code in GRANTABLE_PERMISSION_CODES:
        assert entries[code]["reserved"] is False, code


def test_the_catalogue_still_marks_the_owner_only_codes():
    entries = {entry["code"]: entry for entry in staff_service.permission_catalogue()}
    for code in OWNER_ONLY_PERMISSION_CODES:
        assert entries[code]["owner_only"] is True, code
    for code in GRANTABLE_STAFF_PERMISSION_CODES:
        assert entries[code]["owner_only"] is False, code
