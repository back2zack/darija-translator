"""How much the app is used: one row per API call, and the daily limits.

Every call to /api/transcribe, /api/translate or /api/speak is one "usage event".
The daily limits are checked by counting today's events (days start at midnight UTC):
- DAILY_REQUEST_LIMIT: all calls together,
- DAILY_SPEAK_LIMIT: text-to-speech calls only (the most expensive call).
For now the limits are for everyone together; per-user limits come with accounts.

Two ways to keep the count (same rules, swappable like the AI providers):
- DatabaseUsageStore: in the usage_events table, so it survives restarts and deploys.
- MemoryUsageStore: in memory, used when DATABASE_URL is not set (tests, a quick
  local start). It starts again at 0 whenever the server restarts.
Only when and what is stored, never the text or the audio.
"""

import logging
import threading
from abc import ABC, abstractmethod
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Engine,
    Index,
    Integer,
    String,
    Table,
    case,
    func,
    insert,
    select,
)

from backend.db import metadata
from backend.errors import ERROR_DAILY_LIMIT, ERROR_SPEAK_LIMIT

log = logging.getLogger("uvicorn.error")

# Kinds of calls (the "kind" column).
TRANSCRIBE = "transcribe"
TRANSLATE = "translate"
SPEAK = "speak"

# Until there are accounts, every call belongs to the family.
FAMILY_USER = "family"

usage_events = Table(
    "usage_events",
    metadata,
    # BigInteger in Postgres; SQLite (tests) only counts up for plain INTEGER keys.
    Column("id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("user_id", String(64), nullable=False),
    Column("kind", String(32), nullable=False),
    # Makes "count today's rows" fast, also with millions of rows.
    Index("ix_usage_events_created_at", "created_at"),
)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def start_of_day(moment: datetime) -> datetime:
    """Midnight (UTC) of the day `moment` is in."""
    return moment.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


class UsageStore(ABC):
    """Checks the daily limits and records each allowed call."""

    def __init__(self, request_limit: int, speak_limit: int):
        self.request_limit = request_limit
        self.speak_limit = speak_limit
        # FastAPI runs several requests at the same time (in threads): the lock makes
        # "count, then record" one step, so two calls can't both take the last place.
        self.lock = threading.Lock()

    def try_use(self, kind: str, user_id: str = FAMILY_USER) -> str | None:
        """Record one call if the limits allow it.

        Returns None when the call may go ahead, otherwise the error kind for the
        page (speak_limit or daily_limit). A refused call is not recorded.
        """
        with self.lock:
            total, speak = self.count_today()
            # The speak limit is checked first: a refused speak call doesn't use
            # the shared limit.
            if kind == SPEAK and speak >= self.speak_limit:
                return ERROR_SPEAK_LIMIT
            if total >= self.request_limit:
                return ERROR_DAILY_LIMIT
            self.record(kind, user_id)
            return None

    @abstractmethod
    def count_today(self) -> tuple[int, int]:
        """(all calls today, speak calls today)."""

    @abstractmethod
    def record(self, kind: str, user_id: str) -> None:
        """Store one call."""


class MemoryUsageStore(UsageStore):
    """Counts in memory. Starts again at 0 at midnight (UTC) and on every restart."""

    def __init__(self, request_limit: int, speak_limit: int):
        super().__init__(request_limit, speak_limit)
        self.day = None
        self.total = 0
        self.speak = 0

    def _new_day_check(self) -> None:
        today = start_of_day(now_utc())
        if today != self.day:
            self.day = today
            self.total = 0
            self.speak = 0

    def count_today(self) -> tuple[int, int]:
        self._new_day_check()
        return self.total, self.speak

    def record(self, kind: str, user_id: str) -> None:
        self._new_day_check()
        self.total += 1
        if kind == SPEAK:
            self.speak += 1


class DatabaseUsageStore(UsageStore):
    """Counts in the usage_events table, so the count survives restarts and deploys."""

    def __init__(self, engine: Engine, request_limit: int, speak_limit: int):
        super().__init__(request_limit, speak_limit)
        self.engine = engine

    def count_today(self) -> tuple[int, int]:
        query = select(
            func.count(),
            func.coalesce(func.sum(case((usage_events.c.kind == SPEAK, 1), else_=0)), 0),
        ).where(usage_events.c.created_at >= start_of_day(now_utc()))
        with self.engine.connect() as conn:
            total, speak = conn.execute(query).one()
        return int(total), int(speak)

    def record(self, kind: str, user_id: str) -> None:
        # engine.begin(): a transaction that is saved (committed) at the end.
        with self.engine.begin() as conn:
            conn.execute(
                insert(usage_events).values(created_at=now_utc(), user_id=user_id, kind=kind)
            )

    def try_use(self, kind: str, user_id: str = FAMILY_USER) -> str | None:
        try:
            return super().try_use(kind, user_id)
        except Exception as error:
            # If the database is down, the family can still translate: the limits are
            # a safety net, not the product. The log shows it, so we notice.
            log.error("usage: database not reachable, call allowed without counting (%s)",
                      type(error).__name__)
            return None
