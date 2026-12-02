#!/usr/bin/env python3
"""Tests for `LangLauncher` with `use_compendium=True` (`autoWordle.legacy.compendium`)."""

import sqlite3
from typing import TYPE_CHECKING

import pytest

from autoWordle.modules import computing, helpers, word_codec
from tests.support import ENTROPY_TOLERANCE, WORD_LENGTH, copy_mini_list, encode

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator


#: Guesses whose narrowing is compared between both paths.
GUESSES = ("crane", "level", "ninja")


@pytest.fixture(name="launchers")
def launchers_fixture(
    tmp_path: "pathlib.Path",
) -> "Iterator[tuple[helpers.LangLauncher, helpers.LangLauncher]]":
    """Build the mini list's solver data both ways, in separate directories.

    Args:
        tmp_path (pathlib.Path): Test's scratch directory.

    Yields:
        tuple[helpers.LangLauncher, helpers.LangLauncher]: `(compendium, on_the_fly)`,
        closed after the test.
    """
    with_compendium, on_the_fly = (
        helpers.LangLauncher(
            copy_mini_list(tmp_path / str(use_compendium)),
            compute_best_opening=True,
            word_length=WORD_LENGTH,
            use_compendium=use_compendium,
        )
        for use_compendium in (True, False)
    )
    yield with_compendium, on_the_fly
    with_compendium.close()
    on_the_fly.close()


def test_compendium_path_builds_the_sqlite_cache(
    launchers: tuple[helpers.LangLauncher, helpers.LangLauncher],
) -> None:
    """`use_compendium=True` builds and keeps the SQLite compendium next to the CSV."""
    with_compendium, _ = launchers
    cache_file, words_information_file = word_codec.get_data_paths(
        with_compendium.words_file, WORD_LENGTH
    )

    assert with_compendium.cache is not None
    assert cache_file.exists()
    assert words_information_file.exists()


def test_compendium_path_ranks_like_the_on_the_fly_solver(
    launchers: tuple[helpers.LangLauncher, helpers.LangLauncher],
) -> None:
    """Both paths save the same ranking: same order, entropies equal within tolerance."""
    with_compendium, on_the_fly = launchers

    assert [word for word, _ in with_compendium.words_information] == [
        word for word, _ in on_the_fly.words_information
    ]
    for (_, legacy), (_, current) in zip(
        with_compendium.words_information, on_the_fly.words_information, strict=True
    ):
        assert legacy == pytest.approx(current, abs=ENTROPY_TOLERANCE)


def test_compendium_path_narrows_like_the_on_the_fly_solver(
    launchers: tuple[helpers.LangLauncher, helpers.LangLauncher],
) -> None:
    """Both paths narrow identically, including the all-green pattern keeping the guess."""
    with_compendium, on_the_fly = launchers

    for guess_text in GUESSES:
        guess = encode(guess_text)
        for target in on_the_fly.words:
            pattern = computing.compute_pattern(guess=guess, word=target)
            expected = on_the_fly.narrow_candidates(on_the_fly.words, guess, pattern)

            assert with_compendium.narrow_candidates(on_the_fly.words, guess, pattern) == expected
            assert target in expected

        all_green = computing.compute_pattern(guess=guess, word=guess)
        assert with_compendium.narrow_candidates(on_the_fly.words, guess, all_green) == {guess}


def test_compendium_path_reopens_an_existing_cache(
    launchers: tuple[helpers.LangLauncher, helpers.LangLauncher],
) -> None:
    """Once built, a later launcher opens the cache and loads the CSV instead of rebuilding."""
    with_compendium, _ = launchers

    reopened = helpers.LangLauncher(
        with_compendium.words_file, word_length=WORD_LENGTH, use_compendium=True
    )

    reopened_cache = reopened.cache
    reopened.close()

    assert reopened_cache is not None
    assert reopened.words_information == with_compendium.words_information


def test_close_closes_the_compendium_once(
    launchers: tuple[helpers.LangLauncher, helpers.LangLauncher],
) -> None:
    """`close` closes the compendium's connection and can be called again."""
    with_compendium, _ = launchers
    cache = with_compendium.cache
    assert cache is not None

    with_compendium.close()
    with_compendium.close()

    assert with_compendium.cache is None
    with pytest.raises(sqlite3.ProgrammingError):
        _ = cache.db.execute("SELECT 1")
