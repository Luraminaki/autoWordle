#!/usr/bin/env python3
"""Per-language orchestration: `LangLauncher` and multi-language app-source wiring.

Low-level word-list loading, int-packing codec, and CSV sidecar I/O live in
the companion `word_codec` module instead.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import functools
import logging
import pathlib
import time
from typing import TYPE_CHECKING, override

from autoWordle.legacy import compendium
from autoWordle.modules import solver, word_codec

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from autoWordle.legacy import compendium_cache
    from autoWordle.modules import computing

logger = logging.getLogger(__name__)


class LangLauncher:
    """Loads a language's word list and (optionally) its precomputed solver data."""

    def __init__(
        self,
        words_path: str | pathlib.Path,
        compute_best_opening: bool = False,
        word_length: int = 5,
        *,
        progress_callback: "Callable[[float, float], None] | None" = None,
        use_compendium: bool = False,
    ) -> None:
        """Load the word list and, if requested/available, the exhaustive entropy ranking.

        Args:
            words_path (str | pathlib.Path): Path to a newline-delimited word list file.
            compute_best_opening (bool): Whether to compute (and persist) the
                exhaustive entropy ranking if it isn't already on disk.
            word_length (int): Word length to filter the list to.
            progress_callback (Callable[[float, float], None] | None): If given and a build
                actually runs, called with `(fraction_done, eta_seconds)` periodically.
            use_compendium (bool): Back the solver with a precomputed SQLite
                pattern compendium (`autoWordle.legacy`) instead of computing
                patterns on the fly.

        Raises:
            ValueError: If no word matches `word_length` in `words_path`.
        """
        tic = time.perf_counter()

        self.word_length: int = word_length
        self.use_compendium: bool = use_compendium
        self.shift: int = word_codec.LETTER_SHIFT

        logger.info("Acquiring file %s...", words_path)
        self.words_file: pathlib.Path = (
            pathlib.Path(words_path).expanduser() if isinstance(words_path, str) else words_path
        )

        logger.info("Building word list...")
        self.words: set[computing.Tord] = word_codec.get_words_list(
            self.words_file, self.word_length, self.shift
        )
        if not self.words:
            raise ValueError(f"No {self.word_length}-letter word found in {self.words_file}")
        logger.info(
            "Loaded %d %d-letter words from %s", len(self.words), word_length, self.words_file.name
        )

        self.cache: compendium_cache.CacheDB | None = None
        self.words_information: computing.WordsInformation = self.compute_words_information(
            compute_best_opening, progress_callback
        )

        logger.info(
            "Language launcher for %s initialised in %s second(s)",
            self.words_file.name,
            round(time.perf_counter() - tic, 2),
        )

    @functools.cached_property
    def sorted_words(self) -> "list[computing.Tord]":
        """Every word in alphabetical order: the fixed guess order of whole-list rankings.

        Returns:
            list[computing.Tord]: `words`, sorted (computed once, on first use).
        """
        return sorted(self.words)

    @override
    def __str__(self) -> str:
        """Name the instance by its class: a client-safe placeholder for the live object.

        Returns:
            str: The class name.
        """
        return self.__class__.__name__

    def close(self) -> None:
        """Close the pattern compendium's connection, if `use_compendium` opened one.

        The launcher keeps working afterwards, narrowing on the fly. Safe to call twice.
        """
        if self.cache is None:
            return
        self.cache.close()
        self.cache = None

    def narrow_candidates(
        self, pool: set["computing.Tord"], guess: "computing.Tord", pattern: "computing.Tord"
    ) -> set["computing.Tord"]:
        """Keep the words of `pool` that would have produced `pattern` against `guess`.

        Args:
            pool (set[computing.Tord]): Current candidates.
            guess (computing.Tord): Guess actually played.
            pattern (computing.Tord): Resulting pattern for `guess`.

        Returns:
            set[computing.Tord]: Remaining candidates. `guess` is one of them
            only for the all-EXACT pattern (if it was in `pool`).
        """
        if self.cache is None:
            return solver.narrow_pool(pool, guess, pattern)

        matches = compendium.matching_words(self.cache, guess, pattern)
        # The compendium leaves out every word's pattern against itself, so the
        # all-EXACT pattern (the answer was found) must add the guess back.
        if solver.pattern_code(pattern) == solver.all_exact_code(len(guess)):
            matches.add(guess)
        return pool & matches

    def compute_words_information(
        self,
        compute_best_opening: bool,
        progress_callback: "Callable[[float, float], None] | None" = None,
    ) -> "computing.WordsInformation":
        """Load or compute this language's exhaustive entropy ranking.

        With `use_compendium`, also opens (building it if needed) the pattern
        compendium; without it, no compendium file is ever created.

        Args:
            compute_best_opening (bool): Whether to compute (and persist) the
                ranking if it isn't already on disk.
            progress_callback (Callable[[float, float], None] | None): Forwarded to whichever
                computation actually runs.

        Returns:
            computing.WordsInformation: Words ranked by `solver.sort_by_entropy`
            (empty if no ranking exists on disk and `compute_best_opening` is unset).
        """
        cache_file, words_information_file = word_codec.get_data_paths(
            self.words_file, self.word_length
        )

        if words_information_file.exists():
            logger.info(
                "Loading solver data for %d-letter words of %s",
                self.word_length,
                self.words_file.name,
            )
            words_information = solver.sort_by_entropy(
                word_codec.load_words_information(words_information_file, self.shift), self.words
            )
            if self.use_compendium:
                self.cache = compendium.open_cache(cache_file, self.words, progress_callback)
            return words_information

        if not compute_best_opening:
            logger.info(
                "No solver data yet for %d-letter words of %s: Solve and Assisted need a build",
                self.word_length,
                self.words_file.name,
            )
            return []

        logger.info("Computing and saving exhaustive information for best opening...")
        words_information = self._rank_all_words(cache_file, progress_callback)
        word_codec.save_words_information(words_information_file, words_information, self.shift)
        return words_information

    def _rank_all_words(
        self,
        cache_file: pathlib.Path,
        progress_callback: "Callable[[float, float], None] | None",
    ) -> "computing.WordsInformation":
        """Rank every word against the whole list, each word's match with itself left out.

        Args:
            cache_file (pathlib.Path): Where the compendium path builds its cache.
            progress_callback (Callable[[float, float], None] | None): Progress reporting hook.

        Returns:
            computing.WordsInformation: Words ranked by `solver.sort_by_entropy`.
        """
        if not self.use_compendium:
            return solver.rank_by_entropy(
                self.sorted_words,
                self.words,
                include_self_match=False,
                progress_callback=progress_callback,
            )

        self.cache, ranking = compendium.build_and_rank(cache_file, self.words, progress_callback)
        return solver.sort_by_entropy(ranking, self.words)


