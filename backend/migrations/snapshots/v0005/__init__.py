"""FROZEN snapshot of the schema as of revision 0005_tracking_rate_limit.

Never edit the v0001 or v0004 files. This package holds the schema as it
stands after `0005_tracking_rate_limit`: the v0004 tables unchanged, plus the
`tracking_failures` table that holds the public tracking rate-limit counts.

It has its own MetaData (see `v0005/base.py`): the v0001, v0004 and v0005
snapshots are three views of the schema at three points in time, and they must
not share one MetaData. If they did, loading v0005 would change what revision
0001 renders and the migration chain would create the same table twice.

The tables that did not change are copied from v0004 into this metadata; the
one that did change is declared in `v0005/tracking.py`.
"""
from migrations.snapshots.v0001 import metadata as v0001_metadata
from migrations.snapshots.v0001.base import Base as V0001Base
from migrations.snapshots.v0001.orders import order_number_seq
from migrations.snapshots.v0005.base import Base
from migrations.snapshots.v0005 import tracking  # noqa: F401

metadata = Base.metadata

__all__ = ["Base", "metadata", "order_number_seq", "V0001Base"]
