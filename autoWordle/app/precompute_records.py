#!/usr/bin/env python3
"""Plain records `precompute_store.PrecomputeJobStore` takes and returns.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import dataclasses
import uuid
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from autoWordle.modules import statics


@dataclasses.dataclass
class PrecomputeJobStatus:
    """A single `(lang, word_length)` job's current state."""

    lang: str
    word_length: int
    status: "statics.PrecomputeStatus"
    fraction_done: float
    eta_seconds: float
    error: str
    position: int | None  # 1-indexed queue position if status is QUEUED, else None


@dataclasses.dataclass(frozen=True)
class ClaimedJob:
    """A job its holder runs: its combination and the `run_id` that proves ownership.

    Every claim of a job gets a fresh `run_id`, stored with its row: only the
    holder of the current one may report progress or end the job.
    """

    lang: str
    word_length: int
    run_id: str

    @classmethod
    def new(cls, lang: str, word_length: int) -> Self:
        """Make a new claim on `(lang, word_length)`, with a fresh `run_id`.

        Args:
            lang (str): Language stem.
            word_length (int): Word length.

        Returns:
            Self: The claim, to store with the row and hand to its runner.
        """
        return cls(lang, word_length, uuid.uuid4().hex)

    def key(self) -> tuple[str, int, str]:
        """Identify the row this claim owns.

        Returns:
            tuple[str, int, str]: `(lang, word_length, run_id)`.
        """
        return self.lang, self.word_length, self.run_id


@dataclasses.dataclass
class PrecomputeRequestResult:
    """Result of requesting a job: what the caller should do next."""

    status: "statics.PrecomputeStatus"
    position: int | None
    # Set only for the caller that should run the build itself.
    job: ClaimedJob | None = None
