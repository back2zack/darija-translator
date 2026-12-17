"""Google Gemini provider (google-genai SDK, Interactions API).

One file per provider: it holds every service Gemini does for us
(GeminiTranslator, GeminiTranscriber, GeminiSynthesizer) plus the parts they share
(error sorting, short retries, timeouts).
"""

import base64
import io
import time
import wave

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
from backend.languages import english_name, partner_of_darija
from backend.models import SpeechResult, TranscriptionResult, TranslateRequest, TranslationResult
from backend.providers.base import (
    ERROR_AUTH,
    ERROR_BAD_ANSWER,
    ERROR_CONNECTION,
    ERROR_OTHER,
    ERROR_OVERLOADED,
    ERROR_RATE_LIMITED,
    ERROR_TIMEOUT,
    ProviderError,
    SynthesisError,
    Synthesizer,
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

# --- More time for longer input ---------------------------------------------------
# The limits above are the baseline for a short sentence. Longer input gets a little
# extra time on top, so a long text or a long recording isn't cut off too early,
# while a short one still fails fast when Gemini hangs.
EXTRA_SECONDS_PER_100_CHARS = 1  # translation: +1 s per 100 characters of text
EXTRA_SECONDS_PER_10_AUDIO_SECONDS = 1  # transcription: +1 s per 10 s of speech
# The page records WAV at 16 kHz, mono, 16-bit = 32,000 bytes per second of speech.
WAV_BYTES_PER_SECOND = 16_000 * 2
MAX_TIMEOUT_SECONDS = 60  # never wait longer than this for one try, however long the input


def timeout_for_text(baseline: float, text: str) -> float:
    """Time limit for one try with this text: baseline + extra for long texts."""
    extra = len(text) / 100 * EXTRA_SECONDS_PER_100_CHARS
    return min(baseline + extra, MAX_TIMEOUT_SECONDS)


def timeout_for_audio(baseline: float, audio: bytes) -> float:
    """Time limit for one try with this recording: baseline + extra for long recordings."""
    audio_seconds = len(audio) / WAV_BYTES_PER_SECOND  # an estimate for other formats
    extra = audio_seconds / 10 * EXTRA_SECONDS_PER_10_AUDIO_SECONDS
    return min(baseline + extra, MAX_TIMEOUT_SECONDS)

# The placeholder in the prompt files. The provider replaces it per request with
# a language's English name (from backend/languages.py), e.g. "French".
# (str.replace, not str.format: the prompts contain JSON with { } in the examples.)
LANGUAGE_PLACEHOLDER = "{language}"


def fill_language(template: str, language_code: str) -> str:
    """Put the language's English name into a prompt, e.g. "{language}" -> "French"."""
    return template.replace(LANGUAGE_PLACEHOLDER, english_name(language_code))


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
    client,
    api_key: str,
    error_class: type[ProviderError],
    timeout: float,
    total_seconds: float | None = None,
    **request,
):
    """Call client.interactions.create(**request), retrying a few times on overload.

    Returns the interaction. On failure it raises error_class (TranslationError,
    TranscriptionError or SynthesisError) with the kind and a description that says
    how many tries were made. total_seconds overrides GEMINI_TOTAL_SECONDS (TTS is
    slower than translating, so it gets more time).
    """
    deadline = time.monotonic() + (total_seconds or GEMINI_TOTAL_SECONDS)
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
        # {language} = the non-Darija side of this conversation, e.g. French.
        system_prompt = fill_language(
            self.prompts_dir.read_text(encoding="utf-8"),
            partner_of_darija(request.source, request.target),
        )
        source_lang = english_name(request.source)
        target_lang = english_name(request.target)

        user_input = f"Translate from the {source_lang} to {target_lang} the following text:\n{request.text}"

        # Overload, timeout, wrong key, quota exceeded... -> call_gemini raises a
        # TranslationError with a kind; main.py shows the matching message and logs it.
        # A long text gets more time; the total limit grows by the same extra seconds.
        timeout = timeout_for_text(GEMINI_TIMEOUT_SECONDS, request.text)
        interaction = call_gemini(
            self.client,
            self.api_key,
            TranslationError,
            timeout=timeout,
            total_seconds=GEMINI_TOTAL_SECONDS + (timeout - GEMINI_TIMEOUT_SECONDS),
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
        language:  the spoken language, e.g. "fr" or "ary"
        """
        # Read the prompt on every call, so it can be tuned without restarting the server.
        # {language} = the language spoken in this recording.
        system_prompt = fill_language(
            self.transcriber_prompt_file.read_text(encoding="utf-8"), language
        )

        lang = english_name(language)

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

        # A long recording gets more time; the total limit grows by the same extra seconds.
        timeout = timeout_for_audio(GEMINI_TRANSCRIBE_TIMEOUT_SECONDS, audio)
        interaction = call_gemini(
            self.client,
            self.api_key,
            TranscriptionError,
            timeout=timeout,
            total_seconds=GEMINI_TOTAL_SECONDS + (timeout - GEMINI_TRANSCRIBE_TIMEOUT_SECONDS),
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


# --- Text-to-speech ----------------------------------------------------------------
# Max seconds for one TTS try, and for all tries together. Reading aloud is slower
# than translating: a short sentence takes ~3-5 s, a paragraph longer (see the report).
GEMINI_TTS_TIMEOUT_SECONDS = 30
GEMINI_TTS_TOTAL_SECONDS = 40


class GeminiSynthesizer(Synthesizer):
    """The Gemini text-to-speech provider (TTS models such as gemini-3.8-flash-tts)."""

    def __init__(self, config: Config):
        self.api_key = config.gemini_api_key
        self.model = config.gemini_tts_model
        self.voice = config.gemini_tts_voice
        self.style_files = config.tts_style_files
        self.client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                # The TTS models only exist in the "v1beta" version of the API
                # (with the default version Google answers 404 "model not found").
                api_version="v1beta",
                retry_options=types.HttpRetryOptions(attempts=GEMINI_ATTEMPTS),
            ),
        )

    def synthesize(self, text: str, language: str) -> SpeechResult:
        """Send the text to a Gemini TTS model and return the spoken audio (WAV)."""
        # Read the style on every call, so it can be tuned without restarting the server.
        # The general style file has a {language} placeholder; Darija's own file has none.
        style = fill_language(self.style_files[language].read_text(encoding="utf-8"), language).strip()

        interaction = call_gemini(
            self.client,
            self.api_key,
            SynthesisError,
            timeout=GEMINI_TTS_TIMEOUT_SECONDS,
            total_seconds=GEMINI_TTS_TOTAL_SECONDS,
            model=self.model,
            input=[
                {
                    "type": "user_input",
                    "content": [
                        {
                            "type": "text",
                            "text": text,  # read exactly this, word for word
                            # "how to speak" goes into a separate note, not into the text
                            "annotations": [{"type": "speech_metadata", "style": style}],
                        }
                    ],
                }
            ],
            # Audio in the model's default format: the 3.8 models send a complete WAV
            # file, older ones (3.1) send raw PCM ("audio/l16"), which we wrap below.
            response_format={"type": "audio"},
            generation_config={"speech_config": [{"voice": self.voice}]},
        )

        audio_block = interaction.output_audio  # the last audio part of the answer
        if audio_block is None or not audio_block.data:
            raise SynthesisError("answer contained no audio", kind=ERROR_BAD_ANSWER)
        audio = base64.b64decode(audio_block.data)  # base64 text -> real bytes
        mime_type = (audio_block.mime_type or "").lower()

        if audio[:4] == b"RIFF":  # every WAV file starts with these 4 letters
            return SpeechResult(audio=audio, mime_type="audio/wav")
        if mime_type.startswith("audio/l16"):  # raw PCM: add a WAV header
            return SpeechResult(audio=pcm_to_wav(audio, mime_type), mime_type="audio/wav")
        raise SynthesisError(f"unexpected audio format: {mime_type or 'unknown'}", kind=ERROR_BAD_ANSWER)


def pcm_to_wav(pcm: bytes, mime_type: str = "audio/l16") -> bytes:
    """Wrap raw 16-bit PCM samples in a WAV header, so a browser can play them.

    PCM = just the numbers of the sound wave, nothing else. A WAV file is the same
    numbers plus a 44-byte header that says how to read them: samples per second
    (sample rate), number of channels, and bits per sample.
    The mime type tells us the values, e.g. "audio/l16; rate=24000; channels=1".
    """
    settings = dict(
        part.strip().split("=", 1) for part in mime_type.split(";")[1:] if "=" in part
    )
    rate = int(settings.get("rate", 24000))  # Gemini TTS default: 24 kHz
    channels = int(settings.get("channels", 1))  # mono

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:  # Python's built-in WAV writer
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)  # 16 bit = 2 bytes per sample
        wav_file.setframerate(rate)
        wav_file.writeframes(pcm)
    return buffer.getvalue()
