#!/usr/bin/env python3
"""Tests for `autoWordle.modules.helpers`."""

import logging
from typing import TYPE_CHECKING

import pytest

from autoWordle.modules import computing, helpers, solver, word_codec
from tests.support import (
    ENTROPY_TOLERANCE,
    LANG,
    MINI_WORDS_FILE,
    OTHER_WORD_LENGTH,
    WORD_LENGTH,
    build_mini_launcher,
    copy_mini_list,
    decode,
    encode,
)

if TYPE_CHECKING:
    import pathlib


def test_init_lang_app_data_always_builds_default_word_length(tmp_path: "pathlib.Path") -> None:
    """A language with no ranking on disk still gets a PLAY-only launcher."""
    lang_file = tmp_path / "mini.txt"
    _ = lang_file.write_text("crane\nslate\nadieu\nhouse\nmouse\n", encoding="utf-8")

    # No exhaustive marker files at all - this must still produce a bare
    # LangLauncher for the default word length (regression test for the
    # "fresh install never builds anything" bug).
    app_sources = helpers.init_lang_app_data([lang_file], [], default_word_lengths=[WORD_LENGTH])

    assert "mini" in app_sources
    pre_computed = app_sources["mini"]["pre_computed"]
    assert "5" in pre_computed

    lang_launcher = pre_computed["5"]["lang_launcher"]
    assert isinstance(lang_launcher, helpers.LangLauncher)
    assert lang_launcher.words_information == []
    assert lang_launcher.cache is None


def test_init_lang_app_data_client_view_has_no_live_objects(tmp_path: "pathlib.Path") -> None:
    """The client view holds placeholders, not live launchers."""
    lang_file = tmp_path / "mini.txt"
    _ = lang_file.write_text("crane\nslate\nadieu\nhouse\nmouse\n", encoding="utf-8")

    app_sources = helpers.init_lang_app_data(
        [lang_file], [], default_word_lengths=[WORD_LENGTH], client=True
    )

    pre_computed = app_sources["mini"]["pre_computed"]["5"]
    assert pre_computed["lang_launcher"] == "LangLauncher"
    assert isinstance(pre_computed["path"], str)


