"""Importing this package registers every model on Base.metadata."""
from app.models import (  # noqa: F401
    audit,
    catalog,
    checkout,
    identity,
    inventory,
    orders,
    rewards,
    sales,
    tracking,
)
from app.models.base import Base

__all__ = ["Base"]
