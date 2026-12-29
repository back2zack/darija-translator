"""App settings, read from the .env file."""

import os
from pathlib import Path

from dotenv import load_dotenv

from backend.languages import ALL_LANGUAGES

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
        # Default model: gemini-3.5-flash-lite (fast and cheap)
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

        # Database (see backend/db.py): the Postgres connection string from Supabase.
        self.database_url = os.environ.get("DATABASE_URL", "")

        # User accounts (see backend/auth.py). With SUPABASE_URL set, the app uses
        # accounts (email + password via Supabase Auth) instead of the family password.
        # Both values are public by design: the page needs them to show the login.
        self.supabase_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
        self.supabase_publishable_key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
        # CAPTCHA at login and sign-up (Cloudflare Turnstile). The site key is public;
        # its secret key goes only into Supabase (Authentication > Attack Protection).
        self.turnstile_site_key = os.environ.get("TURNSTILE_SITE_KEY", "")

        # Access (see backend/access.py). Empty password = no password (local use).
        self.family_password = os.environ.get("FAMILY_PASSWORD", "")

        # Daily limits (see backend/usage.py). An empty "NAME=" line uses the default.
        def number(name: str, default: int) -> int:
            return int(os.environ.get(name) or default)

        # Whole app, all users together. With accounts it is only the emergency
        # brake, so its default is much higher than the family password's.
        accounts = bool(self.supabase_url)
        self.daily_request_limit = number("DAILY_REQUEST_LIMIT", 1000 if accounts else 300)
        # Extra limit for text-to-speech only (the most expensive call).
        self.daily_speak_limit = number("DAILY_SPEAK_LIMIT", 300 if accounts else 100)
        # Per user and plan (only with accounts). One conversation turn = up to 3 calls.
        # Free is kept small: anyone can sign up, so it is a trial, not daily use.
        self.free_daily_limit = number("FREE_DAILY_LIMIT", 30)
        self.free_speak_limit = number("FREE_SPEAK_LIMIT", 10)
        self.premium_daily_limit = number("PREMIUM_DAILY_LIMIT", 600)
        self.premium_speak_limit = number("PREMIUM_SPEAK_LIMIT", 200)

        # Text-to-speech settings. Model and voice are settings, so trying another
        # one means changing .env only (see the sample comparison in the report).
        self.tts_provider = os.environ.get("TTS_PROVIDER", "gemini")
        self.gemini_tts_model = os.environ.get("GEMINI_TTS_MODEL") or "gemini-3.8-flash-tts"
        self.gemini_tts_voice = os.environ.get("GEMINI_TTS_VOICE") or "Sulafat"
        # One style instruction ("how to speak") per language. A language with its own
        # file (gemini_tts_style_ary.txt for Darija) uses it; every other language uses
        # the general file, where {language} is replaced by the language's English name.
        general_style_file = BACKEND_DIR / "resources" / "gemini_tts_style.txt"
        self.tts_style_files = {}
        for language in ALL_LANGUAGES:
            own_file = BACKEND_DIR / "resources" / f"gemini_tts_style_{language}.txt"
            self.tts_style_files[language] = own_file if own_file.exists() else general_style_file
        for style_file in self.tts_style_files.values():
            if not style_file.exists():
                raise FileNotFoundError(
                    f"Style file not found at {style_file}. Please ensure the file exists."
                )
