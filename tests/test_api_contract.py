#!/usr/bin/env python3
"""The API's response shapes against what the frontend reads (`frontend/js/*.js`).

Each set lists the fields a frontend module dereferences: a renamed or dropped
field breaks the page silently (`undefined`), so it must break a test instead.
"""

import pathlib
import re
from typing import TYPE_CHECKING

import pytest

from autoWordle import main
from autoWordle.app import display
from autoWordle.modules import statics
from autoWordle.webapp import api_schemas, precompute_views
from tests.api_support import (
    ACTIVE_GAMES_URL,
    APP_SOURCES_URL,
    GUESS_STATS_URL,
    INITIAL_HINTS_URL,
    RESET_URL,
    SESSION_STATS_URL,
    SUBMIT_URL,
    VERSION_URL,
    WORD_TO_GUESS_URL,
    build_solver_data,
    create_session,
    new_session,
    post_session,
    progress_events,
    request_precompute,
)
from tests.support import GUESS, GUESS_VS_TABLE, LANG, OTHER_WORD_LENGTH, WORD_LENGTH

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastapi.testclient import TestClient

    from autoWordle.webapp import app_state

#: Every response's envelope (`api.js`).
ENVELOPE = {"status", "error"}
#: `session_stats` fields read by `game.js`, `app.js` and `setup.js`.
SESSION_STATS_FIELDS = {
    "session_uuid",
    "lang",
    "word_length",
    "game_mode",
    "max_tries",
    "current_tries",
    "guesses",
    "patterns",
}
#: `guess_stats` fields read by `hints.js`.
GUESS_STATS_FIELDS = {
    "pool_size",
    "pool_words",
    "elimination_counts",
    "information",
    "best_guess",
    "pool_letters",
    "pool_letters_dupes",
    "elimination_suggestions",
}
#: `app_sources` fields read by `setup.js`.
APP_SOURCES_FIELDS = {"langs", "game_modes"}
#: A language's fields read by `setup.js`.
LANG_FIELDS = {"word_lengths", "pre_computed"}
#: A word length's fields read by `setup.js`.
PRE_COMPUTED_FIELDS = {"has_exhaustive_data"}
#: `/precompute` fields read by `precompute.js`.
PRECOMPUTE_FIELDS = {"job_status", "queue_position"}
#: Fields of every SSE progress event read by `precompute.js`.
SSE_EVENT_FIELDS = {"status", "error", "position", "fraction_done", "eta_seconds"}
#: The running job's fields a queued event carries, read by `precompute.js`.
SSE_CURRENT_JOB_FIELDS = {"lang", "word_length", "fraction_done", "eta_seconds"}


def _missing(expected: set[str], body: "Mapping[str, object]") -> set[str]:
    """List the fields the frontend reads that a response lacks.

    Args:
        expected (set[str]): Fields the frontend reads.
        body (Mapping[str, object]): The response (or a nested object of it).

    Returns:
        set[str]: The missing ones (empty when the contract holds).
    """
    return expected - body.keys()


@pytest.mark.parametrize(
    ("url", "fields"),
    [(VERSION_URL, {"version"}), (ACTIVE_GAMES_URL, {"active_games"})],
)
def test_get_routes_answer_the_fields_the_setup_screen_reads(
    client: "TestClient", url: str, fields: set[str]
) -> None:
    """`/version` and `/get_active_games` carry the envelope and their one field."""
    assert _missing(ENVELOPE | fields, client.get(url).json()) == set()


def test_app_sources_answer_the_fields_the_setup_screen_reads(client: "TestClient") -> None:
    """Languages and their word lengths are where `setup.js` looks."""
    sources = client.get(APP_SOURCES_URL).json()["app_sources"]

    assert _missing(APP_SOURCES_FIELDS, sources) == set()
    assert _missing(LANG_FIELDS, sources["langs"][LANG]) == set()
    assert _missing(PRE_COMPUTED_FIELDS, sources["langs"][LANG]["pre_computed"]["5"]) == set()


def test_app_sources_keep_the_server_config_to_themselves(client: "TestClient") -> None:
    """Only what `setup.js` reads is sent: no config (data folder, limits, proxy header)."""
    sources = client.get(APP_SOURCES_URL).json()["app_sources"]

    assert set(sources) == APP_SOURCES_FIELDS


def test_session_routes_answer_the_fields_the_game_reads(client: "TestClient") -> None:
    """Create, stats, reset, guess and reveal answer what `setup.js` and `game.js` read."""
    created = create_session(client)
    session_uuid = created["session_uuid"]

    stats = post_session(client, SESSION_STATS_URL, session_uuid)
    reset = post_session(client, RESET_URL, session_uuid)
    guess = post_session(client, SUBMIT_URL, session_uuid, word=GUESS)
    word = post_session(client, WORD_TO_GUESS_URL, session_uuid)

    assert _missing(ENVELOPE | {"session_uuid"}, created) == set()
    assert _missing(SESSION_STATS_FIELDS, created["session_stats"]) == set()
    assert _missing(SESSION_STATS_FIELDS, stats["session_stats"]) == set()
    assert _missing(SESSION_STATS_FIELDS, reset["session_stats"]) == set()
    assert _missing(ENVELOPE | {"pattern", "current_tries"}, guess) == set()
    assert _missing(ENVELOPE | {"word"}, word) == set()


