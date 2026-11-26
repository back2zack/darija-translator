"""Google Gemini provider (google-genai SDK, Interactions API).

One file per provider: it holds every service Gemini does for us
(GeminiTranslator, GeminiTranscriber) plus the parts they share
(error sorting, short retries, timeouts).
"""

import base64
import time

from pydantic import ValidationError
from google import genai
from google.genai import types

# interactions.create() raises its own error family. It lives in a module whose
# name starts with "_" (internal to the SDK), so this import may need updating
# when google-genai is upgraded. google.genai.errors.APIError does NOT catch it.
from google.genai._interactions import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
)
from google.genai._interactions import APIError as GeminiAPIError

from backend.config import Config
from backend.models import TranscriptionResult, TranslateRequest, TranslationResult
from backend.providers.base import (
    ERROR_AUTH,
    ERROR_BAD_ANSWER,
    ERROR_CONNECTION,
    ERROR_OTHER,
    ERROR_OVERLOADED,
    ERROR_RATE_LIMITED,
    ERROR_TIMEOUT,
    ProviderError,
    Transcriber,
    TranscriptionError,
    TranslationError,
    Translator,
)

# Max seconds to wait for one transcription. Listening takes a bit longer than
# translating text, but a short sentence normally takes only a few seconds.
GEMINI_TRANSCRIBE_TIMEOUT_SECONDS = 15

# Max seconds to wait for one Gemini call. The SDK default is "wait forever",
# which made some calls hang for minutes when Gemini was overloaded.
# A normal call takes ~3 s, so 12 s leaves room and keeps the total within 10-15 s.
GEMINI_TIMEOUT_SECONDS = 12

# How many times the SDK may try one call. 1 = only the first try, no automatic
# retries. By default the SDK retries up to 4 times and waits as long as Google
# asks for (Retry-After) between tries, which made calls hang for minutes.
# With 1, an overloaded Gemini fails fast and the user can press the button again.
GEMINI_ATTEMPTS = 1

LANGUAGE_NAMES = {"de": "German", "ary": "Moroccan Darija"}


def classify_gemini_error(error: GeminiAPIError, api_key: str = "") -> tuple[str, str]:
    """Sort a Gemini SDK error into one of our error kinds.

    Returns (kind, description). The description is for the server log, e.g.
    "InternalServerError 503: ... is currently experiencing high demand ...".
    The API key is removed from it, just in case it ever appears in a message.
    Also used by the Gemini transcriber.
    """
    status = getattr(error, "status_code", None)
    message = str(error)
    if api_key:
        message = message.replace(api_key, "<key>")
    description = (
        f"{type(error).__name__}{f' {status}' if status else ''}: {message[:300]}"
    )

    # Order matters: APITimeoutError is a kind of APIConnectionError, so check it first.
    if isinstance(error, APITimeoutError):
        return ERROR_TIMEOUT, description
    if isinstance(error, APIConnectionError):
        return ERROR_CONNECTION, description
    if isinstance(error, APIStatusError):
        if status == 503:
            return ERROR_OVERLOADED, description
        if status == 429:
            return ERROR_RATE_LIMITED, description
        if status in (401, 403):
            return ERROR_AUTH, description
        # Gemini answers an invalid key with 400 "API key not valid"
        if status == 400 and "api key" in message.lower():
            return ERROR_AUTH, description
    return ERROR_OTHER, description


# --- Our own short retries ------------------------------------------------------
# The SDK's automatic retries are off (GEMINI_ATTEMPTS = 1), because they can wait
# for minutes. Instead we retry ourselves, but only in a small, controlled way:
#   - only after "overloaded" (503) or "rate limited" (429): these come back fast
#     and often work a second later,
#   - never after a timeout: that already waited 12 s, waiting again would be too long,
#   - at most 2 retries, after a 1 s and then a 2 s pause,
#   - never longer than GEMINI_TOTAL_SECONDS in total (all tries + pauses together).
RETRY_KINDS = {ERROR_OVERLOADED, ERROR_RATE_LIMITED}
RETRY_PAUSES_SECONDS = [1, 2]  # one pause per retry -> 2 retries = 3 tries in total
GEMINI_TOTAL_SECONDS = 20
# Don't start a new try if less time than this is left before the total limit.
MIN_SECONDS_FOR_A_TRY = 3


