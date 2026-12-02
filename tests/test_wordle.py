#!/usr/bin/env python3
"""Tests for `autoWordle.modules.wordle`."""

import itertools
import logging
from typing import TYPE_CHECKING

from autoWordle.modules import computing, helpers, statics, wordle
from tests.support import build_mini_launcher, encode

if TYPE_CHECKING:
    import pathlib

    import pytest

#: Feedback of a guess that is the answer.
ALL_EXACT = (statics.StatusLetter.EXACT.value,) * 5
#: Encoded 5-letter words that are not in any test list.
NOT_A_WORD = (1, 2, 3, 4, 5)
#: A 5-letter "pattern" whose digits are no feedback value.
NOT_A_PATTERN = (9, 9, 9, 9, 9)
#: A list where one guess ("aabbc") leaves a same-family pool of four only an outsider splits.
FAMILY_TRAP_WORDS = ("aabbc", "aabbd", "aabbe", "aabbf", "bcdea", "qqqqq", "xxxxx", "zzzzz")
#: The outsider testing several of the family's differing letters at once.
FAMILY_BREAKER = "bcdea"
#: Words over a-j, enough to make a pool larger than the full-scan threshold.
LARGE_POOL_SIZE = wordle.FULL_SCAN_POOL_THRESHOLD + 10
#: A guess sharing no letter with the large pool: its all-miss feedback keeps the whole pool.
DISJOINT_GUESS = "vwxyz"
#: Dictionary whose words split the pool {aabbc, aabbd} into ties: aabbc, aabbd, cxxxx and xxxxd
#: all score 1 bit against it, aabbe and qqqqq score 0.
TIE_DICTIONARY = ("qqqqq", "xxxxd", "aabbe", "cxxxx", "aabbd", "aabbc")
#: The guess played (outside the final pool) and the answer it is played against.
TIE_GUESS = "aabbe"
#: See `TIE_GUESS`.
TIE_ANSWER = "aabbd"


def _launcher_for(
    directory: "pathlib.Path", words: "list[str] | tuple[str, ...]"
) -> helpers.LangLauncher:
    """Write a word list and load it with its ranking.

    Args:
        directory (pathlib.Path): Where the list goes.
        words (list[str] | tuple[str, ...]): Its words.

    Returns:
        helpers.LangLauncher: The launcher.
    """
    words_file = directory / "words.txt"
    _ = words_file.write_text("\n".join(words), encoding="utf-8")
    return helpers.LangLauncher(words_file, compute_best_opening=True, word_length=5)


def test_submit_guess_rejects_invalid_word(tmp_path: "pathlib.Path") -> None:
    """A word outside the list gets no pattern."""
    game = wordle.Wordle(build_mini_launcher(tmp_path))

    assert game.submit_guess(NOT_A_WORD) is None


def test_submit_guess_matches_reference_pattern(tmp_path: "pathlib.Path") -> None:
    """A valid guess gets the feedback `computing.compute_pattern` gives against the answer."""
    launcher = build_mini_launcher(tmp_path)
    game = wordle.Wordle(launcher)
    guess = next(word for word in sorted(launcher.words) if word != game.word)

    assert game.submit_guess(guess) == computing.compute_pattern(guess=guess, word=game.word)


def test_submit_guess_correct_word_is_all_exact(tmp_path: "pathlib.Path") -> None:
    """Guessing the answer is all exact."""
    game = wordle.Wordle(build_mini_launcher(tmp_path))

    assert game.submit_guess(game.word) == ALL_EXACT


def test_submit_guess_and_pattern_narrows_pool_matches_brute_force(
    tmp_path: "pathlib.Path",
) -> None:
    """The narrowed pool is exactly the words giving that feedback, no more, no less."""
    launcher = build_mini_launcher(tmp_path)
    game = wordle.Wordle(launcher)
    original_pool = game.pool_words.copy()
    guess = next(word for word in sorted(launcher.words) if word != game.word)
    pattern = computing.compute_pattern(guess=guess, word=game.word)

    result = game.submit_guess_and_pattern(guess, pattern)

    expected_pool = {
        word
        for word in original_pool
        if computing.compute_pattern(guess=guess, word=word) == pattern
    }
    assert game.pool_words == expected_pool
    assert game.word in game.pool_words
    assert result is not None
    assert {word for word, _ in result} == expected_pool


def test_submit_guess_and_pattern_rejects_invalid_word(tmp_path: "pathlib.Path") -> None:
    """A guess outside the list is refused."""
    game = wordle.Wordle(build_mini_launcher(tmp_path))

    assert game.submit_guess_and_pattern(NOT_A_WORD, (1, 1, 1, 1, 1)) is None


