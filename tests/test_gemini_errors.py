"""Tests for sorting real Gemini SDK errors into our error kinds (no network calls).

We build the SDK's own error objects by hand, the same way the SDK does when
Google answers with an error, and check which kind classify_gemini_error picks.
"""

import httpx
import pytest
from google.genai import _interactions as gi

from backend.providers.base import (
    ERROR_AUTH,
    ERROR_CONNECTION,
    ERROR_OTHER,
    ERROR_OVERLOADED,
    ERROR_RATE_LIMITED,
    ERROR_TIMEOUT,
)
from backend.providers.gemini_provider import classify_gemini_error

REQUEST = httpx.Request("POST", "https://example.invalid/v1/interactions")


def status_error(error_class, status, message="Error"):
    """Build an SDK error like the one raised when Google answers with `status`."""
    return error_class(message, response=httpx.Response(status, request=REQUEST), body=None)


@pytest.mark.parametrize(
    "error, expected_kind",
    [
        (status_error(gi.InternalServerError, 503, "high demand"), ERROR_OVERLOADED),
        (status_error(gi.RateLimitError, 429), ERROR_RATE_LIMITED),
        (status_error(gi.AuthenticationError, 401), ERROR_AUTH),
        (status_error(gi.PermissionDeniedError, 403), ERROR_AUTH),
        (status_error(gi.BadRequestError, 400, "API key not valid. Please pass a valid API key."), ERROR_AUTH),
        (status_error(gi.BadRequestError, 400, "Invalid argument"), ERROR_OTHER),
        (gi.APITimeoutError(request=REQUEST), ERROR_TIMEOUT),
        (gi.APIConnectionError(request=REQUEST), ERROR_CONNECTION),
    ],
)
def test_error_kind(error, expected_kind):
    kind, description = classify_gemini_error(error)
    assert kind == expected_kind
    assert type(error).__name__ in description  # the log line names the real error class


def test_description_contains_status_and_message():
    kind, description = classify_gemini_error(status_error(gi.InternalServerError, 503, "is experiencing high demand"))
    assert description.startswith("InternalServerError 503:")
    assert "high demand" in description


def test_api_key_is_removed_from_description():
    error = status_error(gi.BadRequestError, 400, "bad request for key=SECRET123")
    kind, description = classify_gemini_error(error, api_key="SECRET123")
    assert "SECRET123" not in description
    assert "<key>" in description
