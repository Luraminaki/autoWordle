#!/usr/bin/env python3
"""In-memory sliding-window rate limiter, keyed by an arbitrary string (client IP in practice).

Deliberately per-process, unlike `session_store.py`/`precompute_store.py`'s
SQLite-backed stores: a rate limiter's job is blunting abusive bursts, not
metering an exact global quota, so each `uvicorn` worker enforcing its own
independent budget is an acceptable trade for staying dependency-free and
avoiding a disk write on every single request. Running multiple workers
means the *effective* limit is `limit * worker_count`, not a hard cross-worker
guarantee - fine for this project's scale.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import logging
import time
from collections import deque
from threading import Lock

logger = logging.getLogger(__name__)

#: Most callers tracked at once: past it, a new caller is refused until some go idle.
#: Bounds the memory a flood of distinct addresses can take (a few MB at this size).
MAX_TRACKED_KEYS = 10_000


class RateLimiter:
    """A per-key sliding-window request rate limiter."""

    def __init__(self, limit: int, window_seconds: float, max_keys: int = MAX_TRACKED_KEYS) -> None:
        """Configure the limiter.

        Args:
            limit (int): Maximum allowed hits per key within `window_seconds`.
            window_seconds (float): Sliding window size, in seconds. Measured on
                the monotonic clock, so a wall-clock step (NTP, manual change) can neither
                lock a client out nor reset its budget.
            max_keys (int): Most keys tracked at once (see `MAX_TRACKED_KEYS`).
        """
        self.limit: int = limit
        self.window_seconds: float = window_seconds
        self.max_keys: int = max_keys
        self.lock: Lock = Lock()
        self._hits: dict[str, deque[float]] = {}
        self._last_sweep: float = time.monotonic()
        # Whether "full" was logged since the last sweep: once per window, not per request.
        self._full_logged: bool = False

    def allow(self, key: str) -> bool:
        """Record a hit for `key` and report whether it's within the limit.

        Args:
            key (str): Identifies the caller (typically a client IP).

        Returns:
            bool: `True` if this hit is allowed (and is now recorded),
            `False` if `key` is already at its limit within the window, or is
            new while `max_keys` callers are tracked (the hit is not recorded).
        """
        now = time.monotonic()

        with self.lock:
            self._sweep_if_due(now)

            # Until the next sweep frees the idle keys: O(1) per request, even under a flood.
            if key not in self._hits and len(self._hits) >= self.max_keys:
                if not self._full_logged:
                    logger.warning(
                        "Rate limiter full (%d callers): refusing new ones", self.max_keys
                    )
                    self._full_logged = True
                return False

            hits = self._hits.setdefault(key, deque())
            while hits and (now - hits[0]) > self.window_seconds:
                _ = hits.popleft()

            if len(hits) >= self.limit:
                return False

            hits.append(now)
            return True

    def _sweep_if_due(self, now: float) -> None:
        """Drop entries for keys that haven't made a request in over a window.

        A key's deque is only ever trimmed when *that same key* is looked up
        again in `allow()` - a key that stops making requests entirely (the
        common case for a rate limiter: most callers hit it once and never
        return) is never looked up again to trigger that, so without this,
        `self._hits` would grow by one permanent entry per distinct key ever
        seen, for the life of the process. Runs at most once per
        `window_seconds`, amortizing the O(total keys) sweep cost instead of
        paying it on every single call. Caller must already hold `self.lock`.

        Args:
            now (float): The current monotonic time.
        """
        if (now - self._last_sweep) < self.window_seconds:
            return

        stale_keys = [
            key
            for key, hits in self._hits.items()
            if not hits or (now - hits[-1]) > self.window_seconds
        ]
        for key in stale_keys:
            del self._hits[key]

        self._last_sweep = now
        self._full_logged = False
