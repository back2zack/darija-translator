"""Tests for the in-memory audio cache (CachedSynthesizer), with a counting fake."""

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.providers.base import ERROR_OVERLOADED, SynthesisError, Synthesizer
from backend.providers.cache import CachedSynthesizer


class CountingSynthesizer(Synthesizer):
    """Fake provider that counts how often it was really asked."""

    def __init__(self, audio_size=10, fail=False):
        self.calls = 0
        self.audio_size = audio_size
        self.fail = fail

    def synthesize(self, text: str, language: str):
        self.calls += 1
        if self.fail:
            raise SynthesisError("InternalServerError 503: fake", kind=ERROR_OVERLOADED)
        audio = (f"{language}:{text}|".encode() * self.audio_size)[: self.audio_size]
        half = len(audio) // 2
        yield audio[:half]
        yield audio[half:]


def read(synthesizer, text: str, language: str) -> bytes:
    """Listen until the end and return the whole audio."""
    return b"".join(synthesizer.synthesize(text, language))


def test_second_identical_call_does_not_call_the_provider():
    inner = CountingSynthesizer()
    cache = CachedSynthesizer(inner)
    first = read(cache, "Merci", "ary")
    second = read(cache, "Merci", "ary")
    assert inner.calls == 1  # the second one came from memory
    assert second == first
    assert cache.hits == 1


def test_other_text_or_language_calls_the_provider_again():
    inner = CountingSynthesizer()
    cache = CachedSynthesizer(inner)
    read(cache, "Merci", "ary")
    read(cache, "Danke", "de")
    read(cache, "Merci", "de")  # same text, other language
    assert inner.calls == 3


def test_settings_are_part_of_the_key():
    """Different model/voice settings never share audio."""
    inner = CountingSynthesizer()
    read(CachedSynthesizer(inner, settings=("m", "voice-a")), "Hallo", "de")
    read(CachedSynthesizer(inner, settings=("m", "voice-b")), "Hallo", "de")
    assert inner.calls == 2


def test_errors_are_not_cached():
    inner = CountingSynthesizer(fail=True)
    cache = CachedSynthesizer(inner)
    for _ in range(2):
        with pytest.raises(SynthesisError):
            read(cache, "Hallo", "de")
    assert inner.calls == 2  # asked again: a failure is never remembered
    assert cache.entries == {}


def test_half_heard_audio_is_not_cached():
    """Someone pressed talk: the rest never arrived, so it must not be saved."""
    inner = CountingSynthesizer()
    cache = CachedSynthesizer(inner)
    pieces = cache.synthesize("Merci", "ary")
    next(pieces)
    pieces.close()
    assert cache.entries == {}
    assert len(read(cache, "Merci", "ary")) == 10  # the next try gets all of it
    assert inner.calls == 2


def test_same_text_twice_at_the_same_time_is_counted_once():
    cache = CachedSynthesizer(CountingSynthesizer())
    first, second = cache.synthesize("Merci", "ary"), cache.synthesize("Merci", "ary")
    next(first), next(second)
    list(first), list(second)
    assert cache.total_bytes == 10


def test_oldest_entry_is_removed_when_full():
    inner = CountingSynthesizer()
    cache = CachedSynthesizer(inner, max_entries=2)
    read(cache, "eins", "de")
    read(cache, "zwei", "de")
    read(cache, "eins", "de")  # "eins" is used again -> now the newest
    read(cache, "drei", "de")  # full -> the oldest ("zwei") goes
    assert [key[0] for key in cache.entries] == ["eins", "drei"]
    read(cache, "zwei", "de")
    assert inner.calls == 4  # "zwei" had to be asked again


def test_size_limit_in_bytes():
    inner = CountingSynthesizer(audio_size=40)
    cache = CachedSynthesizer(inner, max_bytes=100)
    for word in ["a", "b", "c"]:  # 3 x 40 = 120 bytes > 100
        read(cache, word, "de")
    assert len(cache.entries) == 2
    assert cache.total_bytes == 80


def test_route_serves_the_second_request_from_the_cache():
    inner = CountingSynthesizer()
    cached = CachedSynthesizer(inner)
    main.app.dependency_overrides[main.get_synthesizer] = lambda: cached
    try:
        client = TestClient(main.app)
        for _ in range(2):
            response = client.post("/api/speak", json={"text": "واش كليتي؟", "language": "ary"})
            assert response.status_code == 200
    finally:
        main.app.dependency_overrides.clear()
    assert inner.calls == 1


def test_real_build_wraps_the_provider_in_the_cache(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")  # no call is made
    monkeypatch.setenv("TTS_PROVIDER", "gemini")
    main.build_synthesizer.cache_clear()
    try:
        synthesizer = main.build_synthesizer()
    finally:
        main.build_synthesizer.cache_clear()
    assert isinstance(synthesizer, CachedSynthesizer)
