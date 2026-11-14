from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL, make_url

from app.config import get_settings

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def normalize_database_url(raw: str) -> URL:
    """Accept postgres:// or postgresql:// URLs, use the psycopg 3 driver, require SSL remotely."""
    raw = raw.strip()
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    url = make_url(raw)
    if url.get_backend_name() != "postgresql":
        raise ValueError("ASALA_DATABASE_URL must be a PostgreSQL URL")
    url = url.set(drivername="postgresql+psycopg")
    if url.host not in LOCAL_HOSTS and "sslmode" not in url.query:
        url = url.update_query_dict({"sslmode": "require"})
    return url


@lru_cache
def get_engine() -> Engine:
    """Created on first use, so /health and tests never need a database."""
    secret = get_settings().database_url
    if secret is None:
        raise RuntimeError("ASALA_DATABASE_URL is not set")
    return create_engine(
        normalize_database_url(secret.get_secret_value()),
        pool_size=3,
        max_overflow=2,
        pool_timeout=10,
        pool_pre_ping=True,  # Neon computes sleep; test connections before use
        pool_recycle=300,
        # prepare_threshold=None: Neon's pooled (PgBouncer) endpoint does not support
        # server-side prepared statements.
        connect_args={"connect_timeout": 10, "prepare_threshold": None},
    )


def check_database() -> None:
    """Connectivity check: runs SELECT 1."""
    with get_engine().connect() as conn:
        if conn.execute(text("SELECT 1")).scalar_one() != 1:
            raise RuntimeError("Unexpected result from SELECT 1")


def redact(message: str) -> str:
    """Remove the connection URL and password from any text before it is shown."""
    secret = get_settings().database_url
    if secret is None:
        return message
    raw = secret.get_secret_value()
    message = message.replace(raw, "***")
    try:
        password = make_url(raw).password
    except Exception:
        password = None
    if password:
        message = message.replace(password, "***")
    return message
