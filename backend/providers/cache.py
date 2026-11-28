"""A small in-memory audio cache that works with any text-to-speech provider.

Why: the free Gemini tier allows only ~10 TTS calls per day per model. When the
same sentence is read again (the 🔊 replay button, or a repeated "Merci"), we
send the saved audio instead of asking the provider again.

"In memory" = a plain Python dict inside the running server. It's lost when the
server restarts, which is fine: it's only a shortcut, never the only copy.
"""

from collections import OrderedDict

from backend.models import SpeechResult
from backend.providers.base import Synthesizer

# Limits, so the cache never eats all the memory. A short sentence is ~100-200 KB
# of WAV, so 200 entries or 50 MB is plenty for a family conversation.
MAX_ENTRIES = 200
MAX_BYTES = 50 * 1024 * 1024


class CachedSynthesizer(Synthesizer):
    """Wraps a real synthesizer: same interface, but remembers the last answers.

    The key is (text, language, settings). `settings` holds the model and voice,
    so a different voice never gets the audio of the old one.
    """

    def __init__(self, inner: Synthesizer, settings: tuple = (),
                 max_entries: int = MAX_ENTRIES, max_bytes: int = MAX_BYTES):
        self.inner = inner
        self.settings = settings
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        # OrderedDict remembers the order: the oldest (least recently used) entry is first.
        self.entries: OrderedDict[tuple, SpeechResult] = OrderedDict()
        self.total_bytes = 0
        self.hits = 0  # how many calls were answered from the cache (shown in the log)

    def synthesize(self, text: str, language: str) -> SpeechResult:
        key = (text, language, self.settings)
        if key in self.entries:
            self.entries.move_to_end(key)  # used again -> now the newest
            self.hits += 1
            return self.entries[key]

        # Not saved yet: ask the real provider. An error is raised as usual and
        # nothing is saved, so the next try asks the provider again.
        result = self.inner.synthesize(text, language)
        if len(result.audio) <= self.max_bytes:
            self.entries[key] = result
            self.total_bytes += len(result.audio)
            self._shrink()
        return result

    def _shrink(self) -> None:
        """Remove the oldest entries until both limits are respected."""
        while len(self.entries) > self.max_entries or self.total_bytes > self.max_bytes:
            _, oldest = self.entries.popitem(last=False)
            self.total_bytes -= len(oldest.audio)
