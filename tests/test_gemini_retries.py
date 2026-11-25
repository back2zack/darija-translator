"""Tests for our own short retries in call_gemini (no network calls, no real waiting).

A fake client plays Gemini: it gives back a list of prepared answers one by one
(an error to raise, or a result to return), and remembers every call.
"""

import httpx
import pytest
from google.genai import _interactions as gi

from backend.providers import gemini_provider
from backend.providers.base import ERROR_AUTH, ERROR_OVERLOADED, ERROR_TIMEOUT, TranslationError
from backend.providers.gemini_provider import call_gemini

REQUEST = httpx.Request("POST", "https://example.invalid/v1/interactions")
OVERLOADED = gi.InternalServerError("high demand", response=httpx.Response(503, request=REQUEST), body=None)
TIMEOUT = gi.APITimeoutError(request=REQUEST)
BAD_KEY = gi.AuthenticationError("bad key", response=httpx.Response(401, request=REQUEST), body=None)
SUCCESS = "the interaction"


class FakeInteractions:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []  # the timeout of each call

    def create(self, timeout, **request):
        self.calls.append(timeout)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeClient:
    def __init__(self, answers):
        self.interactions = FakeInteractions(answers)


@pytest.fixture
def pauses(monkeypatch):
    """Replace time.sleep so the tests don't really wait; remember the pauses."""
    slept = []
    monkeypatch.setattr(gemini_provider.time, "sleep", lambda seconds: slept.append(seconds))
    return slept


def run(client):
    return call_gemini(client, "KEY", TranslationError, timeout=12, model="m", input="hi")


def test_success_on_first_try_does_not_retry(pauses):
    client = FakeClient([SUCCESS])
    assert run(client) == SUCCESS
    assert len(client.interactions.calls) == 1
    assert pauses == []


def test_overload_is_retried_and_then_works(pauses):
    client = FakeClient([OVERLOADED, OVERLOADED, SUCCESS])
    assert run(client) == SUCCESS
    assert len(client.interactions.calls) == 3
    assert pauses == [1, 2]  # 1 s, then 2 s


def test_gives_up_after_three_tries(pauses):
    client = FakeClient([OVERLOADED, OVERLOADED, OVERLOADED])
    with pytest.raises(TranslationError) as error:
        run(client)
    assert error.value.kind == ERROR_OVERLOADED
    assert "[try 3 of 3]" in str(error.value)
    assert len(client.interactions.calls) == 3


def test_timeout_is_not_retried(pauses):
    client = FakeClient([TIMEOUT, SUCCESS])
    with pytest.raises(TranslationError) as error:
        run(client)
    assert error.value.kind == ERROR_TIMEOUT
    assert len(client.interactions.calls) == 1
    assert pauses == []


def test_wrong_key_is_not_retried(pauses):
    client = FakeClient([BAD_KEY, SUCCESS])
    with pytest.raises(TranslationError) as error:
        run(client)
    assert error.value.kind == ERROR_AUTH
    assert len(client.interactions.calls) == 1


def test_no_retry_when_total_time_is_used_up(pauses, monkeypatch):
    # Pretend the total limit is only 2 s: a 1 s pause + 3 s for a new try doesn't fit.
    monkeypatch.setattr(gemini_provider, "GEMINI_TOTAL_SECONDS", 2)
    client = FakeClient([OVERLOADED, SUCCESS])
    with pytest.raises(TranslationError):
        run(client)
    assert len(client.interactions.calls) == 1
    assert pauses == []


def test_each_try_waits_at_most_the_time_left(pauses, monkeypatch):
    monkeypatch.setattr(gemini_provider, "GEMINI_TOTAL_SECONDS", 5)
    client = FakeClient([SUCCESS])
    run(client)
    assert client.interactions.calls[0] <= 5  # not the full 12 s
