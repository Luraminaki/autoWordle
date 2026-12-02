# autoWordle

Ever heard of [Wordle](https://en.wikipedia.org/wiki/Wordle)? No? And here I thought I was living under a rock... Anyway, for some reasons, 2 years after watching [3b1b](https://www.3blue1brown.com/lessons/wordle)'s video about it, that topic decided to crawl its way up from the depth of my memory.

I had a couple of goals this time around:
- Try to make an "efficient" solver (reasonably fast, with a low impact on the RAM, and reasonably accurate)
- Allow some room for customisation (word length, language, number of tries, game modes, ...)
- Make it a WebApp that can handle multiple sessions (using pure HTML, CSS, JS to avoid extra dependencies and the need to maintain them every other month)

It's still a "work in progress" as of now... And there is a lot of room for improvement.

![Play mode, mid-game](screenshots/play-mode.png)

## VERSION

The current version lives in [pyproject.toml](pyproject.toml) and is read from package
metadata at runtime. See [CHANGELOG.md](CHANGELOG.md) for the full version history.

## TABLE OF CONTENT

<!-- TOC -->

- [autoWordle](#autowordle)
  - [VERSION](#version)
  - [TABLE OF CONTENT](#table-of-content)
  - [TL;DR](#tldr)
  - [ARCHITECTURE](#architecture)
  - [THE SOLVER](#the-solver)
  - [PROJECT LAYOUT](#project-layout)
  - [API](#api)
  - [INSTALLATION](#installation)
  - [DEPLOYMENT](#deployment)
  - [PLAYING THE GAME](#playing-the-game)

<!-- /TOC -->

## TL;DR

"I don't want to install anything or read anything, just make it quick and easy please." I hear you say? Sure, just click [here](https://autowordle.onrender.com) and have fun.

## ARCHITECTURE

autoWordle is a [FastAPI](https://fastapi.tiangolo.com/) backend that also
serves `frontend/` as static files - a plain HTML/CSS/JS app with no build
step (native ES modules), so nothing needs installing or compiling to run it.
The frontend is same-origin, so there's no CORS middleware.

**Caching** (`webapp/frontend.py`): at startup the server hashes every
stylesheet and module of `frontend/` and serves `index.html` rewritten with
`?v=<content hash>` URLs: its stylesheet links and entry script, an import
map sending each module's plain URL to its versioned one, and a
`modulepreload` link per module (so they download in parallel). The list
comes from the files: a new module needs no edit. A versioned URL is cached
for a year (`public, max-age=31536000, immutable`); `index.html` (with an
ETag), the icon, the manifest and any URL without the current version are
`no-cache` (revalidated, so a deploy is picked up at once); API answers are
`no-store`, the progress stream `no-cache`. A module missing from the map
(added while the server runs) still loads, unversioned. Restart the server
after editing a frontend file so its version changes.

Everything the routes share (the loaded word lists and solver data, both
SQLite stores, the rate limiters) is built once at startup in
`webapp/app_state.py` and injected into each route; importing the package
loads nothing.

- **Sessions** live in a SQLite file (`data/sessions.sqlite`, WAL mode), not
  an in-memory dict, so they survive an app restart *as long as the `data/`
  folder does* (locally, yes; on Render, no - see
  [DEPLOYMENT](#deployment)). They're garbage-collected after
  `SESSION_TTL_SECONDS` of inactivity. The store holds at most
  `MAX_SESSIONS` (200 in the shipped `config.json`): when it's full, a new
  session evicts the least recently active one instead of being refused.
  Two overlapping requests on the same session can't both apply their
  change: the second one gets `SESSION_CONFLICT`.
- **Logging** goes through the stdlib `logging` module, configured from
  `config.json`'s `logging_level` (`autoWordle/app/logging_utils.py`): to the
  console, and to a rotating file `autoWordle.<pid>.log` (5 MB, 5 backups) in
  the directory the server was started from - one file per process, so a
  restart starts a new file.
- **Rate limiting**: every API route is limited per client (an in-memory
  sliding window per `uvicorn` worker - it blunts abusive bursts, it doesn't
  meter an exact global quota): `DEFAULT_RATE_LIMIT_PER_MINUTE` (default
  `60`) for the API as a whole, and a stricter
  `PRECOMPUTE_RATE_LIMIT_PER_MINUTE` (default `5`) for `POST /precompute`.
  The client is identified by the TCP peer address, or by the
  `client_ip_header` request header when one is configured (`null` in the
  shipped `config.json`; on Render, set `AUTOWORDLE_CLIENT_IP_HEADER=CF-Connecting-IP`
  in the service's Environment tab: Cloudflare, in front of it, fills that header in) and holds an IP address -
  see [config.json reference](INSTALL.md#configjson-reference).
  At most 10,000 clients are tracked at once: past that, new ones are
  refused (429) until idle ones leave the window.

```
autoWordle/                  # the installable package
├── main.py                  # FastAPI app factory: lifespan, error handler, routers, frontend mount
├── app/                     # session/app-state domain + cross-cutting utilities
│   ├── models.py            # game sessions: create, reset, guess, solver hints
│   ├── sources.py           # loads config.json, word lists and solver data; picks up data built later
│   ├── session_store.py     # SQLite-backed persistent session store
│   ├── precompute_jobs.py   # runs "Build solver data" jobs and their queue
│   ├── precompute_store.py  # SQLite-backed precompute job progress/queue/lock
│   ├── precompute_records.py # typed rows and results of the precompute job store
│   ├── rate_limiter.py      # in-memory sliding-window rate limiter
│   ├── display.py           # pure display-formatting helpers (models companion)
│   ├── schemas.py           # core Pydantic models (settings and their sources, app sources, session state)
│   ├── logging_utils.py     # logging setup (rotating file + console)
│   └── paths.py             # app-root resolution (AUTOWORDLE_APP_ROOT), version lookup
├── webapp/                  # FastAPI web layer - with main.py, the only code importing fastapi
│   ├── app_state.py         # shared state built at startup, injected into routes
│   ├── api_views.py         # game routes (/api/app/...) and the rate-limit dependencies
│   ├── precompute_views.py  # /precompute and its SSE progress stream
│   ├── frontend.py          # versioned frontend URLs (import map, preloads) and cache headers
│   └── api_schemas.py       # HTTP request/response contracts
├── modules/                 # core game/solver engine - no FastAPI dependency
│   ├── solver.py            # on-the-fly numpy solver: patterns, narrowing, entropy ranking
│   ├── wordle.py            # per-session game/solver state
│   ├── computing.py         # pattern/candidate-pool algorithms, elimination suggestions
│   ├── helpers.py           # LangLauncher, per-language orchestration
│   ├── word_codec.py        # word-list/int-codec/CSV I/O (helpers companion)
│   ├── sqlite_utils.py      # shared SQLite connection/transaction helpers
│   └── statics.py           # enums, pattern<->emoji conversion
└── legacy/                  # previous compendium-backed solver, only used with `use_compendium`
    ├── compendium.py        # LangLauncher's compendium operations (build/open, lookups)
    ├── compendium_cache.py  # SQLite pattern cache, one table per pattern
    ├── vectorized_compendium.py  # numpy-vectorized streaming compendium builder
    ├── entropy.py           # entropy ranking across a ProcessPoolExecutor
    └── legacy_compendium.py # original pure-Python pipeline, kept as a benchmark baseline
```

`config.json` and `data/` live outside the package, at the repository root -
they're runtime/user data, not code, so they aren't bundled into an installed
package.

## THE SOLVER

Guessing narrows down the pool of candidate words by pattern (⬛/🟨/🟩).
`modules/solver.py` does it on the fly with numpy: it computes the patterns
of a guess against the remaining candidates in bounded chunks, keeps the
candidates that would have produced the observed pattern, and ranks guesses
by **entropy** (bits of information a guess is expected to gain, i.e. how
much it should narrow the pool down). While the pool is large only its own
words are ranked; once it's down to 50 words or fewer, every word of the
list is scored against it too, so a word that can't be the answer can still
be suggested to split a family like "wight/tight/night/might". Ties go to a
word that can still be the answer.

What can't be computed per turn is the ranking of the *whole* word list
(the "best opening word", and what Solve/Assisted start from). That's the
**solver data**: one `data/<list>_<N>_info.csv` per word list and word length
(tens to a few hundred KB). It is **not shipped with the repository**
(generated files are gitignored): it's built on first use with the "Build
solver data" button on the setup screen (or `POST /precompute`, or the CLI in
[INSTALL.md](INSTALL.md#building-solver-data)), in seconds - about 0.2 s for
the 2315-word `wordle.txt` at 5 letters, about 2-3 s for `en.txt` at 6
letters. The build runs in the background and streams its progress over
Server-Sent Events (`GET /precompute_progress`). `app/precompute_store.py`
(SQLite-backed) tracks jobs across workers: the same `(lang, word_length)` is
never built twice, one build runs at a time, and the others queue behind it.
Once built, the data is picked up without a restart.

Play (`GAME_MODE_PLAY`) only needs the plain word list; Solve and Assisted
(`GAME_MODE_SOLVE`, `GAME_MODE_ASSISTED`) need the solver data for the
language/word length picked.

The previous design is still available behind the `use_compendium` config
key (default `false`): every `(guess, word)` pattern is precomputed into a
per-list SQLite "compendium" (`data/<list>_<N>_compendium.sqlite`, about
100 MB for `wordle.txt`, over 1 GB for `en.txt` at 6 letters) and candidates
are looked up there. Its code lives in `autoWordle/legacy/`; building it
takes minutes for the large dictionaries.

## PROJECT LAYOUT

- `autoWordle/` - the package (see [ARCHITECTURE](#architecture))
- `config.json` - the app's settings (see
  [config.json reference](INSTALL.md#configjson-reference)); each can be
  overridden by an `AUTOWORDLE_<KEY>` environment variable or a line of an
  optional, git-ignored `.env` next to it (see
  [Overriding settings](INSTALL.md#overriding-settings))
- `.env.example` - every setting as a commented `.env` line, to copy to `.env`
- `data/` - the word lists (`wordle.txt`, `en.txt`, `fr.txt`; each `*.txt`
  is a language) and everything generated at runtime: solver data
  (`*_info.csv`, plus `*_compendium.sqlite` with `use_compendium`),
  `sessions.sqlite` and `precompute_jobs.sqlite` - all gitignored
- `frontend/` - pure JS/HTML/CSS frontend, no build step; served directly by
  the backend
- `scripts/` - manual/dev tools, not part of the installed package; run them
  from the repository root:
  - `python -m scripts.benchmarks.testouille_wordle`: self-play benchmark
    (win rate, average/median tries); needs `data/wordle_5_info.csv`, or
    builds it first
  - `python -m scripts.benchmarks.benchmark_compendium`: timing/size
    benchmarks of the legacy compendium pipeline
  - `python -m scripts.profiling.read_profile <file.prof>`: cProfile report
    reader (`--help` for the options)
- `tests/` - pytest suite, runs against a tiny synthetic word list
  (`tests/data/mini.txt`), never the real `data/` files; `tests/js/` holds
  the frontend's Node unit tests and `tests/e2e/` the end-to-end tests
  (Playwright, Chromium)
- `package.json`, `eslint.config.js` - the frontend's lint and unit-test
  tooling (development only: the app and its deployment don't use Node)
- `.github/workflows/ci.yml` - CI: Python checks and tests, ESLint and Node
  unit tests, end-to-end tests
- `screenshots/` - the images in this README

## API

All routes are under `/api/app/` (`autoWordle/webapp/api_views.py` and
`precompute_views.py`); interactive docs, with the running version, are
served at `/docs`.

| Route | Method | Modes | Purpose |
|---|---|---|---|
| `/version` | GET | - | Report the running app version |
| `/get_active_games` | GET | - | Garbage-collect expired sessions, report the active count |
| `/get_app_sources` | GET | - | Report the languages, the word lengths each list has words of within `min_word_length`..`max_word_length` (`word_lengths`), the loaded ones and which have solver data (`pre_computed`), and the game modes |
| `/create_game_session` | POST | any | Start a session: `lang`, `word_length`, optional `max_tries` (default `6`, at most `50`) and `game_mode` (default `GAME_MODE_PLAY`). Play works at any length of `word_lengths` (one not loaded yet is loaded on first use). Answers the `session_uuid` and the new session's `session_stats` |
| `/reset_game_session` | POST | any | Restart a session (`session_uuid`, optional `game_mode`/`max_tries`, same defaults); same mode check as creation |
| `/delete_game_session` | POST | any | Delete a session (succeeds even if it doesn't exist) |
| `/get_game_session_stats` | POST | any | Report a session's mode/tries/guesses/patterns |
| `/get_word_to_guess` | POST | any | Reveal the hidden word - a deliberate debug cheat, in every mode |
| `/submit_guess` | POST | Play, Assisted | Submit a guess (`word`), get back its emoji pattern and the session's `current_tries` (counting it: a client expecting another count knows another tab played) |
| `/get_initial_hints` | POST | Assisted | Solver hints before the first guess (`guess_stats` is `null` in other modes; same shape as below) |
| `/get_guess_stats` | POST | Solve, Assisted | Narrow the pool with a guess and its pattern (`word`, `pattern`), get solver statistics (`null` in Play mode, or when the guess isn't a word of the list or no candidate matches - the session is then left unchanged): `pool_size` candidates of which `pool_words` lists the best 12, `elimination_suggestions` with the best 5 of each group and `elimination_counts` with each group's size, `pool_letters`/`pool_letters_dupes`, `best_guess` and `information` (bits left) |
| `/precompute` | POST | - | Build (or join the build of) the solver data for `lang`/`word_length` |
| `/precompute_progress` | GET | - | SSE stream of a build's progress/ETA (`?lang=...&word_length=...`) until it ends |

Every JSON response carries `status` (`SUCCESS` or `ERROR`) and `error`:

- **Expected failures** are HTTP 200 with `status: "ERROR"` and an error
  code (`statics.ErrorCode`): `SESSION_NOT_FOUND` (unknown, expired, deleted
  or evicted session), `SESSION_CONFLICT` (another request changed the
  session meanwhile - retry), `WORD_LENGTH_OUT_OF_RANGE` (outside
  `min_word_length`..`max_word_length`), `INVALID_LENGTH` (guess or pattern
  not of the session's word length), `INVALID_WORD` (not in the word list),
  `NO_TRIES_REMAINING`, `UNAVAILABLE_LANGUAGE_LENGTH` (no word list loaded
  for that language/word length), `SOLVER_DATA_MISSING` (Solve/Assisted
  before the solver data is built), `SUBMIT_IN_SOLVE_MODE` (`/submit_guess`
  on a Solve session) and `UNKNOWN_LANGUAGE` (`/precompute`). The frontend
  shows a sentence for each.
- **Invalid requests** (missing field, `max_tries` over 50, a pattern that
  isn't made of ⬛/🟨/🟩, ...) are HTTP 422 with FastAPI's
  `{"detail": [...]}` body.
- **Too many requests** are HTTP 429 with
  `{"detail": "Too many requests - please slow down and try again shortly."}`.
- **Unexpected errors** are HTTP 500 with
  `{"status": "ERROR", "error": "INTERNAL_ERROR"}`; the details only go to
  the server log.
- **`/precompute_progress`** sends `data: {...}` events with `status`
  (`queued`/`running`/`done`/`failed`), `fraction_done`, `eta_seconds`,
  `position` and `error` (`BUILD_FAILED`, or `BUILD_STALLED` when its worker
  stopped responding; plus `current_job` while queued), and ends on
  `done` or `failed`. It sends a single `{"status": "not_found"}` for a job
  that was never requested, and `{"status": "error", "error": ...}` for an
  out-of-range length or an unexpected failure.

## INSTALLATION

See [INSTALL.md](INSTALL.md) for Windows/Debian/Ubuntu/Arch setup instructions,
running the app, the `config.json` reference and the development checks.

## DEPLOYMENT

The public instance runs on Render, without Docker: see
[Deploying on Render](INSTALL.md#deploying-on-render). In short: on Render,
solver data and sessions are lost on every restart or deploy (its disk is
ephemeral), so the first Solve/Assisted game of a language/word length after
one shows "Build solver data" again - a few seconds.

## PLAYING THE GAME

Once the app is running (see [INSTALL.md](INSTALL.md#running-the-app)), open
`http://127.0.0.1:10000/` (or wherever the server is bound) in a browser -
the backend serves the frontend directly, nothing else to start or build.

**Setup screen**: pick a language, word length, game mode, and max tries
(a whole number from 1 to 50; anything else is refused with that range),
then Start. Languages are listed alphabetically; each offers every word
length its word list has words of within `min_word_length`..`max_word_length`
(4 to 8 by default). If the server can't be reached or refuses the request
(too many requests), the screen says why and Start stays disabled until the
"Try again" button loads the languages.

![Setup screen](screenshots/setup.png)

- **Play**: the classic game - guess the hidden word within the allotted
  tries. Works at any offered length.
- **Assisted**: same as Play, plus a live solver-hints panel (candidates
  remaining, uncertainty left, best next guess, letters still possible,
  elimination suggestions), shown from the start of the game, updated after
  every guess, and shown again after a reload.

  ![Assisted mode's solver-hints panel](screenshots/assisted-mode.png)

- **Solve**: for solving an *external* puzzle (paper, another site, a
  friend) rather than one this app generated - enter a guess, set the
  pattern it produced by clicking each tile (or Space on it), then Submit
  (or Enter), and the solver narrows the candidate pool down for you from
  there. A pattern no candidate matches (a typo) is refused and the session
  stays as it was, so you can correct it.

Solve/Assisted need the solver data described in [THE SOLVER](#the-solver).
If it isn't built yet for the language/word length picked, the setup screen
offers a "Build solver data" button with a live progress bar; when it's done
(a few seconds), a line confirms it and Start unlocks. Picking another
language/length/mode stops showing that build (it still finishes on the
server: pick it again and press the button to follow it).

**Typing**: on the game screen, letters, Backspace and Enter always play -
Enter submits the guess even when a button (Reset, the layout toggle, "?")
has the focus; Space activates a focused button. You can type the next
guess while the previous one flips: an Enter pressed meanwhile is sent right
after it. While the "How to play" guide is open, typing goes nowhere.

The **"?"** button in the header opens a "How to play" guide: what each mode
does and what every field of the hints panel means (Escape closes it).

**Sessions** persist across page reloads via the browser's `localStorage`,
and are resumed automatically. If the browser doesn't keep that (e.g.
cleared on close), every game screen shows its session ID with a copy
button - paste it into the "Resume a session" box on the setup screen to
pick up where you left off, as long as the session itself still exists on
the server: it expires after `SESSION_TTL_SECONDS` of inactivity (30 minutes
in the shipped `config.json`; only a guess, a Reset or a Solve guess counts as
activity - opening or reloading the page doesn't), can be evicted by newer sessions once
`MAX_SESSIONS` is reached, and on Render doesn't survive a restart. A game
the server no longer has (expired, or ended with New Game in another tab)
sends you back to the setup screen with a message; a game also played in
another tab is reloaded where the server has it.

The on-screen keyboard (Play/Assisted) can be toggled between QWERTY and
AZERTY layouts - purely cosmetic rearrangement of the clickable keys;
physical typing already follows whatever layout the OS/keyboard is set to,
regardless of this toggle.

The `Theme: Auto/Light/Dark` button in the header cycles a manual color
theme override, stacked on top of the automatic `prefers-color-scheme`
detection (`Auto`, the default, always follows the OS/browser setting). The
choice persists in `localStorage` across reloads. The app is also
installable (manifest + icon, `frontend/manifest.json`) via the browser's
"Install app"/"Add to Home Screen" prompt, for quicker launching - it still
needs the backend to be reachable to do anything, so this isn't offline
support.
