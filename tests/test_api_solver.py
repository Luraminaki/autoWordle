#!/usr/bin/env python3
"""End-to-end tests of the solver routes: guess statistics (SOLVE) and opening hints (ASSISTED)."""

from typing import TYPE_CHECKING

import pytest

from autoWordle.modules import statics
from tests.api_support import (
    GUESS_STATS_URL,
    INITIAL_HINTS_URL,
    SESSION_STATS_URL,
    build_solver_data,
    new_session,
    post_session,
)
from tests.support import MINI_WORD_COUNT

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

#: The guess whose feedback is reported in SOLVE mode.
GUESS = "crane"
#: What `GUESS` gets against "level" or "tests": the only two mini words producing it.
TWO_LEFT_PATTERN = "⬛⬛⬛⬛🟨"
#: Feedback for a guess that is the answer.
ALL_GREEN = "🟩🟩🟩🟩🟩"
#: The mini list's best opening, with its entropy rounded as the API reports it.
BEST_OPENING = {"crane": 3.80583}
#: Information of the whole mini list before any guess: log2(20) bits.
FULL_POOL_INFORMATION = 4.321928094887363


@pytest.fixture(name="solve_session")
def solve_session_fixture(client: "TestClient") -> str:
    """A SOLVE session on the mini list, its ranking built first."""
    build_solver_data(client)
    return new_session(client, statics.GameMode.GAME_MODE_SOLVE)


def test_guess_stats_narrow_the_pool_and_pick_the_best_next_guess(
    client: "TestClient", solve_session: str
) -> None:
    """Two candidates left: both are reported, the best guess is one of them, one bit remains."""
    body = post_session(
        client, GUESS_STATS_URL, solve_session, word=GUESS, pattern=TWO_LEFT_PATTERN
    )

    stats = body["guess_stats"]
    assert body["status"] == "SUCCESS"
    assert stats["pool_words"] == [{"level": 1.0}, {"tests": 1.0}]
    assert stats["best_guess"] == {"level": 1.0}
    assert stats["information"] == 1.0
    assert stats["pool_letters_dupes"] == {"l": 2, "e": 2, "s": 2, "t": 2}


def test_guess_stats_record_the_guess_in_solve_mode(
    client: "TestClient", solve_session: str
) -> None:
    """In SOLVE mode the reported guess and pattern become part of the session's history."""
    _ = post_session(client, GUESS_STATS_URL, solve_session, word=GUESS, pattern=TWO_LEFT_PATTERN)

    stats = post_session(client, SESSION_STATS_URL, solve_session)["session_stats"]

    assert (stats["guesses"], stats["patterns"]) == ([GUESS], [TWO_LEFT_PATTERN])


def test_guess_stats_all_green_keeps_the_guess_as_sole_candidate(
    client: "TestClient", solve_session: str
) -> None:
    """An all-green pattern reports the guess as the last candidate, not "no candidates"."""
    body = post_session(client, GUESS_STATS_URL, solve_session, word=GUESS, pattern=ALL_GREEN)

    assert body["guess_stats"]["pool_words"] == [{GUESS: 0.0}]
    assert body["guess_stats"]["best_guess"] == {GUESS: 0.0}


def test_guess_stats_are_none_in_play_mode(client: "TestClient") -> None:
    """PLAY gives no solver help: the statistics are `None`, the call still succeeds."""
    session_uuid = new_session(client)

    body = post_session(client, GUESS_STATS_URL, session_uuid, word=GUESS, pattern=ALL_GREEN)

    assert (body["status"], body["guess_stats"]) == ("SUCCESS", None)


def test_initial_hints_report_the_best_opening_in_assisted_mode(client: "TestClient") -> None:
    """Before any guess, ASSISTED gets the whole pool, its information and the best opening."""
    build_solver_data(client)
    session_uuid = new_session(client, statics.GameMode.GAME_MODE_ASSISTED)

    hints = post_session(client, INITIAL_HINTS_URL, session_uuid)["guess_stats"]

    assert hints["best_guess"] == BEST_OPENING
    assert hints["information"] == FULL_POOL_INFORMATION
    assert len(hints["pool_words"]) == MINI_WORD_COUNT


def test_initial_hints_are_none_in_play_mode(client: "TestClient") -> None:
    """PLAY gets no opening hint."""
    session_uuid = new_session(client)

    body = post_session(client, INITIAL_HINTS_URL, session_uuid)

    assert (body["status"], body["guess_stats"]) == ("SUCCESS", None)
