"""The translator interface: the "job description" every translation provider follows."""

# ❌ ORIGINAL ------------------------------------------------------------------
# from pydantic import BaseModel
# from pydantic import Field
#
# class BaseTranslation(BaseModel):
#     text: str = Field(..., description="The text to be translated")
#     source_language: str = Field(..., description="The source language of the text")
#     target_language: str = Field(..., description="The target language for translation")
#
#     def translate(self) -> str:
#         """Translate the text from source_language to target_language."""
#         pass
#
# What went wrong:
# 1. One class did two jobs: it held the request DATA (text, languages: the
#    passengers on the bus) AND was the WORKER (translate()). So a new worker
#    had to be built for every request, and the worker couldn't keep things
#    like the Gemini client between requests.
#    -> Split it: the data goes in Pydantic models (TranslationResult here,
#       TranslateRequest in main.py); the worker is a plain class that gets
#       the data as arguments: translate(text, source, target).
# 2. `pass` silently returns None. If a provider forgot to write its own
#    translate(), nothing would warn you, and you'd get None back.
#    -> Use ABC + @abstractmethod: Python then refuses to create a provider
#       that has no translate() of its own (TypeError at startup).
# 3. It returned a plain str. Darija output needs two pieces (Arabic script
#    and Arabizi), so the result is a small model with two fields.
# (Your use of Field(..., description=...) was correct Pydantic, by the way.)
# -----------------------------------------------------------------------------

# ✅ CORRECTED ------------------------------------------------------------------
from abc import ABC, abstractmethod

from pydantic import BaseModel

# Language codes: "de" = German, "ary" = Moroccan Darija (official ISO code).
SUPPORTED_LANGUAGES = {"de", "ary"}


class TranslationResult(BaseModel):
    """What every translator returns (the passengers on the return bus)."""

    translation: str  # Darija in Arabic script, or German
    transliteration: str | None = None  # Arabizi (e.g. "kidayr?"), only for Darija output


class TranslationError(Exception):
    """Raised by a provider when the translation service fails (network, quota, bad answer).

    main.py catches it and returns a friendly 502 error instead of crashing.
    """


class Translator(ABC):
    """Every translation provider (Gemini, OpenAI, a fake one for tests...) must
    inherit from this class and write its own translate()."""

    @abstractmethod
    def translate(self, text: str, source: str, target: str) -> TranslationResult:
        """Translate `text` from language `source` to language `target`."""
