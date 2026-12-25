"""Database settings."""

import pytest
from sqlalchemy.engine import make_url

from api.config import Settings


def test_a_missing_database_password_is_refused(monkeypatch):
    monkeypatch.delenv("POSTGRES_PASSWORD")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="Set POSTGRES_PASSWORD"):
        Settings(_env_file=None)


def test_any_character_works_in_the_database_password(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    url = make_url(Settings(_env_file=None, POSTGRES_PASSWORD="p@ss:w/rd%#").DATABASE_URL)
    assert (url.password, url.host) == ("p@ss:w/rd%#", Settings().POSTGRES_HOST)
