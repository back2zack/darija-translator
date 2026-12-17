"""Tests for the language list (backend/languages.py) and how the routes and prompts use it.

All with fakes: no real Gemini calls.
"""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import languages, main
from backend.models import SpeechResult, TranscriptionResult, TranslateRequest, TranslationResult
from backend.providers.base import Synthesizer, Transcriber, Translator
from backend.providers.gemini_provider import GeminiSynthesizer, GeminiTranscriber, GeminiTranslator

client = TestClient(main.app)
OTHER_CODES = list(languages.OTHER_LANGUAGES)


# --- Fakes for the routes -------------------------------------------------------------


class FakeTranslator(Translator):
    def __init__(self):
        self.requests = []

    def translate(self, request: TranslateRequest) -> TranslationResult:
        self.requests.append(request)
        return TranslationResult(translated_text="x", transliteration="")


class FakeTranscriber(Transcriber):
    def __init__(self):
        self.languages = []

    def transcribe(self, audio: bytes, mime_type: str, language: str) -> TranscriptionResult:
        self.languages.append(language)
        return TranscriptionResult(text="x")


class FakeSynthesizer(Synthesizer):
    def __init__(self):
        self.languages = []

    def synthesize(self, text: str, language: str) -> SpeechResult:
        self.languages.append(language)
        return SpeechResult(audio=b"RIFF", mime_type="audio/wav")


@pytest.fixture
def fakes():
    """Swap all three providers for fakes during a test, then undo it."""
    f = SimpleNamespace(
        translator=FakeTranslator(), transcriber=FakeTranscriber(), synthesizer=FakeSynthesizer()
    )
    main.app.dependency_overrides[main.get_translator] = lambda: f.translator
    main.app.dependency_overrides[main.get_transcriber] = lambda: f.transcriber
    main.app.dependency_overrides[main.get_synthesizer] = lambda: f.synthesizer
    yield f
    main.app.dependency_overrides.clear()


# --- The list itself ------------------------------------------------------------------


def test_the_first_languages_are_listed():
    assert OTHER_CODES == ["de", "fr", "en", "es", "it", "nl"]
    assert languages.DARIJA.code == "ary"
    assert "ary" not in languages.OTHER_LANGUAGES  # Darija is the fixed side, not a choice


def test_valid_pairs():
    assert languages.is_valid_pair("fr", "ary")
    assert languages.is_valid_pair("ary", "fr")
    assert not languages.is_valid_pair("fr", "de")  # no Darija side
    assert not languages.is_valid_pair("ary", "ary")  # same language
    assert not languages.is_valid_pair("xx", "ary")  # unknown code


def test_languages_route_returns_the_list():
    response = client.get("/api/languages")
    assert response.status_code == 200
    body = response.json()
    assert body["darija"]["code"] == "ary"
    assert [lang["code"] for lang in body["languages"]] == OTHER_CODES
    french = body["languages"][1]
    assert french == {
        "code": "fr",
        "english_name": "French",
        "native_name": "Français",
        "flag": "🇫🇷",
        "direction": "ltr",
    }


# --- The routes accept every listed language ------------------------------------------


@pytest.mark.parametrize("code", OTHER_CODES)
def test_translate_works_in_both_directions(fakes, code):
    to_darija = client.post("/api/translate", json={"text": "x", "source": code, "target": "ary"})
    from_darija = client.post("/api/translate", json={"text": "x", "source": "ary", "target": code})
    assert to_darija.status_code == 200
    assert from_darija.status_code == 200
    assert [(r.source, r.target) for r in fakes.translator.requests] == [(code, "ary"), ("ary", code)]


@pytest.mark.parametrize("code", OTHER_CODES + ["ary"])
def test_transcribe_and_speak_accept_every_listed_language(fakes, code):
    files = {"audio": ("recording.wav", b"RIFF", "audio/wav")}
    assert client.post("/api/transcribe", files=files, data={"language": code}).status_code == 200
    assert client.post("/api/speak", json={"text": "x", "language": code}).status_code == 200
    assert fakes.transcriber.languages == [code]
    assert fakes.synthesizer.languages == [code]


def test_two_non_darija_languages_return_400(fakes):
    response = client.post("/api/translate", json={"text": "x", "source": "fr", "target": "de"})
    assert response.status_code == 400
    assert response.json()["detail"]["kind"] == "bad_language_pair"
    assert fakes.translator.requests == []


def test_unknown_code_returns_400(fakes):
    response = client.post("/api/translate", json={"text": "x", "source": "ary", "target": "xx"})
    assert response.status_code == 400
    assert response.json()["detail"]["kind"] == "unknown_language"
    assert fakes.translator.requests == []


# --- The {language} placeholder is filled in the prompts ------------------------------


class FakeInteractions:
    """Stands in for the Gemini client and remembers every request."""

    def __init__(self, answer=None, audio=None):
        self.answer = answer
        self.audio = audio
        self.requests = []

    def create(self, timeout, **request):
        self.requests.append(request)
        return SimpleNamespace(output_text=json.dumps(self.answer), output_audio=self.audio)


def test_translator_prompt_names_the_other_language(tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text('Translate between {language} and Darija. {"json": "stays"}', encoding="utf-8")
    translator = GeminiTranslator(SimpleNamespace(gemini_api_key="KEY", gemini_model="m", prompts_dir=prompt))
    fake = FakeInteractions({"translated_text": "x", "transliteration": "x"})
    translator.client = SimpleNamespace(interactions=fake)

    # Darija -> French: the placeholder is French (the non-Darija side), not Darija.
    translator.translate(TranslateRequest(text="salam", source="ary", target="fr"))

    request = fake.requests[0]
    assert request["system_instruction"] == 'Translate between French and Darija. {"json": "stays"}'
    assert "from the Moroccan Darija to French" in request["input"]


def test_transcriber_prompt_names_the_spoken_language(tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("The speaker speaks {language}.", encoding="utf-8")
    transcriber = GeminiTranscriber(
        SimpleNamespace(gemini_api_key="KEY", gemini_model="m", transcribe_prompt_file=prompt)
    )
    fake = FakeInteractions({"text": "hola"})
    transcriber.client = SimpleNamespace(interactions=fake)

    transcriber.transcribe(b"RIFF", "audio/wav", "es")

    assert fake.requests[0]["system_instruction"] == "The speaker speaks Spanish."


def test_tts_style_names_the_language(tmp_path):
    general = tmp_path / "style.txt"
    general.write_text("speak natural {language}", encoding="utf-8")
    config = SimpleNamespace(
        gemini_api_key="KEY",
        gemini_tts_model="tts",
        gemini_tts_voice="v",
        tts_style_files={"it": general},
    )
    synthesizer = GeminiSynthesizer(config)
    audio = SimpleNamespace(data="UklGRg==", mime_type="audio/wav")  # base64 of b"RIFF"
    fake = FakeInteractions(audio=audio)
    synthesizer.client = SimpleNamespace(interactions=fake)

    synthesizer.synthesize("Ciao", "it")

    style = fake.requests[0]["input"][0]["content"][0]["annotations"][0]["style"]
    assert style == "speak natural Italian"


def test_config_gives_darija_its_own_style_and_the_others_the_general_one():
    from backend.config import Config

    files = Config().tts_style_files
    assert files["ary"].name == "gemini_tts_style_ary.txt"
    for code in OTHER_CODES:
        assert files[code].name == "gemini_tts_style.txt"
    assert "{language}" in files["fr"].read_text(encoding="utf-8")
