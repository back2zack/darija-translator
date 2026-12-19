"""Darija translator: the web server (backend).

Darija is always one side; the other side is a language from backend/languages.py.

Run it from the project folder with:
    python -m uvicorn backend.main:app --reload
"""

import logging
import time
from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from backend.access import count_daily_request, count_daily_speak, require_family_password
from backend import languages
from backend.config import Config
from backend.errors import (
    ERROR_AUDIO_TOO_LONG,
    ERROR_BAD_LANGUAGE_PAIR,
    ERROR_EMPTY_AUDIO,
    ERROR_EMPTY_TEXT,
    ERROR_MISSING_KEY,
    ERROR_UNKNOWN_LANGUAGE,
    ERROR_UNSUPPORTED_AUDIO,
    api_error,
)
from backend.models import SpeakRequest, TranscriptionResult, TranslateRequest, TranslationResult
from backend.providers.base import (
    ProviderError,
    SynthesisError,
    Synthesizer,
    Transcriber,
    TranscriptionError,
    TranslationError,
    Translator,
)
from backend.providers.cache import CachedSynthesizer
from backend.providers.gemini_provider import (
    GeminiSynthesizer,
    GeminiTranscriber,
    GeminiTranslator,
)

# Folder that holds the web page (frontend/), found relative to this file
# so the app works no matter which folder you start it from.
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# Audio upload limits. The page records WAV (mono, 16 kHz) = about 32 KB per second,
# so 10 MB is about 5 minutes. Gemini accepts at most 20 MB per request.
MAX_AUDIO_BYTES = 10 * 1024 * 1024
# Audio file types Gemini accepts (from the Gemini audio docs / the SDK).
SUPPORTED_AUDIO_TYPES = {
    "audio/wav",
    "audio/mp3",
    "audio/aiff",
    "audio/aac",
    "audio/ogg",
    "audio/flac",
    "audio/mpeg",
    "audio/m4a",
    "audio/l16",
    "audio/opus",
    "audio/alaw",
    "audio/mulaw",
    "audio/webm",
}

def provider_failure(task: str, error: ProviderError, seconds: float) -> HTTPException:
    """Log the real cause of a provider failure and build the error for the page.

    The page gets only the kind (e.g. "overloaded") and shows it in the user's language.

    The log line shows the kind and the provider's description, e.g.
    "translate: 1.2 s (failed: overloaded – InternalServerError 503: ...)".
    """
    log.info("%s: %.1f s (failed: %s – %s)", task, seconds, error.kind, error)
    # 502 "Bad Gateway" = the service we depend on (Gemini) failed, not our server.
    return api_error(502, error.kind)


# Timing lines go to the server output, e.g. "transcribe: 2.8 s (ok)".
# Using uvicorn's logger makes them appear next to uvicorn's own lines.
# Never log the text, the audio or the API key here.
log = logging.getLogger("uvicorn.error")

app = FastAPI(title="Darija Translator")

# Checks that run before a route (see backend/access.py):
# - the page needs the family password,
# - the API routes need the password AND count towards the daily limit.
# /health has neither, because the host (Render) calls it to see if the app is alive.
PAGE_CHECKS = [Depends(require_family_password)]
API_CHECKS = [Depends(require_family_password), Depends(count_daily_request)]
# Text-to-speech is the most expensive call: it also has its own, smaller daily limit.
# The speak limit is checked first, so a refused speak call doesn't use the shared limit.
SPEAK_CHECKS = [
    Depends(require_family_password),
    Depends(count_daily_speak),
    Depends(count_daily_request),
]


@app.get("/health")
def health() -> dict:
    """Simple check that the server is running."""
    return {"status": "ok"}


@app.get("/", dependencies=PAGE_CHECKS)
def index() -> FileResponse:
    """Send the main web page to the browser."""
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/languages", dependencies=PAGE_CHECKS)
def list_languages() -> dict:
    """The language list, so the page builds its picker from the backend's list.

    Only the password check: it doesn't call an AI, so it doesn't count
    towards the daily limit.
    """
    return languages.as_json()


def check_gemini_key(app_config: Config) -> None:
    """Stop with a clear message if the Gemini key is missing."""
    if app_config.gemini_api_key == "":
        raise api_error(503, ERROR_MISSING_KEY)


# ---------------------------------------------------------------------------
# Translation
# ---------------------------------------------------------------------------


@lru_cache
def build_translator() -> Translator:
    """Build the translator chosen in .env (TRANSLATOR_PROVIDER).

    @lru_cache remembers the result: the translator (and its Gemini client) is
    built on the first request and then reused. An error is not remembered, so
    after fixing .env and restarting, the next request tries again.
    """
    app_config = Config()
    if app_config.translator_provider == "gemini":
        check_gemini_key(app_config)
        return GeminiTranslator(config=app_config)

    raise HTTPException(
        status_code=500,
        detail=f"Unknown TRANSLATOR_PROVIDER in .env: {app_config.translator_provider!r}",
    )


def get_translator() -> Translator:
    """Give the route its translator. FastAPI calls this because of Depends(...).

    Tests replace this function with one that returns a fake translator
    (app.dependency_overrides), so the tests never call the real API.
    """
    return build_translator()


