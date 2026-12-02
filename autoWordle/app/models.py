#!/usr/bin/env python3
"""Game session management: create, reset, guess and solver hints.

Loading the application sources lives in `sources`, precompute jobs in
`precompute_jobs`, and pure display-formatting helpers (converting internal
shifted-ordinal data into JSON-friendly output) in `display`.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import dataclasses
import logging
import threading
import time
import uuid
import weakref
from typing import TYPE_CHECKING

from autoWordle.app import display, schemas
from autoWordle.modules import computing, statics, wordle

if TYPE_CHECKING:
    from autoWordle.modules import helpers

logger = logging.getLogger(__name__)


# Characters of a session UUID kept in logs: the UUID is the session's only
# credential, so a log reader must not be able to replay it.
_LOGGED_UUID_CHARS = 8

# `get_initial_hints` result per launcher: it only depends on the launcher's
# ranking. Weak keys, so a launcher replaced by a refresh/build is dropped with it.
_INITIAL_HINTS: "weakref.WeakKeyDictionary[helpers.LangLauncher, schemas.GuessStats]" = (
    weakref.WeakKeyDictionary()
)
_INITIAL_HINTS_LOCK = threading.Lock()


@dataclasses.dataclass
class GameSession:
    """A live game session: JSON-serializable metadata plus the running solver state.

    `game` is kept as a plain attribute (not a Pydantic field) because
    `modules.wordle.Wordle` holds large mutable sets/tuples that must not be
    copied or re-validated on every guess.
    """

    meta: schemas.GameSessionMeta
    game: wordle.Wordle
    # Stored row version this session was loaded at (see `session_store`).
    version: int = 0


def redact_uuid(session_uuid: str) -> str:
    """Shorten a session UUID for logging, so logs never hold a usable session credential.

    Args:
        session_uuid (str): Full session UUID.

    Returns:
        str: Its first few characters, enough to correlate log lines.
    """
    return f"{session_uuid[:_LOGGED_UUID_CHARS]}..."


def mode_refusal(
    lang_launcher: "helpers.LangLauncher", game_mode: statics.GameMode
) -> statics.ErrorCode | None:
    """Tell why `game_mode` can't be played with `lang_launcher` - shared by creation and reset.

    Args:
        lang_launcher (helpers.LangLauncher): Loaded word list (and solver data) for a
            language/word length.
        game_mode (statics.GameMode): Requested game mode.

    Returns:
        statics.ErrorCode | None: `SOLVER_DATA_MISSING` if `game_mode` needs the
        exhaustive solver data `lang_launcher` doesn't have, else `None`.
    """
    # Not every LangLauncher has exhaustive data - it's only loaded for
    # language/length combinations already precomputed on disk (see
    # `helpers.init_lang_app_data`), so this must be checked per-launcher.
    if not lang_launcher.words_information and game_mode != statics.GameMode.GAME_MODE_PLAY:
        return statics.ErrorCode.SOLVER_DATA_MISSING
    return None


def guess_refusal(session: GameSession) -> statics.ErrorCode | None:
    """Tell why `submit_guess` can't take a guess for `session` now.

    Args:
        session (GameSession): Session to check.

    Returns:
        statics.ErrorCode | None: `SUBMIT_IN_SOLVE_MODE` in `GAME_MODE_SOLVE`
        (see `submit_guess`), `NO_TRIES_REMAINING` once every try is used,
        else `None`.
    """
    if session.meta.game_mode == statics.GameMode.GAME_MODE_SOLVE:
        return statics.ErrorCode.SUBMIT_IN_SOLVE_MODE
    if session.meta.current_tries >= session.meta.max_tries:
        return statics.ErrorCode.NO_TRIES_REMAINING
    return None


def create_game_session(
    lang: str,
    word_length: int,
    lang_launcher: "helpers.LangLauncher",
    game_mode: statics.GameMode,
    max_tries: int = 6,
) -> GameSession:
    """Create a new game session.

    Args:
        lang (str): Language the session is played in - recorded on the session so
            it can be rehydrated from storage later (see
            `app.session_store`), since the live `lang_launcher` itself isn't
            persisted.
        word_length (int): Word length the session is played at.
        lang_launcher (helpers.LangLauncher): Loaded solver data for
            `lang`/`word_length`, able to play `game_mode` (see `mode_refusal`).
        game_mode (statics.GameMode): Requested game mode.
        max_tries (int): Maximum number of guesses allowed.

    Returns:
        GameSession: The newly created session.
    """
    session_uuid = str(uuid.uuid4())
    now = int(time.time())

    logger.info("Creating game_session %s", redact_uuid(session_uuid))

    meta = schemas.GameSessionMeta(
        session_uuid=session_uuid,
        lang=lang,
        word_length=word_length,
        game_mode=game_mode,
        max_tries=max_tries,
        created_timestamp=now,
        last_active_timestamp=now,
    )

    return GameSession(meta=meta, game=wordle.Wordle(lang_launcher))


def reset_game_session(
    session: GameSession, game_mode: statics.GameMode, max_tries: int = 6
) -> None:
    """Reset a game session to a fresh state, keeping its `session_uuid`.

    Args:
        session (GameSession): Session to reset.
        game_mode (statics.GameMode): New game mode, playable with the session's
            launcher (see `mode_refusal`).
        max_tries (int): New maximum number of guesses allowed.
    """
    session.game.reset()
    session.meta.game_mode = game_mode
    session.meta.max_tries = max_tries
    session.meta.current_tries = 0
    session.meta.guesses = []
    session.meta.patterns = []
    session.meta.last_active_timestamp = int(time.time())


def get_game_session_stats(session: GameSession) -> schemas.GameSessionMeta:
    """Return a session's current metadata.

    Args:
        session (GameSession): Session to inspect.

    Returns:
        schemas.GameSessionMeta: The session's metadata.
    """
    return session.meta


def get_word_to_guess(session: GameSession) -> str:
    """Reveal the word to guess for a session, whatever its mode (an accepted debug cheat).

    Args:
        session (GameSession): Session to inspect.

    Returns:
        str: The word to guess.
    """
    return session.game.spell(session.game.word)


def _build_guess_stats(
    pool: "computing.WordsInformation",
    ranking: "computing.WordsInformation",
    letter_extractor: computing.LetterExtractor,
    shift: int,
    information: float,
) -> schemas.GuessStats:
    """Assemble the display-ready statistics of a candidate pool.

    Args:
        pool (computing.WordsInformation): Remaining candidates, ranked.
        ranking (computing.WordsInformation): Best next guesses; its first entry is
            reported as the best guess.
        letter_extractor (computing.LetterExtractor): Letters known so far.
        shift (int): The launcher's letter offset.
        information (float): Remaining information, in bits.

    Returns:
        schemas.GuessStats: The statistics, with words and letters as text, word
        lists cut to what the hints panel shows.
    """
    pool_letters, pool_letters_dupes = computing.gather_pool_letters(pool)
    suggestions = computing.build_suggestion(
        ranking, pool_letters, pool_letters_dupes, letter_extractor
    )
    # Only what the hints panel shows is converted and sent: the best candidates
    # and suggestions, and how many there are (an en/6 opening was 282 KB).
    return schemas.GuessStats(
        pool_size=len(pool),
        pool_words=display.convert_pool_words(pool[: display.HINT_CANDIDATES_SHOWN], shift),
        pool_letters=display.convert_pool_letters(pool_letters, shift),
        pool_letters_dupes=display.convert_pool_letters_dupes(pool_letters_dupes, shift),
        elimination_suggestions=display.convert_elimination_suggestions(suggestions, shift),
        elimination_counts=display.count_elimination_suggestions(suggestions),
        best_guess=display.convert_best_guess(ranking[0] if ranking else None, shift),
        information=information,
    )


def get_initial_hints(session: GameSession) -> schemas.GuessStats | None:
    """Report solver hints for the state before any guess has been made.

    `wordle.Wordle.best_guesses` (what `get_guess_stats` ranks candidates
    from) starts empty and is only populated by `submit_guess_and_pattern` -
    there's nothing to narrow yet at the start of a fresh game, so it stays
    empty until the first guess. The language's precomputed exhaustive
    entropy ranking (`language_launcher.words_information` - the same data
    that powers the "best opening word" suggestion) is exactly the initial,
    unnarrowed equivalent, so this uses that instead.

    These hints depend only on the launcher (whole word list, nothing known
    yet), so they are computed once per launcher and shared by every session.

    Args:
        session (GameSession): Session to inspect.

    Returns:
        schemas.GuessStats | None: Solver statistics for the full initial
        pool, or `None` outside `GAME_MODE_ASSISTED`, or if exhaustive data
        isn't available for this language/length.
    """
    if session.meta.game_mode != statics.GameMode.GAME_MODE_ASSISTED:
        return None

    lang_launcher = session.game.language_launcher
    words_information = lang_launcher.words_information
    if not words_information:
        return None

    with _INITIAL_HINTS_LOCK:
        hints = _INITIAL_HINTS.get(lang_launcher)
        if hints is None:
            hints = _build_guess_stats(
                words_information,
                words_information,
                computing.LetterExtractor(),
                lang_launcher.shift,
                -computing.safe_log2(1.0 / float(len(words_information))),
            )
            _INITIAL_HINTS[lang_launcher] = hints
    return hints


def get_guess_stats(session: GameSession, word: str, pattern: str) -> schemas.GuessStats | None:
    """Compute elimination/solver statistics for a guess and its resulting pattern.

    Only records the guess into `session.meta.guesses`/`patterns` in
    `GAME_MODE_SOLVE` - the only mode where `submit_guess` isn't also called
    for the same guess (see `submit_guess`'s docstring), so recording it here
    too would double it.

    Args:
        session (GameSession): Session to update.
        word (str): Guessed word.
        pattern (str): Emoji pattern resulting from the guess.

    Returns:
        schemas.GuessStats | None: Solver statistics, or `None` in
        `GAME_MODE_PLAY` (no solver assistance), or if the guess is not a word
        of the list or the pattern leaves no candidate - the session is then
        left as it was, so a corrected guess/pattern can be sent next.

    `word` and `pattern` must already be `session.meta.word_length` long and
    `pattern` made of the three feedback emoji (checked by the API layer).
    """
    if session.meta.game_mode == statics.GameMode.GAME_MODE_PLAY:
        return None

    game = session.game
    t_word = tuple(ord(letter) - game.shift for letter in word)
    t_pattern = tuple(int(letter_status) for letter_status in statics.emoji_to_pattern(pattern))

    pool = game.submit_guess_and_pattern(t_word, t_pattern)
    if pool is None:
        return None

    game.letter_extractor = computing.update_letter_extractor(
        game.letter_extractor, computing.build_letter_extractor(t_word, t_pattern)
    )

    if session.meta.game_mode == statics.GameMode.GAME_MODE_SOLVE:
        session.meta.guesses.append(word)
        session.meta.patterns.append(pattern)
        session.meta.last_active_timestamp = int(time.time())

    # `game.best_guesses` reflects the *current* pool (pool-only entropy while
    # it's still large, full-dictionary-vs-current-pool entropy once it's
    # small enough - see `wordle.Wordle.submit_guess_and_pattern`), unlike the
    # static `language_launcher.words_information`, which never adapts to the
    # game's actual progress.
    return _build_guess_stats(
        pool, game.best_guesses, game.letter_extractor, game.shift, game.information
    )


def submit_guess(session: GameSession, word: str) -> str | None:
    """Submit a guess against a session's hidden word.

    The caller checks `guess_refusal` first: the session must have tries left
    and not be in `GAME_MODE_SOLVE`. That mode is for solving an *external*
    puzzle, where the pattern comes from outside (passed directly to
    `get_guess_stats`) rather than from comparison against
    `session.game.word` - a random internal word irrelevant to the external
    puzzle; recording the guess here as well would double it.

    Args:
        session (GameSession): Session to update.
        word (str): Guessed word.

    Returns:
        str | None: The resulting emoji pattern, or `None` if the guess is invalid.
    """
    t_pattern = session.game.submit_guess(
        tuple(ord(letter) - session.game.shift for letter in word)
    )

    if not t_pattern:
        return None

    pattern = statics.pattern_to_emoji(t_pattern)

    session.meta.guesses.append(word)
    session.meta.patterns.append(pattern)
    session.meta.current_tries += 1
    session.meta.last_active_timestamp = int(time.time())

    return pattern
