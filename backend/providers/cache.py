"""A small in-memory audio cache that works with any text-to-speech provider.

Why: the free Gemini tier allows only ~10 TTS calls per day per model. When the
same sentence is read again (the 🔊 replay button, or a repeated "Merci"), we
send the saved audio instead of asking the provider again.

"In memory" = a plain Python dict inside the running server. It's lost when the
server restarts, which is fine: it's only a shortcut, never the only copy.
"""

from collections import OrderedDict
from collections.abc import Generator
from contextlib import closing

from backend.providers.base import Synthesizer

# Limits, so the cache never eats all the memory. A short sentence is ~100-200 KB
# of audio, so 200 entries or 50 MB is plenty for a family conversation.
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
        self.entries: OrderedDict[tuple, bytes] = OrderedDict()
        self.total_bytes = 0
        self.hits = 0  # how many calls were answered from the cache (shown in the log)

    def synthesize(self, text: str, language: str) -> Generator[bytes]:
        key = (text, language, self.settings)
        if key in self.entries:
            self.entries.move_to_end(key)  # used again -> now the newest
            self.hits += 1
            yield self.entries[key]  # everything is here already: one big piece
            return

        # Not saved yet: ask the real provider, pass each piece on at once, and keep a copy.
        pieces = []
        with closing(self.inner.synthesize(text, language)) as provider_pieces:
            for piece in provider_pieces:
                pieces.append(piece)
                yield piece

        # We only get here when ALL pieces arrived. After an error, or when the page
        # stopped listening, nothing is saved, so the next try asks the provider again.
        audio = b"".join(pieces)
        if len(audio) <= self.max_bytes and key not in self.entries:
            self.entries[key] = audio
            self.total_bytes += len(audio)
            self._shrink()

    def _shrink(self) -> None:
        """Remove the oldest entries until both limits are respected."""
        while len(self.entries) > self.max_entries or self.total_bytes > self.max_bytes:
            _, oldest = self.entries.popitem(last=False)
            self.total_bytes -= len(oldest)
