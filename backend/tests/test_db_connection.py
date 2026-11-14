import pytest

from app.config import get_settings
from app.db import check_database

pytestmark = pytest.mark.db


@pytest.mark.skipif(get_settings().database_url is None, reason="ASALA_DATABASE_URL is not set")
def test_database_answers_select_1():
    check_database()
