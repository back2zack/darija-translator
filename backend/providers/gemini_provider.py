"""Translation with the Google Gemini API (google-genai SDK, Interactions API)."""

from pydantic import ValidationError
from google import genai
# interactions.create() raises its own error family. It lives in a module whose
# name starts with "_" (internal to the SDK), so this import may need updating
# when google-genai is upgraded. google.genai.errors.APIError does NOT catch it.
from google.genai._interactions import APIError as GeminiAPIError

from backend.config import Config
from backend.models import TranslateRequest, TranslationResult
from backend.providers.base import TranslationError, Translator

# Max seconds to wait for one Gemini call. The SDK default is "wait forever",
# which made some calls hang for minutes when Gemini was overloaded.
GEMINI_TIMEOUT_SECONDS = 20

LANGUAGE_NAMES = {"de": "German", "ary": "Moroccan Darija"}


class GeminiTranslator(Translator):
    """The Gemini translation provider."""

    def __init__(self, config: Config):
        self.api_key = config.gemini_api_key
        self.model = config.gemini_model
        self.prompts_dir = config.prompts_dir
        self.client = genai.Client(api_key=self.api_key)

    def translate(self, request: TranslateRequest) -> TranslationResult:
        """Translate the text in the request and return the result."""
        # Read the prompt on every call, so it can be tuned without restarting the server.
        system_prompt = self.prompts_dir.read_text(encoding="utf-8")
        source_lang = LANGUAGE_NAMES[request.source]
        target_lang = LANGUAGE_NAMES[request.target]

        user_input = f"Translate from the {source_lang} to {target_lang} the following text:\n{request.text}"

        try:
            interaction = self.client.interactions.create(
                model=self.model,
                system_instruction=system_prompt,
                input=user_input,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": TranslationResult.model_json_schema(),
                },
                timeout=GEMINI_TIMEOUT_SECONDS,
            )
        except GeminiAPIError as e:
            # Overload, timeout, wrong key, quota exceeded... -> main.py turns this into a 502
            raise TranslationError(f"Gemini API error: {e}") from e

        try:
            return TranslationResult.model_validate_json(interaction.output_text)
        except ValidationError as e:
            # Gemini answered, but not in the JSON shape we asked for
            raise TranslationError(f"Gemini returned an unexpected answer: {e}") from e
