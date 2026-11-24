"""Darija <-> Deutsch translator: the web server (backend).

Run it from the project folder with:
    uvicorn backend.main:app --reload
"""

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

# ❌ ORIGINAL: from providers.gemini_provider import GeminiTranslation
# What went wrong: ModuleNotFoundError: No module named 'providers'.
# uvicorn starts in the project folder and loads "backend.main", so Python
# only knows the top-level package "backend". Imports must start from there,
# like the other files already do.
# ✅ CORRECTED:
from backend import config
from backend.providers.base import (
    SUPPORTED_LANGUAGES,
    TranslationError,
    TranslationResult,
    Translator,
)
from backend.providers.gemini_provider import GeminiTranslator

# Folder that holds the web page (frontend/), found relative to this file
# so the app works no matter which folder you start it from.
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(title="Darija ⇄ Deutsch Translator")

# ❌ ORIGINAL: target_model = "gemini"  # or "gpt4all" for the other model
# What went wrong: nothing breaks, but which provider to use is a setting,
# so it belongs in .env / config.py (TRANSLATOR_PROVIDER), not in the code.
# Then switching provider never needs a code change.


@app.get("/health")
def health() -> dict:
    """Simple check that the server is running."""
    return {"status": "ok"}


@app.get("/")
def index() -> FileResponse:
    """Send the main web page to the browser."""
    return FileResponse(FRONTEND_DIR / "index.html")


# ❌ ORIGINAL ------------------------------------------------------------------
# @app.post("/translate")
# def translate(text: str, target_language: str) -> dict:
#     if target_language not in ["de", "ary"]:
#         raise ValueError(f"Unsupported target language: {target_language}")
#     if target_model == "gemini":
#         translation_request = GeminiTranslation(
#             text=text,
#             source_language="ary" if target_language == "de" else "de",
#             target_language=target_language
#         )
#         translated_text = translation_request.translate()
#         return {"translated_text": translated_text}
#
# What went wrong:
# 1. Plain parameters (text: str) are read from the URL as QUERY parameters
#    (/translate?text=...), not from a JSON body. To read a JSON body, the
#    parameter must be a Pydantic model -> TranslateRequest below. FastAPI
#    then also checks the body's shape for you.
# 2. raise ValueError -> FastAPI answers 500 "Internal Server Error", which
#    means "the server crashed". For bad input, use HTTPException(400, ...),
#    which means "your request was wrong", with a message the page can show.
# 3. Empty text was not checked, and Gemini errors were not caught (crash).
# 4. If target_model was not "gemini", the function returned None.
# 5. Spec mismatches: path /api/translate, the body has text/source/target,
#    and the answer has translation + transliteration.
# -----------------------------------------------------------------------------

# ✅ CORRECTED ------------------------------------------------------------------
class TranslateRequest(BaseModel):
    """The JSON body the page sends (the passengers on the incoming bus)."""

    text: str
    source: str  # "de" or "ary"
    target: str  # "de" or "ary"


# The translator is created once, on the first request, then reused.
_translator: Translator | None = None


def get_translator() -> Translator:
    """Give the route the translator chosen in .env (TRANSLATOR_PROVIDER).

    The route asks for it with Depends(get_translator). In tests we can
    replace this function with one that returns a fake translator, so the
    tests never call the real API.
    """
    global _translator
    if _translator is None:
        if config.TRANSLATOR_PROVIDER == "gemini":
            if not config.GEMINI_API_KEY:
                raise HTTPException(
                    status_code=503,
                    detail="GEMINI_API_KEY is missing. Put your key in the .env file "
                    "and restart the server.",
                )
            _translator = GeminiTranslator(
                api_key=config.GEMINI_API_KEY, model=config.GEMINI_MODEL
            )
        else:
            raise HTTPException(
                status_code=500,
                detail=f"Unknown TRANSLATOR_PROVIDER in .env: {config.TRANSLATOR_PROVIDER!r}",
            )
    return _translator


@app.post("/api/translate")
def translate(
    request: TranslateRequest, translator: Translator = Depends(get_translator)
) -> TranslationResult:
    """Translate text between German and Darija."""
    text = request.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Please type some text to translate.")
    if request.source not in SUPPORTED_LANGUAGES or request.target not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown language. Use one of: {sorted(SUPPORTED_LANGUAGES)}.",
        )
    if request.source == request.target:
        raise HTTPException(status_code=400, detail="Source and target language must differ.")

    try:
        return translator.translate(text, request.source, request.target)
    except TranslationError:
        # 502 "Bad Gateway" = the service we depend on (Gemini) failed, not us.
        raise HTTPException(
            status_code=502,
            detail="The translation service had a problem. Please try again in a moment.",
        )
