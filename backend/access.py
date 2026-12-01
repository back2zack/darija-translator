"""Who may use the app, and how much: the family password and the daily limit.

Once the app is online, its address is public. Without these checks, anyone who
finds it could use our Gemini key (and our quota or money).

- Family password: one shared password (FAMILY_PASSWORD). The browser asks for it
  once with its own login box (HTTP Basic Auth) and then sends it with every request.
  If FAMILY_PASSWORD is empty (e.g. on your own computer), there is no password.
- Daily limit: at most DAILY_REQUEST_LIMIT calls to /api/... per day, for everyone
  together, so a leaked password can't cost much. The count lives in memory: it
  starts at 0 again at midnight (UTC) and whenever the server restarts.
- Daily speak limit: text-to-speech is the most expensive call, so /api/speak also
  has its own, smaller limit (DAILY_SPEAK_LIMIT). A speak call counts towards both.
"""

import logging
import secrets
import threading
from datetime import datetime, timezone
from functools import lru_cache

from fastapi import Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from backend.config import Config

log = logging.getLogger("uvicorn.error")

# auto_error=False: if the browser sends no password, we decide what happens
# (no password needed, or a 401 that makes the browser show its login box).
basic_auth = HTTPBasic(auto_error=False)


@lru_cache
def get_config() -> Config:
    """Read the settings once. Tests replace this with their own settings."""
    config = Config()
    if not config.family_password:
        log.warning(
            "FAMILY_PASSWORD is not set: the app is open to everyone. "
            "Fine on your own computer, never online."
        )
    elif not config.family_password.isascii():
        # The login box's password is decoded as plain ASCII: ä, ö, ü, ß... never match.
        log.warning("FAMILY_PASSWORD contains umlauts or special letters: nobody can log in. Use only A-Z, 0-9 and simple symbols.")
    return config


def require_family_password(
    credentials: HTTPBasicCredentials | None = Depends(basic_auth),
    config: Config = Depends(get_config),
) -> None:
    """Let the request through only with the right family password.

    The username is ignored: everyone in the family types any name and the same password.
    """
    if not config.family_password:
        return  # no password set (local use)

    # compare_digest takes the same time whether the first letter is wrong or the
    # last one, so an attacker can't guess the password letter by letter from timing.
    if credentials is not None and secrets.compare_digest(
        credentials.password.encode("utf-8"), config.family_password.encode("utf-8")
    ):
        return

    # 401 + this header = the browser shows its login box.
    raise HTTPException(
        status_code=401,
        detail="Bitte das Familien-Passwort eingeben.",
        headers={"WWW-Authenticate": 'Basic realm="Darija-Deutsch"'},
    )


class DailyCounter:
    """Counts requests per day and says when the day's limit is reached."""

    def __init__(self, limit: int):
        self.limit = limit
        self.day = None
        self.count = 0
        # FastAPI runs several requests at the same time (in threads): the lock
        # makes sure two requests never change the count at the same moment.
        self.lock = threading.Lock()

    def allow(self) -> bool:
        """Count one request. Returns False if today's limit is already used up."""
        with self.lock:
            today = datetime.now(timezone.utc).date()
            if today != self.day:  # a new day: start counting from 0
                self.day = today
                self.count = 0
            if self.count >= self.limit:
                return False
            self.count += 1
            return True


@lru_cache
def get_daily_counter() -> DailyCounter:
    """One counter for the whole app (tests replace it with a fresh one)."""
    return DailyCounter(get_config().daily_request_limit)


@lru_cache
def get_speak_counter() -> DailyCounter:
    """The extra counter for text-to-speech only (tests replace it with a fresh one)."""
    return DailyCounter(get_config().daily_speak_limit)


def count_daily_speak(counter: DailyCounter = Depends(get_speak_counter)) -> None:
    """Stop a text-to-speech request with 429 when today's speak limit is reached."""
    if not counter.allow():
        log.info("daily speak limit reached (%d today)", counter.limit)
        raise HTTPException(
            status_code=429,
            detail="Vorlese-Limit für heute erreicht – übersetzen geht weiter, nur ohne Ton. Morgen geht es wieder.",
        )


def count_daily_request(counter: DailyCounter = Depends(get_daily_counter)) -> None:
    """Stop the request with 429 when today's limit is reached."""
    if not counter.allow():
        log.info("daily limit reached (%d requests today)", counter.limit)
        raise HTTPException(
            status_code=429,
            detail="Tageslimit erreicht – die App ist heute genug benutzt worden. Morgen geht es wieder.",
        )
