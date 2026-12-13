"""FROZEN snapshot of the schema as of revision 0004_rbac.

Never edit the v0001 files. This package holds the schema as it stands after
`0004_rbac`: the v0001 tables unchanged, plus the RBAC additions
(`staff_permissions`, `asala_owner_holder`) and the extended staff status.

It has its own MetaData (see `v0004/base.py`): the v0001 and v0004 snapshots are
two views of the schema at two points in time, and they must not share one
MetaData. If they did, loading v0004 would change what revision 0001 renders
and the migration chain would create the same table twice.

The tables that did not change are copied from v0001 into this metadata; the
ones that did change are declared in `v0004/identity.py`.
"""
from migrations.snapshots.v0001 import metadata as v0001_metadata
from migrations.snapshots.v0001.base import Base as V0001Base
from migrations.snapshots.v0001.orders import order_number_seq
from migrations.snapshots.v0004.base import Base
from migrations.snapshots.v0004 import identity  # noqa: F401

metadata = Base.metadata

__all__ = ["Base", "metadata", "order_number_seq", "V0001Base"]
