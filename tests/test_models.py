#!/usr/bin/env python3
"""Tests for `autoWordle.app.models` and the sources it plays on (`autoWordle.app.sources`)."""

from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from autoWordle.app import models, schemas, sources
from autoWordle.modules import statics, wordle
from tests.support import (
    GUESS,
    LANG,
    MINI_WORD_COUNT,
    MINI_WORDS_FILE,
    TEST_CONFIG,
    UNKNOWN_LANG,
    WORD_LENGTH,
    build_mini_launcher,
    build_solver_data,
    decode,
    mini_launcher,
    write_app_root,
)

if TYPE_CHECKING:
    import pathlib

    from autoWordle.modules import helpers

#: Tries of a session that ends after its first guess.
ONE_TRY = 1
#: The word lists' launcher, as the client view names it instead of exposing the object.
LAUNCHER_PLACEHOLDER = "LangLauncher"


@pytest.fixture(name="launcher")
def launcher_fixture(app_sources: schemas.AppSources) -> "helpers.LangLauncher":
    """Give the test app root's mini-list launcher, without solver data.

    Args:
        app_sources (schemas.AppSources): The test app root's sources.

    Returns:
        helpers.LangLauncher: The launcher.
    """
    return mini_launcher(app_sources)


def _session(
    lang_launcher: "helpers.LangLauncher",
    game_mode: statics.GameMode = statics.GameMode.GAME_MODE_PLAY,
    max_tries: int = 6,
) -> models.GameSession:
    """Create a mini-list session.

    Args:
        lang_launcher (helpers.LangLauncher): The mini list's launcher.
        game_mode (statics.GameMode): Session mode.
        max_tries (int): Guesses allowed.

    Returns:
        models.GameSession: The session.
    """
    return models.create_game_session(LANG, WORD_LENGTH, lang_launcher, game_mode, max_tries)


def test_app_config_rejects_malformed_shape() -> None:
    """A config missing its required keys doesn't validate."""
    with pytest.raises(ValidationError):
        _ = schemas.AppConfig.model_validate({"service_id": "wordle"})


def test_app_config_defaults_default_word_lengths() -> None:
    """Without `default_word_lengths`, 5-letter words are always offered."""
    assert schemas.AppConfig.model_validate(TEST_CONFIG).default_word_lengths == [5]


def test_app_config_use_compendium_defaults_to_false() -> None:
    """The on-the-fly solver is the default; the compendium path is opt-in."""
    assert schemas.AppConfig.model_validate(TEST_CONFIG).use_compendium is False


def test_init_app_sources_from_test_root(app_sources: "schemas.AppSources") -> None:
    """The mini list is found and loaded for the default word length."""
    assert list(app_sources.langs) == [LANG]
    assert list(app_sources.langs[LANG].pre_computed) == [str(WORD_LENGTH)]


def test_init_app_sources_client_view_holds_placeholders(test_app_root: "pathlib.Path") -> None:
    """`client=True` builds the JSON-safe view: a placeholder instead of the live launcher."""
    client_sources = sources.init_app_sources(app_root=test_app_root, client=True)

    entry = client_sources.langs[LANG].pre_computed[str(WORD_LENGTH)]
    assert entry.lang_launcher == LAUNCHER_PLACEHOLDER


def test_init_app_sources_forwards_use_compendium(tmp_path: "pathlib.Path") -> None:
    """`use_compendium` from `config.json` reaches every `LangLauncher`."""
    app_root = write_app_root(tmp_path, use_compendium=True)

    assert mini_launcher(sources.init_app_sources(app_root=app_root)).use_compendium is True


def test_create_game_session_rejects_missing_lang_launcher() -> None:
    """No launcher (unknown language or length) means no session."""
    with pytest.raises(models.GameSessionNotAllowedError):
        _ = models.create_game_session(LANG, WORD_LENGTH, None, statics.GameMode.GAME_MODE_PLAY)


