"""HTTP helpers for the API tests: route URLs, request shortcuts and an SSE reader.

The URLs are spelled out on purpose: they are the contract the frontend
(`frontend/js/api.js`) calls, so a renamed route must fail these tests.
"""

import json
from typing import TYPE_CHECKING

from autoWordle.modules import statics
from tests.support import LANG, WORD_LENGTH

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

#: Prefix of every API route (`api.js`'s `BASE`).
API = "/api/app"
#: `GET` the installed version.
VERSION_URL = f"{API}/version"
#: `GET` the number of live sessions.
ACTIVE_GAMES_URL = f"{API}/get_active_games"
#: `GET` the languages and word lengths on offer.
APP_SOURCES_URL = f"{API}/get_app_sources"
#: `POST` a new session.
CREATE_URL = f"{API}/create_game_session"
#: `POST` a session reset.
RESET_URL = f"{API}/reset_game_session"
#: `POST` a session deletion.
DELETE_URL = f"{API}/delete_game_session"
#: `POST` for a session's metadata.
SESSION_STATS_URL = f"{API}/get_game_session_stats"
#: `POST` for a session's hidden word.
WORD_TO_GUESS_URL = f"{API}/get_word_to_guess"
#: `POST` a guess and its pattern for solver statistics.
GUESS_STATS_URL = f"{API}/get_guess_stats"
#: `POST` for the hints before the first guess.
INITIAL_HINTS_URL = f"{API}/get_initial_hints"
#: `POST` a guess against the hidden word.
SUBMIT_URL = f"{API}/submit_guess"
#: `POST` a solver-data build request.
PRECOMPUTE_URL = f"{API}/precompute"
#: `GET` the Server-Sent Events stream of a build's progress.
PROGRESS_URL = f"{API}/precompute_progress"
#: Session-bound routes whose body is only a `session_uuid`.
SESSION_ONLY_URLS = (SESSION_STATS_URL, WORD_TO_GUESS_URL, INITIAL_HINTS_URL, RESET_URL)
#: Prefix of an SSE message's payload line.
SSE_DATA_PREFIX = "data: "
#: A session UUID that was never created.
UNKNOWN_UUID = "00000000-0000-0000-0000-000000000000"


def create_session(
    client: "TestClient",
    game_mode: statics.GameMode = statics.GameMode.GAME_MODE_PLAY,
    **overrides: object,
) -> dict:
    """Call `/create_game_session` for the mini list.

    Args:
        client (TestClient): The test client.
        game_mode (statics.GameMode): Session mode.
        **overrides (object): Request fields replacing the defaults.

    Returns:
        dict: The response body.
    """
    body = {"lang": LANG, "word_length": WORD_LENGTH, "game_mode": game_mode, **overrides}
    return client.post(CREATE_URL, json=body).json()


def new_session(
    client: "TestClient", game_mode: statics.GameMode = statics.GameMode.GAME_MODE_PLAY
) -> str:
    """Create a mini-list session that must succeed.

    Args:
        client (TestClient): The test client.
        game_mode (statics.GameMode): Session mode.

    Returns:
        str: Its UUID.
    """
    body = create_session(client, game_mode)
    assert body["status"] == statics.StatusFunction.SUCCESS, body
    return body["session_uuid"]


def post_session(client: "TestClient", url: str, session_uuid: str, **fields: object) -> dict:
    """Call a session-bound route.

    Args:
        client (TestClient): The test client.
        url (str): The route.
        session_uuid (str): The session.
        **fields (object): More body fields (`word`, `pattern`, `game_mode`...).

    Returns:
        dict: The response body.
    """
    return client.post(url, json={"session_uuid": session_uuid, **fields}).json()


def request_precompute(
    client: "TestClient", lang: str = LANG, word_length: int = WORD_LENGTH
) -> dict:
    """Call `/precompute`.

    The test client runs the scheduled build to completion before returning.

    Args:
        client (TestClient): The test client.
        lang (str): Language to build.
        word_length (int): Word length to build.

    Returns:
        dict: The response body.
    """
    return client.post(PRECOMPUTE_URL, json={"lang": lang, "word_length": word_length}).json()


def build_solver_data(client: "TestClient") -> None:
    """Build the mini list's ranking through the API, enabling SOLVE and ASSISTED sessions.

    Args:
        client (TestClient): The test client.
    """
    assert request_precompute(client)["status"] == statics.StatusFunction.SUCCESS


def progress_events(
    client: "TestClient", lang: str = LANG, word_length: int = WORD_LENGTH
) -> list[dict]:
    """Read `/precompute_progress` until the server ends the stream.

    Only for a stream that ends: a job left queued or running streams forever.

    Args:
        client (TestClient): The test client.
        lang (str): Language of the job.
        word_length (int): Word length of the job.

    Returns:
        list[dict]: Every event's JSON payload, in order.
    """
    params = {"lang": lang, "word_length": word_length}
    with client.stream("GET", PROGRESS_URL, params=params) as stream:
        return [
            json.loads(line.removeprefix(SSE_DATA_PREFIX))
            for line in stream.iter_lines()
            if line.startswith(SSE_DATA_PREFIX)
        ]