def _discovered_lengths(lang: str, exhaustive_files: list[pathlib.Path]) -> set[int]:
    """Word lengths that have a completed ranking (`<lang>_<length>_info.csv`) for `lang`.

    The stem is split from the right, so a language whose own name holds an
    underscore (`en_gb`) parses, and compared whole, so `en` doesn't claim
    `ten_6_info.csv`.

    Args:
        lang (str): Language stem (the word list's file stem).
        exhaustive_files (list[pathlib.Path]): `*_info.csv` markers found in the data folder.

    Returns:
        set[int]: The word lengths precomputed for `lang`.
    """
    lengths: set[int] = set()
    for exhaustive_file in exhaustive_files:
        file_lang, _, length = exhaustive_file.stem.removesuffix("_info").rpartition("_")
        if file_lang == lang and length.isdecimal():
            lengths.add(int(length))
    return lengths


def _lengths_to_load(
    lang_file: pathlib.Path,
    discovered_lengths: set[int],
    default_word_lengths: "Iterable[int]",
    word_lengths: set[int],
) -> set[int]:
    """Word lengths to load for a language: its discovered ones, plus the defaults it has words of.

    `default_word_lengths` applies to every word list, but lists differ
    (`wordle.txt` only has 5-letter words): a default length the list has no
    word of is skipped for that language instead of stopping startup. Logged
    at INFO, not WARNING: with lists of different lengths it is the expected
    outcome on every boot, not something to fix.

    Args:
        lang_file (pathlib.Path): The language's word list.
        discovered_lengths (set[int]): Lengths with a ranking on disk (see `_discovered_lengths`).
        default_word_lengths (Iterable[int]): Lengths every language should be loaded for.
        word_lengths (set[int]): Lengths the list has at least one word of.

    Returns:
        set[int]: The lengths to build a `LangLauncher` for.
    """
    missing = set(default_word_lengths) - discovered_lengths
    if not missing:
        return discovered_lengths

    absent = missing - word_lengths
    if absent:
        logger.info(
            "No word of length %s in %s: not offered for <%s>",
            sorted(absent),
            lang_file.name,
            lang_file.stem,
        )
    return discovered_lengths | (missing - absent)


