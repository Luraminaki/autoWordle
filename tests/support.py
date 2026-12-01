"""Shared test helpers: the mini word list, a throwaway app root, word encoding, a fake clock."""

import json
import pathlib
import shutil
from typing import TYPE_CHECKING

from autoWordle.app import paths, precompute_jobs, precompute_store
from autoWordle.modules import word_codec

if TYPE_CHECKING:
    from autoWordle.app import schemas
    from autoWordle.modules import helpers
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
    data_dir = root / DATA_FOLDER
    data_dir.mkdir(exist_ok=True)
    _ = shutil.copy(MINI_WORDS_FILE, data_dir / MINI_WORDS_FILE.name)
    config = {**TEST_CONFIG, **config_overrides}
    _ = (root / paths.CONFIG_FILE).write_text(json.dumps(config), encoding="utf-8")
    return root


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


def mini_launcher(app_sources: "schemas.AppSources") -> "helpers.LangLauncher":
    """Return the mini list's launcher, which the test app root always has.

    Args:
        app_sources (schemas.AppSources): Sources loaded from a test app root.

    Returns:
        helpers.LangLauncher: The launcher.
    """
    lang_launcher = app_sources.langs[LANG].pre_computed[str(WORD_LENGTH)].lang_launcher
    assert lang_launcher is not None
    return lang_launcher


def build_solver_data(app_sources: "schemas.AppSources", job_db: pathlib.Path) -> None:
    """Build the mini list's ranking as `/precompute` would, enabling SOLVE and ASSISTED.

    Args:
        app_sources (schemas.AppSources): Sources to update in place.
        job_db (pathlib.Path): Where the throwaway job store lives.
    """
    jobs = precompute_store.PrecomputeJobStore(job_db)
    try:
        assert precompute_jobs.request_precompute(app_sources, jobs, LANG, WORD_LENGTH).should_start
        precompute_jobs.run_precompute_job(app_sources, jobs, LANG, WORD_LENGTH)
    finally:
        jobs.close()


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
