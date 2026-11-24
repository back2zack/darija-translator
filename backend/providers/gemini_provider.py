"""Translation with the Google Gemini API."""

# ❌ ORIGINAL ------------------------------------------------------------------
# from pydantic import BaseModel
# from pydantic import Field
#
# from backend.providers.base import BaseTranslation
# from backend.config import Config
#
# class GeminiTranslation(BaseTranslation):
#     def __init__(self, text: str, source_language: str, target_language: str):
#         super().__init__(text=text, source_language=source_language, target_language=target_language)
#         self.config = Config('gemini')
#
#     def translate(self) -> str:
#         return f"Translated '{self.text}' from {self.source_language} to {self.target_language} using Gemini."
#
# What went wrong:
# 1. `self.config = ...` on a Pydantic model crashes, because `config` is not a
#    declared field (same problem as in config.py).
# 2. Because the class held the request data, a new object (and a new Config)
#    was made for each request. A translator should be built ONCE when the app
#    starts and then reused, so the Gemini client isn't recreated every time.
# 3. The class read the config itself. It's better to GIVE it what it needs
#    (api_key, model) when it's created. That makes it easy to test and
#    makes clear what the class depends on.
# 4. BaseModel and Field were imported but not used.
# -----------------------------------------------------------------------------

# ✅ CORRECTED ------------------------------------------------------------------
from backend.providers.base import TranslationResult, Translator


class GeminiTranslator(Translator):
    """A translator (worker) that uses Gemini. Created once, reused for every request."""

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        # TODO (to-do #6): create the google-genai client here, once.

    def translate(self, text: str, source: str, target: str) -> TranslationResult:
        # TODO (to-do #6): load backend/prompts/translate.md, call Gemini with
        # structured JSON output, and turn its answer into a TranslationResult.
        # If the Gemini call fails, raise TranslationError (from base.py)
        # so main.py can return a friendly 502 error.
        return TranslationResult(
            translation=f"[placeholder] {text} ({source} -> {target})",
            transliteration=None,
        )