def test_solver_routes_answer_the_fields_the_hints_panel_reads(client: "TestClient") -> None:
    """Opening hints and guess statistics have every field `hints.js` renders."""
    build_solver_data(client)
    session_uuid = new_session(client, statics.GameMode.GAME_MODE_ASSISTED)
    solve_uuid = new_session(client, statics.GameMode.GAME_MODE_SOLVE)

    hints = post_session(client, INITIAL_HINTS_URL, session_uuid)["guess_stats"]
    stats = post_session(client, GUESS_STATS_URL, solve_uuid, word=GUESS, pattern=GUESS_VS_TABLE)

    assert _missing(GUESS_STATS_FIELDS, hints) == set()
    assert _missing(GUESS_STATS_FIELDS, stats["guess_stats"]) == set()


def test_precompute_answers_the_fields_the_build_button_reads(client: "TestClient") -> None:
    """`/precompute` tells the job status and queue position, and its stream every event field."""
    body = request_precompute(client)

    events = progress_events(client)

    assert _missing(ENVELOPE | PRECOMPUTE_FIELDS, body) == set()
    assert [_missing(SSE_EVENT_FIELDS, event) for event in events] == [set()]


def test_queued_event_carries_the_running_job_fields(state: "app_state.AppState") -> None:
    """A queued job's event names the running build and its progress for `precompute.js`."""
    _ = state.jobs.request(LANG, OTHER_WORD_LENGTH)
    _ = state.jobs.request(LANG, WORD_LENGTH)
    queued = state.jobs.get_status(LANG, WORD_LENGTH)
    assert queued is not None

    payload = precompute_views.progress_payload(queued, state.jobs)

    current_job = payload.get("current_job")

    assert _missing(SSE_EVENT_FIELDS, payload) == set()
    assert current_job is not None
    assert _missing(SSE_CURRENT_JOB_FIELDS, current_job) == set()


#: The frontend module that turns error codes into sentences.
API_JS = pathlib.Path(__file__).parents[1] / main.FRONTEND_DIR / "js" / "api.js"


@pytest.mark.parametrize("code", list(statics.ErrorCode))
def test_every_error_code_has_a_frontend_message(code: statics.ErrorCode) -> None:
    """`api.js` has a sentence for every code, or the player would see the raw code."""
    assert f"\n  {code.value}: " in API_JS.read_text(encoding="utf-8")


#: The frontend module that reads the progress stream.
PRECOMPUTE_JS = API_JS.with_name("precompute.js")


@pytest.mark.parametrize("name", ["SSE_JOB_NOT_FOUND", "SSE_STREAM_ERROR"])
def test_stream_statuses_match_the_frontend(name: str) -> None:
    """`precompute.js` compares the stream's non-job statuses to the same strings."""
    value = getattr(precompute_views, name)

    assert f"const {name} = '{value}';" in PRECOMPUTE_JS.read_text(encoding="utf-8")


#: The frontend module mirroring the backend's enums and limits.
STATICS_JS = API_JS.with_name("statics.js")
#: One `NAME: 'VALUE',` member line of a frontend enum object.
_JS_MEMBER = re.compile(r"^  ([A-Z_]+): '([A-Z_]+)',$", re.MULTILINE)


def test_max_tries_limit_matches_the_frontend() -> None:
    """The setup screen's Max tries bound is the API's own."""
    expected = f"export const MAX_TRIES_LIMIT = {api_schemas.MAX_TRIES_LIMIT};"

    assert expected in STATICS_JS.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["HINT_CANDIDATES_SHOWN", "HINT_SUGGESTIONS_SHOWN"])
def test_hint_list_lengths_match_the_frontend(name: str) -> None:
    """The panel shows as many words as the answer lists: the limits are the same."""
    expected = f"export const {name} = {getattr(display, name)};"

    assert expected in STATICS_JS.read_text(encoding="utf-8")


def test_frontend_error_codes_are_backend_codes() -> None:
    """Every code `statics.js` reacts to is a backend code, under its own name."""
    source = STATICS_JS.read_text(encoding="utf-8")
    block = source[source.index("export const ErrorCode = {") :]
    members = _JS_MEMBER.findall(block[: block.index("};")])

    assert members
    assert [(name, statics.ErrorCode(value).name) for name, value in members] == [
        (name, name) for name, _ in members
    ]
