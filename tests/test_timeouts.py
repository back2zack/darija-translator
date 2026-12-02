"""Tests for the time limits that grow with the input length (no network calls)."""

import json
from types import SimpleNamespace

from backend.models import TranslateRequest
from backend.providers import gemini_provider as gp
from backend.providers.gemini_provider import (
    GeminiTranscriber,
    GeminiTranslator,
    timeout_for_audio,
    timeout_for_text,
)


# --- The two helpers ----------------------------------------------------------------


def test_short_text_keeps_the_baseline():
    assert timeout_for_text(12, "") == 12
    assert timeout_for_text(12, "Hallo") == 12.05


def test_long_text_gets_one_second_per_100_characters():
    assert timeout_for_text(12, "a" * 1000) == 22
    assert timeout_for_text(12, "a" * 1500) == 27


def test_text_timeout_never_goes_above_the_maximum():
    assert timeout_for_text(12, "a" * 100_000) == gp.MAX_TIMEOUT_SECONDS


def test_short_recording_keeps_about_the_baseline():
    one_second = b"\x00" * gp.WAV_BYTES_PER_SECOND
    assert timeout_for_audio(15, one_second) == 15.1


def test_long_recording_gets_one_second_per_10_seconds_of_speech():
    two_minutes = b"\x00" * (gp.WAV_BYTES_PER_SECOND * 120)  # the page's maximum
    assert timeout_for_audio(15, two_minutes) == 27


def test_audio_timeout_never_goes_above_the_maximum():
    one_hour = b"\x00" * (gp.WAV_BYTES_PER_SECOND * 3600)
    assert timeout_for_audio(15, one_hour) == gp.MAX_TIMEOUT_SECONDS


# --- The providers really use them -------------------------------------------------


class FakeInteractions:
    def __init__(self, answer):
        self.answer = answer
        self.timeouts = []

    def create(self, timeout, **request):
        self.timeouts.append(timeout)
        return SimpleNamespace(output_text=json.dumps(self.answer))


def test_translator_gives_a_long_text_more_time(tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("translate", encoding="utf-8")
    config = SimpleNamespace(gemini_api_key="KEY", gemini_model="m", prompts_dir=prompt)
    translator = GeminiTranslator(config)
    fake = FakeInteractions({"translated_text": "x", "transliteration": "x"})
    translator.client = SimpleNamespace(interactions=fake)

    translator.translate(TranslateRequest(text="a" * 1000, source="de", target="ary"))

    assert fake.timeouts == [22]  # 12 s baseline + 10 s for 1000 characters


def test_transcriber_gives_a_long_recording_more_time(tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("transcribe", encoding="utf-8")
    config = SimpleNamespace(gemini_api_key="KEY", gemini_model="m", transcribe_prompt_file=prompt)
    transcriber = GeminiTranscriber(config)
    fake = FakeInteractions({"text": "hallo"})
    transcriber.client = SimpleNamespace(interactions=fake)

    one_minute = b"\x00" * (gp.WAV_BYTES_PER_SECOND * 60)
    transcriber.transcribe(one_minute, "audio/wav", "de")

    assert fake.timeouts == [21]  # 15 s baseline + 6 s for 60 s of speech