def test_a_refused_solve_guess_is_logged_in_letters(
    tmp_path: "pathlib.Path", caplog: "pytest.LogCaptureFixture"
) -> None:
    """The log names the refused word as typed, not as its encoded letter codes."""
    game = wordle.Wordle(build_mini_launcher(tmp_path))

    with caplog.at_level(logging.WARNING, logger=wordle.logger.name):
        _ = game.submit_guess_and_pattern(encode(DISJOINT_GUESS), ALL_EXACT)

    assert [record.getMessage() for record in caplog.records] == ["Word vwxyz is not allowed"]


def test_submit_guess_and_pattern_rejects_invalid_pattern(tmp_path: "pathlib.Path") -> None:
    """Feedback digits outside the three values are refused."""
    launcher = build_mini_launcher(tmp_path)
    game = wordle.Wordle(launcher)

    assert game.submit_guess_and_pattern(min(launcher.words), NOT_A_PATTERN) is None


def test_submit_guess_and_pattern_impossible_combo_keeps_pool(tmp_path: "pathlib.Path") -> None:
    """A pattern no candidate produces is refused and the pool left as it was.

    Committing the empty pool used to break the session for good: every later
    guess, even a corrected one, then found no candidate.
    """
    launcher = build_mini_launcher(tmp_path)
    game = wordle.Wordle(launcher)
    pool_before = game.pool_words.copy()
    guess = min(launcher.words)
    # 20 words produce at most 20 of the 3**5 patterns: some pattern is impossible.
    produced = {computing.compute_pattern(guess=guess, word=word) for word in launcher.words}
    impossible = min(
        tuple(int(status) for status in candidate)
        for candidate in statics.pattern_permutations(5)
        if tuple(int(status) for status in candidate) not in produced
    )

    assert game.submit_guess_and_pattern(guess, impossible) is None
    assert game.pool_words == pool_before


def test_best_guesses_escapes_same_family_trap(tmp_path: "pathlib.Path") -> None:
    """An outsider splitting a same-family pool beats every family member.

    Pool-only guessing removes one family member per guess (they all give each
    other the same feedback); the full-dictionary fallback, under its size
    threshold, finds the word testing several differing letters at once. Seen in
    a real self-play failure (wight/tight/night/might/fight).
    """
    game = wordle.Wordle(_launcher_for(tmp_path, FAMILY_TRAP_WORDS))
    family = [encode(word) for word in FAMILY_TRAP_WORDS[:4]]
    shared_pattern = computing.compute_pattern(guess=family[0], word=family[1])

    result = game.submit_guess_and_pattern(family[0], shared_pattern)

    assert result is not None
    assert 1 < len(game.pool_words) <= wordle.FULL_SCAN_POOL_THRESHOLD
    best_guess, best_guess_entropy = game.best_guesses[0]
    assert best_guess == encode(FAMILY_BREAKER)
    assert best_guess_entropy > max(entropy_value for _, entropy_value in result)


def test_best_guesses_falls_back_to_pool_above_size_threshold(tmp_path: "pathlib.Path") -> None:
    """Above the threshold, the best guesses are the pool-only ranking (no full scan)."""
    words = [
        "".join(letters)
        for letters in itertools.islice(itertools.permutations("abcdefghij", 5), LARGE_POOL_SIZE)
    ]
    game = wordle.Wordle(_launcher_for(tmp_path, [*words, DISJOINT_GUESS]))
    guess = encode(DISJOINT_GUESS)
    pattern = computing.compute_pattern(guess=guess, word=min(game.pool_words - {guess}))

    result = game.submit_guess_and_pattern(guess, pattern)

    assert len(game.pool_words) == LARGE_POOL_SIZE
    assert game.best_guesses == result


def test_submit_guess_and_pattern_all_exact_leaves_the_guess(tmp_path: "pathlib.Path") -> None:
    """An all-green pattern narrows the pool to the guess instead of emptying it."""
    game = wordle.Wordle(build_mini_launcher(tmp_path))
    guess = min(game.pool_words)

    result = game.submit_guess_and_pattern(guess, ALL_EXACT)

    assert result == [(guess, 0.0)]
    assert game.pool_words == {guess}
    assert game.best_guesses == [(guess, 0.0)]


def test_best_guesses_break_ties_pool_first_then_alphabetically(tmp_path: "pathlib.Path") -> None:
    """Equal-entropy guesses rank pool members first, then alphabetically, deterministically."""
    game = wordle.Wordle(_launcher_for(tmp_path, TIE_DICTIONARY))
    pattern = computing.compute_pattern(encode(TIE_GUESS), encode(TIE_ANSWER))

    result = game.submit_guess_and_pattern(encode(TIE_GUESS), pattern)

    assert result == [(encode("aabbc"), 1.0), (encode("aabbd"), 1.0)]
    assert game.best_guesses == [
        (encode("aabbc"), 1.0),
        (encode("aabbd"), 1.0),
        (encode("cxxxx"), 1.0),
        (encode("xxxxd"), 1.0),
        (encode("aabbe"), 0.0),
        (encode("qqqqq"), 0.0),
    ]
