"""Tests for POST /api/transcribe, with a FAKE transcriber (no real Gemini calls)."""

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.models import TranscriptionResult
from backend.providers.base import ERROR_OVERLOADED, Transcriber, TranscriptionError

# A few bytes are enough: the fake never really listens to them.
FAKE_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "


class FakeTranscriber(Transcriber):
    """Pretends to transcribe: always returns the same text and remembers what it got."""

    def __init__(self):
        self.calls = []

    def transcribe(self, audio: bytes, mime_type: str, language: str) -> TranscriptionResult:
        self.calls.append((audio, mime_type, language))
        return TranscriptionResult(text="واش كليتي؟")


class FailingTranscriber(Transcriber):
    """Pretends the speech-to-text service is down."""

    def transcribe(self, audio: bytes, mime_type: str, language: str) -> TranscriptionResult:
        raise TranscriptionError("InternalServerError 503: fake high demand", kind=ERROR_OVERLOADED)


client = TestClient(main.app)


def upload(audio=FAKE_WAV, mime_type="audio/wav", language="ary"):
    """Send a multipart upload, like the page does: one file + one form field."""
    return client.post(
        "/api/transcribe",
        files={"audio": ("recording.wav", audio, mime_type)},
        data={"language": language},
    )


@pytest.fixture
def fake():
    fake_transcriber = FakeTranscriber()
    main.app.dependency_overrides[main.get_transcriber] = lambda: fake_transcriber
    yield fake_transcriber
    main.app.dependency_overrides.clear()


def test_valid_upload_returns_text(fake):
    response = upload()
    assert response.status_code == 200
    assert response.json() == {"text": "واش كليتي؟"}
    # The route passed the audio, its type and the language on to the transcriber
    assert fake.calls == [(FAKE_WAV, "audio/wav", "ary")]


def test_empty_audio_returns_400(fake):
    response = upload(audio=b"")
    assert response.status_code == 400
    assert fake.calls == []  # the transcriber was never called


def test_too_large_audio_returns_400(fake):
    response = upload(audio=b"0" * (main.MAX_AUDIO_BYTES + 1))
    assert response.status_code == 400
    assert fake.calls == []


def test_unknown_language_returns_400(fake):
    response = upload(language="fr")
    assert response.status_code == 400
    assert fake.calls == []


def test_unsupported_audio_format_returns_400(fake):
    response = upload(mime_type="video/mp4")
    assert response.status_code == 400


def test_transcriber_failure_returns_502():
    main.app.dependency_overrides[main.get_transcriber] = lambda: FailingTranscriber()
    try:
        response = upload()
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 502
    assert response.json()["detail"] == "Gemini ist gerade überlastet, bitte nochmal versuchen."
