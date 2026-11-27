"""Tests for POST /api/speak, with a FAKE synthesizer (no real Gemini calls)."""

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.models import SpeechResult
from backend.providers.base import ERROR_OVERLOADED, SynthesisError, Synthesizer

# The start of a WAV file is enough: the fake never really speaks.
FAKE_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "


class FakeSynthesizer(Synthesizer):
    """Pretends to read aloud: always returns the same audio and remembers what it got."""

    def __init__(self):
        self.calls = []

    def synthesize(self, text: str, language: str) -> SpeechResult:
        self.calls.append((text, language))
        return SpeechResult(audio=FAKE_WAV, mime_type="audio/wav")


class FailingSynthesizer(Synthesizer):
    """Pretends the text-to-speech service is down."""

    def synthesize(self, text: str, language: str) -> SpeechResult:
        raise SynthesisError("InternalServerError 503: fake high demand", kind=ERROR_OVERLOADED)


client = TestClient(main.app)


@pytest.fixture
def fake():
    fake_synthesizer = FakeSynthesizer()
    main.app.dependency_overrides[main.get_synthesizer] = lambda: fake_synthesizer
    yield fake_synthesizer
    main.app.dependency_overrides.clear()


def test_valid_request_returns_audio(fake):
    response = client.post("/api/speak", json={"text": "  واش كليتي؟ ", "language": "ary"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.content == FAKE_WAV  # raw bytes, not JSON
    # The route removes the spaces around the text and passes the language on
    assert fake.calls == [("واش كليتي؟", "ary")]


def test_empty_text_returns_400(fake):
    response = client.post("/api/speak", json={"text": "   ", "language": "de"})
    assert response.status_code == 400
    assert fake.calls == []  # the synthesizer was never called


def test_unknown_language_returns_400(fake):
    response = client.post("/api/speak", json={"text": "Bonjour", "language": "fr"})
    assert response.status_code == 400
    assert fake.calls == []


def test_synthesizer_failure_returns_502():
    main.app.dependency_overrides[main.get_synthesizer] = lambda: FailingSynthesizer()
    try:
        response = client.post("/api/speak", json={"text": "Hallo", "language": "de"})
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 502
    assert response.json()["detail"] == "Gemini ist gerade überlastet, bitte nochmal versuchen."


def test_failure_log_does_not_contain_the_text(caplog):
    main.app.dependency_overrides[main.get_synthesizer] = lambda: FailingSynthesizer()
    try:
        with caplog.at_level("INFO", logger="uvicorn.error"):
            client.post("/api/speak", json={"text": "Geheimer Satz", "language": "de"})
    finally:
        main.app.dependency_overrides.clear()
    assert "speak:" in caplog.text
    assert "failed: overloaded" in caplog.text
    assert "Geheimer Satz" not in caplog.text