@app.post("/api/translate", dependencies=API_CHECKS)
def translate(
    request: TranslateRequest,
    translator: Translator = Depends(get_translator),
) -> TranslationResult:
    """Translate text between Darija and one of the listed languages."""
    text = request.text.strip()
    if not text:
        raise api_error(400, ERROR_EMPTY_TEXT)
    if not (languages.is_supported(request.source) and languages.is_supported(request.target)):
        raise api_error(400, ERROR_UNKNOWN_LANGUAGE)
    if not languages.is_valid_pair(request.source, request.target):
        raise api_error(400, ERROR_BAD_LANGUAGE_PAIR)

    start = time.perf_counter()
    try:
        result = translator.translate(request.model_copy(update={"text": text}))
    except TranslationError as e:
        raise provider_failure("translate", e, time.perf_counter() - start)
    log.info("translate: %.1f s (ok)", time.perf_counter() - start)
    return result


# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------


@lru_cache
def build_transcriber() -> Transcriber:
    """Build the speech-to-text provider chosen in .env (TRANSCRIBER_PROVIDER), once."""
    app_config = Config()
    if app_config.transcriber_provider == "gemini":
        check_gemini_key(app_config)
        return GeminiTranscriber(config=app_config)

    raise HTTPException(
        status_code=500,
        detail=f"Unknown TRANSCRIBER_PROVIDER in .env: {app_config.transcriber_provider!r}",
    )


def get_transcriber() -> Transcriber:
    """Give the route its transcriber (tests replace this with a fake one)."""
    return build_transcriber()


@app.post("/api/transcribe", dependencies=API_CHECKS)
def transcribe(
    audio: UploadFile = File(...),  # the recorded sound file (multipart upload)
    language: str = Form(...),  # the spoken language, e.g. "fr" or "ary"
    transcriber: Transcriber = Depends(get_transcriber),
) -> TranscriptionResult:
    """Turn a recording of speech (Darija or a listed language) into text."""
    if not languages.is_supported(language):
        raise api_error(400, ERROR_UNKNOWN_LANGUAGE)

    # "audio/webm;codecs=opus" -> "audio/webm"
    mime_type = (audio.content_type or "").split(";")[0].strip().lower()
    if mime_type not in SUPPORTED_AUDIO_TYPES:
        raise api_error(
            400, ERROR_UNSUPPORTED_AUDIO, f"Unsupported audio format: {mime_type or 'unknown'}."
        )

    # Read at most one byte more than allowed, to notice a too-large file
    # without loading a huge file into memory.
    data = audio.file.read(MAX_AUDIO_BYTES + 1)
    if not data:
        raise api_error(400, ERROR_EMPTY_AUDIO)
    if len(data) > MAX_AUDIO_BYTES:
        raise api_error(400, ERROR_AUDIO_TOO_LONG)

    start = time.perf_counter()
    try:
        result = transcriber.transcribe(data, mime_type, language)
    except TranscriptionError as e:
        raise provider_failure("transcribe", e, time.perf_counter() - start)
    log.info(
        "transcribe: %.1f s (ok, %d KB audio)",
        time.perf_counter() - start,
        len(data) // 1024,
    )
    return result


# ---------------------------------------------------------------------------
# Text-to-speech
# ---------------------------------------------------------------------------


@lru_cache
def build_synthesizer() -> Synthesizer:
    """Build the text-to-speech provider chosen in .env (TTS_PROVIDER), once.

    It's wrapped in a CachedSynthesizer: a sentence that was already read aloud
    is answered from memory, without a new (quota-limited) call.
    """
    app_config = Config()
    if app_config.tts_provider == "gemini":
        check_gemini_key(app_config)
        return CachedSynthesizer(
            GeminiSynthesizer(config=app_config),
            settings=("gemini", app_config.gemini_tts_model, app_config.gemini_tts_voice),
        )

    raise HTTPException(
        status_code=500,
        detail=f"Unknown TTS_PROVIDER in .env: {app_config.tts_provider!r}",
    )


def get_synthesizer() -> Synthesizer:
    """Give the route its synthesizer (tests replace this with a fake one)."""
    return build_synthesizer()


@app.post("/api/speak", dependencies=SPEAK_CHECKS)
def speak(
    request: SpeakRequest,
    synthesizer: Synthesizer = Depends(get_synthesizer),
) -> Response:
    """Read a text aloud: returns an audio file (not JSON) that the page plays."""
    text = request.text.strip()
    if not text:
        raise api_error(400, ERROR_EMPTY_TEXT)
    if not languages.is_supported(request.language):
        raise api_error(400, ERROR_UNKNOWN_LANGUAGE)

    # TODO (speed, issue #8): this is the slowest step of a turn.
    # Measured on 2026-12-19, 6 turns with long sentences (median, range):
    #   transcribe 3.5 s (3.0-4.3) | translate 3.6 s (2.4-4.5) | speak 10.0 s (6.6-19.9)
    # So about 60 % of the waiting is here. We wait until Gemini has made the WHOLE
    # audio file, and only then send it: the longer the text, the longer the silence.
    # Ideas: stream the audio (start playing while the rest is still being made),
    # read long texts sentence by sentence, or try a faster TTS model.
    start = time.perf_counter()
    try:
        result = synthesizer.synthesize(text, request.language)
    except SynthesisError as e:
        raise provider_failure("speak", e, time.perf_counter() - start)
    log.info(
        "speak: %.1f s (ok, %d KB audio)",
        time.perf_counter() - start,
        len(result.audio) // 1024,
    )
    # Response = send raw bytes; media_type tells the browser it's a sound file.
    return Response(content=result.audio, media_type=result.mime_type)
