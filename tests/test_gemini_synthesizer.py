"""Tests for GeminiSynthesizer with a fake Gemini client (no network calls)."""

import base64
from types import SimpleNamespace

import httpx
import pytest

from backend.providers.base import (
    ERROR_BAD_ANSWER,
    ERROR_CONNECTION,
    ERROR_TIMEOUT,
    SynthesisError,
)
from backend.providers.gemini_provider import GeminiSynthesizer


class FakeStream:
    """Gives out events one by one, like Gemini. An exception in the list is raised."""

    def __init__(self, events):
        self.events = iter(events)
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        event = next(self.events)
        if isinstance(event, Exception):
            raise event
        return event

    def close(self):
        self.closed = True


class FakeInteractions:
    def __init__(self, stream):
        self.stream = stream
        self.requests = []

    def create(self, timeout, **request):
        self.requests.append(request)
        return self.stream


def sound(data: bytes, mime_type="audio/l16", sample_rate=24000, channels=1):
    """An event with a piece of audio."""
    delta = SimpleNamespace(
        type="audio",
        data=base64.b64encode(data).decode("ascii"),
        mime_type=mime_type,
        sample_rate=sample_rate,
        channels=channels,
    )
    return SimpleNamespace(event_type="step.delta", delta=delta)


START = SimpleNamespace(event_type="interaction.created")
END = SimpleNamespace(event_type="interaction.completed")


def make_synthesizer(tmp_path, *events):
    """A GeminiSynthesizer whose Gemini client is replaced by a fake one."""
    style_files = {}
    for language, style in (("de", "friendly"), ("ary", "Moroccan Darija")):
        style_files[language] = tmp_path / f"style_{language}.txt"
        style_files[language].write_text(style, encoding="utf-8")
    config = SimpleNamespace(
        gemini_api_key="KEY",
        gemini_tts_model="tts-model",
        gemini_tts_voice="Sulafat",
        tts_style_files=style_files,
    )
    synthesizer = GeminiSynthesizer(config)
    synthesizer.client = SimpleNamespace(interactions=FakeInteractions(FakeStream(events)))
    return synthesizer


def stream_of(synthesizer):
    return synthesizer.client.interactions.stream


def test_hands_over_pieces_and_sends_text_style_and_voice(tmp_path):
    synthesizer = make_synthesizer(tmp_path, START, sound(b"aa"), sound(b"bbbb"), END)
    assert list(synthesizer.synthesize("واش كليتي؟", "ary")) == [b"aa", b"bbbb"]

    request = synthesizer.client.interactions.requests[0]
    assert request["stream"] is True
    assert request["model"] == "tts-model"
    text_part = request["input"][0]["content"][0]
    assert text_part["text"] == "واش كليتي؟"  # the text is sent unchanged
    assert text_part["annotations"][0]["style"] == "Moroccan Darija"  # the Darija style
    assert request["generation_config"] == {"speech_config": [{"voice": "Sulafat"}]}
    assert stream_of(synthesizer).closed


@pytest.mark.parametrize(
    "events, kind",
    [
        ([START, END], ERROR_BAD_ANSWER),  # no audio at all
        ([sound(b"aa")], ERROR_CONNECTION),  # cut off: the "completed" event is missing
        ([sound(b"aa"), httpx.ReadTimeout("slow")], ERROR_TIMEOUT),
        ([sound(b"aa"), httpx.ReadError("gone")], ERROR_CONNECTION),
        ([sound(b"mp3", mime_type="audio/mpeg")], ERROR_BAD_ANSWER),
        ([sound(b"aa", sample_rate=16000)], ERROR_BAD_ANSWER),  # would sound too fast
        ([sound(b"aa", channels=2)], ERROR_BAD_ANSWER),
        ([sound(b"aa"), SimpleNamespace(event_type="error", error=None)], "other"),
    ],
)
def test_problems_raise_the_right_kind_and_close_the_stream(tmp_path, events, kind):
    synthesizer = make_synthesizer(tmp_path, *events)
    with pytest.raises(SynthesisError) as error:
        list(synthesizer.synthesize("Hallo", "de"))
    assert error.value.kind == kind
    assert stream_of(synthesizer).closed


def test_stopping_halfway_closes_the_stream_to_gemini(tmp_path):
    synthesizer = make_synthesizer(tmp_path, sound(b"aa"), sound(b"bb"), END)
    pieces = synthesizer.synthesize("Hallo", "de")
    next(pieces)
    pieces.close()  # what happens when someone presses talk
    assert stream_of(synthesizer).closed
