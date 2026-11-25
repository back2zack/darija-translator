"""App settings, read from the .env file."""

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent

# Read .env (in the project folder) and put its values into os.environ.
# If .env does not exist, nothing happens and the app still starts.
load_dotenv(PROJECT_DIR / ".env")

# Which translation provider to use. Changing provider = changing this setting.
TRANSLATOR_PROVIDER = os.environ.get("TRANSLATOR_PROVIDER", "gemini")

# Gemini settings. An empty string means "not filled in".
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
# TODO (to-do #2): put the default model name here after we check the Gemini docs.
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "")

# Folder with the prompt files (the instructions sent to the AI).
PROMPTS_DIR = BACKEND_DIR / "prompts"

class Config:
    """Configuration settings for the application."""
    def __init__(self):
        self.translator_provider = TRANSLATOR_PROVIDER
        self.gemini_api_key = GEMINI_API_KEY
        self.gemini_model = GEMINI_MODEL
        self.prompts_dir = PROMPTS_DIR
        