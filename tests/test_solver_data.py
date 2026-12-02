#!/usr/bin/env python3
"""Regression tests for solver data on disk: paths, atomic writes, discovery, builds, caches."""

from typing import TYPE_CHECKING

import pytest

from autoWordle.app import models
from autoWordle.legacy import compendium
from autoWordle.modules import computing, helpers, statics, word_codec
from tests.support import (
    GUESS,
    LANG,
    MAX_TRIES,
    PATTERN_UNITS,
    WORD_LENGTH,
    build_mini_launcher,
    copy_mini_list,
    encode,
)

if TYPE_CHECKING:
    import pathlib


#: A ranking already on disk, which a failed rewrite must not destroy.
OLD_CSV = b"crane,3.5\r\n"
#: A "word" whose letter code is beyond Unicode: writing it fails after the rows before it.
UNWRITABLE_WORD = (0x110000,)
#: Bytes of a cache file left behind by a build that crashed before writing a valid database.
LEFTOVER_CACHE = b"not a sqlite database"
#: ASSISTED sessions sharing one launcher.
SESSION_COUNT = 2
#: See `GUESS`.
ANSWER = "table"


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
    ranking = [(encode("slate"), 3.0), (UNWRITABLE_WORD, 1.0)]

    with pytest.raises(ValueError, match="chr"):
        word_codec.save_words_information(path, ranking, word_codec.LETTER_SHIFT)

    assert path.read_bytes() == OLD_CSV


def test_ranking_write_replaces_the_file_in_one_step(tmp_path: "pathlib.Path") -> None:
    """After a successful write only the final CSV exists, holding the new ranking."""
    path = tmp_path / "wordle_5_info.csv"
    _ = path.write_bytes(OLD_CSV)
    ranking = [(encode("slate"), 3.0)]

    word_codec.save_words_information(path, ranking, word_codec.LETTER_SHIFT)

    assert word_codec.load_words_information(path, word_codec.LETTER_SHIFT) == ranking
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


def test_compendium_build_replaces_a_leftover_partial_cache(tmp_path: "pathlib.Path") -> None:
    """A build starts from scratch even if a crashed build left its file behind."""
    words_file = copy_mini_list(tmp_path)
    cache_file, _ = word_codec.get_data_paths(words_file, WORD_LENGTH)
    _ = cache_file.write_bytes(LEFTOVER_CACHE)
    lang_launcher = helpers.LangLauncher(words_file, word_length=WORD_LENGTH)

    cache, _ = compendium.build_cache(cache_file, lang_launcher.words)

    pattern = computing.compute_pattern(encode(GUESS), encode(ANSWER))
    targets = cache.get_words_for_guess(
        word_codec.tord_to_int(pattern, PATTERN_UNITS), word_codec.tord_to_int(encode(GUESS))
    )
    assert targets == [word_codec.tord_to_int(encode(ANSWER))]
    cache.close()


def test_a_fast_build_still_reports_its_completion(tmp_path: "pathlib.Path") -> None:
    """Each phase's end reaches the callback, the job heartbeat, however fast the phase."""
    calls: list[tuple[float, float]] = []

    _ = helpers.LangLauncher(
        copy_mini_list(tmp_path),
        compute_best_opening=True,
        word_length=WORD_LENGTH,
        progress_callback=lambda done, eta: calls.append((done, eta)),
    )

    assert [done for done, _ in calls] == [1.0]


def test_initial_hints_are_computed_once_per_launcher(
    tmp_path: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every ASSISTED session of a language shares one computation of its opening hints."""
    lang_launcher = build_mini_launcher(tmp_path)
    sessions = [
        models.create_game_session(
            LANG, WORD_LENGTH, lang_launcher, statics.GameMode.GAME_MODE_ASSISTED, MAX_TRIES
        )
        for _ in range(SESSION_COUNT)
    ]
    computed: list[int] = []
    original = computing.gather_pool_letters

    def counting(pool: computing.WordsInformation) -> tuple[set[int], dict[int, int]]:
        """Count the calls, then gather the letters as usual.

        Args:
            pool (computing.WordsInformation): The ranked pool.

        Returns:
            tuple[set[int], dict[int, int]]: What `gather_pool_letters` returns.
        """
        computed.append(len(pool))
        return original(pool)

    monkeypatch.setattr(computing, "gather_pool_letters", counting)

    first, second = (models.get_initial_hints(session) for session in sessions)

    assert first is not None
    assert first == second
    assert len(computed) == 1
