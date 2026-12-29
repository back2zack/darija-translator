"""The errors the API sends back: a KIND for the page, plus an English message.

The page turns the kind into a sentence in the language the user picked
(see UI_TEXT in frontend/index.html). The English message is only a fallback,
for a kind the page doesn't know yet and for people reading the API directly.

Answer body of an error: {"detail": {"kind": "timeout", "message": "..."}}
"""

from fastapi import HTTPException

from backend.providers.base import (
    ERROR_AUTH,
    ERROR_BAD_ANSWER,
    ERROR_CONNECTION,
    ERROR_OTHER,
    ERROR_OVERLOADED,
    ERROR_RATE_LIMITED,
    ERROR_TIMEOUT,
)

# Kinds for a request the server refuses before calling any provider.
ERROR_EMPTY_TEXT = "empty_text"
ERROR_UNKNOWN_LANGUAGE = "unknown_language"  # a code that isn't in the language list
ERROR_BAD_LANGUAGE_PAIR = "bad_language_pair"  # same language twice, or no Darija side
ERROR_EMPTY_AUDIO = "empty_audio"
ERROR_AUDIO_TOO_LONG = "audio_too_long"
ERROR_UNSUPPORTED_AUDIO = "unsupported_audio"
ERROR_MISSING_KEY = "missing_key"
ERROR_DAILY_LIMIT = "daily_limit"
ERROR_SPEAK_LIMIT = "speak_limit"
ERROR_LOGIN_REQUIRED = "login_required"  # accounts mode: no or an expired login
ERROR_PLAN_LIMIT = "plan_limit"  # this user used up their plan's calls for today
ERROR_PLAN_SPEAK_LIMIT = "plan_speak_limit"  # ... or their plan's read-alouds

MESSAGES = {
    # The provider failed (see backend/providers/base.py)
    ERROR_OVERLOADED: "The AI service is busy right now. Please try again.",
    ERROR_RATE_LIMITED: "Limit reached. Please wait a moment and try again.",
    ERROR_TIMEOUT: "Timeout: the AI service took too long. Please try again.",
    ERROR_AUTH: "API key invalid or not allowed. Check GEMINI_API_KEY in .env.",
    ERROR_CONNECTION: "Connection problem. Check the internet connection and try again.",
    ERROR_BAD_ANSWER: "The AI service sent an unexpected answer. Please try again.",
    ERROR_OTHER: "Unexpected error at the AI service. Details are in the server log.",
    # The request was refused
    ERROR_EMPTY_TEXT: "Please give some text.",
    ERROR_UNKNOWN_LANGUAGE: "Unknown language.",
    ERROR_BAD_LANGUAGE_PAIR: "One side must be Darija (ary), the other a different language.",
    ERROR_EMPTY_AUDIO: "The recording is empty. Please try again.",
    ERROR_AUDIO_TOO_LONG: "The recording is too long. Please keep it under 5 minutes.",
    ERROR_UNSUPPORTED_AUDIO: "Unsupported audio format.",
    ERROR_MISSING_KEY: "GEMINI_API_KEY is missing. Put your key in the .env file and restart the server.",
    ERROR_DAILY_LIMIT: "Daily limit reached. The app works again tomorrow.",
    ERROR_SPEAK_LIMIT: "Read-aloud limit reached for today. Translating still works, without sound.",
    ERROR_LOGIN_REQUIRED: "Please log in.",
    ERROR_PLAN_LIMIT: "You have used all your translations for today. It works again tomorrow.",
    ERROR_PLAN_SPEAK_LIMIT: "You have used all your read-alouds for today. Translating still works, without sound.",
}


def api_error(status_code: int, kind: str, message: str | None = None) -> HTTPException:
    """Build the error for the page: {"kind": ..., "message": ...}."""
    return HTTPException(
        status_code=status_code,
        detail={"kind": kind, "message": message or MESSAGES.get(kind, MESSAGES[ERROR_OTHER])},
    )
