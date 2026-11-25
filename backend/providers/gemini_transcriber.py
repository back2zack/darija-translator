"""Speech-to-text with the Google Gemini API (Interactions API, audio sent inline).

Gemini is multimodal: it accepts audio as input. We send the recording together
with the instructions ("write down exactly what was said") and get the text back.
"""

import base64

from pydantic import ValidationError
from google import genai
from google.genai import types

from backend.config import Config
from backend.models import TranscriptionResult
from backend.providers.base import ERROR_BAD_ANSWER, Transcriber, TranscriptionError
# Same SDK settings as the translator: no automatic SDK retries, our own short retries.
from backend.providers.gemini_provider import GEMINI_ATTEMPTS, LANGUAGE_NAMES, call_gemini

# Max seconds to wait for one transcription. Listening takes a bit longer than
# translating text, but a short sentence normally takes only a few seconds.
GEMINI_TRANSCRIBE_TIMEOUT_SECONDS = 15


class GeminiTranscriber(Transcriber):
    """The Gemini speech-to-text provider."""

    def __init__(self, config: Config):
        self.api_key = config.gemini_api_key
        self.model = config.gemini_model
        self.prompt_file = config.transcribe_prompt_file
        self.client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                retry_options=types.HttpRetryOptions(attempts=GEMINI_ATTEMPTS)
            ),
        )

    def transcribe(self, audio: bytes, mime_type: str, language: str) -> TranscriptionResult:
        """Send the audio to Gemini and return what was said, as text."""
        # Read the prompt on every call, so it can be tuned without restarting the server.
        system_prompt = self.prompt_file.read_text(encoding="utf-8")

        # Overload, timeout, wrong key, unsupported audio... -> call_gemini retries a
        # few times on overload, otherwise raises a TranscriptionError with a kind.
        interaction = call_gemini(
            self.client,
            self.api_key,
            TranscriptionError,
            timeout=GEMINI_TRANSCRIBE_TIMEOUT_SECONDS,
            model=self.model,
            system_instruction=system_prompt,
            # The input is a list of "parts": a short text plus the audio itself.
            input=[
                {"type": "text", "text": f"The speaker is speaking {LANGUAGE_NAMES[language]}. Transcribe the audio."},
                {
                    "type": "audio",
                    # The SDK wants the bytes as base64 text (letters and digits only).
                    "data": base64.b64encode(audio).decode("ascii"),
                    "mime_type": mime_type,
                },
            ],
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": TranscriptionResult.model_json_schema(),
            },
        )

        try:
            return TranscriptionResult.model_validate_json(interaction.output_text)
        except ValidationError as e:
            raise TranscriptionError(f"unexpected answer shape: {e.error_count()} validation error(s)", kind=ERROR_BAD_ANSWER) from e