def init_lang_app_data(
    lang_files: list[pathlib.Path],
    exhaustive_files: list[pathlib.Path],
    default_word_lengths: list[int] | tuple[int, ...] = (5,),
    client: bool = False,
    use_compendium: bool = False,
) -> dict[str, dict]:
    """Build the raw (pre-Pydantic) app source mapping for every language found.

    Every language gets a `LangLauncher` for each of `default_word_lengths`
    its word list has words of (see `_lengths_to_load`), in addition to any
    length discovered via an existing `*_info.csv` marker.
    Without this, a fresh install with no precomputed sidecars yet would never
    build a `LangLauncher` for any language/length at all - not even for
    `GAME_MODE_PLAY`, which needs nothing but the plain word list - since the
    only other source of word lengths to build is markers *produced by*
    already having built one.

    Never eagerly computes exhaustive data here - `LangLauncher` only *loads*
    already-precomputed data for a length with a discovered marker (cheap),
    and does nothing for a `default_word_lengths` entry with no marker yet
    (also cheap, `GAME_MODE_PLAY`-only). Actually building fresh exhaustive
    data is always a deliberate, explicit act (`POST /precompute`, the "Build
    solver data" button, or the CLI command in INSTALL.md) - never triggered
    just by finding a language at startup, which would otherwise silently
    make *every* language eagerly precompute on first boot - seconds per
    language with the on-the-fly solver, but minutes and up to gigabytes of
    disk per language with `use_compendium`.

    Args:
        lang_files (list[pathlib.Path]): Plain word list files (one language each).
        exhaustive_files (list[pathlib.Path]): `*_info.csv` markers of completed
            exhaustive precomputation.
        default_word_lengths (list[int] | tuple[int, ...]): Word lengths to build a
            `LangLauncher` for, in every language that has words of that length.
        client (bool): When `True`, produce a JSON-serializable view (no live
            `LangLauncher` instances) suitable for `schemas.LangSource.model_validate`.
        use_compendium (bool): Forwarded to every `LangLauncher` built.

    Returns:
        dict[str, dict]: `{lang_stem: {"path", "word_lengths", "pre_computed": {word_length:
        {...}}}}`, `word_lengths` listing every length the word list has words of.
    """
    app_sources: dict[str, dict] = {}

    for lang_file in lang_files:
        discovered_lengths = _discovered_lengths(lang_file.stem, exhaustive_files)
        # One scan of the list (about 15 ms for the 90k-word fr.txt): the setup screen
        # offers every length it has words of, even those not loaded yet.
        word_counts = word_codec.count_words_by_length(lang_file)
        word_lengths = set(word_counts)
        logger.info(
            "Found language <%s>: %d words in %s",
            lang_file.stem,
            sum(word_counts.values()),
            lang_file.name,
        )
        lengths = _lengths_to_load(
            lang_file, discovered_lengths, default_word_lengths, word_lengths
        )
        app_sources[lang_file.stem] = {
            "path": lang_file if not client else lang_file.name,
            "word_lengths": sorted(word_lengths),
            "pre_computed": {},
        }

        for word_length in lengths:
            pre_computed = {
                "path": lang_file if not client else lang_file.name,
                "length": word_length,
                # `str(LangLauncher)` (the class, not an instance) never actually
                # invokes `LangLauncher.__str__` - it gives "<class '...'>". Use
                # `__name__` directly for the intended plain "LangLauncher" placeholder.
                "lang_launcher": LangLauncher(
                    lang_file, word_length=word_length, use_compendium=use_compendium
                )
                if not client
                else LangLauncher.__name__,
                # Whether this length has a real `*_info.csv` marker on disk, as
                # opposed to a bare `default_word_lengths` entry with only a plain
                # word list (PLAY-mode only) - the only signal a client can use to
                # know SOLVE/ASSISTED are actually available without attempting
                # (and having rejected) a session creation first.
                "has_exhaustive_data": word_length in discovered_lengths,
            }
            app_sources[lang_file.stem]["pre_computed"][str(word_length)] = pre_computed

    return app_sources
