"""Tests for POST /api/translate.

Run them from the project folder with:
    python -m pytest

They use a FAKE translator, so they never call the real Gemini API:
they are free, fast, work offline and always give the same result.
"""

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.models import TranslateRequest, TranslationResult
from backend.providers.base import (
    ERROR_AUTH,
    ERROR_BAD_ANSWER,
    ERROR_CONNECTION,
    ERROR_OTHER,
    ERROR_OVERLOADED,
    ERROR_RATE_LIMITED,
    ERROR_TIMEOUT,
    TranslationError,
    Translator,
)


class FakeTranslator(Translator):
    """Pretends to translate: always returns the same answer and remembers the request."""

    def __init__(self):
        self.last_request = None

    def translate(self, request: TranslateRequest) -> TranslationResult:
        self.last_request = request
        return TranslationResult(translated_text="واش كليتي؟", transliteration="wach kliti?")


class FailingTranslator(Translator):
    """Pretends the translation service failed, with a chosen kind of error."""

    def __init__(self, kind: str = ERROR_OVERLOADED):
        self.kind = kind

    def translate(self, request: TranslateRequest) -> TranslationResult:
        raise TranslationError("InternalServerError 503: fake high demand", kind=self.kind)


client = TestClient(main.app)


@pytest.fixture
def fake():
    """Swap the real translator for the fake one during a test, then undo it."""
    fake_translator = FakeTranslator()
    main.app.dependency_overrides[main.get_translator] = lambda: fake_translator
    yield fake_translator
    main.app.dependency_overrides.clear()


def test_valid_request_returns_translation(fake):
    response = client.post(
        "/api/translate", json={"text": "  Hast du gegessen?  ", "source": "de", "target": "ary"}
    )
    assert response.status_code == 200
    assert response.json() == {"translated_text": "واش كليتي؟", "transliteration": "wach kliti?"}
    # The route removes the spaces around the text before translating
    assert fake.last_request.text == "Hast du gegessen?"


def test_empty_text_returns_400(fake):
    response = client.post("/api/translate", json={"text": "   ", "source": "de", "target": "ary"})
    assert response.status_code == 400
    assert fake.last_request is None  # the translator was never called


def test_unknown_language_returns_400(fake):
    response = client.post("/api/translate", json={"text": "Hallo", "source": "xx", "target": "ary"})
    assert response.status_code == 400
    assert response.json()["detail"]["kind"] == "unknown_language"


def test_same_language_returns_400(fake):
    response = client.post("/api/translate", json={"text": "Hallo", "source": "de", "target": "de"})
    assert response.status_code == 400
    assert response.json()["detail"]["kind"] == "bad_language_pair"


def test_translation_service_failure_returns_502():
    main.app.dependency_overrides[main.get_translator] = lambda: FailingTranslator()
    try:
        response = client.post("/api/translate", json={"text": "Hallo", "source": "de", "target": "ary"})
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 502
    # The page gets the kind and shows it in the user's language; the message is a fallback.
    assert response.json()["detail"] == {
        "kind": "overloaded",
        "message": "The AI service is busy right now. Please try again.",
    }


@pytest.mark.parametrize(
    "kind, words_in_message",
    [
        (ERROR_OVERLOADED, "busy"),
        (ERROR_RATE_LIMITED, "Limit"),
        (ERROR_TIMEOUT, "Timeout"),
        (ERROR_AUTH, "API key"),
        (ERROR_CONNECTION, "Connection"),
        (ERROR_BAD_ANSWER, "unexpected answer"),
        (ERROR_OTHER, "server log"),
    ],
)
def test_each_failure_kind_is_sent_with_a_message(kind, words_in_message):
    main.app.dependency_overrides[main.get_translator] = lambda: FailingTranslator(kind)
    try:
        response = client.post("/api/translate", json={"text": "Hallo", "source": "de", "target": "ary"})
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 502
    assert response.json()["detail"]["kind"] == kind
    assert words_in_message in response.json()["detail"]["message"]


def test_failure_log_shows_cause_but_not_the_text(caplog):
    main.app.dependency_overrides[main.get_translator] = lambda: FailingTranslator(ERROR_OVERLOADED)
    try:
        with caplog.at_level("INFO", logger="uvicorn.error"):
            client.post("/api/translate", json={"text": "Geheimer Satz", "source": "de", "target": "ary"})
    finally:
        main.app.dependency_overrides.clear()
    assert "translate:" in caplog.text
    assert "failed: overloaded" in caplog.text
    assert "503" in caplog.text
    assert "Geheimer Satz" not in caplog.text  # the user's text is never logged


def test_missing_api_key_returns_503(monkeypatch):
    # No fake here: the real build_translator() runs, but with an empty key,
    # so it stops before any Gemini call is made.
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("TRANSLATOR_PROVIDER", "gemini")
    main.build_translator.cache_clear()  # forget a translator built earlier
    try:
        response = client.post("/api/translate", json={"text": "Hallo", "source": "de", "target": "ary"})
    finally:
        main.build_translator.cache_clear()
    assert response.status_code == 503
    assert response.json()["detail"]["kind"] == "missing_key"
    assert ".env" in response.json()["detail"]["message"]
