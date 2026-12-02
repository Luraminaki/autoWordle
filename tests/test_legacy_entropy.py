#!/usr/bin/env python3
"""Tests for `autoWordle.legacy.entropy`."""

from typing import TYPE_CHECKING

from autoWordle.legacy import entropy, legacy_compendium

if TYPE_CHECKING:
    import pytest

#: Five encoded words whose patterns against each other differ.
WORDS = {(1, 2, 3, 4, 5), (6, 7, 8, 9, 10), (1, 7, 3, 9, 5), (6, 2, 8, 4, 10), (2, 4, 6, 8, 10)}
#: Worker processes of the parallel path.
WORKERS = 2
#: A pool size threshold no test pool reaches: forces the serial path.
UNREACHABLE_THRESHOLD = 1_000_000


def test_rank_words_by_entropy_uses_explicit_nbr_words_not_pool_size() -> None:
    """The probability denominator is `nbr_words`, not the number of guesses ranked.

    The full-dictionary fallback ranks guesses outside the target pool: using
    `len(pool_words)` there would silently divide by the wrong size.
    """
    guesses = {(1, 2, 3), (4, 5, 6)}
    word_counter_by_pattern = {
        (1, 1, 1): {(1, 2, 3): 3, (4, 5, 6): 7},
        (2, 2, 2): {(1, 2, 3): 7, (4, 5, 6): 3},
    }

    ranked = entropy.rank_words_by_entropy(
        guesses, word_counter_by_pattern, threads=1, nbr_words=10
    )

    # Both guesses split 10 words 3/7: -(0.3 log2 0.3 + 0.7 log2 0.7) bits each.
    assert [round(value, 6) for _, value in ranked] == [0.881291, 0.881291]


def test_rank_words_by_entropy_serial_matches_parallel(monkeypatch: "pytest.MonkeyPatch") -> None:
    """The serial path (small pools) and the process pool give identical rankings."""
    compendium = legacy_compendium.build_pattern_compendium(WORDS)
    word_counter_by_pattern = legacy_compendium.compute_word_counter_by_pattern(compendium)

    monkeypatch.setattr(entropy, "SERIAL_THRESHOLD", 0)
    parallel = entropy.rank_words_by_entropy(WORDS, word_counter_by_pattern, threads=WORKERS)
    monkeypatch.setattr(entropy, "SERIAL_THRESHOLD", UNREACHABLE_THRESHOLD)
    serial = entropy.rank_words_by_entropy(WORDS, word_counter_by_pattern, threads=WORKERS)

    assert serial == parallel


def test_rank_words_by_entropy_below_threshold_does_not_use_process_pool(
    monkeypatch: "pytest.MonkeyPatch",
) -> None:
    """Below the threshold no process pool is even created."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        """Stand in for `ProcessPoolExecutor`, which must not be used.

        Args:
            *_args (object): Ignored.
            **_kwargs (object): Ignored.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("ProcessPoolExecutor used below SERIAL_THRESHOLD")

    monkeypatch.setattr(entropy, "SERIAL_THRESHOLD", UNREACHABLE_THRESHOLD)
    monkeypatch.setattr(entropy, "ProcessPoolExecutor", refuse)

    result = entropy.rank_words_by_entropy(WORDS, {(1, 1, 1): {}}, threads=WORKERS)

    assert {word for word, _ in result} == WORDS
