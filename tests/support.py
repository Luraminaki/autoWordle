"""Shared test helpers: the mini word list, a throwaway app root, word encoding, a fake clock."""

import collections.abc
import json
import pathlib
import shutil
import threading
from typing import TYPE_CHECKING

from autoWordle.app import paths, precompute_jobs, precompute_store
from autoWordle.modules import helpers, statics, word_codec
from autoWordle.webapp import app_state, precompute_views

if TYPE_CHECKING:
    from collections.abc import Callable

    from autoWordle.app import precompute_records, schemas
    from autoWordle.modules.computing import Tord

#: The small synthetic 5-letter word list every app-level test plays on.
MINI_WORDS_FILE = pathlib.Path(__file__).parent / "data" / "mini.txt"
#: Language stem of the mini list: a word list's language is its file name.
LANG = MINI_WORDS_FILE.stem
#: Word length of every mini word, inside the default 4..8 range.
WORD_LENGTH = 5
#: Number of words in the mini list (the whole pool before any guess).
MINI_WORD_COUNT = 20
#: A word length the mini list has no word of, still inside the allowed range.
OTHER_WORD_LENGTH = 6
#: A mini word used as a guess across the tests.
GUESS = "crane"
#: What `GUESS` gets against "table": only "table" in the mini list produces it.
GUESS_VS_TABLE = "⬛⬛🟨⬛🟩"
#: Feedback of a 5-letter guess that is the answer.
ALL_GREEN = "🟩🟩🟩🟩🟩"
#: A language no test word list provides.
UNKNOWN_LANG = "klingon"
#: Guesses a session allows when none is asked for (the API's default).
MAX_TRIES = 6
#: Feedback digit of a letter absent from the answer.
MISS = statics.StatusLetter.MISS.value
#: Feedback digit of a letter present elsewhere in the answer.
MISPLACED = statics.StatusLetter.MISPLACED.value
#: Feedback digit of a letter at its place in the answer.
EXACT = statics.StatusLetter.EXACT.value
#: Tolerance for entropies computed in a different summation order.
ENTROPY_TOLERANCE = 1e-12
#: Store capacity of the test config: small enough to fill quickly.
MAX_SESSIONS = 5
#: Session inactivity limit of the test config (the production value).
SESSION_TTL_SECONDS = 1800
#: Data folder of the test config, relative to the app root.
DATA_FOLDER = "data/"
#: Valid `config.json` content of the test app root (only the required keys).
TEST_CONFIG: dict[str, object] = {
    "service_id": "wordle-test",
    "logging_level": "INFO",
    "data_folder": DATA_FOLDER,
    "MAX_SESSIONS": MAX_SESSIONS,
    "SESSION_TTL_SECONDS": SESSION_TTL_SECONDS,
}
#: Distribution name the installed version is read from (`pyproject.toml`'s project name).
DISTRIBUTION = "autowordle"
#: Patterns are packed one decimal digit per letter (feedback digits are 1 to 3).
PATTERN_UNITS = 10
#: Seed `random` gets before every test: target words are drawn with it.
RANDOM_SEED = 20_260_101
#: Start of the fake clock: an arbitrary epoch time, far from 0 so no age goes negative.
CLOCK_START = 1_700_000_000.0


def write_app_root(root: pathlib.Path, **config_overrides: object) -> pathlib.Path:
    """Lay out an app root: `config.json` and a data folder holding the mini list.

    Args:
        root (pathlib.Path): Directory to fill (it must exist).
        **config_overrides (object): `config.json` keys replacing `TEST_CONFIG`'s.

    Returns:
        pathlib.Path: `root`.
    """
    _ = copy_mini_list(root / DATA_FOLDER)
    config = {**TEST_CONFIG, **config_overrides}
    _ = (root / paths.CONFIG_FILE).write_text(json.dumps(config), encoding="utf-8")
    return root


def copy_mini_list(directory: pathlib.Path) -> pathlib.Path:
    """Copy the mini list into `directory` (created if missing), so its sidecar files land there.

    Args:
        directory (pathlib.Path): Destination directory.

    Returns:
        pathlib.Path: The copy.
    """
    directory.mkdir(parents=True, exist_ok=True)
    return pathlib.Path(shutil.copy(MINI_WORDS_FILE, directory / MINI_WORDS_FILE.name))


