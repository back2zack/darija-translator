"""Usage per user for one month: how much each user used, and what it may cost.

Run from the project folder (uses DATABASE_URL from .env):
    python -m backend.report            this month
    python -m backend.report 2026-12    another month

What it shows per user: plan, calls, minutes of recorded audio (speech-to-text),
characters translated and characters read aloud. The sizes come from
usage_events.request_bytes, so they are close estimates, not exact:
- audio: the page sends WAV at 16 kHz, 16 bit, mono = 32,000 bytes per second;
- text: bytes of the request (one byte per Latin letter, two per Arabic letter),
  minus the bytes of the request's own wrapping (TEXT_WRAPPING_BYTES).
Calls from before request_bytes existed count as calls, with size 0.

Costs: fill in PRICES_EUR from the AI provider's current price list (roadmap D1);
until then the cost column is left empty rather than guessed.
"""

import sys
from datetime import datetime, timezone

from sqlalchemy import Engine, case, func, select

from backend.usage import SPEAK, TRANSCRIBE, TRANSLATE, profiles, usage_events

AUDIO_BYTES_PER_SECOND = 32_000  # WAV, 16 kHz, 16 bit, mono (frontend/index.html)
# Bytes of the page's request around the text itself (JSON.stringify, no spaces):
TEXT_WRAPPING_BYTES = {
    TRANSLATE: 40,  # {"text":"","source":"de","target":"ary"}
    SPEAK: 27,  # {"text":"","language":"de"}
}

# Euro per unit, from the provider's price list. None = unknown (no cost column).
PRICES_EUR = {
    "per_audio_minute": None,  # speech-to-text
    "per_1000_chars_translated": None,  # translation
    "per_1000_chars_spoken": None,  # text-to-speech
}


def month_range(year: int, month: int) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1, tzinfo=timezone.utc)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc)
    return start, end


def monthly_usage(engine: Engine, year: int, month: int) -> list[dict]:
    """One dict per user who used the app that month, biggest users first."""
    start, end = month_range(year, month)
    e = usage_events.c
    size = func.coalesce(e.request_bytes, 0)
    has_size = case((e.request_bytes.is_not(None), 1), else_=0)

    def total(kind, value):
        return func.coalesce(func.sum(case((e.kind == kind, value), else_=0)), 0)

    query = (
        select(
            e.user_id,
            func.coalesce(profiles.c.plan, "-").label("plan"),
            func.count().label("calls"),
            total(TRANSCRIBE, size).label("audio_bytes"),
            total(TRANSLATE, size).label("translate_bytes"),
            total(TRANSLATE, has_size).label("translate_sized"),
            total(SPEAK, size).label("speak_bytes"),
            total(SPEAK, has_size).label("speak_sized"),
        )
        .select_from(usage_events.outerjoin(profiles, profiles.c.user_id == e.user_id))
        .where(e.created_at >= start, e.created_at < end)
        .group_by(e.user_id, profiles.c.plan)
        .order_by(func.count().desc())
    )
    with engine.connect() as conn:
        rows = conn.execute(query).mappings().all()

    result = []
    for row in rows:
        # Only calls with a known size had wrapping to take off.
        chars_translated = max(0, row["translate_bytes"] - TEXT_WRAPPING_BYTES[TRANSLATE] * row["translate_sized"])
        chars_spoken = max(0, row["speak_bytes"] - TEXT_WRAPPING_BYTES[SPEAK] * row["speak_sized"])
        usage = {
            "user_id": row["user_id"],
            "plan": row["plan"],
            "calls": row["calls"],
            "audio_minutes": round(row["audio_bytes"] / AUDIO_BYTES_PER_SECOND / 60, 1),
            "chars_translated": chars_translated,
            "chars_spoken": chars_spoken,
        }
        usage["cost_eur"] = estimated_cost(usage)
        result.append(usage)
    return result


def estimated_cost(usage: dict) -> float | None:
    """Euro for this usage, or None while PRICES_EUR isn't filled in."""
    if any(price is None for price in PRICES_EUR.values()):
        return None
    return round(
        usage["audio_minutes"] * PRICES_EUR["per_audio_minute"]
        + usage["chars_translated"] / 1000 * PRICES_EUR["per_1000_chars_translated"]
        + usage["chars_spoken"] / 1000 * PRICES_EUR["per_1000_chars_spoken"],
        4,
    )


def print_report(rows: list[dict], year: int, month: int) -> None:
    print(f"Usage {year}-{month:02d} ({len(rows)} users)")
    header = f"{'user':<12} {'plan':<8} {'calls':>6} {'audio min':>9} {'chars transl.':>13} {'chars spoken':>12} {'cost EUR':>9}"
    print(header)
    print("-" * len(header))
    for r in rows:
        user = r["user_id"] if len(r["user_id"]) <= 12 else r["user_id"][:11] + "…"
        cost = "-" if r["cost_eur"] is None else f"{r['cost_eur']:.4f}"
        print(f"{user:<12} {r['plan']:<8} {r['calls']:>6} {r['audio_minutes']:>9} "
              f"{r['chars_translated']:>13} {r['chars_spoken']:>12} {cost:>9}")
    if rows and rows[0]["cost_eur"] is None:
        print("\nCost: fill in PRICES_EUR in backend/report.py (roadmap D1).")


def main() -> None:
    from backend.db import get_engine

    if len(sys.argv) > 1:
        year, month = (int(part) for part in sys.argv[1].split("-"))
    else:
        today = datetime.now(timezone.utc)
        year, month = today.year, today.month
    print_report(monthly_usage(get_engine(), year, month), year, month)


if __name__ == "__main__":
    main()