def test_create_game_session_rejects_solve_mode_without_exhaustive_data(
    launcher: "helpers.LangLauncher",
) -> None:
    """SOLVE without a ranking is refused (it used to return `{}` and fail later)."""
    with pytest.raises(models.GameSessionNotAllowedError):
        _ = _session(
            launcher,
            statics.GameMode.GAME_MODE_SOLVE,
        )


def test_create_game_session_allows_play_mode_without_exhaustive_data(
    launcher: "helpers.LangLauncher",
) -> None:
    """PLAY needs nothing but the word list."""
    session = _session(launcher)

    assert session.meta.game_mode == statics.GameMode.GAME_MODE_PLAY
    assert session.meta.current_tries == 0


def test_submit_guess_rejects_solve_mode(tmp_path: "pathlib.Path") -> None:
    """SOLVE plays an external puzzle: submitting against the internal word is refused.

    Otherwise the guess would get a meaningless pattern and be recorded twice
    (here and by `get_guess_stats`).
    """
    session = _session(build_mini_launcher(tmp_path), statics.GameMode.GAME_MODE_SOLVE)

    with pytest.raises(models.GameSessionNotAllowedError):
        _ = models.submit_guess(session, GUESS)

    assert session.meta.guesses == []
    assert session.meta.current_tries == 0


def test_submit_guess_raises_when_no_tries_remaining(launcher: "helpers.LangLauncher") -> None:
    """Out of tries raises its own error, distinct from an invalid word's `None`."""
    session = _session(launcher, max_tries=ONE_TRY)
    _ = models.submit_guess(session, GUESS)

    with pytest.raises(models.NoTriesRemainingError):
        _ = models.submit_guess(session, GUESS)


def test_submit_guess_and_get_stats_round_trip(launcher: "helpers.LangLauncher") -> None:
    """A PLAY guess is counted and recorded, and the stats show it."""
    session = _session(launcher)

    pattern = models.submit_guess(session, GUESS)

    stats = models.get_game_session_stats(session)
    assert pattern is not None
    assert len(pattern) == WORD_LENGTH
    assert (stats.current_tries, stats.guesses, stats.patterns) == (1, [GUESS], [pattern])


def test_get_word_to_guess_spells_the_hidden_word(launcher: "helpers.LangLauncher") -> None:
    """The revealed word is the game's target, decoded."""
    session = _session(launcher)

    assert models.get_word_to_guess(session) == decode(session.game.word)


def test_reset_game_session_starts_over_with_the_new_settings(
    test_app_root: "pathlib.Path",
    app_sources: "schemas.AppSources",
) -> None:
    """Reset keeps the UUID, clears the history and applies the new mode and tries."""
    build_solver_data(app_sources, test_app_root)
    session = _session(mini_launcher(app_sources))
    session_uuid = session.meta.session_uuid
    _ = models.submit_guess(session, GUESS)

    models.reset_game_session(session, statics.GameMode.GAME_MODE_SOLVE, max_tries=3)

    meta = session.meta
    assert (meta.session_uuid, meta.game_mode, meta.max_tries) == (
        session_uuid,
        statics.GameMode.GAME_MODE_SOLVE,
        3,
    )
    assert (meta.current_tries, meta.guesses, meta.patterns) == (0, [], [])
    assert len(session.game.pool_words) == MINI_WORD_COUNT


def test_reset_game_session_refused_leaves_the_session_untouched(
    launcher: "helpers.LangLauncher",
) -> None:
    """A refused reset (SOLVE without a ranking) changes nothing."""
    session = _session(launcher)
    _ = models.submit_guess(session, GUESS)

    with pytest.raises(models.GameSessionNotAllowedError):
        models.reset_game_session(session, statics.GameMode.GAME_MODE_SOLVE)

    assert (session.meta.game_mode, session.meta.guesses) == (
        statics.GameMode.GAME_MODE_PLAY,
        [GUESS],
    )