@pytest.mark.parametrize("client", [False, True])
def test_init_lang_app_data_skips_a_default_length_the_list_has_no_word_of(
    client: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """A default length missing from a word list is skipped (and logged), not a startup crash."""
    with caplog.at_level(logging.INFO, logger=helpers.logger.name):
        app_sources = helpers.init_lang_app_data(
            [MINI_WORDS_FILE],
            [],
            default_word_lengths=[WORD_LENGTH, OTHER_WORD_LENGTH],
            client=client,
        )

    assert list(app_sources[LANG]["pre_computed"]) == ["5"]
    assert any(
        record.levelno == logging.INFO and "No word of length [6]" in record.getMessage()
        for record in caplog.records
    )


def test_init_lang_app_data_scans_each_word_list_once(
    tmp_path: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """One scan gives both the lengths offered and the default lengths to load."""
    lang_launcher = build_mini_launcher(tmp_path)
    _, marker = word_codec.get_data_paths(lang_launcher.words_file, WORD_LENGTH)
    scan = word_codec.count_words_by_length
    scanned: list[pathlib.Path] = []

    def recording_scan(path: "pathlib.Path") -> dict[int, int]:
        """Record the scanned file, then scan it.

        Args:
            path (pathlib.Path): Word list file.

        Returns:
            dict[int, int]: Its word counts by length.
        """
        scanned.append(path)
        return scan(path)

    monkeypatch.setattr(word_codec, "count_words_by_length", recording_scan)

    app_sources = helpers.init_lang_app_data(
        [lang_launcher.words_file], [marker], default_word_lengths=[WORD_LENGTH], client=True
    )

    assert app_sources[LANG]["pre_computed"]["5"]["has_exhaustive_data"] is True
    assert app_sources[LANG]["word_lengths"] == [5]
    assert scanned == [lang_launcher.words_file]


#: A word list with words of two lengths: the total must count both, the load only its length.
TWO_LENGTHS_WORDS = "crane\nslate\nadieu\nhouse\nmouse\nplanet\n"


def test_init_lang_app_data_logs_the_file_total_and_the_loaded_length(
    tmp_path: "pathlib.Path", caplog: pytest.LogCaptureFixture
) -> None:
    """Startup logs the word list's total, then how many words of which length it loaded."""
    lang_file = tmp_path / f"{LANG}.txt"
    _ = lang_file.write_text(TWO_LENGTHS_WORDS, encoding="utf-8")

    with caplog.at_level(logging.INFO, logger=helpers.logger.name):
        _ = helpers.init_lang_app_data([lang_file], [], default_word_lengths=[WORD_LENGTH])

    messages = [record.getMessage() for record in caplog.records]
    assert f"Found language <{LANG}>: 6 words in {LANG}.txt" in messages
    assert f"Loaded 5 5-letter words from {LANG}.txt" in messages
    # No `*_info.csv` marker here: the launcher says Solve and Assisted need a build.
    assert (
        f"No solver data yet for 5-letter words of {LANG}.txt: Solve and Assisted need a build"
        in messages
    )


#: The mini list's exhaustive ranking as the compendium pipeline wrote it before the on-the-fly
#: solver (first rows of `mini_5_info.csv`), with equal-entropy rows now in alphabetical order.
EXPECTED_MINI_RANKING_HEAD = [
    ("crane", 3.805831690142994),
    ("grape", 3.7058316901429937),
    ("plane", 3.6680873150348203),
    ("chair", 3.5680873150348202),
    ("slate", 3.4680873150348206),
    ("table", 3.4680873150348206),
]


def test_exhaustive_ranking_reproduces_the_compendium_values(tmp_path: "pathlib.Path") -> None:
    """The on-the-fly ranking keeps the old values and orders ties pool-first, alphabetically."""
    lang_launcher = build_mini_launcher(tmp_path)

    head = [
        (decode(word), entropy)
        for word, entropy in lang_launcher.words_information[: len(EXPECTED_MINI_RANKING_HEAD)]
    ]

    assert [word for word, _ in head] == [word for word, _ in EXPECTED_MINI_RANKING_HEAD]
    for (_, entropy), (_, expected) in zip(head, EXPECTED_MINI_RANKING_HEAD, strict=True):
        assert entropy == pytest.approx(expected, abs=ENTROPY_TOLERANCE)


def test_exhaustive_ranking_writes_csv_but_no_compendium(tmp_path: "pathlib.Path") -> None:
    """Without `use_compendium`, the build saves the ranking CSV and no SQLite file."""
    lang_launcher = build_mini_launcher(tmp_path)

    cache_file, words_information_file = word_codec.get_data_paths(
        lang_launcher.words_file, WORD_LENGTH
    )

    assert lang_launcher.cache is None
    assert words_information_file.exists()
    assert not cache_file.exists()


def test_exhaustive_ranking_reports_progress(
    tmp_path: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """The build's progress callback fires, so the precompute heartbeat stays fresh."""
    monkeypatch.setattr(solver, "PROGRESS_INTERVAL_SECONDS", 0.0)
    calls: list[tuple[float, float]] = []

    _ = helpers.LangLauncher(
        copy_mini_list(tmp_path),
        compute_best_opening=True,
        word_length=WORD_LENGTH,
        progress_callback=lambda done, eta: calls.append((done, eta)),
    )

    assert calls
    assert calls[-1][0] == 1.0


def test_narrow_candidates_matches_brute_force(tmp_path: "pathlib.Path") -> None:
    """Narrowing keeps exactly the pool words producing the same pattern."""
    lang_launcher = build_mini_launcher(tmp_path, ranked=False)
    guess = encode("crane")
    target = encode("grape")
    pattern = computing.compute_pattern(guess=guess, word=target)

    matches = lang_launcher.narrow_candidates(lang_launcher.words, guess, pattern)

    assert matches == {
        word
        for word in lang_launcher.words
        if computing.compute_pattern(guess=guess, word=word) == pattern
    }
    assert target in matches


def test_lang_launcher_refuses_a_list_without_a_word_of_the_length(
    tmp_path: "pathlib.Path",
) -> None:
    """A list holding no word of the requested length is an error, not an empty game."""
    words_file = tmp_path / "short.txt"
    _ = words_file.write_text("abc\nabcd\n", encoding="utf-8")

    with pytest.raises(ValueError, match=f"No {WORD_LENGTH}-letter word found in"):
        _ = helpers.LangLauncher(words_file, word_length=WORD_LENGTH)
