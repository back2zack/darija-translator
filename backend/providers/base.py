"""The provider interfaces: the "job descriptions" every provider follows.

One interface per AI task, so each task can use (and compare) its own providers:
- Translator:  text in one language -> text in the other language
- Transcriber: recorded speech (audio) -> text (speech-to-text)
- Synthesizer: text -> spoken audio (text-to-speech)
"""

from abc import ABC, abstractmethod
from backend.models import SpeechResult, TranscriptionResult, TranslationResult, TranslateRequest

# What kind of failure happened. Every provider sorts its own errors into these
# kinds, so main.py can show the right message without knowing the provider.
ERROR_OVERLOADED = "overloaded"  # the service is too busy (HTTP 503)
ERROR_RATE_LIMITED = "rate_limited"  # too many requests / quota used up (HTTP 429)
ERROR_TIMEOUT = "timeout"  # no answer within our time limit
ERROR_AUTH = "auth"  # API key wrong or not allowed (HTTP 401 / 403)
ERROR_CONNECTION = "connection"  # no connection to the service (network problem)
ERROR_BAD_ANSWER = "bad_answer"  # the service answered, but not in the expected shape
ERROR_OTHER = "other"  # anything else


class ProviderError(Exception):
    """Base class for provider failures.

    The message (str(error)) describes the real cause for the server log, e.g.
    "InternalServerError 503: ... high demand". It must never contain the API key,
    the user's text or the audio. `kind` is one of the ERROR_... values above.
    """

    def __init__(self, message: str, kind: str = ERROR_OTHER):
        super().__init__(message)
        self.kind = kind


class TranslationError(ProviderError):
    """Raised when a translation fails for any reason."""

    pass


class Translator(ABC):
    """The interface every translation provider must implement."""

    @abstractmethod
    def translate(self, request: TranslateRequest) -> TranslationResult:
        """Translate the text in the request and return the result."""
        pass


class TranscriptionError(ProviderError):
    """Raised when a transcription fails for any reason (service down, timeout, bad answer)."""

    pass


class Transcriber(ABC):
    """The interface every speech-to-text provider must implement."""

    @abstractmethod
    def transcribe(
        self, audio: bytes, mime_type: str, language: str
    ) -> TranscriptionResult:
        """Write down what is said in `audio`.

        audio:     the recorded sound file, as raw bytes
        mime_type: the file type, e.g. "audio/wav"
        language:  the spoken language, a code from backend/languages.py, e.g. "fr" or "ary"
        """
        pass


class SynthesisError(ProviderError):
    """Raised when text-to-speech fails for any reason (service down, timeout, bad answer)."""

    pass


class Synthesizer(ABC):
    """The interface every text-to-speech provider must implement."""

    @abstractmethod
    def synthesize(self, text: str, language: str) -> SpeechResult:
        """Read `text` aloud and return the audio.

        text:      what to say (e.g. French text, or Darija in Arabic script)
        language:  the language of the text, e.g. "fr" or "ary"
        """
        pass
