#!/usr/bin/env python3
"""Tests for `autoWordle.modules.word_codec`."""

from typing import TYPE_CHECKING

from autoWordle.modules import word_codec
from tests.support import decode, encode

if TYPE_CHECKING:
    import pathlib

#: Decimal digits per letter when packing a word into an int.
PACKING_UNITS = 100


def test_letter_shift_encodes_the_alphabet_on_two_digits() -> None:
    """`a` encodes as 10 and `z` as 35: every letter packs as exactly two decimal digits."""
    assert (encode("a"), encode("z")) == ((10,), (35,))


def test_get_words_list_filters_by_length_and_normalizes(tmp_path: "pathlib.Path") -> None:
    """Accents and case are normalized; wrong lengths and non-letters are dropped."""
    words_file = tmp_path / "words.txt"
    _ = words_file.write_text("crane\nÉtude\nabc\ntoolong\nnot-a-word\n", encoding="utf-8")

    words = word_codec.get_words_list(words_file, 5, word_codec.LETTER_SHIFT)

    assert {decode(word) for word in words} == {"crane", "etude"}


def test_get_words_list_missing_file_returns_empty(tmp_path: "pathlib.Path") -> None:
    """A missing list yields no word instead of raising."""
    assert word_codec.get_words_list(tmp_path / "missing.txt", 5, word_codec.LETTER_SHIFT) == set()


def test_count_words_by_length_counts_normalized_words_only(tmp_path: "pathlib.Path") -> None:
    """Counts come from the same normalized words `get_words_list` keeps."""
    words_file = tmp_path / "words.txt"
    _ = words_file.write_text("crane\nÉtude\nabc\ntoolong\nnot-a-word\n\n", encoding="utf-8")

    assert word_codec.count_words_by_length(words_file) == {3: 1, 5: 2, 7: 1}


def test_count_words_by_length_missing_file_returns_empty(tmp_path: "pathlib.Path") -> None:
    """A missing list has no word instead of raising."""
    assert word_codec.count_words_by_length(tmp_path / "missing.txt") == {}


def test_tord_int_round_trip() -> None:
    """Packing a word into an int and back gives the same word."""
    word = encode("crane")

    packed = word_codec.tord_to_int(word, PACKING_UNITS)

    assert packed == 1227102314
    assert word_codec.tord_from_int(packed, len(word), PACKING_UNITS) == word


def test_get_data_paths_naming_convention(tmp_path: "pathlib.Path") -> None:
    """Sidecar files sit next to the list, named after it and the word length."""
    cache_file, words_information_file = word_codec.get_data_paths(tmp_path / "wordle.txt", 5)

    assert cache_file == tmp_path / "wordle_5_compendium.sqlite"
    assert words_information_file == tmp_path / "wordle_5_info.csv"


#: What another build writing the same ranking has put in its temporary file so far.
OTHER_WRITER_CONTENT = "crane,5.8\n"


def test_save_words_information_leaves_another_writers_file_alone(
    tmp_path: "pathlib.Path",
) -> None:
    """Each writer has its own temporary file: a concurrent build's half-written one is untouched.

    Every writer used to share `<file>.partial`, so two builds of one combination (a
    restarted build next to the one presumed dead) could move each other's half files.
    """
    path = tmp_path / "info.csv"
    shared_partial = tmp_path / "info.csv.partial"
    _ = shared_partial.write_text(OTHER_WRITER_CONTENT, encoding="utf-8")
    words_information = [(encode("crane"), 5.87321), (encode("slate"), 4.12345)]

    word_codec.save_words_information(path, words_information, word_codec.LETTER_SHIFT)

    assert shared_partial.read_text(encoding="utf-8") == OTHER_WRITER_CONTENT
    assert word_codec.load_words_information(path, word_codec.LETTER_SHIFT) == words_information
    assert sorted(child.name for child in tmp_path.iterdir()) == ["info.csv", "info.csv.partial"]


def test_save_and_load_words_information_round_trip(tmp_path: "pathlib.Path") -> None:
    """A ranking written to CSV reads back identical."""
    words_information = [(encode("crane"), 5.87321), (encode("slate"), 4.12345)]
    path = tmp_path / "info.csv"

    word_codec.save_words_information(path, words_information, word_codec.LETTER_SHIFT)

    assert word_codec.load_words_information(path, word_codec.LETTER_SHIFT) == words_information
