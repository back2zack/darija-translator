"""Tests for plans and per-user limits (backend/usage.py), /api/v1/me and the report.

Database tests use a temporary in-memory SQLite database made by the real migrations.
"""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, select, update
from sqlalchemy.pool import StaticPool

from backend import access, auth, main, report, usage
from backend.migrate import upgrade_database
from tests.test_access import FakeSynthesizer, FakeTranslator
from tests.test_accounts import FakeConfig as AccountsConfig
from tests.test_accounts import FakeKeyClient, bearer, make_token

PLANS = {usage.FREE: usage.Limits(calls=3, speak=1), usage.PREMIUM: usage.Limits(calls=10, speak=5)}
client = TestClient(main.app)
GOOD = {"text": "Hallo", "source": "de", "target": "ary"}
SPEAK = {"text": "Hallo", "language": "de"}


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        upgrade_database(conn)
    return engine


def db_store(engine, limit=1000, speak_limit=1000):
    return usage.DatabaseUsageStore(engine, limit, speak_limit, PLANS)


def set_plan(engine, user_id, plan):
    with engine.begin() as conn:
        conn.execute(update(usage.profiles).where(usage.profiles.c.user_id == user_id).values(plan=plan))


# --- Per-user limits ----------------------------------------------------------


@pytest.mark.parametrize("make_store", ["memory", "database"])
def test_free_user_stops_at_the_plan_limit(make_store, engine):
    store = usage.MemoryUsageStore(1000, 1000, PLANS) if make_store == "memory" else db_store(engine)
    for _ in range(3):
        assert store.try_use(usage.TRANSLATE, "anna") is None
    assert store.try_use(usage.TRANSLATE, "anna") == "plan_limit"
    # Another user has their own limit.
    assert store.try_use(usage.TRANSLATE, "omar") is None


@pytest.mark.parametrize("make_store", ["memory", "database"])
def test_plan_speak_limit_keeps_translating(make_store, engine):
    store = usage.MemoryUsageStore(1000, 1000, PLANS) if make_store == "memory" else db_store(engine)
    assert store.try_use(usage.SPEAK, "anna") is None
    assert store.try_use(usage.SPEAK, "anna") == "plan_speak_limit"
    assert store.try_use(usage.TRANSLATE, "anna") is None


def test_premium_user_gets_more(engine):
    store = db_store(engine)
    store.try_use(usage.TRANSLATE, "papa")  # first call creates the free profile
    set_plan(engine, "papa", usage.PREMIUM)
    for _ in range(9):
        assert store.try_use(usage.TRANSLATE, "papa") is None
    assert store.try_use(usage.TRANSLATE, "papa") == "plan_limit"  # 10 in total


def test_first_call_creates_a_free_profile(engine):
    db_store(engine).try_use(usage.TRANSLATE, "new-user")
    with engine.connect() as conn:
        plan = conn.execute(select(usage.profiles.c.plan).where(usage.profiles.c.user_id == "new-user")).scalar()
    assert plan == "free"


def test_unknown_plan_counts_as_free(engine):
    store = db_store(engine)
    store.try_use(usage.TRANSLATE, "x")
    set_plan(engine, "x", "gold")  # a typo in the dashboard
    assert store.limits_for("x") == ("gold", PLANS[usage.FREE])


def test_app_wide_brake_still_works(engine):
    store = db_store(engine, limit=2)
    assert store.try_use(usage.TRANSLATE, "anna") is None
    assert store.try_use(usage.TRANSLATE, "omar") is None
    assert store.try_use(usage.TRANSLATE, "lina") == "daily_limit"


def test_family_has_no_per_user_limit():
    store = usage.MemoryUsageStore(1000, 1000, PLANS)
    for _ in range(5):  # more than the free plan's 3
        assert store.try_use(usage.TRANSLATE, usage.FAMILY_USER) is None


def test_call_size_is_stored(engine):
    db_store(engine).try_use(usage.TRANSCRIBE, "anna", request_bytes=64000)
    with engine.connect() as conn:
        assert conn.execute(select(usage.usage_events.c.request_bytes)).scalar() == 64000


