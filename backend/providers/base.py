"""The translator interface: the "job description" every translation provider follows."""

from abc import ABC, abstractmethod
from backend.models import TranslationResult, TranslateRequest



class TranslationError(Exception):
    """Raised when a translation fails for any reason."""
    pass

class Translator(ABC):
    """The interface every translation provider must implement."""

    @abstractmethod
    def translate(self, request: TranslateRequest) -> TranslationResult:
        """Translate the text in the request and return the result."""
        pass