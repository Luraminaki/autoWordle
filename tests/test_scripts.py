#!/usr/bin/env python3
"""Tests for the dev scripts: the self-play summary and the profile reader."""

import cProfile
import logging
from typing import TYPE_CHECKING

from scripts.benchmarks import testouille_wordle
from scripts.profiling import read_profile

if TYPE_CHECKING:
    import pathlib

    import pytest

#: Guesses a self-play game allows.
MAX_TRIES = testouille_wordle.MAX_TRIES
#: Statement profiled to get a real cProfile file.
PROFILED_STATEMENT = "sum(range(10))"


def test_summary_median_of_an_even_count_averages_the_middle_pair() -> None:
    """Four games: the median is between the 2nd and 3rd (it used to pick the 3rd)."""
    assert testouille_wordle.summarize([4, 1, 3, 2], MAX_TRIES).median_tries == 2.5


def test_summary_median_of_an_odd_count_is_the_middle_game() -> None:
    """Three games: the median is the 2nd (it used to average the 2nd and 3rd)."""
    assert testouille_wordle.summarize([5, 1, 3], MAX_TRIES).median_tries == 3


def test_summary_counts_every_game_over_the_limit_as_failed() -> None:
    """A game over the limit is lost, even one cut at the cap (13 tries).

    The old count looked for the first game at exactly 7 to 12 tries: with none
    there, a capped game counted as won.
    """
    stats = testouille_wordle.summarize([1, MAX_TRIES, 2 * MAX_TRIES + 1], MAX_TRIES)

    assert (stats.failed_games, stats.lucky_guesses, stats.min_tries, stats.max_tries) == (
        1,
        1,
        1,
        13,
    )


def test_read_profile_reports_a_missing_file_as_a_failure(
    tmp_path: "pathlib.Path", caplog: "pytest.LogCaptureFixture"
) -> None:
    """A missing profile is an error with a non-zero exit status (it used to exit 0)."""
    missing = tmp_path / "missing.prof"

    with caplog.at_level(logging.ERROR, logger=read_profile.logger.name):
        status = read_profile.main([str(missing)])

    assert status == read_profile.EXIT_NO_PROFILE
    assert str(missing) in caplog.text


def test_read_profile_writes_the_report_bundle(
    tmp_path: "pathlib.Path", capsys: "pytest.CaptureFixture[str]"
) -> None:
    """A real profile gets its console summary and the five report files."""
    profile = tmp_path / "run.prof"
    cProfile.run(PROFILED_STATEMENT, str(profile))
    export_dir = tmp_path / "reports"

    status = read_profile.main([str(profile), "--export-dir", str(export_dir)])

    assert status == 0
    assert "Top functions" in capsys.readouterr().out
    assert sorted(path.name for path in export_dir.iterdir()) == [
        "00_summary.txt",
        "01_top_cumtime.txt",
        "02_top_tottime.txt",
        "03_top_ncalls.txt",
        "04_top_files.txt",
    ]
