#!/usr/bin/env python3
"""Word-list loading, int-packing codec, and CSV sidecar I/O.

Pure, stateless utility functions with no dependency on `LangLauncher` or any
other class state - split out from `helpers` so the low-level word-list/file
mechanics stay separate from the higher-level per-language orchestration.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import collections
import csv
import logging
import os
import threading
from typing import TYPE_CHECKING

import unidecode

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

    from autoWordle.modules.computing import Tord, WordsInformation

logger = logging.getLogger(__name__)

#: Offset subtracted from a letter's ordinal to encode it: `a` becomes 10, `z` 35, so every
#: letter packs as two decimal digits (see `tord_to_int`).
LETTER_SHIFT = ord("a") - 10


def tord_from_int(txt: int, word_length: int, units: int = 100) -> "Tord":
    """Unpack a base-`units`-encoded int back into a shifted-ordinal word tuple.

    Args:
        txt (int): Packed integer, as produced by `tord_to_int`.
        word_length (int): Number of letters to unpack.
        units (int): Base used for packing (matches the base used in `tord_to_int`).

    Returns:
        Tord: Decoded shifted-ordinal word.
    """
    res = [0] * word_length

    for cptr in range(-1, -word_length - 1, -1):
        res[cptr] = txt % units
        txt = txt // units

    return tuple(res)


def tord_to_int(tord: "Tord", units: int = 100) -> int:
    """Pack a shifted-ordinal word tuple into a single base-`units` int.

    Args:
        tord (Tord): Shifted-ordinal word.
        units (int): Base to pack with (100 comfortably fits any single shifted ordinal digit-pair).

    Returns:
        int: Packed integer.
    """
    acc = 0

    for ord_letter in tord:
        acc = (acc * units) + ord_letter

    return acc


def _normalized_words(path: "pathlib.Path") -> "Iterator[str]":
    """Yield every entry of a word list file, normalized, that is made of letters only.

    Accents are stripped and case folded, so `get_words_list` and
    `count_words_by_length` agree on what counts as a word.

    Args:
        path (pathlib.Path): Newline-delimited word list file.

    Yields:
        str: Each lowercase, ASCII-only, letters-only entry, in file order.
    """
    if not path.is_file():
        logger.warning("Invalid path for file %s", path)
        return

    with path.open("r", encoding="utf-8") as fp:
        for line in fp:
            word = unidecode.unidecode(line.strip()).lower()
            if word.isalpha():
                yield word


def get_words_list(path: "pathlib.Path", word_length: int, shift: int) -> set["Tord"]:
    """Load every `word_length`-letter word from a word list file.

    Args:
        path (pathlib.Path): Newline-delimited word list file.
        word_length (int): Word length to filter to.
        shift (int): Ordinal shift applied when encoding letters.

    Returns:
        set[Tord]: Distinct matching words, as shifted-ordinal tuples (empty if the
        file is missing).
    """
    return {
        tuple(ord(letter) - shift for letter in word)
        for word in _normalized_words(path)
        if len(word) == word_length
    }


def count_words_by_length(path: "pathlib.Path") -> dict[int, int]:
    """Count a word list file's words of each length.

    Counts entries, not distinct words: a set of every word would cost about
    10 MB at startup for the 90k-word `fr.txt`, against nothing for this count,
    and the bundled lists have no duplicate (`get_words_list` dedups anyway).

    Args:
        path (pathlib.Path): Newline-delimited word list file.

    Returns:
        dict[int, int]: How many words of each length (empty if the file is missing).
    """
    return dict(collections.Counter(len(word) for word in _normalized_words(path)))


def get_data_paths(
    words_file: "pathlib.Path", word_length: int
) -> tuple["pathlib.Path", "pathlib.Path"]:
    """Derive this word list's precomputed sidecar file paths for a given word length.

    Args:
        words_file (pathlib.Path): Source word list file.
        word_length (int): Word length these sidecars are precomputed for.

    Returns:
        tuple[pathlib.Path, pathlib.Path]: `(cache_file, words_information_file)`.
    """
    # `with_name`, not a string replace over the whole path: the file name can
    # also occur in a parent directory's name (e.g. `en.txt/en.txt`).
    cache_file = words_file.expanduser().with_name(
        f"{words_file.stem}_{word_length}_compendium.sqlite"
    )
    words_information_file = words_file.expanduser().with_name(
        f"{words_file.stem}_{word_length}_info.csv"
    )

    return cache_file, words_information_file


def save_words_information(
    path: "pathlib.Path", words_information: "WordsInformation", shift: int
) -> None:
    """Persist an entropy ranking to a CSV sidecar file, atomically.

    The CSV is what marks solver data as available (another worker may load it
    as soon as it exists), so it is written to a temporary file next to `path`
    and moved into place in one step: a reader never sees a partial file, and
    a crash mid-write leaves no `path` at all.

    Args:
        path (pathlib.Path): Destination CSV file (overwritten if it exists).
        words_information (WordsInformation): Words ranked by entropy.
        shift (int): Ordinal shift used to decode letters back to characters.
    """
    # One temporary file per writer: a build presumed dead (see `precompute_store`) can
    # still be writing while its replacement writes too; each must move a whole file.
    partial = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.partial")

    # `newline=''` is required by the stdlib csv module whenever it does the
    # line-ending writing itself: without it, Python's universal-newline text
    # mode also translates the `\n` inside csv.writer's own `\r\n` terminator
    # on Windows, doubling every row separator into `\r\r\n` - `csv.reader`
    # then chokes on the resulting blank rows.
    with partial.open("w", encoding="utf-8", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerows(
            ["".join(chr(letter + shift) for letter in word), entropy]
            for word, entropy in words_information
        )

    _ = partial.replace(path)


def load_words_information(path: "pathlib.Path", shift: int) -> "WordsInformation":
    """Load a previously persisted entropy ranking from a CSV sidecar file.

    Args:
        path (pathlib.Path): Source CSV file, as written by `save_words_information`.
        shift (int): Ordinal shift used to encode letters.

    Returns:
        WordsInformation: Words ranked by entropy, as persisted.
    """
    # See save_words_information's `newline=''` note - the csv module docs
    # recommend it symmetrically for reading too.
    with path.open("r", encoding="utf-8", newline="") as fp:
        reader = csv.reader(fp)
        return [
            (tuple(ord(letter) - shift for letter in word), float(entropy))
            for word, entropy in reader
        ]
