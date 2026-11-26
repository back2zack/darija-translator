"""a template for an x provider provider"""

from backend.models import TranslateRequest, TranslationResult


from backend.providers.base import Translator


class XTranslator(Translator):
    """The X translation provider."""

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model

    def translate(self, request: TranslateRequest) -> TranslationResult:
        """Translate the text in the request and return the result."""
        # TODO: here is where you ll call the X API with the request.text, request.source, and request.target
        return TranslationResult(
            translated_text="translated text", transliteration="transliteration"
        )
