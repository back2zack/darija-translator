from pydantic import BaseModel


class TranslateRequest(BaseModel):
    """The JSON body the page sends (the passengers on the incoming bus)."""

    text: str
    source: str  # "de" or "ary"
    target: str  # "de" or "ary"


class TranslationResult(BaseModel):
    """The JSON body the route sends back (the passengers on the outgoing bus)."""

    translated_text: str
    transliteration: str


class TranscriptionResult(BaseModel):
    """What a transcriber returns: the words that were said, as text."""

    text: str  # empty string if nothing intelligible was said
