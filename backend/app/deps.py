"""FastAPI dependencies."""
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.db import get_engine
from app.errors import ServiceUnavailable


@lru_cache
def get_session_factory() -> "sessionmaker[Session]":
    return sessionmaker(bind=get_engine(), expire_on_commit=False, autoflush=False)


def get_session() -> Iterator[Session]:
    """One READ-ONLY database session per public request.

    The public catalogue can never write: PostgreSQL itself rejects any INSERT/UPDATE/DELETE here.
    """
    try:
        factory = get_session_factory()
    except RuntimeError as exc:  # ASALA_DATABASE_URL is not set
        raise ServiceUnavailable("The database is not configured") from exc
    with factory() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text("SET LOCAL statement_timeout = '8s'"))
        yield session


def get_write_session() -> Iterator[Session]:
    """A read-write session for the few public endpoints that create data (guest checkout)."""
    try:
        factory = get_session_factory()
    except RuntimeError as exc:  # ASALA_DATABASE_URL is not set
        raise ServiceUnavailable("The database is not configured") from exc
    with factory() as session:
        session.execute(text("SET LOCAL statement_timeout = '15s'"))
        session.execute(text("SET LOCAL lock_timeout = '5s'"))
        yield session
