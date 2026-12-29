"""How much the app is used: one row per API call, plans, and the daily limits.

Every call to /api/transcribe, /api/translate or /api/speak is one "usage event"
(when, who, what, how big). Days start at midnight UTC. Two kinds of limits:

- Per user, by plan (only with user accounts): each user has a plan, "free" or
  "premium" (table profiles), and each plan allows so many calls and read-alouds
  per day (FREE_/PREMIUM_DAILY_LIMIT, FREE_/PREMIUM_SPEAK_LIMIT).
- For the whole app (always): DAILY_REQUEST_LIMIT / DAILY_SPEAK_LIMIT, all users
  together. With accounts this is the emergency brake (a bug or an attack can't
  cost a fortune); with the family password it is the only limit, as before.

Two ways to keep the count (same rules, swappable like the AI providers):
- DatabaseUsageStore: in the database, so it survives restarts and deploys.
- MemoryUsageStore: in memory, used when DATABASE_URL is not set (tests, a quick
  local start). It starts again at 0 whenever the server restarts.
Only when, who, what and how big is stored, never the text or the audio.
"""

import logging
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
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
from sqlalchemy.exc import IntegrityError

from backend.db import metadata
from backend.errors import (
    ERROR_DAILY_LIMIT,
    ERROR_PLAN_LIMIT,
    ERROR_PLAN_SPEAK_LIMIT,
    ERROR_SPEAK_LIMIT,
)

log = logging.getLogger("uvicorn.error")

# Kinds of calls (the "kind" column).
TRANSCRIBE = "transcribe"
TRANSLATE = "translate"
SPEAK = "speak"

# Without accounts, every call belongs to the family (no per-user limits).
FAMILY_USER = "family"

# Plans. A user without a row in profiles gets one with FREE on first use.
FREE = "free"
PREMIUM = "premium"

