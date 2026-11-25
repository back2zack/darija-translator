"""Darija <-> Deutsch translator: the web server (backend).

Run it from the project folder with:
    uvicorn backend.main:app --reload
"""

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse

from backend import config
from backend.models import TranslateRequest, TranslationResult
from backend.providers.base import (
    TranslationResult,
    Translator,
)
from backend.providers.gemini_provider import GeminiTranslator
from backend.config import Config


# Folder that holds the web page (frontend/), found relative to this file
# so the app works no matter which folder you start it from.
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(title="Darija ⇄ Deutsch Translator")


@app.get("/health")
def health() -> dict:
    """Simple check that the server is running."""
    return {"status": "ok"}

@app.get("/")
def index() -> FileResponse:
    """Send the main web page to the browser."""
    return FileResponse(FRONTEND_DIR / "index.html")





@app.post("/api/translate")
def translate(
    request: TranslateRequest,
    ) -> TranslationResult:
    translation_results : TranslationResult
    # instead of building a separate function that triggers the building of the translator object i do it insted the post fastapi function
    # if it works then i can rebuilt it and separate the code
    gemini_config = Config()
    if gemini_config.translator_provider == 'gemini':
        if gemini_config.gemini_api_key == "":
            raise HTTPException(
                status_code=503,
                detail="GEMINI_API_KEY is missing. Put your key in the .env file "
                "and restart the server.",
            )
        else:
            _translator = GeminiTranslator(
                api_key=gemini_config.gemini_api_key, model=gemini_config.gemini_model
            )
            if request.text is None:
                raise ValueError('source text has no value ')
            translation_results = _translator.translate(request)

    return translation_results




# def get_translator() -> Translator:
#     """Give the route the translator chosen in .env (TRANSLATOR_PROVIDER).

#     The route asks for it with Depends(get_translator). In tests we can
#     replace this function with one that returns a fake translator, so the
#     tests never call the real API.
#     """
#     global _translator
#     if _translator is None:
#         if config.TRANSLATOR_PROVIDER == "gemini":
#             if not config.GEMINI_API_KEY:
#                 raise HTTPException(
#                     status_code=503,
#                     detail="GEMINI_API_KEY is missing. Put your key in the .env file "
#                     "and restart the server.",
#                 )
#             _translator = GeminiTranslator(
#                 api_key=config.GEMINI_API_KEY, model=config.GEMINI_MODEL
#             )
#         else:
#             raise HTTPException(
#                 status_code=500,
#                 detail=f"Unknown TRANSLATOR_PROVIDER in .env: {config.TRANSLATOR_PROVIDER!r}",
#             )
#     return _translator


# @app.post("/api/translate")
# def translate(
#     request: TranslateRequest, translator: Translator = Depends(get_translator)
# ) -> TranslationResult:
#     """Translate text between German and Darija."""
#     text = request.text.strip()
#     if not text:
#         raise HTTPException(status_code=400, detail="Please type some text to translate.")
#     if request.source not in SUPPORTED_LANGUAGES or request.target not in SUPPORTED_LANGUAGES:
#         raise HTTPException(
#             status_code=400,
#             detail=f"Unknown language. Use one of: {sorted(SUPPORTED_LANGUAGES)}.",
#         )
#     if request.source == request.target:
#         raise HTTPException(status_code=400, detail="Source and target language must differ.")

#     try:
#         return translator.translate(text, request.source, request.target)
#     except TranslationError:
#         # 502 "Bad Gateway" = the service we depend on (Gemini) failed, not us.
#         raise HTTPException(
#             status_code=502,
#             detail="The translation service had a problem. Please try again in a moment.",
#         )
