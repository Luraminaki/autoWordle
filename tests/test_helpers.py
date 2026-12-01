#!/usr/bin/env python3
"""Tests for `autoWordle.modules.helpers`."""

# ==================================================================================================

from typing import TYPE_CHECKING

import pytest

from autoWordle.modules import computing, helpers, solver, word_codec

if TYPE_CHECKING:
    import pathlib

# ==================================================================================================


def test_init_lang_app_data_always_builds_default_word_length(tmp_path: "pathlib.Path") -> None:
    """A language with no ranking on disk still gets a PLAY-only launcher."""
    lang_file = tmp_path / "mini.txt"
    _ = lang_file.write_text("crane\nslate\nadieu\nhouse\nmouse\n", encoding="utf-8")

    # No exhaustive marker files at all - this must still produce a bare
    # LangLauncher for the default word length (regression test for the
    # "fresh install never builds anything" bug).
    app_sources = helpers.init_lang_app_data([lang_file], [], default_word_lengths=[5])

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

    app_sources = helpers.init_lang_app_data([lang_file], [], default_word_lengths=[5], client=True)

    pre_computed = app_sources["mini"]["pre_computed"]["5"]
    assert pre_computed["lang_launcher"] == "LangLauncher"
    assert isinstance(pre_computed["path"], str)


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
#: Tolerance for entropies summed in a different order than the old pipeline did.
ENTROPY_TOLERANCE = 1e-12


def _copy_mini(tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path") -> "pathlib.Path":
    """Copy the mini word list into `tmp_path`, so its sidecar files land there.

    Args:
        tmp_path (pathlib.Path): Test's scratch directory.
        mini_words_file (pathlib.Path): The shared mini word list.

    Returns:
        pathlib.Path: The copy.
    """
    words_file = tmp_path / mini_words_file.name
    _ = words_file.write_text(mini_words_file.read_text(encoding="utf-8"), encoding="utf-8")
    return words_file


def _decode(word: computing.Tord, shift: int) -> str:
    """Turn a shifted-ordinal word back into text.

    Args:
        word (computing.Tord): Encoded word.
        shift (int): The launcher's letter offset.

    Returns:
        str: The word.
    """
    return "".join(chr(letter + shift) for letter in word)


def test_exhaustive_ranking_reproduces_the_compendium_values(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """The on-the-fly ranking keeps the old values and orders ties pool-first, alphabetically."""
    lang_launcher = helpers.LangLauncher(
        _copy_mini(tmp_path, mini_words_file), compute_best_opening=True, word_length=5
    )

    head = [
        (_decode(word, lang_launcher.shift), entropy)
        for word, entropy in lang_launcher.words_information[: len(EXPECTED_MINI_RANKING_HEAD)]
    ]

    assert [word for word, _ in head] == [word for word, _ in EXPECTED_MINI_RANKING_HEAD]
    for (_, entropy), (_, expected) in zip(head, EXPECTED_MINI_RANKING_HEAD, strict=True):
        assert entropy == pytest.approx(expected, abs=ENTROPY_TOLERANCE)


def test_exhaustive_ranking_writes_csv_but_no_compendium(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """Without `use_compendium`, the build saves the ranking CSV and no SQLite file."""
    words_file = _copy_mini(tmp_path, mini_words_file)
    cache_file, words_information_file = word_codec.get_data_paths(words_file, 5)

    lang_launcher = helpers.LangLauncher(words_file, compute_best_opening=True, word_length=5)

    assert lang_launcher.cache is None
    assert words_information_file.exists()
    assert not cache_file.exists()


def test_exhaustive_ranking_reports_progress(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """The build's progress callback fires, so the precompute heartbeat stays fresh."""
    monkeypatch.setattr(solver, "PROGRESS_INTERVAL_SECONDS", 0.0)
    calls: list[tuple[float, float]] = []

    _ = helpers.LangLauncher(
        _copy_mini(tmp_path, mini_words_file),
        compute_best_opening=True,
        word_length=5,
        progress_callback=lambda done, eta: calls.append((done, eta)),
    )

    assert calls
    assert calls[-1][0] == 1.0


def test_narrow_candidates_matches_brute_force(
    tmp_path: "pathlib.Path", mini_words_file: "pathlib.Path"
) -> None:
    """Narrowing keeps exactly the pool words producing the same pattern."""
    lang_launcher = helpers.LangLauncher(_copy_mini(tmp_path, mini_words_file), word_length=5)
    shift = lang_launcher.shift
    guess = tuple(ord(c) - shift for c in "crane")
    target = tuple(ord(c) - shift for c in "grape")
    pattern = computing.compute_pattern(guess=guess, word=target)

    matches = lang_launcher.narrow_candidates(lang_launcher.words, guess, pattern)

    assert matches == {
        word
        for word in lang_launcher.words
        if computing.compute_pattern(guess=guess, word=word) == pattern
    }
    assert target in matches
