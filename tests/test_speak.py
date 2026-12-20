"""Tests for POST /api/speak, with a FAKE synthesizer (no real Gemini calls)."""

import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend import main
from backend.providers.base import ERROR_OVERLOADED, SynthesisError, Synthesizer

# Any bytes are enough: the fake never really speaks.
PIECES = [b"\x01\x00", b"\x02\x00\x03\x00", b"\x04\x00"]


class FakeSynthesizer(Synthesizer):
    """Pretends to read aloud: always returns the same audio and remembers what it got."""

    def __init__(self):
        self.calls = []

    def synthesize(self, text: str, language: str):
        self.calls.append((text, language))
        yield from PIECES


class FailingSynthesizer(Synthesizer):
    """Pretends the text-to-speech service is down."""

    def synthesize(self, text: str, language: str):
        raise SynthesisError("InternalServerError 503: fake high demand", kind=ERROR_OVERLOADED)
        yield  # makes it a generator: the error comes when the first piece is asked for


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
    assert response.headers["content-type"] == "audio/L16;rate=24000;channels=1"
    assert response.content == b"".join(PIECES)  # raw bytes, not JSON
    # The route removes the spaces around the text and passes the language on
    assert fake.calls == [("واش كليتي؟", "ary")]


def test_empty_text_returns_400(fake):
    response = client.post("/api/speak", json={"text": "   ", "language": "de"})
    assert response.status_code == 400
    assert fake.calls == []  # the synthesizer was never called


def test_unknown_language_returns_400(fake):
    response = client.post("/api/speak", json={"text": "Hallo", "language": "xx"})
    assert response.status_code == 400
    assert fake.calls == []


def test_synthesizer_failure_returns_502():
    main.app.dependency_overrides[main.get_synthesizer] = lambda: FailingSynthesizer()
    try:
        response = client.post("/api/speak", json={"text": "Hallo", "language": "de"})
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 502
    assert response.json()["detail"]["kind"] == "overloaded"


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


class BreakingSynthesizer(Synthesizer):
    """Pretends the connection to the service breaks after the first piece."""

    def synthesize(self, text: str, language: str):
        yield PIECES[0]
        raise SynthesisError("stream broke: ReadError", kind="connection")


class SilentSynthesizer(Synthesizer):
    """Pretends the service answers without any sound."""

    def synthesize(self, text: str, language: str):
        yield from []


def test_no_audio_at_all_returns_502():
    main.app.dependency_overrides[main.get_synthesizer] = lambda: SilentSynthesizer()
    try:
        response = client.post("/api/speak", json={"text": "Hallo", "language": "de"})
    finally:
        main.app.dependency_overrides.clear()
    assert response.status_code == 502
    assert response.json()["detail"]["kind"] == "bad_answer"


def test_first_piece_is_sent_before_the_rest_is_made():
    """The whole point of streaming: nobody waits for the last piece."""
    made = []

    def pieces():
        for piece in PIECES:
            made.append(piece)
            yield piece

    source = pieces()
    sent = main.send_speech(next(source), source, start=0.0)
    assert next(sent) == PIECES[0]
    assert made == PIECES[:1]  # the other pieces don't exist yet
    assert list(sent) == PIECES[1:]


def test_break_in_the_middle_cuts_the_connection(caplog):
    """The page must notice a break: a short audio must not look complete."""
    main.app.dependency_overrides[main.get_synthesizer] = lambda: BreakingSynthesizer()
    try:
        with caplog.at_level("INFO", logger="uvicorn.error"):
            with pytest.raises(RuntimeError, match="broke off"):
                client.post("/api/speak", json={"text": "Geheimer Satz", "language": "de"})
    finally:
        main.app.dependency_overrides.clear()
    assert "broke off: connection" in caplog.text
    assert "Geheimer Satz" not in caplog.text


class EndlessSynthesizer(Synthesizer):
    """Keeps talking until it's told to stop, and remembers that it was."""

    def __init__(self):
        self.stopped = threading.Event()

    def synthesize(self, text: str, language: str):
        try:
            while True:
                yield b"\x01\x00" * 1000
                time.sleep(0.01)
        finally:
            self.stopped.set()


def test_page_stops_listening_also_stops_the_provider():
    """Someone presses talk: Gemini must stop too, not only the page.

    Needs a real little server: the TestClient can't hang up in the middle.
    """
    endless = EndlessSynthesizer()
    main.app.dependency_overrides[main.get_synthesizer] = lambda: endless
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}/api/speak"
        with httpx.stream("POST", url, json={"text": "Hallo", "language": "de"}) as response:
            next(response.iter_raw())  # hear a little, then hang up
        assert endless.stopped.wait(timeout=3)
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        main.app.dependency_overrides.clear()
