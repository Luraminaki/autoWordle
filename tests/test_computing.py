#!/usr/bin/env python3
"""Tests for `autoWordle.modules.computing`."""

from autoWordle.modules import computing
from tests.support import EXACT, MISPLACED, MISS

#: An encoded word with five distinct letters.
DISTINCT = (1, 2, 3, 4, 5)


def test_compute_pattern_exact_match() -> None:
    """A word against itself is all exact."""
    assert computing.compute_pattern(guess=DISTINCT, word=DISTINCT) == (EXACT,) * 5


def test_compute_pattern_no_overlap() -> None:
    """No shared letter is all miss."""
    assert computing.compute_pattern(guess=(6, 7, 8, 9, 10), word=DISTINCT) == (MISS,) * 5


def test_compute_pattern_duplicate_letter_not_overcounted() -> None:
    """A guess letter repeated once more than in the answer: only the exact copy counts."""
    guess = (1, 1, 6, 7, 8)

    assert computing.compute_pattern(guess=guess, word=DISTINCT) == (EXACT, MISS, MISS, MISS, MISS)


def test_compute_pattern_duplicate_letter_misplaced() -> None:
    """With the answer holding the letter twice, the guess's second copy is misplaced."""
    word = (1, 1, 2, 3, 4)
    guess = (1, 5, 1, 6, 7)

    assert computing.compute_pattern(guess=guess, word=word) == (EXACT, MISS, MISPLACED, MISS, MISS)


def test_compute_pattern_misplaced_survives_later_exact_match_on_same_letter() -> None:
    """Exacts are matched first, so a leftover copy still makes a later guess letter misplaced.

    guess "jelly" vs answer "allay": the first `l` of `jelly` is exact; its second `l`
    must use `allay`'s other, still unmatched `l`. A left-to-right implementation
    spends that `l` before learning index 2 is exact and reports a miss instead.
    """
    guess = (19, 14, 21, 21, 34)
    word = (10, 21, 21, 10, 34)

    assert computing.compute_pattern(guess=guess, word=word) == (
        MISS,
        MISS,
        EXACT,
        MISPLACED,
        EXACT,
    )


def test_build_letter_extractor_splits_included_and_excluded_letters() -> None:
    """Exact and misplaced letters are known present (at least once); misses are excluded."""
    extractor = computing.build_letter_extractor(DISTINCT, (EXACT, MISS, MISPLACED, MISS, EXACT))

    assert extractor.incl == {1: 1, 3: 1, 5: 1}
    assert extractor.excl == {2: 1, 4: 1}


def test_build_letter_extractor_counts_a_repeated_non_grey_letter() -> None:
    """A letter both exact and misplaced in one guess is known present at least twice."""
    guess = (1, 1, 2, 3, 4)

    extractor = computing.build_letter_extractor(guess, (EXACT, MISPLACED, MISS, MISS, MISS))

    assert extractor.incl == {1: 2}
    assert extractor.excl == {2: 1, 3: 1, 4: 1}


def test_update_letter_extractor_keeps_the_highest_count_not_the_sum() -> None:
    """Two guesses each showing "at least one" of a letter mean one, not two; a higher bound wins.

    Each guess re-derives an independent lower bound on the same letter count.
    """
    one = computing.LetterExtractor(incl={1: 1})
    two = computing.LetterExtractor(incl={1: 2})

    assert computing.update_letter_extractor(computing.LetterExtractor(incl={1: 1}), one).incl == {
        1: 1
    }
    assert computing.update_letter_extractor(computing.LetterExtractor(incl={1: 1}), two).incl == {
        1: 2
    }
    assert computing.update_letter_extractor(computing.LetterExtractor(incl={1: 2}), one).incl == {
        1: 2
    }


def test_update_letter_extractor_merges_new_letters() -> None:
    """Letters only the new guess knows about are added, included and excluded alike."""
    new = computing.build_letter_extractor(DISTINCT, (EXACT, MISS, MISPLACED, MISS, EXACT))

    merged = computing.update_letter_extractor(computing.LetterExtractor(incl={1: 1}), new)

    assert merged.incl == {1: 1, 3: 1, 5: 1}
    assert merged.excl == {2: 1, 4: 1}


def test_gather_pool_letters_detects_dupes() -> None:
    """Only letters repeated within a word get a dupes entry, not that word's other letters."""
    pool = [((1, 1, 2, 3, 4), 1.0), ((5, 6, 7, 8, 9), 1.0)]

    pool_letters, dupes = computing.gather_pool_letters(pool)

    assert pool_letters == {1, 2, 3, 4, 5, 6, 7, 8, 9}
    assert dupes == {1: 2}
