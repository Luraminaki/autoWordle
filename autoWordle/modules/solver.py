#!/usr/bin/env python3
"""On-the-fly numpy solver: guess x target pattern matrix, candidate narrowing, entropy ranking.

Everything the solver needs is computed directly from the word list, in
bounded chunks of `(guesses, targets)` pairs - no precomputed pattern
compendium on disk, and no worker processes. Patterns are handled as base-3
codes (one digit per letter, `StatusLetter.MISS` -> 0, `MISPLACED` -> 1,
`EXACT` -> 2, first letter most significant), which `pattern_code` derives
from a `computing.Tord` pattern.

Results follow `computing.compute_pattern`'s rules exactly (repeated letters
included): exact matches first, then misplaced letters assigned left to right
in guess order while the target still has an unmatched copy of that letter.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import dataclasses
import logging
import os
import threading
import time
from typing import TYPE_CHECKING

import numpy as np

from autoWordle.modules import statics

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Sequence
    from collections.abc import Set as AbstractSet

    from autoWordle.modules.computing import Tord, WordsInformation

logger = logging.getLogger(__name__)

# How often (in wall-clock seconds) a long computation logs its progress and
# calls its progress callback - also the heartbeat `app.precompute_store`
# relies on to tell a slow-but-alive build from an abandoned one.
PROGRESS_INTERVAL_SECONDS = 5.0

# Upper bound on `(guess, target)` pairs evaluated per chunk: keeps the
# `(chunk, targets, word_length)` working arrays to a few MB whatever the
# word-list size.
_CHUNK_PAIRS = 1 << 18

# Pattern digits as int8 scalars: `np.where` on Python ints would build int64 planes,
# and adding those to the int32 codes would silently widen every code array to int64.
_MISS_DIGIT = np.int8(0)
_MISPLACED_DIGIT = np.int8(1)
_EXACT_DIGIT = np.int8(2)
_BASE = 3


def ranking_slots() -> int:
    """Number of rankings allowed to run at once: one per CPU this process may use.

    Returns:
        int: The CPUs in this process's affinity mask (where the OS reports one), else
        the machine's CPU count, at least 1.
    """
    if hasattr(os, "sched_getaffinity"):
        return max(1, len(os.sched_getaffinity(0)))
    return max(1, os.cpu_count() or 1)


@dataclasses.dataclass
class RankingSlots:
    """How many rankings may run at once, and the semaphore enforcing it.

    Bounds concurrent rankings: each one peaks at ~10-15 MB of numpy work arrays,
    and FastAPI's pool runs up to 40 requests at once (~600 MB, over a 512 MB
    instance). More rankings than CPUs would only share the same cores anyway.
    """

    count: int
    semaphore: threading.BoundedSemaphore


#: The bound every ranking runs under (see `limit_concurrent_rankings`).
RANKING_SLOTS = RankingSlots(_cpu_slots := ranking_slots(), threading.BoundedSemaphore(_cpu_slots))


def limit_concurrent_rankings(count: int | None) -> None:
    """Let at most `count` rankings run at once (at startup, before any runs).

    A ranking already running keeps the semaphore it took: the `with` statement
    in `rank_by_entropy` holds that one, not the attribute.

    Args:
        count (int | None): The cap, or `None` for one per usable CPU (`ranking_slots`).
    """
    slots = count if count is not None else ranking_slots()
    RANKING_SLOTS.count = slots
    RANKING_SLOTS.semaphore = threading.BoundedSemaphore(slots)
    logger.info("Up to %d solver ranking(s) at once", slots)


class ProgressReporter:
    """Log progress and forward it to an optional callback, at most once per interval."""

    def __init__(
        self, label: str, total: int, callback: "Callable[[float, float], None] | None" = None
    ) -> None:
        """Start timing a computation of `total` steps.

        Args:
            label (str): What is being computed, for the log line.
            total (int): Number of steps the computation takes.
            callback (Callable[[float, float], None] | None): Called with
                `(fraction_done, eta_seconds)` on each report.
        """
        self.label: str = label
        self.total: int = total
        self.callback: Callable[[float, float], None] | None = callback
        self.start: float = time.perf_counter()
        self.last_report: float = self.start

    def advance(self, done: int) -> None:
        """Report `done` steps out of `total` if the reporting interval has elapsed.

        Each step is assumed to cost about the same, so the ETA is a linear
        extrapolation of the elapsed time. The last step is always reported
        when there is a callback: a long build chains several phases, and that
        report is the heartbeat bridging one phase into the next.

        Args:
            done (int): Steps completed so far.
        """
        now = time.perf_counter()
        due = now - self.last_report >= PROGRESS_INTERVAL_SECONDS
        finished = done >= self.total and self.callback is not None
        if not (due or finished):
            return

        elapsed = now - self.start
        fraction_done = done / self.total
        eta_seconds = (elapsed / fraction_done) - elapsed
        logger.info(
            "%s: %.1f%% (%d/%d), ~%.0fs remaining",
            self.label,
            fraction_done * 100,
            done,
            self.total,
            eta_seconds,
        )
        if self.callback is not None:
            self.callback(fraction_done, eta_seconds)
        self.last_report = now


def encode_words(words: "Iterable[Tord]") -> np.ndarray:
    """Stack words into a `(n, word_length)` int16 array.

    Args:
        words (Iterable[Tord]): Words, as shifted-ordinal tuples of equal length.

    Returns:
        np.ndarray: One row per word, in iteration order.
    """
    return np.array(list(words), dtype=np.int16)


def pattern_code(pattern: "Tord") -> int:
    """Convert a `StatusLetter`-valued pattern into its base-3 code.

    Args:
        pattern (Tord): One `StatusLetter` value per letter.

    Returns:
        int: The pattern's code, as produced by `pattern_codes`.
    """
    code = 0
    for status in pattern:
        code = code * _BASE + (status - statics.StatusLetter.MISS)
    return code


def all_exact_code(word_length: int) -> int:
    """Return the code of the all-EXACT pattern, i.e. of a guess against itself.

    Args:
        word_length (int): Word length.

    Returns:
        int: `pattern_code` of `word_length` EXACT statuses.
    """
    return _BASE**word_length - 1


def pattern_codes(guesses: np.ndarray, targets: np.ndarray) -> np.ndarray:
    """Code of every guess's pattern against every target, vectorized.

    Args:
        guesses (np.ndarray): Shape `(g, word_length)` int array.
        targets (np.ndarray): Shape `(t, word_length)` int array.

    Returns:
        np.ndarray: Shape `(g, t)` int32 array of pattern codes.
    """
    word_length = guesses.shape[1]
    # One (g, t) plane per letter position: short per-position loops over contiguous
    # planes beat reducing a (g, t, word_length) array over its tiny last axis.
    not_exact = [guesses[:, j, None] != targets[None, :, j] for j in range(word_length)]
    codes = np.zeros(not_exact[0].shape, dtype=np.int32)

    for pos in range(word_length):
        letter = guesses[:, pos, None]
        # Copies of this letter still unmatched in the target once exact matches are removed...
        budget = np.zeros(codes.shape, dtype=np.int8)
        for j in range(word_length):
            budget += (targets[None, :, j] == letter) & not_exact[j]
        # ...minus those already claimed by the same letter earlier in the guess: every
        # earlier non-exact occurrence was marked misplaced as long as copies remained.
        claimed = np.zeros(codes.shape, dtype=np.int8)
        for k in range(pos):
            claimed += (guesses[:, k, None] == letter) & not_exact[k]
        misplaced = not_exact[pos] & (budget > claimed)
        digit = np.where(
            not_exact[pos], np.where(misplaced, _MISPLACED_DIGIT, _MISS_DIGIT), _EXACT_DIGIT
        )
        codes = codes * _BASE + digit

    return codes


def narrow_pool(pool: "Collection[Tord]", guess: "Tord", pattern: "Tord") -> set["Tord"]:
    """Keep the candidates that would have produced `pattern` had `guess` been played against them.

    `guess` itself stays a candidate only for the all-EXACT pattern (the only
    pattern a word produces against itself).

    Args:
        pool (Collection[Tord]): Current candidates.
        guess (Tord): Guess actually played.
        pattern (Tord): Pattern it produced.

    Returns:
        set[Tord]: The candidates consistent with `pattern`.
    """
    if not pool:
        return set()

    pool_list = list(pool)
    codes = pattern_codes(encode_words([guess]), encode_words(pool_list))[0]
    return {pool_list[index] for index in np.flatnonzero(codes == pattern_code(pattern))}


def _row_entropies(codes: np.ndarray, nbr_targets: int) -> np.ndarray:
    """Shannon entropy (bits) of each row's pattern distribution.

    Codes below zero are ignored (excluded pairs) but the probabilities stay
    relative to `nbr_targets`. Each row's terms are summed smallest bucket
    first, so two guesses splitting the targets into the same bucket sizes get
    bit-identical entropies: ties stay ties.

    Args:
        codes (np.ndarray): Shape `(g, t)` pattern codes, `-1` for excluded pairs.
        nbr_targets (int): Size of the target pool the probabilities refer to.

    Returns:
        np.ndarray: Shape `(g,)` float64 entropies.
    """
    rows, cols = codes.shape
    flat = np.sort(codes, axis=1).ravel()
    starts = np.flatnonzero(np.r_[True, flat[1:] != flat[:-1]] | (np.arange(flat.size) % cols == 0))
    sizes = np.diff(np.r_[starts, flat.size])
    row_of_bucket = starts // cols
    kept = flat[starts] >= 0
    sizes, row_of_bucket = sizes[kept], row_of_bucket[kept]

    order = np.lexsort((sizes, row_of_bucket))
    probabilities = sizes[order] / nbr_targets
    return np.bincount(
        row_of_bucket[order], weights=-probabilities * np.log2(probabilities), minlength=rows
    )


def sort_by_entropy(
    words_information: "Iterable[tuple[Tord, float]]", pool: "AbstractSet[Tord]"
) -> "WordsInformation":
    """Order a ranking: entropy descending, then pool members first, then alphabetically.

    Args:
        words_information (Iterable[tuple[Tord, float]]): `(word, entropy)` pairs.
        pool (AbstractSet[Tord]): Current candidates, preferred on equal entropy
            since guessing one of them can win outright.

    Returns:
        WordsInformation: The same pairs, deterministically ordered.
    """
    return sorted(words_information, key=lambda item: (-item[1], item[0] not in pool, item[0]))


def rank_by_entropy(
    guesses: "Sequence[Tord]",
    targets: "AbstractSet[Tord]",
    *,
    include_self_match: bool = True,
    progress_callback: "Callable[[float, float], None] | None" = None,
) -> "WordsInformation":
    """Rank `guesses` by expected information gain against the `targets` pool.

    At most `RANKING_SLOTS.count` rankings run at a time; others wait.

    Args:
        guesses (Sequence[Tord]): Candidate guesses to rank.
        targets (AbstractSet[Tord]): Possible answers, equally likely.
        include_self_match (bool): Whether a guess that is also a target counts
            its own all-EXACT outcome. The exhaustive ranking saved by the
            "Build solver data" flow leaves it out (probabilities still over
            `len(targets)`), as it always has; live in-game rankings keep it.
        progress_callback (Callable[[float, float], None] | None): Forwarded
            to a `ProgressReporter` advanced after each chunk.

    Returns:
        WordsInformation: `(guess, entropy)` pairs, ordered by `sort_by_entropy`
        (empty if there is nothing to rank or no target to rank against).
    """
    if not guesses or not targets:
        return []

    with RANKING_SLOTS.semaphore:
        targets_arr = encode_words(targets)
        guesses_arr = encode_words(guesses)
        chunk = max(1, _CHUNK_PAIRS // len(targets_arr))
        entropies = np.empty(len(guesses_arr))
        reporter = ProgressReporter("Ranking words by entropy", len(guesses_arr), progress_callback)

        for start in range(0, len(guesses_arr), chunk):
            codes = pattern_codes(guesses_arr[start : start + chunk], targets_arr)
            if not include_self_match:
                codes[codes == all_exact_code(targets_arr.shape[1])] = -1
            entropies[start : start + chunk] = _row_entropies(codes, len(targets_arr))
            reporter.advance(min(start + chunk, len(guesses_arr)))

    return sort_by_entropy(zip(guesses, entropies.tolist(), strict=True), targets)