def call_gemini(
    client, api_key: str, error_class: type[ProviderError], timeout: float, **request
):
    """Call client.interactions.create(**request), retrying a few times on overload.

    Returns the interaction. On failure it raises error_class (TranslationError or
    TranscriptionError) with the kind and a description that says how many tries were made.
    Also used by the Gemini transcriber.
    """
    deadline = time.monotonic() + GEMINI_TOTAL_SECONDS
    max_tries = len(RETRY_PAUSES_SECONDS) + 1

    for try_number in range(1, max_tries + 1):
        # Each try waits at most `timeout`, but never past the total deadline.
        seconds_left = deadline - time.monotonic()
        try:
            return client.interactions.create(
                timeout=min(timeout, seconds_left), **request
            )
        except GeminiAPIError as e:
            kind, description = classify_gemini_error(e, api_key)
            description = f"{description} [try {try_number} of {max_tries}]"

            if kind not in RETRY_KINDS or try_number == max_tries:
                raise error_class(
                    description, kind=kind
                ) from e  # not worth retrying / no tries left

            pause = RETRY_PAUSES_SECONDS[try_number - 1]
            if time.monotonic() + pause + MIN_SECONDS_FOR_A_TRY > deadline:
                raise error_class(
                    description, kind=kind
                ) from e  # no time left for another try

            time.sleep(pause)


class GeminiTranslator(Translator):
    """The Gemini translation provider."""

    def __init__(self, config: Config):
        self.api_key = config.gemini_api_key
        self.model = config.gemini_model
        self.prompts_dir = config.prompts_dir
        self.client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                retry_options=types.HttpRetryOptions(attempts=GEMINI_ATTEMPTS)
            ),
        )

    def translate(self, request: TranslateRequest) -> TranslationResult:
        """Translate the text in the request and return the result."""
        # Read the prompt on every call, so it can be tuned without restarting the server.
        system_prompt = self.prompts_dir.read_text(encoding="utf-8")
        source_lang = LANGUAGE_NAMES[request.source]
        target_lang = LANGUAGE_NAMES[request.target]

        user_input = f"Translate from the {source_lang} to {target_lang} the following text:\n{request.text}"

        # Overload, timeout, wrong key, quota exceeded... -> call_gemini raises a
        # TranslationError with a kind; main.py shows the matching message and logs it.
        interaction = call_gemini(
            self.client,
            self.api_key,
            TranslationError,
            timeout=GEMINI_TIMEOUT_SECONDS,
            model=self.model,
            system_instruction=system_prompt,
            input=user_input,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": TranslationResult.model_json_schema(),
            },
        )

        try:
            return TranslationResult.model_validate_json(interaction.output_text)
        except ValidationError as e:
            # Gemini answered, but not in the JSON shape we asked for
            raise TranslationError(
                f"unexpected answer shape: {e.error_count()} validation error(s)",
                kind=ERROR_BAD_ANSWER,
            ) from e


class GeminiTranscriber(Transcriber):
    """The Gemini speech-to-text provider."""

    def __init__(self, config: Config):
        self.api_key = config.gemini_api_key
        self.model = config.gemini_model
        self.transcriber_prompt_file = config.transcribe_prompt_file
        # Same as the translator: SDK retries off, call_gemini does short retries itself.
        self.client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                retry_options=types.HttpRetryOptions(attempts=GEMINI_ATTEMPTS)
            ),
        )

    def transcribe(
        self, audio: bytes, mime_type: str, language: str
    ) -> TranscriptionResult:
        """Send the audio to Gemini and return what was said, as text.

        audio:     the recorded sound file, as raw bytes
        mime_type: the file type, e.g. "audio/wav"
        language:  the spoken language, e.g. "de" or "ary"
        """
        # Read the prompt on every call, so it can be tuned without restarting the server.
        system_prompt = self.transcriber_prompt_file.read_text(encoding="utf-8")

        lang = LANGUAGE_NAMES[language]

        data_input = [
            {
                "type": "text",
                "text": f"The speaker is speaking {lang}. Transcribe the audio.",
            },
            {
                "type": "audio",
                "data": base64.b64encode(audio).decode("ascii"),
                "mime_type": mime_type,
            },
        ]
        response_format = {
            "type": "text",
            "mime_type": "application/json",
            "schema": TranscriptionResult.model_json_schema(),
        }

        interaction = call_gemini(
            self.client,
            self.api_key,
            TranscriptionError,
            timeout=GEMINI_TRANSCRIBE_TIMEOUT_SECONDS,
            model=self.model,
            system_instruction=system_prompt,
            input=data_input,
            response_format=response_format,
        )
        try:
            return TranscriptionResult.model_validate_json(interaction.output_text)
        except ValidationError as e:
            # Only the number of problems: the details could contain what was said.
            raise TranscriptionError(
                f"unexpected answer shape: {e.error_count()} validation error(s)",
                kind=ERROR_BAD_ANSWER,
            ) from e
