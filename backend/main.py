"""Darija <-> Deutsch translator: the web server (backend).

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
from backend.config import Config
from backend.models import SpeakRequest, TranscriptionResult, TranslateRequest, TranslationResult
from backend.providers.base import (
    ERROR_AUTH,
    ERROR_BAD_ANSWER,
    ERROR_CONNECTION,
    ERROR_OTHER,
    ERROR_OVERLOADED,
    ERROR_RATE_LIMITED,
    ERROR_TIMEOUT,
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

SUPPORTED_LANGUAGES = {"de", "ary"}  # "de" = German, "ary" = Moroccan Darija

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

# The message the page shows for each kind of provider failure.
ERROR_MESSAGES = {
    ERROR_OVERLOADED: "Gemini ist gerade überlastet, bitte nochmal versuchen.",
    ERROR_RATE_LIMITED: "Limit erreicht – bitte kurz warten und nochmal versuchen.",
    ERROR_TIMEOUT: "Zeitüberschreitung – Gemini hat zu lange gebraucht. Bitte nochmal versuchen.",
    ERROR_AUTH: "API-Schlüssel ungültig oder ohne Berechtigung – bitte GEMINI_API_KEY in .env prüfen.",
    ERROR_CONNECTION: "Verbindungsproblem – bitte Internetverbindung prüfen und nochmal versuchen.",
    ERROR_BAD_ANSWER: "Gemini hat eine unerwartete Antwort geschickt. Bitte nochmal versuchen.",
    ERROR_OTHER: "Unerwarteter Fehler beim KI-Dienst. Details stehen im Server-Fenster.",
}


def provider_failure(task: str, error: ProviderError, seconds: float) -> HTTPException:
    """Log the real cause of a provider failure and build the error for the page.

    The log line shows the kind and the provider's description, e.g.
    "translate: 1.2 s (failed: overloaded – InternalServerError 503: ...)".
    """
    log.info("%s: %.1f s (failed: %s – %s)", task, seconds, error.kind, error)
    message = ERROR_MESSAGES.get(error.kind, ERROR_MESSAGES[ERROR_OTHER])
    # 502 "Bad Gateway" = the service we depend on (Gemini) failed, not our server.
    return HTTPException(status_code=502, detail=message)


# Timing lines go to the server output, e.g. "transcribe: 2.8 s (ok)".
# Using uvicorn's logger makes them appear next to uvicorn's own lines.
# Never log the text, the audio or the API key here.
log = logging.getLogger("uvicorn.error")

app = FastAPI(title="Darija ⇄ Deutsch Translator")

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


def check_gemini_key(app_config: Config) -> None:
    """Stop with a clear message if the Gemini key is missing."""
    if app_config.gemini_api_key == "":
        raise HTTPException(
            status_code=503,
            detail="GEMINI_API_KEY is missing. Put your key in the .env file "
            "and restart the server.",
        )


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
    """Translate text between German and Darija."""
    text = request.text.strip()
    if not text:
        raise HTTPException(
            status_code=400, detail="Please type some text to translate."
        )
    if (
        request.source not in SUPPORTED_LANGUAGES
        or request.target not in SUPPORTED_LANGUAGES
    ):
        raise HTTPException(
            status_code=400,
            detail=f"Unknown language. Use one of: {', '.join(sorted(SUPPORTED_LANGUAGES))}.",
        )
    if request.source == request.target:
        raise HTTPException(
            status_code=400, detail="Source and target language must be different."
        )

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


# ---------------> why this inside the get_transcriber() function? B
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
    language: str = Form(...),  # the spoken language: "de" or "ary"
    transcriber: Transcriber = Depends(get_transcriber),
) -> TranscriptionResult:
    """Turn a recording of German or Darija speech into text."""
    if language not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown language. Use one of: {', '.join(sorted(SUPPORTED_LANGUAGES))}.",
        )

    # "audio/webm;codecs=opus" -> "audio/webm"
    mime_type = (audio.content_type or "").split(";")[0].strip().lower()
    if mime_type not in SUPPORTED_AUDIO_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio format: {mime_type or 'unknown'}.",
        )

    # Read at most one byte more than allowed, to notice a too-large file
    # without loading a huge file into memory.
    data = audio.file.read(MAX_AUDIO_BYTES + 1)
    if not data:
        raise HTTPException(
            status_code=400, detail="The recording is empty. Please try again."
        )
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=400,
            detail="The recording is too long. Please keep it under 5 minutes.",
        )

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
        raise HTTPException(status_code=400, detail="Please give some text to read aloud.")
    if request.language not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown language. Use one of: {', '.join(sorted(SUPPORTED_LANGUAGES))}.",
        )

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
