#!/usr/bin/env python3
"""Tests for `autoWordle.legacy.vectorized_compendium`, against the brute-force reference."""

from collections import defaultdict
from typing import TYPE_CHECKING

import pytest

from autoWordle.legacy import compendium_cache, legacy_compendium, vectorized_compendium
from autoWordle.modules import solver, statics, word_codec
from tests.support import EXACT, MINI_WORDS_FILE, MISPLACED, MISS, PATTERN_UNITS, WORD_LENGTH

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

    from autoWordle.modules.computing import PatternCompendium, Tord

#: A flush threshold far below the mini list's pair count: forces several flushes.
SMALL_BATCH = 3


@pytest.fixture(name="cache")
def cache_fixture(tmp_path: "pathlib.Path") -> "Iterator[compendium_cache.CacheDB]":
    """Open a build-mode cache with a table for every 5-letter pattern.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Yields:
        compendium_cache.CacheDB: The cache, closed after the test.
    """
    patterns = [
        word_codec.tord_to_int(pattern, PATTERN_UNITS)
        for pattern in statics.pattern_permutations(WORD_LENGTH)
    ]
    cache = compendium_cache.CacheDB(tmp_path / "compendium.sqlite", patterns, build_mode=True)
    yield cache
    cache.close()


def _mini_words() -> "set[Tord]":
    """Load the mini list, encoded.

    Returns:
        set[Tord]: Its words.
    """
    return word_codec.get_words_list(MINI_WORDS_FILE, WORD_LENGTH, word_codec.LETTER_SHIFT)


def _cached_targets(
    cache: compendium_cache.CacheDB, compendium: "PatternCompendium"
) -> tuple[dict, dict]:
    """Read back from `cache` the targets of every (pattern, guess) the compendium holds.

    Args:
        cache (compendium_cache.CacheDB): A cache the builder streamed into.
        compendium (PatternCompendium): The reference `(guess, word)` pairs by pattern.

    Returns:
        tuple[dict, dict]: `(cached, expected)` sorted target lists by `(pattern, guess)`.
    """
    expected: defaultdict[tuple[int, int], list[int]] = defaultdict(list)
    for pattern, pairs in compendium.items():
        pattern_int = word_codec.tord_to_int(pattern, PATTERN_UNITS)
        for guess, word in pairs:
            expected[pattern_int, word_codec.tord_to_int(guess)].append(
                word_codec.tord_to_int(word)
            )
    cached = {key: sorted(cache.get_words_for_guess(*key)) for key in expected}
    return cached, {key: sorted(targets) for key, targets in expected.items()}


@pytest.mark.parametrize(
    ("guess", "word", "expected"),
    [
        ((15, 16, 17, 18, 19), (10, 11, 12, 13, 14), (MISS,) * 5),
        ((10, 10, 15, 16, 17), (10, 11, 12, 13, 14), (EXACT, MISS, MISS, MISS, MISS)),
        ((10, 14, 10, 15, 16), (10, 10, 11, 12, 13), (EXACT, MISS, MISPLACED, MISS, MISS)),
        # A repeated letter's second copy is misplaced even though its first copy is an
        # exact match elsewhere ("jelly" vs "allay", see `computing.compute_pattern`).
        ((19, 14, 21, 21, 34), (10, 21, 21, 10, 34), (MISS, MISS, EXACT, MISPLACED, EXACT)),
    ],
)
def test_stream_computes_each_pattern_like_the_reference(
    cache: compendium_cache.CacheDB,
    guess: "Tord",
    word: "Tord",
    expected: "Tord",
) -> None:
    """Duplicate-letter cases get the reference feedback (counter and cache alike)."""
    counter = vectorized_compendium.stream_pattern_compendium_to_cache({guess, word}, cache)

    pattern_int = word_codec.tord_to_int(expected, PATTERN_UNITS)
    assert counter[expected][guess] == 1
    assert cache.get_words_for_guess(pattern_int, word_codec.tord_to_int(guess)) == [
        word_codec.tord_to_int(word)
    ]


def test_stream_pattern_compendium_matches_full_compendium(
    cache: compendium_cache.CacheDB,
) -> None:
    """Same tally and same cached pairs as the brute-force compendium, on the whole mini list."""
    words = _mini_words()
    expected_compendium = legacy_compendium.build_pattern_compendium(words)

    counter = vectorized_compendium.stream_pattern_compendium_to_cache(words, cache)

    assert counter == legacy_compendium.compute_word_counter_by_pattern(expected_compendium)
    cached, expected = _cached_targets(cache, expected_compendium)
    assert cached == expected


def test_stream_pattern_compendium_rejects_out_of_range_letters(
    cache: compendium_cache.CacheDB,
) -> None:
    """Letters outside the encoded alphabet fail loudly instead of wrapping to another letter."""
    with pytest.raises(ValueError, match="shifted-ordinal"):
        _ = vectorized_compendium.stream_pattern_compendium_to_cache(
            {(1, 2, 3, 4, 5), (6, 7, 8, 9, 10)}, cache
        )


def test_stream_pattern_compendium_calls_progress_callback(
    cache: compendium_cache.CacheDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no reporting interval, progress is reported once per guess and ends at 100%."""
    monkeypatch.setattr(solver, "PROGRESS_INTERVAL_SECONDS", 0.0)
    words = _mini_words()
    calls: list[tuple[float, float]] = []

    _ = vectorized_compendium.stream_pattern_compendium_to_cache(
        words, cache, progress_callback=lambda fraction, eta: calls.append((fraction, eta))
    )

    assert len(calls) == len(words)
    assert all(0.0 < fraction <= 1.0 and eta >= 0.0 for fraction, eta in calls)
    assert calls[-1][0] == 1.0


def test_stream_pattern_compendium_flushes_in_small_batches(
    cache: compendium_cache.CacheDB,
) -> None:
    """Flushing every few pairs neither drops nor duplicates any."""
    words = _mini_words()
    expected_compendium = legacy_compendium.build_pattern_compendium(words)

    _ = vectorized_compendium.stream_pattern_compendium_to_cache(
        words, cache, batch_size=SMALL_BATCH
    )

    cached, expected = _cached_targets(cache, expected_compendium)
    assert cached == expected
