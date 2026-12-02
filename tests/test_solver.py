#!/usr/bin/env python3
"""Tests for `autoWordle.modules.solver`, checked against an independent rules-based oracle."""

import itertools
import math
import os
from collections import Counter

import numpy as np
import pytest

from autoWordle.modules import computing, solver, statics
from tests.support import ENTROPY_TOLERANCE

#: Letter offset of the `word_codec` encoding (`ord("a") - 10`); only `LangLauncher` instances
#: carry it, there is no module constant to import.
SHIFT = ord("a") - 10
#: Small alphabet with repeats: every length-5 word over it covers all duplicate-letter shapes.
ORACLE_ALPHABET = "abc"
#: Word length of the exhaustive oracle sweep.
ORACLE_LENGTH = 5
#: Feedback emoji, spelled out so the oracle does not reuse `statics` mappings.
GREEN = "🟩"
#: See `GREEN`.
YELLOW = "🟨"
#: See `GREEN`.
GREY = "⬛"


def oracle_feedback(guess: str, answer: str) -> str:
    """Reference Wordle feedback written from the published rules, not from the solver.

    Greens first; then each remaining guess letter, left to right, is yellow while
    the answer still has an unmatched copy of it.

    Args:
        guess (str): Guessed word.
        answer (str): Hidden word.

    Returns:
        str: One emoji per letter.
    """
    unmatched = Counter(a for g, a in zip(guess, answer, strict=True) if g != a)
    out = []
    for g, a in zip(guess, answer, strict=True):
        if g == a:
            out.append(GREEN)
        elif unmatched[g] > 0:
            unmatched[g] -= 1
            out.append(YELLOW)
        else:
            out.append(GREY)
    return "".join(out)


def oracle_entropy(guess: str, answers: list[str], include_self_match: bool = True) -> float:
    """Reference Shannon entropy (bits) of the oracle feedback of `guess` over `answers`.

    Args:
        guess (str): Guessed word.
        answers (list[str]): Equally likely answers.
        include_self_match (bool): Whether `guess` against itself counts.

    Returns:
        float: Expected information gain, probabilities over `len(answers)`.
    """
    buckets = Counter(
        oracle_feedback(guess, answer)
        for answer in answers
        if include_self_match or answer != guess
    )
    return -sum(size / len(answers) * math.log2(size / len(answers)) for size in buckets.values())


def encode(word: str) -> computing.Tord:
    """Encode a word like `word_codec.get_words_list` does.

    Args:
        word (str): Lowercase word.

    Returns:
        computing.Tord: Shifted-ordinal tuple.
    """
    return tuple(ord(letter) - SHIFT for letter in word)


def decode_code(code: int, word_length: int) -> str:
    """Render a `solver.pattern_codes` code as feedback emoji.

    Args:
        code (int): Base-3 pattern code.
        word_length (int): Number of letters.

    Returns:
        str: One emoji per letter.
    """
    digits = []
    for _ in range(word_length):
        code, digit = divmod(code, 3)
        digits.append((GREY, YELLOW, GREEN)[digit])
    return "".join(reversed(digits))


def oracle_words() -> list[str]:
    """Every word of `ORACLE_LENGTH` letters over `ORACLE_ALPHABET`.

    Returns:
        list[str]: The words, in lexicographic order.
    """
    return ["".join(p) for p in itertools.product(ORACLE_ALPHABET, repeat=ORACLE_LENGTH)]


@pytest.mark.parametrize(
    ("guess", "answer", "expected"),
    [
        ("speed", "abide", "⬛⬛🟨⬛🟨"),
        ("eerie", "speed", "🟨🟨⬛⬛⬛"),
        ("jelly", "allay", "⬛⬛🟩🟨🟩"),
        ("llama", "hello", "🟨🟨⬛⬛⬛"),
        ("abbey", "kebab", "🟨🟨🟩🟨⬛"),
    ],
)
def test_pattern_codes_repeated_letters(guess: str, answer: str, expected: str) -> None:
    """Hand-checked repeated-letter cases agree for the matrix code and `compute_pattern`."""
    codes = solver.pattern_codes(
        solver.encode_words([encode(guess)]), solver.encode_words([encode(answer)])
    )

    assert decode_code(int(codes[0, 0]), len(guess)) == expected
    assert (
        statics.pattern_to_emoji(computing.compute_pattern(encode(guess), encode(answer)))
        == expected
    )


def test_pattern_codes_match_oracle_exhaustively() -> None:
    """Every guess/answer pair over a 3-letter alphabet agrees with the oracle."""
    words = oracle_words()
    encoded = solver.encode_words([encode(word) for word in words])

    codes = solver.pattern_codes(encoded, encoded)

    for (gi, guess), (ai, answer) in itertools.product(enumerate(words), repeat=2):
        assert decode_code(int(codes[gi, ai]), ORACLE_LENGTH) == oracle_feedback(guess, answer)


