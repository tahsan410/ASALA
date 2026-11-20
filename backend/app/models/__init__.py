"""Importing this package registers every model on Base.metadata."""
from app.models import audit, catalog, checkout, identity, inventory, orders, rewards, sales  # noqa: F401
from app.models.base import Base

__all__ = ["Base"]
