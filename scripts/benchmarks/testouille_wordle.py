#!/usr/bin/env python3
"""Manual self-play benchmark harness: plays autoWordle against itself and reports win-rate stats.

Run from the repository root: `python -m scripts.benchmarks.testouille_wordle`.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import dataclasses
import logging
import pathlib
import random
import statistics
import time
from typing import TYPE_CHECKING

from autoWordle.app import logging_utils
from autoWordle.modules import helpers, statics, wordle

if TYPE_CHECKING:
    from autoWordle.modules.computing import Tord

logger = logging.getLogger(__name__)

#: Word list played, relative to the repository root.
WORDS_FILE = "data/wordle.txt"
#: Letters per word.
WORD_LENGTH = 5
#: Guesses a game allows before it counts as lost.
MAX_TRIES = 6
#: Games played (at most one per word of the list).
MAX_GAMES = 5
#: Open with the ranking's best word instead of a random one.
BEST_OPENING = True


@dataclasses.dataclass(frozen=True)
class GameStats:
    """Summary of a benchmark run."""

    games: int
    average_tries: float
    median_tries: float
    min_tries: int
    max_tries: int
    lucky_guesses: int
    failed_games: int


def play_game(language_launcher: helpers.LangLauncher, word: "Tord", max_tries: int) -> int:
    """Play one game against `word`, always guessing the solver's best word.

    Args:
        language_launcher (helpers.LangLauncher): The word list and its ranking.
        word (Tord): The answer.
        max_tries (int): Guesses allowed; the game is cut at twice as many.

    Returns:
        int: Guesses used, the winning one included.
    """
    game = wordle.Wordle(language_launcher)
    game.word = word
    win_pattern = (statics.StatusLetter.EXACT.value,) * len(word)
    guess = (
        language_launcher.words_information[0][0]
        if BEST_OPENING
        else random.choice(sorted(language_launcher.words))
    )

    for tries in range(1, max_tries * 2 + 1):
        logger.info(
            "Attempt n° %d -- Trying word: %s -- %d/%d",
            tries,
            _spell(guess, game.shift),
            len(game.pool_words),
            len(language_launcher.words),
        )
        pattern = game.submit_guess(guess)
        if not pattern or pattern == win_pattern:
            return tries
        if game.submit_guess_and_pattern(guess, pattern) is None:
            return tries
        # `best_guesses` already reflects the current pool - pool-only entropy
        # while it's still large, full-dictionary-vs-current-pool entropy once
        # it's small enough that a same-family cluster is plausible (see
        # `wordle.FULL_SCAN_POOL_THRESHOLD`).
        guess = game.best_guesses[0][0]
    return max_tries * 2


def _spell(word: "Tord", shift: int) -> str:
    """Turn an encoded word back into text, for the log.

    Args:
        word (Tord): Encoded word.
        shift (int): The launcher's letter offset.

    Returns:
        str: The word.
    """
    return "".join(chr(letter + shift) for letter in word)


def summarize(tries_per_game: list[int], max_tries: int) -> GameStats:
    """Summarize the guesses each game took.

    Args:
        tries_per_game (list[int]): Guesses used by each game (at least one game).
        max_tries (int): Guesses allowed: a game using more is lost.

    Returns:
        GameStats: The summary.
    """
    return GameStats(
        games=len(tries_per_game),
        average_tries=round(statistics.fmean(tries_per_game), 2),
        median_tries=statistics.median(tries_per_game),
        min_tries=min(tries_per_game),
        max_tries=max(tries_per_game),
        lucky_guesses=tries_per_game.count(1),
        failed_games=sum(1 for tries in tries_per_game if tries > max_tries),
    )


def log_stats(stats: GameStats, max_tries: int, elapsed: float) -> None:
    """Log a run's summary.

    Args:
        stats (GameStats): The summary.
        max_tries (int): Guesses allowed per game.
        elapsed (float): Duration of the run, in seconds.
    """
    logger.info(
        "END -- Played %d games in %.2f second(s) (%.2f second(s) / game)",
        stats.games,
        elapsed,
        elapsed / stats.games,
    )
    logger.info("END -- Average tries is %s", stats.average_tries)
    logger.info("END -- Median tries is %s", stats.median_tries)
    logger.info("END -- (Min, Max) tries are (%d, %d)", stats.min_tries, stats.max_tries)
    logger.info("END -- %d Lucky guess (1st try)", stats.lucky_guesses)
    logger.info("END -- %d Game Over (More than %d tries)", stats.failed_games, max_tries)


def main() -> None:
    """Play `MAX_GAMES` games, one per word of the list in its order, and log the summary."""
    language_launcher = helpers.LangLauncher(
        WORDS_FILE, compute_best_opening=BEST_OPENING, word_length=WORD_LENGTH
    )
    tries_per_game: list[int] = []
    tic = time.perf_counter()

    for game_number, word in enumerate(sorted(language_launcher.words)[:MAX_GAMES], start=1):
        logger.info(
            "Starting game n°%d, word to guess: %s",
            game_number,
            _spell(word, language_launcher.shift),
        )
        tries = play_game(language_launcher, word, MAX_TRIES)
        if tries > MAX_TRIES:
            logger.warning("FAIL -- no solution found in %d attempts or fewer", MAX_TRIES)
        tries_per_game.append(tries)

    log_stats(summarize(tries_per_game, MAX_TRIES), MAX_TRIES, time.perf_counter() - tic)


if __name__ == "__main__":
    # The log goes next to this script, not into the working directory (the repository root).
    logging_utils.configure_logging(log_file_stem=str(pathlib.Path(__file__).with_suffix("")))
    main()


# To profile: cProfile.runctx("main()", globals(), locals(), filename="testouille_wordle.prof")
# To run with PyPy
# - Download PyPy https://www.pypy.org/
# - Run `pypy -m ensurepip`
# - Run `pypy -m pip install unidecode`
# - Run `pypy -m scripts.benchmarks.testouille_wordle`
