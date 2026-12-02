#!/usr/bin/env python3
"""Tests for `autoWordle.modules.statics`."""

import itertools

from autoWordle.modules import statics

#: Every feedback digit, in `StatusLetter` order.
STATUS_DIGITS = [status.value for status in statics.StatusLetter]
#: Number of feedback values a letter can get.
STATUS_COUNT = 3


def test_pattern_to_emoji_known_values() -> None:
    """Each feedback digit maps to its emoji, in order."""
    pattern = (
        statics.StatusLetter.EXACT.value,
        statics.StatusLetter.MISS.value,
        statics.StatusLetter.MISPLACED.value,
        statics.StatusLetter.MISS.value,
        statics.StatusLetter.MISS.value,
    )

    assert statics.pattern_to_emoji(pattern) == "🟩⬛🟨⬛⬛"


def test_emoji_to_pattern_known_values() -> None:
    """Each emoji maps back to its feedback digit."""
    assert statics.emoji_to_pattern("🟩⬛🟨⬛⬛") == "31211"


def test_pattern_emoji_round_trip() -> None:
    """Every 5-letter pattern survives the emoji round trip."""
    for pattern in itertools.product(STATUS_DIGITS, repeat=5):
        emoji = statics.pattern_to_emoji(pattern)

        assert tuple(int(digit) for digit in statics.emoji_to_pattern(emoji)) == pattern


def test_pattern_permutations_count() -> None:
    """There is one pattern per combination of the three feedback values."""
    assert len(statics.pattern_permutations(5)) == STATUS_COUNT**5


def test_pattern_emoji_lists_the_three_feedback_emoji() -> None:
    """The API's pattern validation accepts exactly these three characters."""
    assert statics.PATTERN_EMOJI == "⬛🟨🟩"


def test_game_mode_is_plain_string() -> None:
    """Game modes cross the API as their own names."""
    assert statics.GameMode.GAME_MODE_PLAY == "GAME_MODE_PLAY"
    assert statics.GameMode.GAME_MODE_PLAY.value == statics.GameMode.GAME_MODE_PLAY.name


def test_status_function_is_plain_string() -> None:
    """Response statuses cross the API as their own names."""
    assert statics.StatusFunction.SUCCESS == "SUCCESS"
    assert statics.StatusFunction.SUCCESS.value == statics.StatusFunction.SUCCESS.name
