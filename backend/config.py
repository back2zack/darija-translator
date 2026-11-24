"""App settings, read from the .env file."""

# ❌ ORIGINAL ------------------------------------------------------------------
# import os
# from pydantic import BaseModel
# from pydantic import Field
#
# class Config(BaseModel):
#     "basic config needed for the models to be called"
#     def __init__(self, provider_name: str):
#         self.provider_name = provider_name
#         if provider_name == 'gemini':
#             self.gemini_api_key = os.environ.get("GEMINI_API_KEY", None)
#             self.prompt_template = os.environ.get("PROMPT_TEMPLATE", None)
#         else:
#             raise ValueError(f"Unknown provider name: {provider_name}")
#
# What went wrong:
# 1. The .env file was never loaded. os.environ only contains variables that
#    Windows/PowerShell set, not the ones written in .env. python-dotenv's
#    load_dotenv() copies the lines of .env into os.environ. Without it,
#    GEMINI_API_KEY was always None.
# 2. Pydantic BaseModel + your own __init__ crashes:
#       ValueError: "Config" object has no field "provider_name"
#    A BaseModel only accepts attributes declared as fields at class level
#    (name: type = ...), and its own __init__ must run. Setting new
#    attributes on self in a custom __init__ is refused.
#    -> Pydantic is for DATA that must be validated (request bodies, results).
#       Plain settings don't need a class at all: module-level variables are
#       the simplest option. Any file can do `from backend import config`
#       and read `config.GEMINI_API_KEY`.
# 3. The prompt is not a setting. It is long, multi-line text and not secret,
#    so it lives in its own file: backend/prompts/translate.md.
# 4. GEMINI_MODEL was missing, and `Field` was imported but never used.
# -----------------------------------------------------------------------------

# ✅ CORRECTED ------------------------------------------------------------------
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
