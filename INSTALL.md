# INSTALL

autoWordle is a plain Python (FastAPI) backend. It's packaged with a standard
`pyproject.toml` and installed with the stdlib `venv` + `pip` - no extra
tooling (uv, Poetry, ...) required.

Requires **Python 3.12+** (`pip` refuses to install it on 3.11 or older).

<!-- TOC -->

- [INSTALL](#install)
  - [Windows](#windows)
  - [Linux (Ubuntu / Debian)](#linux-ubuntu--debian)
  - [Linux (Arch)](#linux-arch)
  - [Running the app](#running-the-app)
  - [Deploying on Render](#deploying-on-render)
  - [config.json reference](#configjson-reference)
    - [Overriding settings](#overriding-settings)
  - [Building solver data](#building-solver-data)
  - [Running the tests](#running-the-tests)

<!-- /TOC -->

Two install options below, and every OS section shows both:
- `pip install -e .` - just the app itself (FastAPI, uvicorn, numpy, ...) -
  all you need to **run** the game.
- `pip install -e ".[dev]"` - adds the test and quality tools (`pytest`,
  `pytest-cov`, `httpx2`, `pytest-playwright` (with `playwright`), `ruff`, `basedpyright`,
  `pylint`, `radon`, `vulture`) and `fastapi-cli` (`fastapi dev autoWordle/main.py`) on top -
  only needed if you're going to **run the tests or lint** (see
  [Running the tests](#running-the-tests)). Skip it if you just want to play.

## Windows

1. Install Python 3.12+ from [python.org](https://www.python.org/downloads/windows/) (check "Add python.exe to PATH" in the installer).
2. From the repository root, in PowerShell or `cmd.exe`:

   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\activate
   pip install -e .
   # Or, to also be able to run tests/lint: pip install -e ".[dev]"
   ```

## Linux (Ubuntu / Debian)

Debian and Ubuntu split `venv` out of the base Python package, so install it
explicitly. Which Python package to use depends on the release:

| Release | Python | Packages |
| --- | --- | --- |
| Ubuntu 24.04 | 3.12 | `python3.12 python3.12-venv` |
| Debian 13 (trixie) | 3.13 | `python3 python3-venv` |
| Debian 12 (bookworm), Ubuntu 22.04 | 3.11 / 3.10 - **too old** | install Python 3.12+ another way first (e.g. from [python.org](https://www.python.org/downloads/source/)) |

Ubuntu 24.04:

```bash
sudo apt update
sudo apt install python3.12 python3.12-venv

python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
# Or, to also be able to run tests/lint: pip install -e ".[dev]"
```

Debian 13:

```bash
sudo apt update
sudo apt install python3 python3-venv

python3 -m venv .venv
source .venv/bin/activate
pip install -e .
# Or, to also be able to run tests/lint: pip install -e ".[dev]"
```

## Linux (Arch)

Arch's `python` package (a current 3.x) already bundles `venv`:

```bash
sudo pacman -S python python-pip

python -m venv .venv
source .venv/bin/activate
pip install -e .
# Or, to also be able to run tests/lint: pip install -e ".[dev]"
```

## Running the app

From the repository root, with the virtual environment activated:

```bash
uvicorn autoWordle.main:app --reload --reload-include '*.js' --reload-include '*.css' --reload-include '*.html' --port 10000
```

Then open **http://127.0.0.1:10000/** in a browser to play - the same
`uvicorn` process serves the frontend directly, nothing else to start or
build. See [PLAYING THE GAME](README.md#playing-the-game) in the README for
how the web UI itself works. Solve and Assisted need solver data, which
isn't in the repository: the setup screen's "Build solver data" button
builds it in a few seconds (see [Building solver data](#building-solver-data)).

**`--reload` is for development only** - it watches source files and
restarts the process on every change. It only watches Python files unless
told otherwise: the `--reload-include` options make it restart on frontend
edits too, which the server needs to give an edited stylesheet or module its
new versioned URL (it hashes them at startup; until then an edited file is
served uncached, under its old URL). To serve it for real, drop it and bind
explicitly with `--host 0.0.0.0` (uvicorn otherwise defaults to `127.0.0.1`,
loopback-only, which isn't reachable from outside the machine/container):

```bash
uvicorn autoWordle.main:app --host 0.0.0.0 --port 10000
```

Run **one worker** (no `--workers`): that's how the public instance runs.
Each extra worker loads its own copy of every word list and solver data, and
keeps its own rate-limit counters (so the effective limit becomes the
configured one times the worker count). Sessions and build jobs are stored
in SQLite, so several workers would still share them correctly.

Rate limits key on the TCP peer address: the shipped `config.json` trusts no
proxy header (`client_ip_header` is `null`), which is the safe choice
anywhere but behind a proxy that sets the header itself (see
[Deploying on Render](#deploying-on-render)).

The app reads `config.json` and the `data/` folder relative to the current
working directory by default - run it from the repository root. To run it
from elsewhere (or point it at a different config/data location entirely),
set `AUTOWORDLE_APP_ROOT`:

```bash
AUTOWORDLE_APP_ROOT=/path/to/autoWordle uvicorn autoWordle.main:app --port 10000
```

**What persists**: sessions (`data/sessions.sqlite`), build jobs
(`data/precompute_jobs.sqlite`) and solver data (`data/*_info.csv`) are
plain files in `data/`, so locally they survive a restart.

**Logs** go to the console and to `autoWordle.<pid>.log` in the directory the
server was started from (not `AUTOWORDLE_APP_ROOT`): one file per process,
rotated at 5 MB with 5 backups (`.log.1`, ...), so each restart starts a new
file. They're gitignored; delete old ones whenever you like.

The API is served under `/api/app/...` (see [API](README.md#api)); interactive
docs are available at `/docs` once the app is running.

## Deploying on Render

The public instance is a Render web service, without Docker:

| Setting | Value |
| --- | --- |
| Build command | `pip install -U .` |
| Start command | `uvicorn autoWordle.main:app --host 0.0.0.0 --port 10000` |
| Python | 3.12 or later (Render reads it from the `PYTHON_VERSION` environment variable or a `.python-version` file) |

The start command runs from the repository root, so `config.json` and
`data/` are found without `AUTOWORDLE_APP_ROOT`. It runs a **single worker on
purpose**: every worker holds its own copy of the word lists and solver data
in memory, and the rate limiter is in-process, so more workers would cost
memory and multiply the rate limits.

**Nothing written at runtime survives a restart or a deploy**: Render's disk
is ephemeral. Sessions are lost (a returning player lands back on the setup
screen and starts a new game), and so is the solver data: the first Solve/Assisted game of a
language/word length after a restart shows "Build solver data" again - a few
seconds. Locally, all of it persists (see [Running the app](#running-the-app)).

**Before deploying**, add these environment variables in the service's
**Environment** tab:

| Key | Value |
| --- | --- |
| `AUTOWORDLE_CLIENT_IP_HEADER` | `CF-Connecting-IP` |
| `AUTOWORDLE_MAX_CONCURRENT_RANKINGS` | `1` (recommended for Render's small instances) |

Render puts Cloudflare in front of every web service. Cloudflare sets the
`CF-Connecting-IP` header to the real client address (and rejects requests
that try to send their own), so with this variable rate limits apply per
visitor. Without it nothing breaks, but every visitor shares one rate-limit
budget (Render's proxy address). Don't set it anywhere else: a client could
send its own header and pick its own rate-limit key.

`AUTOWORDLE_MAX_CONCURRENT_RANKINGS` caps the solver rankings running at
once (each takes about 10-15 MB): Render's small instances have little memory
and fewer CPUs than their container may report, which the default (one per
CPU) would trust. The startup log line "Up to N solver ranking(s) at once"
shows the value in effect (see [Overriding settings](#overriding-settings)).

**Logs**: read them in Render's log stream (the console output). The
`autoWordle.<pid>.log` files are written too, but on the ephemeral disk.

**Caching**: the app sets its own `Cache-Control` headers (stylesheets and
modules under content-hashed URLs cached for a year, `index.html`
revalidated, API answers never stored - see
[ARCHITECTURE](README.md#architecture)), so a deploy reaches every browser
on its next page load with no cache to purge. Nothing to configure on Render.

## config.json reference

Validated by `autoWordle/app/schemas.py`'s `AppConfig` at startup, after
the overrides below are applied: a missing
required key, a wrong type, an invalid value **or an unknown key** (e.g. a
typo, or the removed `compute_best_opening`) stops the app with a validation
error instead of being silently ignored. The version number is deliberately
**not** here - it's read from installed package metadata instead (see
[VERSION](README.md#version)).

| Key | Type | Required? | Description |
| --- | --- | --- | --- |
| `service_id` | string | **Required** | Arbitrary identifier for this deployment/instance. Not read anywhere else in the app yet - reserved for future use (e.g. distinguishing instances in logs/metrics). |
| `logging_level` | string | **Required** | Root logging level: `"DEBUG"`, `"INFO"`, `"WARNING"`, `"ERROR"`, or `"CRITICAL"` - anything else is refused. |
| `data_folder` | string | **Required** | Path, relative to the app root, where word lists (`*.txt`, one per language) and generated solver/session data live, e.g. `"data/"`. |
| `MAX_SESSIONS` (any case) | integer (> 0) | **Required** | Maximum number of stored game sessions (`200` in the shipped config). When full, creating a session evicts the least recently active one. |
| `SESSION_TTL_SECONDS` | integer (> 0) | **Required** | Inactivity timeout, in seconds, after which a session is garbage-collected (`1800`, 30 min, in the shipped config). |
| `DEFAULT_RATE_LIMIT_PER_MINUTE` | integer (> 0) | Optional (default `60`) | Per-client request budget for the API as a whole (see [ARCHITECTURE](README.md#architecture)). |
| `PRECOMPUTE_RATE_LIMIT_PER_MINUTE` | integer (> 0) | Optional (default `5`) | Stricter per-client budget for `POST /precompute`. |
| `default_word_lengths` | list of integers | Optional (default `[5]`) | Word length(s) every language is loaded for at startup, on top of any length that already has solver data. Each must be within `min_word_length`..`max_word_length`. A word list with no word of a length isn't loaded for it, which is logged at startup (`wordle.txt` only has 5-letter words). The setup screen offers more than these: every length within `min_word_length`..`max_word_length` the language's list has words of; a Play game at a length not loaded yet loads it on first use (tens of milliseconds). |
| `min_word_length` | integer | Optional (default `4`) | Shortest word length the API accepts (sessions, `/precompute`, `/precompute_progress`); anything outside the range gets `WORD_LENGTH_OUT_OF_RANGE`. |
| `max_word_length` | integer (at most `19`) | Optional (default `8`) | Longest word length the API accepts. Must not be lower than `min_word_length`. The solver's cost grows fast with the length. |
| `use_compendium` | boolean | Optional (default `false`) | `false`: the solver computes patterns and entropy on the fly with numpy, and "Build solver data" only writes `<list>_<N>_info.csv`. `true`: the previous design (`autoWordle/legacy/`) - a per-list `<list>_<N>_compendium.sqlite` pattern cache is built alongside it (about 100 MB to over 1 GB, minutes for the large dictionaries) and candidates are looked up there. |
| `client_ip_header` | string or `null` | Optional (default `null`) | Request header holding the real client address, for rate limiting. Only safe behind a proxy that sets it itself (Cloudflare, so Render: `AUTOWORDLE_CLIENT_IP_HEADER=CF-Connecting-IP`); must stay `null` anywhere else, or clients choose their own rate-limit key. `null` (or a request without the header, or whose header isn't an IP address) uses the TCP peer address. |
| `max_concurrent_rankings` | integer (> 0) or `null` | Optional (default `null`) | Most solver rankings running at once (each takes about 10-15 MB); others wait their turn. `null`: one per CPU the process may use, which a container can overstate (it may report the host's CPUs). |

The shipped `config.json` sets every key explicitly, with the defaults above.

### Overriding settings

Every key can be overridden without editing `config.json`, by an environment
variable or a line in a `.env` file: the key, upper-cased (any case works),
prefixed with `AUTOWORDLE_` - e.g. `AUTOWORDLE_MAX_SESSIONS=300`. Priority,
highest first:

1. real environment variables (Render's Environment tab, the shell),
2. `.env` in the app root (next to `config.json`; optional, git-ignored),
3. `config.json`,
4. the code defaults in the table above.

Values are text: `null` means `null` (`AUTOWORDLE_CLIENT_IP_HEADER=null`),
and a list is JSON (`AUTOWORDLE_DEFAULT_WORD_LENGTHS=[5,6]`). An invalid
value stops startup with a validation error naming the setting, as in
`config.json`. A `.env` line starting with `AUTOWORDLE_` but naming no
setting (a typo) is refused too; other variables are ignored.
`AUTOWORDLE_APP_ROOT` is not a setting: it says where `config.json` and
`.env` are, so it only works in the environment (in `.env` it's ignored with
a warning).

[`.env.example`](.env.example) lists every setting with its meaning: copy it
to `.env` and uncomment what you change.

## Building solver data

Solve and Assisted need the solver data of the language/word length played:
the ranking of every word of the list, saved as `data/<list>_<N>_info.csv`.
It is **not shipped** with the repository (generated files are gitignored)
and never built automatically at startup.

The easiest way to build it is from the running app itself: picking
Solve/Assisted for a language/word length that doesn't have it yet shows a
"Build solver data" button on the setup screen, with a live progress bar -
no command line needed. It takes about 0.2 s for `wordle.txt` at 5 letters
and 2-3 s for `en.txt` at 6 letters.

The same build from the command line, e.g. to prepare it ahead of time (run
from the repository root, with the virtual environment activated; replace
`<file>` and `<N>`):

```bash
python -c "from autoWordle.modules import helpers; helpers.LangLauncher('data/<file>.txt', compute_best_opening=True, word_length=<N>)"
```

This writes `data/<file>_<N>_info.csv` (and nothing else: the compendium is
only built with `use_compendium` enabled, by the app). A running app uses it
from the next request for that language/length, no restart needed (the setup
screen already offers every length the list has words of).

## Running the tests

Requires the `[dev]` extras (`pip install -e ".[dev]"` - see above) if you
only installed the base package so far.

Two more one-time steps for the frontend's tests and lint (development only:
neither the app nor its deployment uses Node):

```bash
playwright install chromium   # the browser of the end-to-end tests (Linux CI: --with-deps)
npm ci                        # ESLint, from package-lock.json; needs Node 24+ and npm
```

Then, from the repository root (or `pytest <repo>/tests` from anywhere):

```bash
pytest                  # everything, end-to-end tests included (runs them last)
pytest -m "not e2e"     # the fast path: no browser needed
pytest -m e2e           # only the end-to-end tests
```

- **Python tests** (`tests/test_*.py`).
- **Frontend unit tests** (`tests/js/*.test.mjs`, `node:test`): the frontend's
  modules (statics, api with a stubbed `fetch`, storage, keyboard, board,
  hints, the Assisted hints catch-up, session error handling, toast,
  precompute) run in Node against a minimal fake DOM
  (`tests/js/support/fake_dom.mjs`). `tests/test_frontend_unit.py` runs them
  through `node --test`, so `pytest` covers them; it's skipped when `node`
  isn't on `PATH`. Run them alone with `npm test` (no `npm ci` needed). They
  live in `tests/js/`, not `frontend/`, which the server publishes as is.
- **End-to-end tests** (`tests/e2e/`, marked `e2e`): start the real server
  (`uvicorn` on the app factory, in a subprocess, on a throwaway app root
  holding the mini list and three small ones beside it, the mini and `pair`
  lists with solver data, with raised rate limits) and play it in headless
  Chromium: setup screen (lengths offered, Max tries, building solver data,
  a refused first load), a win, a loss, a refused word, a reload that
  resumes the game, feedback colors on a repeated letter, typing (Enter with
  a button focused, the help modal, Enter during a flip), sessions deleted
  or played in another tab, stored sessions, Assisted hints across a lost
  call or a reload, Solve's pattern tiles, and phone widths (320 and 375 px).
  Each game's answer is read from `/get_word_to_guess`; failures are staged
  by intercepting requests (`page.route`); waits are on the page's state
  (the tries badge, finished CSS animations), never on fixed delays. Add
  `--headed` to watch them, `--tracing retain-on-failure` to keep a trace
  of a failure in `test-results/`.

Tests run against a tiny synthetic word list (`tests/data/mini.txt`) and never
touch the real `data/` folder. Any warning fails the suite
(`filterwarnings = ["error"]` in `pyproject.toml`), and the Starlette test
client runs on `httpx2` (plain `httpx` is deprecated there). Besides the
behaviour tests, convention tests hold every Python file of `autoWordle/`,
`scripts/` and `tests/` to the project's rules:
- `test_conventions.py`: complete Google docstrings (`Args`/`Returns`/`Raises`/`Yields`),
  names imported from the module that defines them, no first-party dotted name
  retyped as a string, no file over 500 lines;
- `test_unused.py`: no dead code;
- `test_duplication.py`: no duplicated logic, no function that only forwards a call;
- `test_complexity.py`: no function above radon grade B.

The quality checks, all configured in `pyproject.toml`:

```bash
ruff check .
ruff format --check .   # drop --check to reformat
basedpyright
pylint autoWordle tests scripts
radon cc -s -n C autoWordle scripts   # prints any function above grade B
vulture --min-confidence 80 --ignore-names cls autoWordle scripts | grep -v "unused import"
```

The frontend's lint (after `npm ci`; `eslint.config.js`: ESLint's recommended
rules, plus complexity at most 10, functions of at most 50 lines (comments
and blank lines aside), files of at most 500, `eqeqeq`, `prefer-const`):

```bash
npx eslint .
```

Each prints nothing (or a clean summary) when everything passes. `vulture`'s
"unused import" lines are filtered out because it can't see names used only
in quoted annotations (`if TYPE_CHECKING:` imports); unused imports are
`ruff`'s job.

CI (`.github/workflows/ci.yml`, on pushes to `main` and pull requests) runs
all of the above: the Python checks on 3.12, `pytest -m "not e2e"` on 3.12,
3.13 and 3.14 (without Node: the frontend job runs the Node unit tests), ESLint
and the Node unit tests on Node 24 and 26, and the end-to-end tests in
Chromium, whose traces and screenshots are uploaded as the `e2e-test-results`
artifact when one fails.
