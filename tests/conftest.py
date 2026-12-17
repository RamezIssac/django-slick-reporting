"""pytest settings for the mutation run (scripts/mutate_changed.py); `python runtests.py` does not load this file."""

import pytest
from django.conf import settings


@pytest.fixture(scope="session")
def django_db_modify_db_settings():
    """Give each mutmut worker its own in-memory test database: workers sharing the tst_db.sqlite3 file fail."""
    settings.DATABASES["default"]["TEST"]["NAME"] = ":memory:"
