#!/usr/bin/env python3
"""Tests for `autoWordle.legacy.legacy_compendium`.

The running app no longer calls these (see the module's docstring):
`build_pattern_compendium` stays the brute-force reference oracle of
`vectorized_compendium`, so it is kept honest here.
"""

from autoWordle.legacy import legacy_compendium

#: Five encoded words sharing no letter.
DISJOINT_WORDS = {
    (1, 2, 3, 4, 5),
    (6, 7, 8, 9, 10),
    (11, 12, 13, 14, 15),
    (16, 17, 18, 19, 20),
    (21, 22, 23, 24, 25),
}
#: Four encoded words, two letters shared between pairs.
OVERLAPPING_WORDS = {(1, 2, 3, 4, 5), (6, 7, 8, 9, 10), (1, 7, 3, 9, 5), (6, 2, 8, 4, 10)}


def test_build_pattern_compendium_pairs_every_word_with_every_other() -> None:
    """Every ordered pair of distinct words appears once: n * (n - 1) pairs."""
    compendium = legacy_compendium.build_pattern_compendium(DISJOINT_WORDS)

    assert sum(len(pairs) for pairs in compendium.values()) == 5 * 4


def test_compute_words_information_is_sorted_and_complete() -> None:
    """Every word is ranked once, best entropy first."""
    compendium = legacy_compendium.build_pattern_compendium(OVERLAPPING_WORDS)

    info = legacy_compendium.compute_words_information(OVERLAPPING_WORDS, compendium, threads=1)

    assert {word for word, _ in info} == OVERLAPPING_WORDS
    # Each word gets a distinct pattern from each of the 3 others, out of 4: 3 * 1/4 * 2 bits.
    assert [value for _, value in info] == [1.5, 1.5, 1.5, 1.5]