def test_pattern_code_matches_pattern_codes() -> None:
    """A `Tord` pattern converts to the code the matrix produces for it."""
    guess, answer = encode("jelly"), encode("allay")
    codes = solver.pattern_codes(solver.encode_words([guess]), solver.encode_words([answer]))

    assert solver.pattern_code(computing.compute_pattern(guess, answer)) == int(codes[0, 0])


def test_all_exact_code_is_a_word_against_itself() -> None:
    """The all-EXACT code is what a word produces against itself."""
    word = encode("speed")
    codes = solver.pattern_codes(solver.encode_words([word]), solver.encode_words([word]))

    assert solver.all_exact_code(len(word)) == int(codes[0, 0]) == 242


def test_narrow_pool_matches_oracle() -> None:
    """Narrowing keeps exactly the words giving the same oracle feedback."""
    words = oracle_words()
    pool = {encode(word) for word in words}

    for guess, answer in [("aabbc", "cabba"), ("abcab", "bbbbb"), ("ccccc", "abcab")]:
        expected = {
            encode(word)
            for word in words
            if oracle_feedback(guess, word) == oracle_feedback(guess, answer)
        }
        pattern = computing.compute_pattern(encode(guess), encode(answer))

        assert solver.narrow_pool(pool, encode(guess), pattern) == expected


def test_narrow_pool_all_exact_keeps_only_the_guess() -> None:
    """An all-green pattern leaves the guess itself as the only candidate."""
    pool = {encode(word) for word in ("crane", "crate", "slate")}
    guess = encode("crane")

    assert solver.narrow_pool(pool, guess, computing.compute_pattern(guess, guess)) == {guess}


def test_narrow_pool_empty_pool() -> None:
    """Narrowing an empty pool gives an empty pool."""
    guess = encode("crane")

    assert solver.narrow_pool(set(), guess, computing.compute_pattern(guess, guess)) == set()


@pytest.mark.parametrize("include_self_match", [True, False])
def test_rank_by_entropy_matches_oracle(include_self_match: bool) -> None:
    """Entropies match the oracle's, with and without the self match."""
    guesses = ["aabbc", "abcab", "ccccc", "bacca"]
    answers = ["abcab", "bbbbb", "cabba", "aabbc", "ccbaa"]

    ranking = solver.rank_by_entropy(
        [encode(word) for word in guesses],
        {encode(word) for word in answers},
        include_self_match=include_self_match,
    )

    assert len(ranking) == len(guesses)
    for word, entropy in ranking:
        guess = "".join(chr(letter + SHIFT) for letter in word)
        expected = oracle_entropy(guess, answers, include_self_match)
        assert entropy == pytest.approx(expected, abs=ENTROPY_TOLERANCE)


def test_rank_by_entropy_breaks_ties_pool_first_then_alphabetically() -> None:
    """Equal entropies rank pool members first, then alphabetically."""
    # Against {aabbc, aabbd}, every one of these guesses splits the pool in two
    # (1 bit): the pool members must come first, then the rest, alphabetically.
    pool = {encode("aabbd"), encode("aabbc")}
    guesses = [encode(word) for word in ("xxxxd", "aabbd", "cxxxx", "aabbc")]

    ranking = solver.rank_by_entropy(guesses, pool)

    assert [word for word, _ in ranking] == [
        encode("aabbc"),
        encode("aabbd"),
        encode("cxxxx"),
        encode("xxxxd"),
    ]
    assert {entropy for _, entropy in ranking} == {1.0}


def test_rank_by_entropy_ties_are_bit_identical() -> None:
    """Guesses with the same bucket sizes get exactly the same entropy."""
    # Same bucket sizes (2 + 1 + 1) reached through different patterns: the
    # summation order must not let floating-point rounding break the tie.
    answers = {encode(word) for word in ("abcab", "bbbbb", "cabba", "ccbaa")}
    guesses = [encode(word) for word in oracle_words()]

    ranking = solver.rank_by_entropy(guesses, answers)
    by_buckets: dict[tuple[int, ...], set[float]] = {}
    for word, entropy in ranking:
        guess = "".join(chr(letter + SHIFT) for letter in word)
        sizes = Counter(oracle_feedback(guess, "".join(chr(c + SHIFT) for c in a)) for a in answers)
        by_buckets.setdefault(tuple(sorted(sizes.values())), set()).add(entropy)

    assert all(len(entropies) == 1 for entropies in by_buckets.values())


