"""App settings, read from the .env file."""

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent

# Read .env (in the project folder) and put its values into os.environ.
# If .env does not exist, nothing happens and the app still starts.
load_dotenv(PROJECT_DIR / ".env")


class Config:
    """Configuration settings for the application."""

    def __init__(self):
        self.translator_provider = os.environ.get("TRANSLATOR_PROVIDER", "gemini")
        self.gemini_api_key = os.environ.get("GEMINI_API_KEY", "")
        # pined this by default to the gemini 3,5-flash-lite
        # ("or" also uses the default when .env has an empty "GEMINI_MODEL=" line)
        self.gemini_model = os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite"
        PROMPTS_DIR = Path(os.path.join(BACKEND_DIR, "resources", "gemini_prompt.txt"))
        if os.path.exists(PROMPTS_DIR):
            self.prompts_dir = PROMPTS_DIR
        else:
            raise FileNotFoundError(
                f"Prompt file not found at {PROMPTS_DIR}. Please ensure the file exists."
            )

        # Speech-to-text settings (same pattern as translation)
        self.transcriber_provider = os.environ.get("TRANSCRIBER_PROVIDER", "gemini")
        transcribe_prompt_file = (
            BACKEND_DIR / "resources" / "gemini_transcribe_prompt.txt"
        )
        if not transcribe_prompt_file.exists():
            raise FileNotFoundError(
                f"Prompt file not found at {transcribe_prompt_file}. Please ensure the file exists."
            )
        self.transcribe_prompt_file = transcribe_prompt_file
