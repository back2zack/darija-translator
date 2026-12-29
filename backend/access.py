"""Who may use the app, and how much: logins and the daily limits.

Once the app is online, its address is public. Without these checks, anyone who
finds it could use our Gemini key (and our quota or money).

Two ways to log in, chosen by the settings:
- Accounts (when SUPABASE_URL is set): every user has an account (email + password,
  Supabase Auth). The page is open and shows its own login; every API call carries
  the user's token, checked in backend/auth.py. Usage is counted per user id.
- Family password (otherwise, as before): one shared password (FAMILY_PASSWORD). The browser asks for it
  once with its own login box (HTTP Basic Auth) and then sends it with every request.
  If FAMILY_PASSWORD is empty (e.g. on your own computer), there is no password.
- Daily limit: at most DAILY_REQUEST_LIMIT calls to /api/... per day, for everyone
  together, so a leaked password can't cost much. The count lives in the database
  (backend/usage.py), so it survives restarts; without DATABASE_URL it lives in
  memory and starts at 0 again whenever the server restarts. A new day starts at
  midnight (UTC).
- Daily speak limit: text-to-speech is the most expensive call, so /api/speak also
  has its own, smaller limit (DAILY_SPEAK_LIMIT). A speak call counts towards both.
"""

import logging
import secrets
from functools import lru_cache

from fastapi import Depends, HTTPException, Request
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBasic,
    HTTPBasicCredentials,
    HTTPBearer,
)

from backend.config import Config
from backend.db import get_engine
from backend.auth import InvalidLogin, verify_token
from backend.errors import ERROR_LOGIN_REQUIRED, api_error
from backend.usage import (
    FAMILY_USER,
    FREE,
    PREMIUM,
    DatabaseUsageStore,
    Limits,
    MemoryUsageStore,
    UsageStore,
)

log = logging.getLogger("uvicorn.error")

# auto_error=False: if the browser sends no password, we decide what happens
# (no password needed, or a 401 that makes the browser show its login box).
basic_auth = HTTPBasic(auto_error=False)
# The accounts' token: "Authorization: Bearer <token>" (None when there is none).
bearer_auth = HTTPBearer(auto_error=False)


def uses_accounts(config: Config) -> bool:
    return bool(getattr(config, "supabase_url", ""))


@lru_cache
def get_config() -> Config:
    """Read the settings once. Tests replace this with their own settings."""
    config = Config()
    if uses_accounts(config):
        log.info("login: user accounts (Supabase Auth)")
    elif not config.family_password:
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
    With accounts the page itself is open (it shows the login), so nothing to check.
    """
    if uses_accounts(config) or not config.family_password:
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


@lru_cache
def get_usage_store() -> UsageStore:
    """One usage store for the whole app (tests replace it with a fresh one).

    With DATABASE_URL the count lives in the database (survives restarts and
    deploys), otherwise in memory, as before.
    """
    config = get_config()
    # Per-user limits only exist with accounts (the family shares one limit).
    plan_limits = None
    if uses_accounts(config):
        plan_limits = {
            FREE: Limits(config.free_daily_limit, config.free_speak_limit),
            PREMIUM: Limits(config.premium_daily_limit, config.premium_speak_limit),
        }
    limits = (config.daily_request_limit, config.daily_speak_limit, plan_limits)
    if config.database_url:
        return DatabaseUsageStore(get_engine(), *limits)
    log.warning(
        "DATABASE_URL is not set: usage is counted in memory and starts again at 0 "
        "after every restart."
    )
    return MemoryUsageStore(*limits)


def current_user(
    basic: HTTPBasicCredentials | None = Depends(basic_auth),
    bearer: HTTPAuthorizationCredentials | None = Depends(bearer_auth),
    config: Config = Depends(get_config),
) -> str:
    """Who is calling the API: the user id, or "family" without accounts.

    Refuses the call (401) without a valid login, BEFORE it is counted, so strangers
    can't use up the limits.
    """
    if uses_accounts(config):
        if bearer is None:
            raise api_error(401, ERROR_LOGIN_REQUIRED)
        try:
            return verify_token(bearer.credentials, config.supabase_url).id
        except InvalidLogin as error:
            log.info("login refused: %s", error)  # never log the token itself
            raise api_error(401, ERROR_LOGIN_REQUIRED) from None
    require_family_password(basic, config)
    return FAMILY_USER


def request_size(request: Request) -> int | None:
    """How big the call is (text or audio), from the Content-Length header.

    Read from the header, so the body isn't read twice. For the cost per user only.
    """
    size = request.headers.get("content-length", "")
    return int(size) if size.isdigit() else None


def count_usage(kind: str):
    """A check for one kind of call: who is calling, then the daily limits (429).

    Use it as Depends(count_usage("translate")) in a route's dependencies.
    """

    def check(
        request: Request,
        user_id: str = Depends(current_user),
        store: UsageStore = Depends(get_usage_store),
    ) -> None:
        refused = store.try_use(kind, user_id, request_size(request))
        if refused:
            log.info("%s refused: %s reached", kind, refused)
            raise api_error(429, refused)  # the page shows it in the user's language

    return check
