"""Darija translator: the web server (backend).

Darija is always one side; the other side is a language from backend/languages.py.

Run it from the project folder with:
    python -m uvicorn backend.main:app --reload
"""

import logging
import time
from collections.abc import AsyncIterator, Generator
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse

from backend.access import (
    count_usage,
    current_user,
    get_config,
    get_usage_store,
    require_family_password,
    uses_accounts,
)
from backend import languages
from backend.config import Config
from backend.migrate import upgrade_database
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
from backend.usage import SPEAK, TRANSCRIBE, TRANSLATE, UsageStore
from backend.providers.base import (
    ERROR_BAD_ANSWER,
    SPEECH_MIME_TYPE,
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

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Runs once when the server starts: bring the database tables up to date."""
    if Config().database_url:
        try:
            # Alembic is slow-ish and blocking: run it in a thread.
            await run_in_threadpool(upgrade_database)
            log.info("database: tables up to date")
        except Exception as error:
            # The app still starts: translating works without the database (the
            # limits then can't be counted, see backend/usage.py).
            log.error("database: update failed (%s: %s)", type(error).__name__,
                      str(error).split("\n")[0][:200])
    yield


app = FastAPI(title="Darija Translator", lifespan=lifespan)

# The API routes live on a router that is added to the app twice (at the end of
# this file):
# - /api/v1/... for the phone apps (and anyone else). The version is in the address,
#   so a later, different API can be /api/v2 while installed apps keep using v1.
#   The documentation (http://localhost:8000/docs) shows these.
# - /api/...    the same routes for our own web page, which is always up to date.
api = APIRouter()
API_VERSION = "v1"

# Checks that run before a route (see backend/access.py):
# - the page needs the family password (with accounts it is open: it shows the login),
# - the API routes need a login (family password or the user's token) AND count
#   towards the daily limits (backend/usage.py: one row per call in the database).
# /health and /api/config have neither: Render calls /health to see if the app is
# alive, and the page needs /api/config before anyone has logged in.
PAGE_CHECKS = [Depends(require_family_password)]
TRANSLATE_CHECKS = [Depends(count_usage(TRANSLATE))]
TRANSCRIBE_CHECKS = [Depends(count_usage(TRANSCRIBE))]
# Text-to-speech is the most expensive call: it also has its own, smaller daily limit.
SPEAK_CHECKS = [Depends(count_usage(SPEAK))]


@app.get("/health")
def health() -> dict:
    """Simple check that the server is running."""
    return {"status": "ok"}


@api.get("/config")
def page_config(config: Config = Depends(get_config)) -> dict:
    """How the page should log in: "accounts" (+ the public Supabase values) or "family".

    The Supabase URL and publishable key are public by design (every page or phone
    app that uses Supabase contains them); the secret key is never used.
    """
    if uses_accounts(config):
        answer = {
            "auth": "accounts",
            "supabase_url": config.supabase_url,
            "supabase_publishable_key": config.supabase_publishable_key,
        }
        # The CAPTCHA's site key (public, like the publishable key), when one is set.
        if getattr(config, "turnstile_site_key", ""):
            answer["captcha_site_key"] = config.turnstile_site_key
        return answer
    return {"auth": "family"}


@api.get("/me")
def me(
    user_id: str = Depends(current_user), store: UsageStore = Depends(get_usage_store)
) -> dict:
    """The caller's plan, how much they used today and their limits.

    Needs a login like the other API routes, but doesn't count as a call. The app
    can show "12 of 60 translations left today" and, later, a "go premium" button.
    Without accounts the plan is "family" and the limits are the app-wide ones.
    """
    return store.status(user_id)


@app.get("/", dependencies=PAGE_CHECKS)
def index() -> FileResponse:
    """Send the main web page to the browser."""
    return FileResponse(FRONTEND_DIR / "index.html")


@api.get("/languages", dependencies=PAGE_CHECKS)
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


@api.post("/translate", dependencies=TRANSLATE_CHECKS)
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


@api.post("/transcribe", dependencies=TRANSCRIBE_CHECKS)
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


class SpeechResponse(StreamingResponse):
    """A StreamingResponse that closes the audio as soon as nobody listens anymore.

    When the page cancels (someone pressed talk), the normal StreamingResponse just
    drops the generator without closing it, and Gemini would keep sending audio.
    """

    def __init__(self, pieces: Generator[bytes], **options):
        super().__init__(pieces, **options)
        self.pieces = pieces

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await run_in_threadpool(self.pieces.close)  # does nothing if it's already done


def send_speech(first_piece: bytes, pieces: Generator[bytes], start: float) -> Generator[bytes]:
    """Pass the audio on to the page, piece by piece, and log how it ended."""
    first_seconds = time.perf_counter() - start
    size = 0
    result = "stopped by the page"  # stays like this if nobody listens until the end
    try:
        yield first_piece
        size += len(first_piece)
        for piece in pieces:
            yield piece
            size += len(piece)
        result = "ok"
    except SynthesisError as e:
        result = f"broke off: {e.kind} – {e}"
        # Too late for an error message: the page already got "200 OK" and some sound.
        # An exception here cuts the connection, and the page notices that.
        # ("from None" keeps the provider's details out of the server's error print.)
        raise RuntimeError("the audio stream broke off") from None
    finally:
        pieces.close()  # tell the provider to stop, if it isn't done yet
        log.info(
            "speak: first sound %.1f s, all %.1f s (%s, %d KB audio)",
            first_seconds,
            time.perf_counter() - start,
            result,
            size // 1024,
        )


@api.post("/speak", dependencies=SPEAK_CHECKS)
def speak(
    request: SpeakRequest,
    synthesizer: Synthesizer = Depends(get_synthesizer),
) -> SpeechResponse:
    """Read a text aloud: sends raw audio (not JSON) while it's still being made.

    Speed (issue #8): waiting for the complete audio took 6.6-19.9 s for long sentences
    (2026-12-19). The first piece is here after about 2 s, however long the text is.
    """
    text = request.text.strip()
    if not text:
        raise api_error(400, ERROR_EMPTY_TEXT)
    if not languages.is_supported(request.language):
        raise api_error(400, ERROR_UNKNOWN_LANGUAGE)

    start = time.perf_counter()
    pieces = synthesizer.synthesize(text, request.language)
    try:
        # Wait for the first piece BEFORE answering: until then we can still send a
        # proper error message. Afterwards we can only cut the connection.
        first_piece = next(pieces, None)
        if first_piece is None:
            raise SynthesisError("no audio", kind=ERROR_BAD_ANSWER)
    except SynthesisError as e:
        raise provider_failure("speak", e, time.perf_counter() - start)
    return SpeechResponse(
        send_speech(first_piece, pieces, start), media_type=SPEECH_MIME_TYPE
    )


# Add the API routes (see "api = APIRouter()" above). This must come after all
# @api routes, because include_router copies the routes that exist at this moment.
app.include_router(api, prefix=f"/api/{API_VERSION}")
app.include_router(api, prefix="/api", include_in_schema=False)
