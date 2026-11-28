"""Tests for GeminiSynthesizer with a fake Gemini client (no network calls)."""

import base64
import io
import wave
from types import SimpleNamespace

import pytest

from backend.providers.base import ERROR_BAD_ANSWER, SynthesisError
from backend.providers.gemini_provider import GeminiSynthesizer, pcm_to_wav

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "


class FakeInteractions:
    def __init__(self, audio_block):
        self.audio_block = audio_block
        self.requests = []

    def create(self, timeout, **request):
        self.requests.append(request)
        return SimpleNamespace(output_audio=self.audio_block)


def make_synthesizer(tmp_path, audio_block):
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
    synthesizer.client = SimpleNamespace(interactions=FakeInteractions(audio_block))
    return synthesizer


def audio_block(data: bytes, mime_type="audio/wav"):
    return SimpleNamespace(data=base64.b64encode(data).decode("ascii"), mime_type=mime_type)


def test_returns_wav_and_sends_text_style_and_voice(tmp_path):
    synthesizer = make_synthesizer(tmp_path, audio_block(WAV))
    result = synthesizer.synthesize("واش كليتي؟", "ary")

    assert result.audio == WAV
    assert result.mime_type == "audio/wav"
    request = synthesizer.client.interactions.requests[0]
    assert request["model"] == "tts-model"
    text_part = request["input"][0]["content"][0]
    assert text_part["text"] == "واش كليتي؟"  # the text is sent unchanged
    assert text_part["annotations"][0]["style"] == "Moroccan Darija"  # the Darija style
    assert request["generation_config"] == {"speech_config": [{"voice": "Sulafat"}]}


def test_answer_without_audio_is_bad_answer(tmp_path):
    synthesizer = make_synthesizer(tmp_path, None)
    with pytest.raises(SynthesisError) as error:
        synthesizer.synthesize("Hallo", "de")
    assert error.value.kind == ERROR_BAD_ANSWER


def test_raw_pcm_answer_is_turned_into_wav(tmp_path):
    pcm = b"\x01\x00" * 2400  # 2400 samples = 0.1 s at 24 kHz
    synthesizer = make_synthesizer(tmp_path, audio_block(pcm, "audio/l16; rate=24000; channels=1"))
    result = synthesizer.synthesize("Hallo", "de")
    assert result.mime_type == "audio/wav"
    assert result.audio[:4] == b"RIFF"
    assert result.audio[44:] == pcm  # the sound itself is unchanged, behind the header


def test_unknown_audio_format_is_bad_answer(tmp_path):
    synthesizer = make_synthesizer(tmp_path, audio_block(b"ID3 mp3 data", "audio/mpeg"))
    with pytest.raises(SynthesisError) as error:
        synthesizer.synthesize("Hallo", "de")
    assert error.value.kind == ERROR_BAD_ANSWER


def test_pcm_to_wav_header():
    pcm = b"\x00\x00" * 16000  # 1 second of silence at 16 kHz
    wav = pcm_to_wav(pcm, "audio/l16; rate=16000; channels=1")
    with wave.open(io.BytesIO(wav)) as f:
        assert f.getframerate() == 16000  # sample rate
        assert f.getnchannels() == 1  # mono
        assert f.getsampwidth() == 2  # 16 bit
        assert f.getnframes() == 16000  # 1 second
    assert len(wav) == 44 + len(pcm)  # 44-byte header + the samples


def test_pcm_to_wav_defaults_to_24khz_mono():
    with wave.open(io.BytesIO(pcm_to_wav(b"\x00\x00" * 10))) as f:
        assert f.getframerate() == 24000
        assert f.getnchannels() == 1
