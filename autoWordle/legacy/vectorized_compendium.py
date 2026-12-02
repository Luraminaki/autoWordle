#!/usr/bin/env python3
"""Numpy-vectorized pattern-compendium building.

Computes the same `O(n**2)` `(guess, word)` pairs as
`legacy_compendium.build_pattern_compendium`, but every guess's patterns against the
full word pool are computed in a handful of vectorized array operations
instead of one Python-level `computing.compute_pattern` call per pair - a
large constant-factor speedup that grows with pool size (benchmarked: ~30%
faster than the pure-Python streaming builder it replaces for the bundled
2315-word `wordle.txt`, ~2x faster for a 7452-word list at `word_length=6`).

Peak memory stays bounded per guess (`O(n)`, not `O(n**2)`): only one guess's
`(n, word_length)` working arrays are ever held at once, and matches are
streamed straight to the SQLite cache in bounded batches - the same
memory-bounding design as the pure-Python streaming builder this replaces,
just with a vectorized inner loop.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

from typing import TYPE_CHECKING

import numpy as np

from autoWordle.modules import solver, statics, word_codec

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from autoWordle.legacy import compendium_cache
    from autoWordle.modules.computing import Tord, WordCounterByPattern

# `word_codec` encodes letters as `ord(letter) - word_codec.LETTER_SHIFT`, i.e. every
# letter (already normalized to lowercase a-z by `unidecode` in
# `word_codec.get_words_list`) packs into 10..35 - the 26-letter range this
# module's per-letter counting loop is sized for.
_ALPHABET_MIN = ord("a") - word_codec.LETTER_SHIFT
_ALPHABET_SIZE = 26

_MISS = int(statics.StatusLetter.MISS)
_MISPLACED = int(statics.StatusLetter.MISPLACED)
_EXACT = int(statics.StatusLetter.EXACT)

# Flush a pattern's buffered (guess, word) pairs to the cache once its buffer
# reaches this size - bounds peak memory independent of word-list size,
# instead of accumulating every pair for every pattern before writing any of
# them out (what `legacy_compendium.build_pattern_compendium` does).
_STREAM_BATCH_SIZE = 200_000


def _compute_letter_counts(words_arr: np.ndarray) -> np.ndarray:
    """Total occurrence count of each of the 26 letters, per word.

    Guess-invariant - depends only on `words_arr` itself, never on which
    guess is being scored - so callers looping `_compute_patterns_for_guess`
    over many guesses against the same `words_arr` should compute this once
    and pass it in, instead of paying its `O(alphabet_size * n)` cost again
    for every single guess.

    Args:
        words_arr (np.ndarray): Shape `(n, word_length)` int array.

    Returns:
        np.ndarray: Shape `(n, _ALPHABET_SIZE)` int array.
    """
    letter_counts = np.zeros((words_arr.shape[0], _ALPHABET_SIZE), dtype=np.int16)
    for offset in range(_ALPHABET_SIZE):
        letter_counts[:, offset] = (words_arr == (_ALPHABET_MIN + offset)).sum(axis=1)
    return letter_counts


def _compute_patterns_for_guess(
    guess_row: np.ndarray, words_arr: np.ndarray, letter_counts: np.ndarray
) -> np.ndarray:
    """Pattern of one guess against every row of `words_arr`, vectorized.

    Same result as calling `computing.compute_pattern(guess, word)` once per
    row of `words_arr`, packed the same way as `word_codec.tord_to_int(pattern,
    10)` - but computed for every word at once via array operations instead
    of one Python-level call per word.

    Args:
        guess_row (np.ndarray): Shape `(word_length,)` int array, one guess's letters.
        words_arr (np.ndarray): Shape `(n, word_length)` int array, every candidate word's letters.
        letter_counts (np.ndarray): Precomputed via `_compute_letter_counts(words_arr)` -
            guess-invariant, so a caller looping over many guesses against the
            same `words_arr` should compute this once and reuse it here,
            rather than every call recomputing it from scratch.

    Returns:
        np.ndarray: Shape `(n,)` int array of packed pattern ints.
    """
    n, length = words_arr.shape
    exact = words_arr == guess_row[None, :]

    # Per-letter count remaining in each word after removing letters already
    # spent on an exact match - the budget the second pass below draws down.
    # Only the letters actually present in *this* guess are ever consulted
    # below (`remaining[:, offset]` for `offset` derived from `guess_row`),
    # so only those need their exact-match count subtracted here - looping
    # over all 26 possible letters regardless would redo the same
    # `is_letter & exact` work for letters this guess can never ask about.
    remaining = letter_counts.copy()
    for offset in {int(letter) - _ALPHABET_MIN for letter in guess_row}:
        is_letter = words_arr == (_ALPHABET_MIN + offset)
        remaining[:, offset] -= (is_letter & exact).sum(axis=1)

    pattern = np.full((n, length), _MISS, dtype=np.int8)
    pattern[exact] = _EXACT

    # Misplaced letters are assigned left-to-right in *guess* order, budgeted
    # by `remaining` - inherently sequential (an earlier position's
    # assignment changes what's left for a later position with the same
    # letter), so this loop runs `length` times (5-6), never `n` times.
    for pos in range(length):
        offset = int(guess_row[pos]) - _ALPHABET_MIN
        can_be_misplaced = (~exact[:, pos]) & (remaining[:, offset] > 0)
        pattern[can_be_misplaced, pos] = _MISPLACED
        remaining[can_be_misplaced, offset] -= 1

    units = (10 ** np.arange(length - 1, -1, -1)).astype(np.int64)
    return pattern.astype(np.int64) @ units


def stream_pattern_compendium_to_cache(
    pool_words: set["Tord"],
    cache: "compendium_cache.CacheDB",
    batch_size: int = _STREAM_BATCH_SIZE,
    progress_callback: "Callable[[float, float], None] | None" = None,
) -> "WordCounterByPattern":
    """Cross-evaluate every ordered pair in `pool_words`, one guess at a time, vectorized.

    Same `(guess, word)` pairs as `legacy_compendium.build_pattern_compendium`, but
    each guess's patterns against the full pool are computed in one batch of
    array operations (see `_compute_patterns_for_guess`) instead of one
    Python-level `computing.compute_pattern` call per pair, and matches are
    written to `cache` in bounded batches instead of being held in a full
    `O(n**2)` `PatternCompendium` first.

    Logs progress (`% complete`, ETA) and, if given, calls `progress_callback`
    with the same numbers, at most once every `solver.PROGRESS_INTERVAL_SECONDS`
    - each guess does essentially equal work (same vectorized computation
    size every iteration), so the linear `elapsed / fraction_done`
    extrapolation is accurate here, unlike most progress estimates.

    Args:
        pool_words (set[Tord]): Candidate words to cross-evaluate. Every letter must fall
            in the `word_codec` shift range `[10, 36)` - i.e. `pool_words`
            must come from `word_codec.get_words_list`/`tord_from_int`, not
            arbitrary int tuples - `_compute_patterns_for_guess` indexes a
            fixed-size 26-column array by `letter - 10` with no bounds check,
            so an out-of-range letter would silently corrupt results (wrap to
            an unrelated column) rather than fail loudly.
        cache (compendium_cache.CacheDB): Cache to write matches into; must already have a table for
            every possible pattern (see `statics.pattern_permutations`).
        batch_size (int): Flush buffered pairs to `cache` once at least this many
            are pending - bounds peak memory independent of word-list size.
        progress_callback (Callable[[float, float], None] | None): If given, called with
            `(fraction_done, eta_seconds)` on the same cadence as the progress log
            line - e.g. to publish progress somewhere observable across processes
            (see `app.precompute_store`), rather than just the local log.

    Returns:
        WordCounterByPattern: Pattern -> {guess: occurrence count}.

    Raises:
        ValueError: If any letter falls outside `[_ALPHABET_MIN, _ALPHABET_MIN + _ALPHABET_SIZE)`.
    """
    words_list = list(pool_words)
    words_arr = np.array(words_list, dtype=np.int16)
    _check_alphabet(words_arr)

    word_ints = np.array([word_codec.tord_to_int(word) for word in words_list], dtype=np.int64)
    letter_counts = _compute_letter_counts(words_arr)
    stream = _CompendiumStream(cache, batch_size, word_length=words_arr.shape[1])
    reporter = solver.ProgressReporter(
        "Building pattern compendium", len(words_list), progress_callback
    )

    for gi, guess in enumerate(words_list):
        pattern_ints = _compute_patterns_for_guess(words_arr[gi], words_arr, letter_counts)
        reporter.advance(gi + 1)
        for pattern_val, targets in _pattern_groups(pattern_ints, word_ints, gi):
            stream.record(guess, int(word_ints[gi]), pattern_val, targets)
        stream.flush_if_full()

    stream.flush()
    return stream.word_counter_by_pattern


def _check_alphabet(words_arr: np.ndarray) -> None:
    """Refuse letters outside the encoded alphabet, which the letter counts can't index.

    Args:
        words_arr (np.ndarray): Shape `(n, word_length)` int array.

    Raises:
        ValueError: If any letter falls outside `[_ALPHABET_MIN, _ALPHABET_MIN + _ALPHABET_SIZE)`.
    """
    if not words_arr.size:
        return
    lowest = int(words_arr.min())
    highest = int(words_arr.max())
    if lowest >= _ALPHABET_MIN and highest < _ALPHABET_MIN + _ALPHABET_SIZE:
        return
    alphabet_range = f"[{_ALPHABET_MIN}, {_ALPHABET_MIN + _ALPHABET_SIZE})"
    raise ValueError(
        f"Letters must be shifted-ordinal values in {alphabet_range} (see word_codec)"
        + f" - got min={lowest}, max={highest}"
    )


def _pattern_groups(
    pattern_ints: np.ndarray, word_ints: np.ndarray, guess_index: int
) -> "Iterator[tuple[int, np.ndarray]]":
    """Group one guess's targets by pattern, leaving the guess itself out.

    Args:
        pattern_ints (np.ndarray): Shape `(n,)` packed pattern of the guess against each word.
        word_ints (np.ndarray): Shape `(n,)` packed words, aligned with `pattern_ints`.
        guess_index (int): Row of the guess, excluded from its own targets (matching
            `legacy_compendium.build_pattern_compendium`'s `word == guess` skip).

    Yields:
        tuple[int, np.ndarray]: Each packed pattern with its non-empty packed targets.
    """
    order = np.argsort(pattern_ints, kind="stable")
    sorted_patterns = pattern_ints[order]
    sorted_word_ints = word_ints[order]
    not_self = order != guess_index

    boundaries = np.nonzero(np.diff(sorted_patterns))[0] + 1
    starts = np.concatenate(([0], boundaries))
    ends = np.concatenate((boundaries, [len(sorted_patterns)]))

    for start, end in zip(starts, ends, strict=True):
        targets = sorted_word_ints[start:end][not_self[start:end]]
        if len(targets):
            yield int(sorted_patterns[start]), targets


class _CompendiumStream:
    """Tally of `(guess, word)` pairs by pattern, flushed to the cache in bounded batches."""

    def __init__(
        self, cache: "compendium_cache.CacheDB", batch_size: int, word_length: int
    ) -> None:
        """Start an empty tally.

        Args:
            cache (compendium_cache.CacheDB): Where the pairs are written.
            batch_size (int): Pending pairs that trigger a flush.
            word_length (int): Letters per word (to unpack pattern ints).
        """
        self.cache: compendium_cache.CacheDB = cache
        self.batch_size: int = batch_size
        self.word_length: int = word_length
        self.word_counter_by_pattern: WordCounterByPattern = {}
        self.pending: dict[int, tuple[list[int], list[int]]] = {}
        self.pending_count: int = 0

    def record(self, guess: "Tord", guess_int: int, pattern_val: int, targets: np.ndarray) -> None:
        """Count one guess's targets for one pattern and queue its pairs for the cache.

        Args:
            guess (Tord): The guess.
            guess_int (int): The guess, packed.
            pattern_val (int): The packed pattern.
            targets (np.ndarray): Packed words giving that pattern for the guess.
        """
        pattern_tuple = word_codec.tord_from_int(pattern_val, self.word_length, units=10)
        self.word_counter_by_pattern.setdefault(pattern_tuple, {})[guess] = len(targets)

        guesses, words = self.pending.setdefault(pattern_val, ([], []))
        guesses.extend([guess_int] * len(targets))
        words.extend(int(word) for word in targets)
        self.pending_count += len(targets)

    def flush_if_full(self) -> None:
        """Write the pending pairs once there are at least `batch_size` of them."""
        if self.pending_count >= self.batch_size:
            self.flush()

    def flush(self) -> None:
        """Write the pending pairs, if any."""
        if self.pending:
            _ = self.cache.add_entries_batch(self.pending)
        self.pending.clear()
        self.pending_count = 0