def test_rank_by_entropy_chunks_give_the_same_result(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chunking the guesses does not change the ranking."""
    guesses = [encode(word) for word in oracle_words()]
    answers = set(guesses)
    whole = solver.rank_by_entropy(guesses, answers)

    # One guess row per chunk: exercises the chunk loop's boundaries.
    monkeypatch.setattr(solver, "_CHUNK_PAIRS", 1)

    assert solver.rank_by_entropy(guesses, answers) == whole


def test_rank_by_entropy_reports_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    """The progress callback fires after each chunk, ending at 100%."""
    monkeypatch.setattr(solver, "PROGRESS_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(solver, "_CHUNK_PAIRS", 1)
    guesses = [encode(word) for word in ("aabbc", "abcab", "ccccc")]
    calls: list[tuple[float, float]] = []

    _ = solver.rank_by_entropy(
        guesses, set(guesses), progress_callback=lambda done, eta: calls.append((done, eta))
    )

    assert [done for done, _ in calls] == pytest.approx([1 / 3, 2 / 3, 1.0])
    assert all(eta >= 0.0 for _, eta in calls)


def test_rank_by_entropy_empty_inputs() -> None:
    """Nothing to rank, or nothing to rank against, gives an empty ranking."""
    word = encode("crane")

    assert solver.rank_by_entropy([], {word}) == []
    assert solver.rank_by_entropy([word], set()) == []


def test_sort_by_entropy_orders_entropy_then_pool_then_alphabet() -> None:
    """Ordering: entropy descending, pool members first, then alphabetical."""
    pool = {encode("zzzzz")}
    ranking = [
        (encode("bbbbb"), 1.0),
        (encode("zzzzz"), 1.0),
        (encode("aaaaa"), 1.0),
        (encode("ccccc"), 2.0),
    ]

    assert solver.sort_by_entropy(ranking, pool) == [
        (encode("ccccc"), 2.0),
        (encode("zzzzz"), 1.0),
        (encode("aaaaa"), 1.0),
        (encode("bbbbb"), 1.0),
    ]


def test_encode_words_shape() -> None:
    """Words stack into one int16 row each."""
    encoded = solver.encode_words([encode("crane"), encode("slate")])

    assert encoded.shape == (2, 5)
    assert encoded.dtype == np.int16


def test_pattern_codes_are_int32_up_to_the_longest_supported_word() -> None:
    """Codes stay int32 (they used to widen to int64), and the longest word's all-EXACT fits."""
    word = tuple(range(10, 10 + statics.MAX_SUPPORTED_WORD_LENGTH))
    encoded = solver.encode_words([word])

    codes = solver.pattern_codes(encoded, encoded)

    assert codes.dtype == np.int32
    assert int(codes[0, 0]) == solver.all_exact_code(statics.MAX_SUPPORTED_WORD_LENGTH)


class _RecordingSlot:
    """Stands in for the ranking semaphore, recording whether a slot is held."""

    def __init__(self) -> None:
        """Start with no slot held."""
        self.held: bool = False

    def __enter__(self) -> None:
        """Take the slot."""
        self.held = True

    def __exit__(self, *_exc: object) -> None:
        """Give the slot back.

        Args:
            *_exc (object): Ignored exception details.
        """
        self.held = False


def test_rank_by_entropy_computes_only_while_holding_a_ranking_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every pattern matrix of a ranking is computed inside the concurrency bound."""
    slot = _RecordingSlot()
    monkeypatch.setattr(solver.RANKING_SLOTS, "semaphore", slot)
    real_pattern_codes = solver.pattern_codes
    held_while_computing: list[bool] = []

    def recording_pattern_codes(guesses: np.ndarray, targets: np.ndarray) -> np.ndarray:
        """Record whether the slot is held, then compute as usual.

        Args:
            guesses (np.ndarray): Guesses, encoded.
            targets (np.ndarray): Targets, encoded.

        Returns:
            np.ndarray: The real pattern codes.
        """
        held_while_computing.append(slot.held)
        return real_pattern_codes(guesses, targets)

    monkeypatch.setattr(solver, "pattern_codes", recording_pattern_codes)

    ranking = solver.rank_by_entropy([encode("crane")], {encode("crane"), encode("slate")})

    assert len(ranking) == 1
    assert held_while_computing == [True]
    assert slot.held is False


def test_ranking_slots_follow_the_usable_cpus(monkeypatch: pytest.MonkeyPatch) -> None:
    """One slot per CPU in the affinity mask, else per CPU, and never zero."""
    monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: {0, 1, 2}, raising=False)
    assert solver.ranking_slots() == 3

    monkeypatch.delattr(os, "sched_getaffinity", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert solver.ranking_slots() == 1
