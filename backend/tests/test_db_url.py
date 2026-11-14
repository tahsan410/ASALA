import pytest

from app.db import normalize_database_url


def test_remote_url_gets_psycopg_driver_and_ssl():
    url = normalize_database_url("postgresql://user:pw@ep-test-pooler.example.neon.tech/neondb")
    assert url.drivername == "postgresql+psycopg"
    assert url.query["sslmode"] == "require"


def test_postgres_scheme_accepted_and_local_host_not_forced_to_ssl():
    url = normalize_database_url("postgres://user:pw@localhost/db")
    assert url.drivername == "postgresql+psycopg"
    assert "sslmode" not in url.query


def test_non_postgres_url_is_rejected():
    with pytest.raises(ValueError):
        normalize_database_url("mysql://user:pw@host/db")
