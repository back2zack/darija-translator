from backend.models import TranslationResult, TranslateRequest
from backend.providers.base import Translator
from pydantic import BaseModel


class GeminiTranslator(Translator):
    """The Gemini translation provider."""

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model

    def translate(self, request: TranslateRequest) -> TranslationResult:
        """Translate the text in the request and return the result."""
        #TODO : here is where you ll call the Gemini API with the request.text, request.source, and request.target
        return TranslationResult(translated_text="translated text", transliteration="transliteration")
    