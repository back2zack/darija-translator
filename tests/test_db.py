"""Tests for backend/db.py. They never touch the real (Supabase) database."""

import pytest
from sqlalchemy import create_engine

from backend import db


@pytest.mark.parametrize(
    "given, expected",
    [
        ("postgresql://u:p@host:5432/postgres", "postgresql+psycopg://u:p@host:5432/postgres"),
        ("postgres://u:p@host:5432/postgres", "postgresql+psycopg://u:p@host:5432/postgres"),
        ("postgresql+psycopg://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
        ("sqlite://", "sqlite://"),
    ],
)
def test_to_sqlalchemy_url(given, expected):
    assert db.to_sqlalchemy_url(given) == expected


def test_check_database_answers():
    # An in-memory SQLite database stands in for Postgres.
    assert db.check_database(create_engine("sqlite://")) is True


def test_missing_database_url_gives_a_clear_error(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    db.get_engine.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
            db.get_engine()
    finally:
        db.get_engine.cache_clear()
