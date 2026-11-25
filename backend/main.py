"""Darija <-> Deutsch translator: the web server (backend).

Run it from the project folder with:
    uvicorn backend.main:app --reload
"""

from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse

from backend.config import Config
from backend.models import TranslateRequest, TranslationResult
from backend.providers.base import TranslationError, Translator
from backend.providers.gemini_provider import GeminiTranslator

# Folder that holds the web page (frontend/), found relative to this file
# so the app works no matter which folder you start it from.
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

SUPPORTED_LANGUAGES = {"de", "ary"}  # "de" = German, "ary" = Moroccan Darija

app = FastAPI(title="Darija ⇄ Deutsch Translator")


@app.get("/health")
def health() -> dict:
    """Simple check that the server is running."""
    return {"status": "ok"}


@app.get("/")
def index() -> FileResponse:
    """Send the main web page to the browser."""
    return FileResponse(FRONTEND_DIR / "index.html")


@lru_cache
def build_translator() -> Translator:
    """Build the translator chosen in .env (TRANSLATOR_PROVIDER).

    @lru_cache remembers the result: the translator (and its Gemini client) is
    built on the first request and then reused. An error is not remembered, so
    after fixing .env and restarting, the next request tries again.
    """
    app_config = Config()
    if app_config.translator_provider == "gemini":
        if app_config.gemini_api_key == "":
            raise HTTPException(
                status_code=503,
                detail="GEMINI_API_KEY is missing. Put your key in the .env file "
                "and restart the server.",
            )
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


@app.post("/api/translate")
def translate(
    request: TranslateRequest,
    translator: Translator = Depends(get_translator),
) -> TranslationResult:
    """Translate text between German and Darija."""
    text = request.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Please type some text to translate.")
    if request.source not in SUPPORTED_LANGUAGES or request.target not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown language. Use one of: {', '.join(sorted(SUPPORTED_LANGUAGES))}.",
        )
    if request.source == request.target:
        raise HTTPException(status_code=400, detail="Source and target language must be different.")

    try:
        return translator.translate(request.model_copy(update={"text": text}))
    except TranslationError:
        # 502 "Bad Gateway" = the service we depend on (Gemini) failed, not our server.
        raise HTTPException(
            status_code=502,
            detail="The translation service is not answering right now. Please try again in a moment.",
        )