def test_status(engine):
    store = db_store(engine)
    store.try_use(usage.TRANSLATE, "anna")
    store.try_use(usage.SPEAK, "anna")
    assert store.status("anna") == {
        "plan": "free",
        "today": {"calls": 2, "speak": 1},
        "limits": {"calls": 3, "speak": 1},
    }


# --- Through the API (accounts mode) -------------------------------------------


@pytest.fixture
def api_store(monkeypatch):
    monkeypatch.setattr(auth, "get_jwks_client", lambda url: FakeKeyClient())
    store = usage.MemoryUsageStore(1000, 1000, PLANS)
    main.app.dependency_overrides[access.get_config] = lambda: AccountsConfig()
    main.app.dependency_overrides[access.get_usage_store] = lambda: store
    main.app.dependency_overrides[main.get_translator] = lambda: FakeTranslator()
    main.app.dependency_overrides[main.get_synthesizer] = lambda: FakeSynthesizer()
    yield store
    main.app.dependency_overrides.clear()


def test_api_refuses_with_plan_limit(api_store):
    headers = bearer(make_token("anna"))
    for _ in range(3):
        assert client.post("/api/v1/translate", json=GOOD, headers=headers).status_code == 200
    response = client.post("/api/v1/translate", json=GOOD, headers=headers)
    assert response.status_code == 429
    assert response.json()["detail"]["kind"] == "plan_limit"


def test_me_shows_plan_and_use(api_store):
    headers = bearer(make_token("anna"))
    client.post("/api/v1/speak", json=SPEAK, headers=headers)
    assert client.get("/api/v1/me", headers=headers).json() == {
        "plan": "free",
        "today": {"calls": 1, "speak": 1},
        "limits": {"calls": 3, "speak": 1},
    }
    # Asking doesn't count as a call.
    assert api_store.count_today("anna").user_total == 1


def test_me_needs_a_login(api_store):
    assert client.get("/api/v1/me").status_code == 401


def test_me_without_accounts_shows_the_family_limits():
    main.app.dependency_overrides[access.get_usage_store] = lambda: usage.MemoryUsageStore(300, 100)
    try:
        assert client.get("/api/v1/me").json() == {
            "plan": "family",
            "today": {"calls": 0, "speak": 0},
            "limits": {"calls": 300, "speak": 100},
        }
    finally:
        main.app.dependency_overrides.clear()


# --- Monthly report -------------------------------------------------------------


def test_monthly_report(engine):
    store = db_store(engine)
    store.try_use(usage.TRANSCRIBE, "anna", request_bytes=32_000 * 60)  # one minute of audio
    store.try_use(usage.TRANSLATE, "anna", request_bytes=report.TEXT_WRAPPING_BYTES[usage.TRANSLATE] + 100)
    store.try_use(usage.SPEAK, "omar", request_bytes=report.TEXT_WRAPPING_BYTES[usage.SPEAK] + 50)
    with engine.begin() as conn:
        # A call in another month doesn't count.
        conn.execute(insert(usage.usage_events).values(
            created_at=datetime(2020, 1, 5, tzinfo=timezone.utc), user_id="anna", kind="translate"))
        # An old call without a size (from before migration 0002) counts as a call
        # and doesn't lower the characters.
        conn.execute(insert(usage.usage_events).values(
            created_at=datetime.now(timezone.utc), user_id="anna", kind="translate"))
    today = datetime.now(timezone.utc)
    rows = {r["user_id"]: r for r in report.monthly_usage(engine, today.year, today.month)}
    assert rows["anna"]["calls"] == 3
    assert rows["anna"]["plan"] == "free"
    assert rows["anna"]["audio_minutes"] == 1.0
    assert rows["anna"]["chars_translated"] == 100
    assert rows["omar"]["chars_spoken"] == 50
    assert rows["anna"]["cost_eur"] is None  # prices not filled in yet


def test_month_range_over_new_year():
    start, end = report.month_range(2026, 12)
    assert (start.month, end.year, end.month) == (12, 2027, 1)
