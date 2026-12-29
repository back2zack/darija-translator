"""Tests for counting usage in the database (backend/usage.py) and the migration.

They use a temporary SQLite database in memory, never the real Supabase one.
The tables are made by the real Alembic migration, so this also checks that
migrations/versions/ creates what backend/usage.py expects.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, insert, inspect, select
from sqlalchemy.pool import StaticPool

from backend import usage
from backend.migrate import upgrade_database


@pytest.fixture
def engine():
    # StaticPool: every connection is the same one, so the in-memory database
    # (which lives inside one connection) is shared by all of them.
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        upgrade_database(conn)
    return engine


def totals(store):
    """(all calls today, read-alouds today) for the whole app."""
    counts = store.count_today()
    return counts.total, counts.speak


def store_for(engine, limit=300, speak_limit=100):
    return usage.DatabaseUsageStore(engine, limit, speak_limit)


def test_migration_creates_the_usage_table(engine):
    columns = {c["name"] for c in inspect(engine).get_columns("usage_events")}
    assert columns == {"id", "created_at", "user_id", "kind", "request_bytes"}


def test_each_allowed_call_is_one_row(engine):
    store = store_for(engine)
    assert store.try_use(usage.TRANSLATE) is None
    assert store.try_use(usage.SPEAK) is None
    with engine.connect() as conn:
        rows = conn.execute(select(usage.usage_events.c.user_id, usage.usage_events.c.kind)).all()
    assert sorted(rows) == [("family", "speak"), ("family", "translate")]
    assert totals(store) == (2, 1)


def test_daily_limit_from_the_database(engine):
    store = store_for(engine, limit=2)
    assert store.try_use(usage.TRANSCRIBE) is None
    assert store.try_use(usage.TRANSLATE) is None
    assert store.try_use(usage.TRANSLATE) == "daily_limit"
    assert totals(store) == (2, 0)  # the refused call is not stored


def test_speak_limit_from_the_database(engine):
    store = store_for(engine, limit=300, speak_limit=1)
    assert store.try_use(usage.SPEAK) is None
    assert store.try_use(usage.SPEAK) == "speak_limit"
    assert store.try_use(usage.TRANSLATE) is None  # translating still works
    assert totals(store) == (2, 1)


def test_count_survives_a_restart(engine):
    # A "restart" = a new store object on the same database.
    store_for(engine, limit=1).try_use(usage.TRANSLATE)
    assert store_for(engine, limit=1).try_use(usage.TRANSLATE) == "daily_limit"


def test_yesterdays_calls_do_not_count(engine):
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    with engine.begin() as conn:
        conn.execute(
            insert(usage.usage_events).values(created_at=yesterday, user_id="family", kind="speak")
        )
    assert totals(store_for(engine)) == (0, 0)


def test_database_down_still_allows_the_call():
    # Nothing listens on this address: the call goes ahead, and the log says why.
    broken = create_engine("sqlite:////no/such/folder/x.db")
    assert store_for(broken, limit=0).try_use(usage.TRANSLATE) is None


def test_start_of_day_is_midnight_utc():
    moment = datetime(2026, 12, 29, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    # 23:30 at UTC-5 is already 04:30 on the 30th in UTC.
    assert usage.start_of_day(moment) == datetime(2026, 12, 30, tzinfo=timezone.utc)