def build_mini_launcher(directory: pathlib.Path, *, ranked: bool = True) -> helpers.LangLauncher:
    """Copy the mini list into `directory` and load it, with or without its ranking.

    Args:
        directory (pathlib.Path): Where the list and its sidecar files go.
        ranked (bool): Whether to build the exhaustive ranking (SOLVE/ASSISTED data).

    Returns:
        helpers.LangLauncher: The launcher.
    """
    return helpers.LangLauncher(
        copy_mini_list(directory), compute_best_opening=ranked, word_length=WORD_LENGTH
    )


def encode(word: str) -> "Tord":
    """Encode a word the way `word_codec` does.

    Args:
        word (str): Lowercase word.

    Returns:
        Tord: Its shifted ordinals.
    """
    return tuple(ord(letter) - word_codec.LETTER_SHIFT for letter in word)


def decode(word: "Tord") -> str:
    """Turn shifted ordinals back into text.

    Args:
        word (Tord): Encoded word.

    Returns:
        str: The word.
    """
    return "".join(chr(letter + word_codec.LETTER_SHIFT) for letter in word)


def mini_launcher(app_sources: "schemas.AppSources") -> helpers.LangLauncher:
    """Return the mini list's launcher, which the test app root always has.

    Args:
        app_sources (schemas.AppSources): Sources loaded from a test app root.

    Returns:
        helpers.LangLauncher: The launcher.
    """
    lang_launcher = app_sources.langs[LANG].pre_computed[str(WORD_LENGTH)].lang_launcher
    assert lang_launcher is not None
    return lang_launcher


def build_solver_data(app_sources: "schemas.AppSources", directory: pathlib.Path) -> None:
    """Build the mini list's ranking as `/precompute` would, enabling SOLVE and ASSISTED.

    Args:
        app_sources (schemas.AppSources): Sources to update in place.
        directory (pathlib.Path): Where the throwaway job store lives.
    """
    jobs = precompute_store.PrecomputeJobStore(directory / app_state.PRECOMPUTE_JOBS_DB_FILE)
    try:
        job = precompute_jobs.request_precompute(app_sources, jobs, LANG, WORD_LENGTH).job
        assert job is not None
        precompute_jobs.run_precompute_job(app_sources, jobs, job)
    finally:
        jobs.close()


def run_in_threads(target: "Callable[[], None]", count: int) -> None:
    """Run `target` in `count` threads at once and wait for all of them.

    Args:
        target (Callable[[], None]): What each thread runs.
        count (int): Number of threads.
    """
    threads = [threading.Thread(target=target) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


class FakeClock:
    """A `time.time` replacement that only moves when a test says so."""

    def __init__(self) -> None:
        """Start at `CLOCK_START`."""
        self.now: float = CLOCK_START

    def __call__(self) -> float:
        """Read the clock.

        Returns:
            float: The current fake time, in seconds since the epoch.
        """
        return self.now

    def advance(self, seconds: float) -> None:
        """Move the clock forward.

        Args:
            seconds (float): How far.
        """
        self.now += seconds


def stall_behind_a_dead_worker(
    state: "app_state.AppState", clock: FakeClock, running: int, queued: int
) -> None:
    """Queue one mini-list job behind another, then let the running one go stale.

    Args:
        state (app_state.AppState): The started app's state.
        clock (FakeClock): The fake clock, moved past the stale timeout.
        running (int): Word length of the job whose worker died.
        queued (int): Word length of the job waiting behind it.
    """
    _ = state.jobs.request(LANG, running)
    _ = state.jobs.request(LANG, queued)
    clock.advance(precompute_store.STALE_TIMEOUT_SECONDS + 1)


def claim_job(
    jobs: precompute_store.PrecomputeJobStore, lang: str, word_length: int
) -> "precompute_records.ClaimedJob":
    """Request a build that must start right away, and return the claim its runner holds.

    Args:
        jobs (precompute_store.PrecomputeJobStore): The job store.
        lang (str): Language to build.
        word_length (int): Word length to build.

    Returns:
        precompute_records.ClaimedJob: The claim.
    """
    job = jobs.request(lang, word_length).job
    assert job is not None
    return job


async def first_progress_event(state: app_state.AppState) -> str:
    """Open the mini list's `/precompute_progress` stream, read its first event, close it.

    Args:
        state (app_state.AppState): A started app's state.

    Returns:
        str: The first SSE message.
    """
    response = await precompute_views.precompute_progress(LANG, WORD_LENGTH, state)
    events = aiter(response.body_iterator)
    first = await anext(events)
    assert isinstance(events, collections.abc.AsyncGenerator)
    await events.aclose()
    assert isinstance(first, str)
    return first
