"""Darija <-> Deutsch translator: the web server (backend).

Run it from the project folder with:
    uvicorn backend.main:app --reload
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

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
