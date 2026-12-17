"""Tests for the family password and the daily limit (backend/access.py).

They use fake settings and a fake translator, so no .env and no Gemini calls are needed.
"""

import pytest
from fastapi.testclient import TestClient

from backend import access, main
from backend.models import SpeechResult, TranslationResult
from backend.providers.base import Synthesizer, Translator

client = TestClient(main.app)

GOOD = {"text": "Hallo", "source": "de", "target": "ary"}


class FakeTranslator(Translator):
    def translate(self, request):
        return TranslationResult(translated_text="سلام", transliteration="salam")


class FakeSynthesizer(Synthesizer):
    def synthesize(self, text, language):
        return SpeechResult(audio=b"RIFF fake wav", mime_type="audio/wav")


class FakeConfig:
    """Only the settings access.py reads."""

    def __init__(self, family_password="", daily_request_limit=300, daily_speak_limit=100):
        self.family_password = family_password
        self.daily_request_limit = daily_request_limit
        self.daily_speak_limit = daily_speak_limit


def use_settings(password="", limit=300, speak_limit=100):
    """Make the app use these settings, fresh daily counters and fake providers."""
    counter = access.DailyCounter(limit)
    speak_counter = access.DailyCounter(speak_limit)
    main.app.dependency_overrides[access.get_config] = lambda: FakeConfig(password, limit, speak_limit)
    main.app.dependency_overrides[access.get_daily_counter] = lambda: counter
    main.app.dependency_overrides[access.get_speak_counter] = lambda: speak_counter
    main.app.dependency_overrides[main.get_translator] = lambda: FakeTranslator()
    main.app.dependency_overrides[main.get_synthesizer] = lambda: FakeSynthesizer()
    return counter, speak_counter


@pytest.fixture(autouse=True)
def clean_overrides():
    yield
    main.app.dependency_overrides.clear()


# --- Family password ----------------------------------------------------------


def test_no_password_set_means_open():
    use_settings(password="")
    assert client.get("/").status_code == 200
    assert client.post("/api/translate", json=GOOD).status_code == 200


def test_page_without_password_asks_for_login():
    use_settings(password="geheim")
    response = client.get("/")
    assert response.status_code == 401
    # This header makes the browser show its login box.
    assert response.headers["www-authenticate"].startswith("Basic")


def test_wrong_password_is_refused():
    use_settings(password="geheim")
    assert client.get("/", auth=("mama", "falsch")).status_code == 401
    assert client.post("/api/translate", json=GOOD, auth=("mama", "falsch")).status_code == 401


def test_right_password_with_any_username_works():
    use_settings(password="geheim")
    assert client.get("/", auth=("mama", "geheim")).status_code == 200
    assert client.get("/", auth=("", "geheim")).status_code == 200
    response = client.post("/api/translate", json=GOOD, auth=("papa", "geheim"))
    assert response.status_code == 200
    assert response.json()["transliteration"] == "salam"


def test_password_with_umlaut_cannot_log_in():
    # Known limit: the login box's password is read as plain ASCII, so umlauts never
    # match. That's why .env.example says: only A-Z, 0-9 and simple symbols.
    use_settings(password="Brötchen")
    assert client.get("/", auth=("x", "Brötchen")).status_code == 401


def test_all_api_routes_are_protected():
    use_settings(password="geheim")
    assert client.post("/api/translate", json=GOOD).status_code == 401
    assert client.post("/api/speak", json={"text": "Hallo", "language": "de"}).status_code == 401
    files = {"audio": ("a.wav", b"RIFF", "audio/wav")}
    assert client.post("/api/transcribe", files=files, data={"language": "de"}).status_code == 401


def test_health_needs_no_password():
    use_settings(password="geheim")
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# --- Daily limit --------------------------------------------------------------


def test_daily_limit_stops_after_the_limit():
    use_settings(limit=2)
    assert client.post("/api/translate", json=GOOD).status_code == 200
    assert client.post("/api/translate", json=GOOD).status_code == 200
    response = client.post("/api/translate", json=GOOD)
    assert response.status_code == 429
    assert response.json()["detail"]["kind"] == "daily_limit"


def test_wrong_password_does_not_use_the_limit():
    use_settings(password="geheim", limit=1)
    for _ in range(3):
        client.post("/api/translate", json=GOOD, auth=("x", "falsch"))
    # The strangers didn't use up the family's one request.
    assert client.post("/api/translate", json=GOOD, auth=("x", "geheim")).status_code == 200


def test_page_and_health_do_not_count():
    use_settings(limit=1)
    client.get("/")
    client.get("/health")
    assert client.post("/api/translate", json=GOOD).status_code == 200


def test_counter_starts_again_on_a_new_day():
    counter = access.DailyCounter(limit=1)
    assert counter.allow() is True
    assert counter.allow() is False
    counter.day = None  # pretend the date changed
    assert counter.allow() is True


# --- Daily speak limit (text-to-speech only) ------------------------------------

SPEAK = {"text": "Hallo", "language": "de"}


def test_speak_limit_stops_speaking_but_not_translating():
    use_settings(limit=300, speak_limit=2)
    assert client.post("/api/speak", json=SPEAK).status_code == 200
    assert client.post("/api/speak", json=SPEAK).status_code == 200
    response = client.post("/api/speak", json=SPEAK)
    assert response.status_code == 429
    assert response.json()["detail"]["kind"] == "speak_limit"
    # Translating still works.
    assert client.post("/api/translate", json=GOOD).status_code == 200


def test_speak_counts_towards_the_shared_limit_too():
    counter, speak_counter = use_settings(limit=300, speak_limit=100)
    client.post("/api/speak", json=SPEAK)
    client.post("/api/translate", json=GOOD)
    assert speak_counter.count == 1  # only the speak call
    assert counter.count == 2  # both calls


def test_refused_speak_does_not_use_the_shared_limit():
    counter, _ = use_settings(limit=300, speak_limit=1)
    client.post("/api/speak", json=SPEAK)  # ok
    client.post("/api/speak", json=SPEAK)  # refused by the speak limit
    assert counter.count == 1


def test_shared_limit_also_stops_speaking():
    use_settings(limit=1, speak_limit=100)
    assert client.post("/api/translate", json=GOOD).status_code == 200
    response = client.post("/api/speak", json=SPEAK)
    assert response.status_code == 429
    assert response.json()["detail"]["kind"] == "daily_limit"
