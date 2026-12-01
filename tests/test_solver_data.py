#!/usr/bin/env python3
"""Regression tests for solver data on disk: paths, atomic writes, discovery, builds, caches."""

# ==================================================================================================
from typing import TYPE_CHECKING

import pytest

from autoWordle.app import models
from autoWordle.legacy import compendium
from autoWordle.modules import computing, helpers, statics, word_codec

if TYPE_CHECKING:
    import pathlib

# ==================================================================================================

#: Word length of every mini word.
WORD_LENGTH = 5
#: Letter offset used by `LangLauncher` (`ord("a") - 10`).
SHIFT = 87
#: A ranking already on disk, which a failed rewrite must not destroy.
OLD_CSV = b"crane,3.5\r\n"
#: A "word" whose letter code is beyond Unicode: writing it fails after the rows before it.
UNWRITABLE_WORD = (0x110000,)
#: Bytes of a cache file left behind by a build that crashed before writing a valid database.
LEFTOVER_CACHE = b"not a sqlite database"
#: Guesses allowed per session.
MAX_TRIES = 6


def _copy_mini(directory: "pathlib.Path", mini_words_file: "pathlib.Path") -> "pathlib.Path":
    """Copy the mini word list into `directory`, so its sidecar files land there.

    Args:
        directory (pathlib.Path): Destination directory (created if missing).
        mini_words_file (pathlib.Path): The shared mini word list.

    Returns:
        pathlib.Path: The copy.
    """
    directory.mkdir(parents=True, exist_ok=True)
    words_file = directory / mini_words_file.name
    _ = words_file.write_text(mini_words_file.read_text(encoding="utf-8"), encoding="utf-8")
    return words_file


def test_data_paths_only_rename_the_file_itself(tmp_path: "pathlib.Path") -> None:
    """A directory whose name contains the word list's name is left alone."""
    words_file = tmp_path / "old_wordle.txt" / "wordle.txt"

    cache_file, words_information_file = word_codec.get_data_paths(words_file, WORD_LENGTH)

    assert cache_file == tmp_path / "old_wordle.txt" / "wordle_5_compendium.sqlite"
    assert words_information_file == tmp_path / "old_wordle.txt" / "wordle_5_info.csv"


def test_failed_ranking_rewrite_keeps_the_previous_file(tmp_path: "pathlib.Path") -> None:
    """A write failing midway neither truncates nor half-writes the published CSV."""
    path = tmp_path / "wordle_5_info.csv"
    _ = path.write_bytes(OLD_CSV)
    ranking = [(tuple(ord(letter) - SHIFT for letter in "slate"), 3.0), (UNWRITABLE_WORD, 1.0)]

    with pytest.raises(ValueError, match="chr"):
        word_codec.save_words_information(path, ranking, SHIFT)

    assert path.read_bytes() == OLD_CSV


def test_ranking_write_replaces_the_file_in_one_step(tmp_path: "pathlib.Path") -> None:
    """After a successful write only the final CSV exists, holding the new ranking."""
    path = tmp_path / "wordle_5_info.csv"
    _ = path.write_bytes(OLD_CSV)
    ranking = [(tuple(ord(letter) - SHIFT for letter in "slate"), 3.0)]

    word_codec.save_words_information(path, ranking, SHIFT)

    assert word_codec.load_words_information(path, SHIFT) == ranking
    assert [file.name for file in tmp_path.iterdir()] == ["wordle_5_info.csv"]


def test_discovery_matches_the_whole_language_stem(tmp_path: "pathlib.Path") -> None:
    """`en` doesn't claim `ten`'s ranking, and an underscored language parses."""
    en_file = tmp_path / "en.txt"
    en_gb_file = tmp_path / "en_gb.txt"
    for lang_file in (en_file, en_gb_file):
        _ = lang_file.write_text("crane\nslate\n", encoding="utf-8")
    markers = [tmp_path / "ten_6_info.csv", tmp_path / "en_gb_5_info.csv"]

    langs = helpers.init_lang_app_data(
        [en_file, en_gb_file], markers, default_word_lengths=[WORD_LENGTH], client=True
    )

    assert sorted(langs["en"]["pre_computed"]) == ["5"]
    assert langs["en_gb"]["pre_computed"]["5"]["has_exhaustive_data"] is True


def test_compendium_build_replaces_a_leftover_partial_cache(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """A build starts from scratch even if a crashed build left its file behind."""
    words_file = _copy_mini(tmp_path, mini_words_file)
    cache_file, _ = word_codec.get_data_paths(words_file, WORD_LENGTH)
    _ = cache_file.write_bytes(LEFTOVER_CACHE)
    lang_launcher = helpers.LangLauncher(words_file, word_length=WORD_LENGTH)

    cache, _ = compendium.build_cache(cache_file, lang_launcher.words)

    assert cache.get_entries(0) == []
    cache.close()


def test_a_fast_build_still_reports_its_completion(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """Each phase's end reaches the callback, the job heartbeat, however fast the phase."""
    calls: list[tuple[float, float]] = []

    _ = helpers.LangLauncher(
        _copy_mini(tmp_path, mini_words_file),
        compute_best_opening=True,
        word_length=WORD_LENGTH,
        progress_callback=lambda done, eta: calls.append((done, eta)),
    )

    assert [done for done, _ in calls] == [1.0]


def test_initial_hints_are_computed_once_per_launcher(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every ASSISTED session of a language shares one computation of its opening hints."""
    lang_launcher = helpers.LangLauncher(
        _copy_mini(tmp_path, mini_words_file), compute_best_opening=True, word_length=WORD_LENGTH
    )
    sessions = [
        models.create_game_session(
            "mini", WORD_LENGTH, lang_launcher, statics.GameMode.GAME_MODE_ASSISTED, MAX_TRIES
        )
        for _ in range(2)
    ]
    computed: list[int] = []
    original = computing.gather_pool_letters

    def counting(pool: computing.WordsInformation) -> tuple[set[int], dict[int, int]]:
        computed.append(len(pool))
        return original(pool)

    monkeypatch.setattr(computing, "gather_pool_letters", counting)

    first, second = (models.get_initial_hints(session) for session in sessions)

    assert first is not None
    assert first == second
    assert len(computed) == 1