usage_events = Table(
    "usage_events",
    metadata,
    # BigInteger in Postgres; SQLite (tests) only counts up for plain INTEGER keys.
    Column("id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("user_id", String(64), nullable=False),
    Column("kind", String(32), nullable=False),
    # Size of the call in bytes (text length or audio size), for the cost per user.
    Column("request_bytes", Integer, nullable=True),
    # Make "today's rows" and "this user's rows today" fast, also with millions of rows.
    Index("ix_usage_events_created_at", "created_at"),
    Index("ix_usage_events_user_created", "user_id", "created_at"),
)

profiles = Table(
    "profiles",
    metadata,
    Column("user_id", String(64), primary_key=True),
    Column("plan", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


@dataclass(frozen=True)
class Limits:
    calls: int  # all calls per day
    speak: int  # read-alouds per day (they also count as calls)


@dataclass(frozen=True)
class Counts:
    total: int  # all calls today, everyone
    speak: int  # read-alouds today, everyone
    user_total: int  # this user's calls today
    user_speak: int  # this user's read-alouds today


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def start_of_day(moment: datetime) -> datetime:
    """Midnight (UTC) of the day `moment` is in."""
    return moment.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


class UsageStore(ABC):
    """Checks the daily limits and records each allowed call."""

    def __init__(
        self,
        request_limit: int,
        speak_limit: int,
        plan_limits: dict[str, Limits] | None = None,
    ):
        self.request_limit = request_limit  # whole app
        self.speak_limit = speak_limit  # whole app
        # Per-user limits by plan; None = no per-user limits (family password).
        self.plan_limits = plan_limits
        # FastAPI runs several requests at the same time (in threads): the lock makes
        # "count, then record" one step, so two calls can't both take the last place.
        self.lock = threading.Lock()

    def limits_for(self, user_id: str) -> tuple[str, Limits | None]:
        """(plan, the user's limits), or ("family", None) without per-user limits."""
        if self.plan_limits is None or user_id == FAMILY_USER:
            return FAMILY_USER, None
        plan = self.plan_of(user_id)
        return plan, self.plan_limits.get(plan, self.plan_limits[FREE])

    def try_use(
        self, kind: str, user_id: str = FAMILY_USER, request_bytes: int | None = None
    ) -> str | None:
        """Record one call if the limits allow it.

        Returns None when the call may go ahead, otherwise the error kind for the
        page. A refused call is not recorded. The user's own limits are checked
        first, so a user who used up their plan sees "your limit", not "the app's".
        """
        _, limits = self.limits_for(user_id)
        with self.lock:
            counts = self.count_today(user_id)
            if limits is not None:
                if kind == SPEAK and counts.user_speak >= limits.speak:
                    return ERROR_PLAN_SPEAK_LIMIT
                if counts.user_total >= limits.calls:
                    return ERROR_PLAN_LIMIT
            # Whole app. The speak limit first: a refused speak call doesn't use the
            # shared limit.
            if kind == SPEAK and counts.speak >= self.speak_limit:
                return ERROR_SPEAK_LIMIT
            if counts.total >= self.request_limit:
                return ERROR_DAILY_LIMIT
            self.record(kind, user_id, request_bytes)
            return None

    def status(self, user_id: str) -> dict:
        """The user's plan, today's use and limits (for /api/v1/me)."""
        plan, limits = self.limits_for(user_id)
        counts = self.count_today(user_id)
        if limits is None:  # family password: the app-wide limits are the only ones
            limits = Limits(self.request_limit, self.speak_limit)
            used = Limits(counts.total, counts.speak)
        else:
            used = Limits(counts.user_total, counts.user_speak)
        return {
            "plan": plan,
            "today": {"calls": used.calls, "speak": used.speak},
            "limits": {"calls": limits.calls, "speak": limits.speak},
        }

    @abstractmethod
    def count_today(self, user_id: str = FAMILY_USER) -> Counts:
        """Today's calls: everyone's and this user's."""

    @abstractmethod
    def record(self, kind: str, user_id: str, request_bytes: int | None) -> None:
        """Store one call."""

    @abstractmethod
    def plan_of(self, user_id: str) -> str:
        """The user's plan; a new user gets FREE."""


class MemoryUsageStore(UsageStore):
    """Counts in memory. Starts again at 0 at midnight (UTC) and on every restart."""

    def __init__(self, request_limit: int, speak_limit: int, plan_limits=None):
        super().__init__(request_limit, speak_limit, plan_limits)
        self.day = None
        self.total = 0
        self.speak = 0
        self.per_user: dict[str, list[int]] = {}  # user_id -> [calls, speak] today
        self.plans: dict[str, str] = {}  # user_id -> plan (tests set it directly)

    def _new_day_check(self) -> None:
        today = start_of_day(now_utc())
        if today != self.day:
            self.day = today
            self.total = 0
            self.speak = 0
            self.per_user = {}

    def count_today(self, user_id: str = FAMILY_USER) -> Counts:
        self._new_day_check()
        user_total, user_speak = self.per_user.get(user_id, [0, 0])
        return Counts(self.total, self.speak, user_total, user_speak)

    def record(self, kind: str, user_id: str, request_bytes: int | None = None) -> None:
        self._new_day_check()
        self.total += 1
        user = self.per_user.setdefault(user_id, [0, 0])
        user[0] += 1
        if kind == SPEAK:
            self.speak += 1
            user[1] += 1

    def plan_of(self, user_id: str) -> str:
        return self.plans.setdefault(user_id, FREE)


class DatabaseUsageStore(UsageStore):
    """Counts in the usage_events table, so the count survives restarts and deploys."""

    def __init__(self, engine: Engine, request_limit: int, speak_limit: int, plan_limits=None):
        super().__init__(request_limit, speak_limit, plan_limits)
        self.engine = engine

    def count_today(self, user_id: str = FAMILY_USER) -> Counts:
        is_speak = usage_events.c.kind == SPEAK
        is_user = usage_events.c.user_id == user_id

        def how_many(condition):
            return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)

        # One query for all four numbers.
        query = select(
            func.count(), how_many(is_speak), how_many(is_user), how_many(is_user & is_speak)
        ).where(usage_events.c.created_at >= start_of_day(now_utc()))
        with self.engine.connect() as conn:
            row = conn.execute(query).one()
        return Counts(*(int(n) for n in row))

    def record(self, kind: str, user_id: str, request_bytes: int | None = None) -> None:
        # engine.begin(): a transaction that is saved (committed) at the end.
        with self.engine.begin() as conn:
            conn.execute(
                insert(usage_events).values(
                    created_at=now_utc(), user_id=user_id, kind=kind, request_bytes=request_bytes
                )
            )

    def plan_of(self, user_id: str) -> str:
        query = select(profiles.c.plan).where(profiles.c.user_id == user_id)
        with self.engine.connect() as conn:
            plan = conn.execute(query).scalar()
        if plan is not None:
            return plan
        # First use: create the user's profile with the free plan.
        try:
            with self.engine.begin() as conn:
                conn.execute(insert(profiles).values(user_id=user_id, plan=FREE, created_at=now_utc()))
        except IntegrityError:
            pass  # two first calls at the same moment: the other one made the row
        return FREE

    def try_use(
        self, kind: str, user_id: str = FAMILY_USER, request_bytes: int | None = None
    ) -> str | None:
        try:
            return super().try_use(kind, user_id, request_bytes)
        except Exception as error:
            # If the database is down, the family can still translate: the limits are
            # a safety net, not the product. The log shows it, so we notice.
            log.error("usage: database not reachable, call allowed without counting (%s)",
                      type(error).__name__)
            return None