def test_refresh_lang_launcher_picks_up_a_build_from_another_worker(
    test_app_root: "pathlib.Path",
) -> None:
    """Sources are per process: a build by another worker is found on disk at the next use."""
    worker_a = sources.init_app_sources(app_root=test_app_root)
    worker_b = sources.init_app_sources(app_root=test_app_root)
    build_solver_data(worker_a, test_app_root)
    assert not mini_launcher(worker_b).words_information

    refreshed = sources.refresh_lang_launcher_if_stale(worker_b, LANG, WORD_LENGTH)

    assert refreshed is not None
    assert refreshed.words_information
    assert mini_launcher(worker_b) is refreshed


def test_refresh_lang_launcher_if_stale_returns_none_for_unknown_lang(
    app_sources: "schemas.AppSources",
) -> None:
    """An unknown language has no launcher."""
    assert sources.refresh_lang_launcher_if_stale(app_sources, UNKNOWN_LANG, WORD_LENGTH) is None


def test_build_client_view_names_files_without_server_paths(
    app_sources: "schemas.AppSources",
) -> None:
    """The client view shows file names only, never the server's directory layout."""
    client_view = sources.build_client_view(app_sources)

    entry = client_view.langs[LANG].pre_computed[str(WORD_LENGTH)]
    assert client_view.langs[LANG].path == MINI_WORDS_FILE.name
    assert (entry.path, entry.lang_launcher, entry.has_exhaustive_data) == (
        MINI_WORDS_FILE.name,
        LAUNCHER_PLACEHOLDER,
        False,
    )


def test_build_client_view_picks_up_build_from_another_worker(
    test_app_root: "pathlib.Path",
) -> None:
    """A combination another worker built shows as having solver data."""
    worker_a = sources.init_app_sources(app_root=test_app_root)
    worker_b = sources.init_app_sources(app_root=test_app_root)
    build_solver_data(worker_a, test_app_root)

    client_view = sources.build_client_view(worker_b)

    assert client_view.langs[LANG].pre_computed[str(WORD_LENGTH)].has_exhaustive_data is True


def test_build_client_view_reports_exhaustive_data_right_after_its_own_build(
    test_app_root: "pathlib.Path",
    app_sources: "schemas.AppSources",
) -> None:
    """The building worker reports its own fresh data at once.

    The rebuilt entry used to default `has_exhaustive_data` to False, leaving the
    Start button disabled forever after a same-worker build.
    """
    build_solver_data(app_sources, test_app_root)

    client_view = sources.build_client_view(app_sources)

    assert client_view.langs[LANG].pre_computed[str(WORD_LENGTH)].has_exhaustive_data is True


def test_get_initial_hints_reports_best_opening_before_any_guess(
    test_app_root: "pathlib.Path",
    app_sources: "schemas.AppSources",
) -> None:
    """ASSISTED hints before a guess rank the whole pool, without touching the session."""
    build_solver_data(app_sources, test_app_root)
    session = _session(mini_launcher(app_sources), statics.GameMode.GAME_MODE_ASSISTED)

    hints = models.get_initial_hints(session)

    assert hints is not None
    assert hints.best_guess == {GUESS: 3.80583}
    assert len(hints.pool_words) == MINI_WORD_COUNT
    assert (session.meta.guesses, session.meta.current_tries) == ([], 0)


def test_get_initial_hints_returns_none_for_play_mode(launcher: "helpers.LangLauncher") -> None:
    """PLAY gets no hints."""
    session = _session(launcher)

    assert models.get_initial_hints(session) is None


def test_get_initial_hints_returns_none_without_exhaustive_data(
    launcher: "helpers.LangLauncher",
) -> None:
    """Without a ranking, hints are `None` even if an ASSISTED session got built anyway.

    `create_game_session` refuses that case; the session is built by hand to check
    `get_initial_hints` doesn't rely on it.
    """
    lang_launcher = launcher
    assert not lang_launcher.words_information
    meta = schemas.GameSessionMeta(
        session_uuid="test",
        lang=LANG,
        word_length=WORD_LENGTH,
        game_mode=statics.GameMode.GAME_MODE_ASSISTED,
        max_tries=6,
        created_timestamp=0,
        last_active_timestamp=0,
    )
    session = models.GameSession(meta=meta, game=wordle.Wordle(lang_launcher))

    assert models.get_initial_hints(session) is None
