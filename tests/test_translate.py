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
from backend.providers.base import TranslationError, Translator


class FakeTranslator(Translator):
    """Pretends to translate: always returns the same answer and remembers the request."""

    def __init__(self):
        self.last_request = None

    def translate(self, request: TranslateRequest) -> TranslationResult:
        self.last_request = request
        return TranslationResult(translated_text="واش كليتي؟", transliteration="wach kliti?")


class FailingTranslator(Translator):
    """Pretends the translation service is down."""

    def translate(self, request: TranslateRequest) -> TranslationResult:
        raise TranslationError("Gemini is down")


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
    response = client.post("/api/translate", json={"text": "Bonjour", "source": "fr", "target": "ary"})
    assert response.status_code == 400


def test_same_language_returns_400(fake):
    response = client.post("/api/translate", json={"text": "Hallo", "source": "de", "target": "de"})
    assert response.status_code == 400


def test_translation_service_failure_returns_502():
    main.app.dependency_overrides[main.get_translator] = lambda: FailingTranslator()
    try:
        response = client.post("/api/translate", json={"text": "Hallo", "source": "de", "target": "ary"})
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 502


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
    assert ".env" in response.json()["detail"]
