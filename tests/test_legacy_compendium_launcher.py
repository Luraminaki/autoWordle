#!/usr/bin/env python3
"""Tests for `LangLauncher` with `use_compendium=True` (`autoWordle.legacy.compendium`)."""

# ==================================================================================================

from typing import TYPE_CHECKING

import pytest

from autoWordle.modules import computing, helpers, word_codec

if TYPE_CHECKING:
    import pathlib

# ==================================================================================================

#: Tolerance between the compendium ranking and the on-the-fly one (summation order differs).
ENTROPY_TOLERANCE = 1e-12
#: Word length of the mini list.
WORD_LENGTH = 5
#: Guesses whose narrowing is compared between both paths.
GUESSES = ("crane", "level", "ninja")


def _launchers(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> tuple[helpers.LangLauncher, helpers.LangLauncher]:
    """Build the mini list's solver data both ways, in separate directories.

    Args:
        tmp_path (pathlib.Path): Test's scratch directory.
        mini_words_file (pathlib.Path): The shared mini word list.

    Returns:
        tuple[helpers.LangLauncher, helpers.LangLauncher]: `(compendium, on_the_fly)`.
    """
    launchers = []
    for use_compendium in (True, False):
        folder = tmp_path / str(use_compendium)
        folder.mkdir()
        words_file = folder / mini_words_file.name
        _ = words_file.write_text(mini_words_file.read_text(encoding="utf-8"), encoding="utf-8")
        launchers.append(
            helpers.LangLauncher(
                words_file,
                compute_best_opening=True,
                word_length=WORD_LENGTH,
                use_compendium=use_compendium,
            )
        )
    return launchers[0], launchers[1]


def test_compendium_path_builds_the_sqlite_cache(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """`use_compendium=True` builds and keeps the SQLite compendium next to the CSV."""
    with_compendium, _ = _launchers(tmp_path, mini_words_file)
    cache_file, words_information_file = word_codec.get_data_paths(
        with_compendium.words_file, WORD_LENGTH
    )

    assert with_compendium.cache is not None
    assert cache_file.exists()
    assert words_information_file.exists()


def test_compendium_path_ranks_like_the_on_the_fly_solver(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """Both paths save the same ranking: same order, entropies equal within tolerance."""
    with_compendium, on_the_fly = _launchers(tmp_path, mini_words_file)

    assert [word for word, _ in with_compendium.words_information] == [
        word for word, _ in on_the_fly.words_information
    ]
    for (_, legacy), (_, current) in zip(
        with_compendium.words_information, on_the_fly.words_information, strict=True
    ):
        assert legacy == pytest.approx(current, abs=ENTROPY_TOLERANCE)


def test_compendium_path_narrows_like_the_on_the_fly_solver(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """Both paths narrow identically, including the all-green pattern keeping the guess."""
    with_compendium, on_the_fly = _launchers(tmp_path, mini_words_file)
    shift = on_the_fly.shift

    for guess_text in GUESSES:
        guess = tuple(ord(letter) - shift for letter in guess_text)
        for target in on_the_fly.words:
            pattern = computing.compute_pattern(guess=guess, word=target)
            expected = on_the_fly.narrow_candidates(on_the_fly.words, guess, pattern)

            assert with_compendium.narrow_candidates(on_the_fly.words, guess, pattern) == expected
            assert target in expected

        all_green = computing.compute_pattern(guess=guess, word=guess)
        assert with_compendium.narrow_candidates(on_the_fly.words, guess, all_green) == {guess}


def test_compendium_path_reopens_an_existing_cache(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """Once built, a later launcher opens the cache and loads the CSV instead of rebuilding."""
    with_compendium, _ = _launchers(tmp_path, mini_words_file)

    reopened = helpers.LangLauncher(
        with_compendium.words_file, word_length=WORD_LENGTH, use_compendium=True
    )

    assert reopened.cache is not None
    assert reopened.words_information == with_compendium.words_information
