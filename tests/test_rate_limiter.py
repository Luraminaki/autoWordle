#!/usr/bin/env python3
"""Unit tests for `autoWordle.app.rate_limiter.RateLimiter`."""

import time

import pytest

from autoWordle.app import rate_limiter
from tests.support import FakeClock

#: A client address used as the limiter key.
CLIENT_A = "client-a"
#: Another client.
CLIENT_B = "client-b"
#: Window of the limiters in these tests.
WINDOW_SECONDS = 10.0
#: A step past the window: every earlier hit has left it.
PAST_WINDOW = WINDOW_SECONDS + 0.1
#: A step inside the window.
INSIDE_WINDOW = WINDOW_SECONDS - 1.0
#: Hits allowed per window, comfortably above what the sweep tests make.
ROOMY_LIMIT = 5


def _tracked_keys(limiter: rate_limiter.RateLimiter) -> set[str]:
    """List the keys the limiter still holds hits for.

    The sweep exists only to bound memory: nothing public observes it, so this
    reads the private table on purpose.

    Args:
        limiter (rate_limiter.RateLimiter): The limiter.

    Returns:
        set[str]: Its tracked keys.
    """
    return set(limiter._hits)  # pyright: ignore[reportPrivateUsage]  # pylint: disable=protected-access  # see docstring


@pytest.fixture(name="monotonic")
def monotonic_fixture(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Replace `time.monotonic` (the limiter's clock) with one that only moves when told.

    Args:
        monkeypatch (pytest.MonkeyPatch): Restores the real clock afterwards.

    Returns:
        FakeClock: The clock to advance.
    """
    fake = FakeClock()
    monkeypatch.setattr(time, "monotonic", fake)
    return fake


def test_allow_under_limit_returns_true() -> None:
    """Every hit up to the limit is allowed."""
    limiter = rate_limiter.RateLimiter(limit=3, window_seconds=WINDOW_SECONDS)

    assert [limiter.allow(CLIENT_A) for _ in range(3)] == [True, True, True]


def test_allow_blocks_once_limit_reached() -> None:
    """The hit past the limit is refused."""
    limiter = rate_limiter.RateLimiter(limit=2, window_seconds=WINDOW_SECONDS)

    assert [limiter.allow(CLIENT_A) for _ in range(3)] == [True, True, False]


def test_allow_tracks_keys_independently() -> None:
    """Each key has its own budget."""
    limiter = rate_limiter.RateLimiter(limit=1, window_seconds=WINDOW_SECONDS)

    assert [limiter.allow(key) for key in (CLIENT_A, CLIENT_B, CLIENT_A, CLIENT_B)] == [
        True,
        True,
        False,
        False,
    ]


def test_allow_window_slides(monotonic: FakeClock) -> None:
    """Once the window has passed, the key is allowed again."""
    limiter = rate_limiter.RateLimiter(limit=1, window_seconds=WINDOW_SECONDS)
    first = limiter.allow(CLIENT_A)
    refused = limiter.allow(CLIENT_A)

    monotonic.advance(PAST_WINDOW)

    assert (first, refused, limiter.allow(CLIENT_A)) == (True, False, True)


def test_abandoned_keys_are_swept_after_a_window(monotonic: FakeClock) -> None:
    """A key that never comes back is dropped, triggered by another key's request.

    It used to stay in memory for the life of the process.
    """
    limiter = rate_limiter.RateLimiter(limit=ROOMY_LIMIT, window_seconds=WINDOW_SECONDS)
    _ = limiter.allow(CLIENT_A)

    monotonic.advance(PAST_WINDOW)
    _ = limiter.allow(CLIENT_B)

    assert _tracked_keys(limiter) == {CLIENT_B}


def test_sweep_does_not_remove_keys_still_within_their_window(monotonic: FakeClock) -> None:
    """A sweep keeps a key whose latest hit is recent, even if its first one is old."""
    limiter = rate_limiter.RateLimiter(limit=ROOMY_LIMIT, window_seconds=WINDOW_SECONDS)
    _ = limiter.allow(CLIENT_A)
    monotonic.advance(INSIDE_WINDOW)
    _ = limiter.allow(CLIENT_A)

    monotonic.advance(PAST_WINDOW - INSIDE_WINDOW)
    _ = limiter.allow(CLIENT_B)

    assert _tracked_keys(limiter) == {CLIENT_A, CLIENT_B}


#: Keys a capped limiter tracks in the cap tests.
SMALL_KEY_CAP = 1


def test_a_full_limiter_refuses_new_callers_until_the_sweep_frees_idle_ones(
    monotonic: FakeClock,
) -> None:
    """Past `max_keys` callers, a new one is refused (memory stays bounded) until a sweep."""
    limiter = rate_limiter.RateLimiter(
        limit=ROOMY_LIMIT, window_seconds=WINDOW_SECONDS, max_keys=SMALL_KEY_CAP
    )
    assert limiter.allow(CLIENT_A)

    refused = limiter.allow(CLIENT_B)
    known_caller = limiter.allow(CLIENT_A)
    monotonic.advance(PAST_WINDOW)  # CLIENT_A idle for a whole window: swept on the next call

    assert (refused, known_caller, limiter.allow(CLIENT_B)) == (False, True, True)
    assert _tracked_keys(limiter) == {CLIENT_B}
