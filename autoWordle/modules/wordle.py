#!/usr/bin/env python3
"""Single-session Wordle game/solver state.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import dataclasses
import logging
import random
import time
from typing import TYPE_CHECKING

from autoWordle.modules import computing, solver, statics

if TYPE_CHECKING:
    from autoWordle.modules import helpers

logger = logging.getLogger(__name__)

# Above this pool size, only pool members are considered as the next guess
# (cheap: O(pool_size**2)). At or below it, every word in the language is also
# scored against the current pool (`best_guesses`) - O(dictionary * pool), about
# 10-60ms with `solver` - only worth paying for once the pool is small enough
# that a same-family cluster (e.g. "wight"/"tight"/"night"/"might"/"fight") is
# actually plausible: comfortably covers the failure range observed in a real
# 2315-game self-play run (pool sizes 2-9 at the point of failure).
FULL_SCAN_POOL_THRESHOLD = 50


@dataclasses.dataclass
class GameState:
    """The persisted part of a game: what `Wordle` restores a stored session from."""

    word: computing.Tord
    pool_words: set[computing.Tord]
    information: float
    letter_extractor: computing.LetterExtractor


class Wordle:
    """Tracks one game's candidate pool, remaining entropy, and target word."""

    def __init__(
        self, language_launcher: "helpers.LangLauncher", state: GameState | None = None
    ) -> None:
        """Start a new game against `language_launcher`'s word list, or resume one.

        Args:
            language_launcher (helpers.LangLauncher): Loaded word list (and, if available,
                exhaustive solver data).
            state (GameState | None): A stored game to resume. Without it, a new
                target word is drawn (see `reset`) - which copies the whole word
                list, wasted work when the state is about to be overwritten.
        """
        self.language_launcher: helpers.LangLauncher = language_launcher
        self.shift: int = language_launcher.shift
        # Best next-guess ranking: pool-only entropy while the pool is large
        # (cheap, already what `pool_words_information` is), or full-dictionary
        # entropy against the current pool once it's small enough to be worth
        # the extra cost (see `FULL_SCAN_POOL_THRESHOLD`) - set by
        # `submit_guess_and_pattern`, not `reset()`, since there's nothing
        # meaningful to narrow yet at the start of a fresh game.
        self.best_guesses: computing.WordsInformation = []

        if state is None:
            state = self._draw_new_game()
            logger.debug("New game, remaining information: %s bit(s)", round(state.information, 2))

        self.word: computing.Tord = state.word
        self.pool_words: set[computing.Tord] = state.pool_words
        self.information: float = state.information
        self.letter_extractor: computing.LetterExtractor = state.letter_extractor

    def _is_invalid_word(self, word: computing.Tord) -> bool:
        """Tell whether `word` is not a word of the list (or not of its length).

        Args:
            word (computing.Tord): Encoded guess.

        Returns:
            bool: `True` if the guess must be refused.
        """
        return (
            len(word) != self.language_launcher.word_length
            or word not in self.language_launcher.words
        )

    def _is_invalid_pattern(self, pattern: computing.Tord) -> bool:
        """Tell whether `pattern` has the wrong length or a digit that is no feedback value.

        Args:
            pattern (computing.Tord): Feedback digits.

        Returns:
            bool: `True` if the pattern must be refused.
        """
        allowed = [entry.value for entry in statics.StatusLetter]
        foreign_found = not all(status in allowed for status in set(pattern))

        return len(pattern) != self.language_launcher.word_length or foreign_found

    def spell(self, word: computing.Tord) -> str:
        """Spell an encoded word in letters (logs, the revealed answer).

        Args:
            word (computing.Tord): Encoded word (letter ordinals minus `shift`).

        Returns:
            str: The word.
        """
        return "".join(chr(ord_letter + self.shift) for ord_letter in word)

    def _draw_new_game(self) -> GameState:
        """Draw a random target word, with the whole word list as candidates.

        Returns:
            GameState: A fresh game's state.
        """
        pool_words = self.language_launcher.words.copy()
        return GameState(
            word=random.choice(self.language_launcher.sorted_words),
            pool_words=pool_words,
            information=-computing.safe_log2(1.0 / float(len(pool_words))),
            letter_extractor=computing.LetterExtractor(),
        )

    def reset(self) -> None:
        """Pick a new random target word and reset the candidate pool/solver state."""
        state = self._draw_new_game()
        self.word = state.word
        self.pool_words = state.pool_words
        self.information = state.information
        self.letter_extractor = state.letter_extractor
        self.best_guesses = []

    def submit_guess_and_pattern(
        self, guess: computing.Tord, pattern: computing.Tord
    ) -> computing.WordsInformation | None:
        """Narrow the candidate pool given a guess and its resulting pattern (solve/assisted modes).

        Args:
            guess (computing.Tord): Guessed word.
            pattern (computing.Tord): Resulting pattern for `guess`.

        Returns:
            computing.WordsInformation | None: Remaining candidates ranked by
            entropy, or `None` if `guess`/`pattern` are invalid or would leave
            no candidate (the game is then left unchanged).
        """
        if self._is_invalid_word(guess):
            logger.warning("Word %s is not allowed", self.spell(guess))
            return None

        if self._is_invalid_pattern(pattern):
            logger.warning("Pattern %s is not allowed", pattern)
            return None

        tic = time.perf_counter()

        if not self.pool_words:
            logger.info("Pool words is empty")
            return None

        narrowed = self.language_launcher.narrow_candidates(self.pool_words, guess, pattern)
        if not narrowed:
            # Keep the current pool: an impossible guess/pattern pair is most
            # likely a typo, and committing the empty pool would leave the game
            # with no candidate for good.
            logger.info("No candidate matches this guess/pattern - pool left unchanged")
            return None
        self.pool_words = narrowed

        # Each guess's own "self-match" outcome (guessing pool word W when the
        # answer actually is W) counts here: it is real information.
        pool_words_information = solver.rank_by_entropy(sorted(self.pool_words), self.pool_words)

        self.information = -computing.safe_log2(1.0 / float(len(pool_words_information)))

        # Pool-only ranking by default; once the pool is small enough that a
        # same-family cluster is plausible (e.g. "wight"/"tight"/"night"/
        # "might"/"fight" - guessing any one against any other always
        # produces the identical pattern, so pool-only guessing can only
        # eliminate one candidate per guess), also score every word in the
        # language against the current pool - a word outside the family that
        # tests several of the differentiating letters at once can split it
        # in one guess instead (see `FULL_SCAN_POOL_THRESHOLD`).
        self.best_guesses = pool_words_information
        if 1 < len(self.pool_words) <= FULL_SCAN_POOL_THRESHOLD:
            self.best_guesses = solver.rank_by_entropy(
                self.language_launcher.sorted_words, self.pool_words
            )

        tac = time.perf_counter() - tic

        logger.info("Found %d matches in %s second(s)", len(self.pool_words), round(tac, 2))
        logger.info("Remaining information is %s", round(self.information, 2))

        return pool_words_information

    def submit_guess(self, guess: computing.Tord) -> computing.Tord | None:
        """Evaluate a guess against this game's target word (play mode).

        Args:
            guess (computing.Tord): Guessed word.

        Returns:
            computing.Tord | None: Resulting pattern, or `None` if `guess` isn't a valid word.
        """
        if self._is_invalid_word(guess):
            logger.warning("Word %s is not allowed", self.spell(guess))
            return None

        pattern = computing.compute_pattern(guess=guess, word=self.word)
        logger.info("%s", statics.pattern_to_emoji(pattern))

        return pattern
