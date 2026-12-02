#!/usr/bin/env python3
"""Shared enums and pattern/emoji conversion helpers.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import enum
import itertools as it

# Longest word the solver can handle: its base-3 pattern codes are int32 arrays
# (`solver.pattern_codes`), and 3**19 - 1 is the largest all-EXACT code that still
# fits (3**20 - 1 overflows int32).
MAX_SUPPORTED_WORD_LENGTH = 19


class StatusLetter(enum.IntEnum):
    """Per-letter guess evaluation, as an ordered int enum (used as pattern digits)."""

    MISS = 1
    MISPLACED = 2
    EXACT = 3


class GameMode(enum.StrEnum):
    """Game session mode.

    A `str` enum so it round-trips as a plain string over the API/JSON boundary
    and through FastAPI/Pydantic validation without extra conversion.
    """

    GAME_MODE_PLAY = "GAME_MODE_PLAY"
    GAME_MODE_SOLVE = "GAME_MODE_SOLVE"
    GAME_MODE_ASSISTED = "GAME_MODE_ASSISTED"


class StatusFunction(enum.StrEnum):
    """Outcome status reported back by API handlers.

    A `str` enum for the same reason as `GameMode`: it must serialize as the
    plain status name (e.g. `"SUCCESS"`), not an opaque integer.
    """

    SUCCESS = "SUCCESS"
    FAIL = "FAIL"
    ONGOING = "ONGOING"
    DONE = "DONE"
    ERROR = "ERROR"
    WARNING = "WARNING"


class PrecomputeStatus(enum.StrEnum):
    """A precompute job's lifecycle state, as tracked by `app.precompute_store`.

    A `str` enum for the same reason as `GameMode`/`StatusFunction`: it's
    stored as plain text in SQLite and serialized as-is over the API/SSE
    boundary, with no separate mapping needed either direction.
    """

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class ErrorCode(enum.StrEnum):
    """Machine-readable `error` values of a failed (`status == ERROR`) response or build.

    The frontend turns each one into a readable sentence (`frontend/js/api.js`):
    a new member needs its message there too.
    """

    # The session doesn't exist (never did, expired, deleted or evicted).
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    # Another request changed the session between this one's load and save.
    SESSION_CONFLICT = "SESSION_CONFLICT"
    # The word length is outside the configured `min_word_length`..`max_word_length`.
    WORD_LENGTH_OUT_OF_RANGE = "WORD_LENGTH_OUT_OF_RANGE"
    # A guess or pattern doesn't have the session's word length.
    INVALID_LENGTH = "INVALID_LENGTH"
    # The guess isn't in the session's word list.
    INVALID_WORD = "INVALID_WORD"
    NO_TRIES_REMAINING = "NO_TRIES_REMAINING"
    # No word list is loaded for this language/word length.
    UNAVAILABLE_LANGUAGE_LENGTH = "UNAVAILABLE_LANGUAGE_LENGTH"
    # Solve/Assisted need the solver data of this language/word length, not built yet.
    SOLVER_DATA_MISSING = "SOLVER_DATA_MISSING"
    # Solve mode solves an outside puzzle: guesses go with their pattern to `get_guess_stats`.
    SUBMIT_IN_SOLVE_MODE = "SUBMIT_IN_SOLVE_MODE"
    # `/precompute` for a language with no word list.
    UNKNOWN_LANGUAGE = "UNKNOWN_LANGUAGE"
    # A solver data build failed (the details are only in the server log).
    BUILD_FAILED = "BUILD_FAILED"
    # A solver data build stopped reporting progress (its worker died) and was abandoned.
    BUILD_STALLED = "BUILD_STALLED"
    # Anything unexpected - the details are only in the server log.
    INTERNAL_ERROR = "INTERNAL_ERROR"


_PATTERN_TO_EMOJI = {
    StatusLetter.MISS: "⬛",
    StatusLetter.MISPLACED: "🟨",
    StatusLetter.EXACT: "🟩",
}
_EMOJI_TO_PATTERN = {emoji: status.value for status, emoji in _PATTERN_TO_EMOJI.items()}

# Every emoji a pattern may contain, one per `StatusLetter`.
PATTERN_EMOJI = "".join(_PATTERN_TO_EMOJI.values())


def pattern_to_emoji(pattern: tuple[int, ...]) -> str:
    """Convert a numeric guess pattern into its emoji representation.

    Args:
        pattern (tuple[int, ...]): Sequence of `StatusLetter` values, one per letter.

    Returns:
        str: Emoji string (e.g. `"🟩⬛🟨⬛⬛"`).
    """
    return "".join(_PATTERN_TO_EMOJI[StatusLetter(x)] for x in pattern)


def emoji_to_pattern(pattern: str) -> str:
    """Convert an emoji guess pattern back into its digit-string representation.

    Args:
        pattern (str): Emoji string (e.g. `"🟩⬛🟨⬛⬛"`).

    Returns:
        str: Digit string (e.g. `"31211"`), one `StatusLetter` value per character.
    """
    return "".join(str(_EMOJI_TO_PATTERN[x]) for x in pattern)


def pattern_permutations(word_length: int = 5) -> set[tuple[int, ...]]:
    """Build every possible guess pattern for a given word length.

    Args:
        word_length (int): Number of letters in the word.

    Returns:
        set[tuple[int, ...]]: All `3 ** word_length` possible patterns.
    """
    return set(
        it.product(
            [StatusLetter.MISS, StatusLetter.MISPLACED, StatusLetter.EXACT], repeat=word_length
        )
    )
