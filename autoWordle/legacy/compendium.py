#!/usr/bin/env python3
"""`LangLauncher`'s compendium-backed operations, used only when `use_compendium` is enabled.

Builds (or reopens) a language's SQLite pattern compendium, ranks its words
from the counts gathered during the build, and looks candidates up in it.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import logging
import time
from typing import TYPE_CHECKING

from autoWordle.legacy import compendium_cache, entropy, vectorized_compendium
from autoWordle.modules import statics, word_codec

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from autoWordle.modules.computing import Tord, WordCounterByPattern, WordsInformation

logger = logging.getLogger(__name__)


def build_cache(
    path: "pathlib.Path",
    words: "set[Tord]",
    progress_callback: "Callable[[float, float], None] | None" = None,
) -> "tuple[compendium_cache.CacheDB, WordCounterByPattern]":
    """Build a fresh pattern cache for `words`, streaming pairs in as they're computed.

    Pre-creates a table for every one of the `3 ** word_length` possible
    patterns upfront (see `statics.pattern_permutations`), so no discovery
    pass over the word pool is needed first to know which tables to create.

    Args:
        path (pathlib.Path): SQLite cache file path, replaced if it exists.
        words (set[Tord]): The language's words.
        progress_callback (Callable[[float, float], None] | None): Forwarded to
            `vectorized_compendium.stream_pattern_compendium_to_cache`.

    Returns:
        tuple[compendium_cache.CacheDB, WordCounterByPattern]: The newly built
        cache, and the pattern -> {guess: count} tally accumulated along the
        way (the input of the entropy ranking).
    """
    logger.info("Building cache compendium...")
    # A build that died midway leaves a partial cache behind: start from
    # scratch, or its rows would be duplicated and `open_cache` would trust it.
    path.unlink(missing_ok=True)
    word_length = len(next(iter(words)))
    patterns = [
        word_codec.tord_to_int(pattern, 10) for pattern in statics.pattern_permutations(word_length)
    ]
    cache = compendium_cache.CacheDB(path, patterns, build_mode=True)

    tic = time.perf_counter()
    word_counter_by_pattern = vectorized_compendium.stream_pattern_compendium_to_cache(
        words, cache, progress_callback=progress_callback
    )
    logger.info("Built cache compendium in %s second(s)...", round(time.perf_counter() - tic, 2))

    # The build_mode=True connection is kept for gameplay reads - without
    # downgrading its exclusive lock now, no other connection to this file
    # (another worker process, or this process reopening it) could open it.
    cache.finish_build()

    return cache, word_counter_by_pattern


def open_cache(
    path: "pathlib.Path",
    words: "set[Tord]",
    progress_callback: "Callable[[float, float], None] | None" = None,
) -> compendium_cache.CacheDB:
    """Open the pattern cache at `path`, building it first if it doesn't exist yet.

    Args:
        path (pathlib.Path): SQLite cache file path.
        words (set[Tord]): The language's words, in case a build is needed.
        progress_callback (Callable[[float, float], None] | None): Forwarded to `build_cache`.

    Returns:
        compendium_cache.CacheDB: The opened cache.
    """
    if path.exists():
        return compendium_cache.CacheDB(path)

    cache, _ = build_cache(path, words, progress_callback)
    return cache


def build_and_rank(
    path: "pathlib.Path",
    words: "set[Tord]",
    progress_callback: "Callable[[float, float], None] | None" = None,
) -> "tuple[compendium_cache.CacheDB, WordsInformation]":
    """Build the pattern cache for `words` and rank them by entropy from its counts.

    Args:
        path (pathlib.Path): SQLite cache file path, replaced if it exists.
        words (set[Tord]): The language's words.
        progress_callback (Callable[[float, float], None] | None): Forwarded to
            `build_cache` and to the entropy ranking that follows it.

    Returns:
        tuple[compendium_cache.CacheDB, WordsInformation]: The cache, and the
        words ranked by entropy (self-pairs excluded, as the cache stores them).
    """
    cache, word_counter_by_pattern = build_cache(path, words, progress_callback)
    return cache, entropy.rank_words_by_entropy(
        words, word_counter_by_pattern, progress_callback=progress_callback
    )


def matching_words(cache: compendium_cache.CacheDB, guess: "Tord", pattern: "Tord") -> "set[Tord]":
    """Look up every word that would produce `pattern` if `guess` were played against it.

    Filters by `guess` inside the SQLite query rather than fetching every pair
    recorded for `pattern` and filtering in Python. The cache never stores a
    word's pattern against itself, so `guess` is never part of the result.

    Args:
        cache (compendium_cache.CacheDB): The language's pattern cache.
        guess (Tord): Guess actually played.
        pattern (Tord): Resulting pattern for `guess`.

    Returns:
        set[Tord]: Matching target words (empty if none match).
    """
    guess_int = word_codec.tord_to_int(guess)
    pattern_int = word_codec.tord_to_int(pattern, 10)

    return {
        word_codec.tord_from_int(word, len(guess))
        for word in cache.get_words_for_guess(pattern_int, guess_int)
    }
