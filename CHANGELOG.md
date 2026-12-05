# CHANGELOG

- 0.4.2: Link previews.
  - **Frontend**: the page carries a description, its author and Open Graph
    tags (`og:title`, `og:type`, `og:description`), so a shared link shows a
    preview on Discord and the like, as pySET and goSwitch do.

- 0.4.1: Clearer startup logs, CI fix.
  - **Logs**: startup now logs each word list's total (`Found language
    <fr>: 90618 words in fr.txt`), then the words loaded for each length
    (`Loaded 3456 5-letter words from fr.txt`) instead of an unlabelled
    `Found 3456 words...`. A length without solver data on disk logs that
    Solve and Assisted need a build ("Build solver data"), instead of
    "solver is thus unavailable".
  - **CI**: the lint job installs into `.venv`, where `pyproject.toml`
    points basedpyright (it stopped on a config error without it).

- 0.4.0: On-the-fly solver, bug fixes, faster frontend, and an API/config clean-up.
  - **Solver**: a new numpy solver (`modules/solver.py`) computes patterns
    and rankings on the fly, so "Build solver data" now takes seconds and
    writes only `<list>_<N>_info.csv`: `wordle.txt` at 5 letters went from
    5 s and 102 MB on disk to 0.22 s, `en.txt` at 6 letters from 60 s and
    1.18 GB to 2.3 s. Turns are much faster too (a late-game Assisted turn:
    188 -> 6.3 ms on `wordle.txt`, 686 -> 17 ms on `en.txt` at 6 letters),
    and a worker's peak memory over 40 games went from 199 to 81 MB. The
    previous SQLite compendium design moved to `autoWordle/legacy/`, still
    available with the new `use_compendium` config key (default `false`).
    Solver data is not shipped with the repository: it's built on first use
    (see [THE SOLVER](README.md#the-solver)).
  - **Better guesses**: on equal information, the suggested guess is now
    one that can still be the answer (average game on 40 seeded Assisted
    `wordle.txt` games: 3.65 -> 3.35 guesses).
  - **Frontend**: a "?" How-to-play guide in the header (game modes, every
    field of the hints panel); Assisted mode shows its hints from the start
    of the game (new `POST /get_initial_hints`); on-screen keys give visible
    press feedback; centered game and Solve screens.
  - **Fixes**:
    - An all-green guess in Solve/Assisted showed "No matching candidates".
    - A pattern no candidate matches (a typo in Solve) emptied the pool and
      broke every later guess of the session; it's now refused and the
      session is left as it was.
    - Reset didn't clear the previous hints in Assisted mode, and allowed
      switching to Solve/Assisted without solver data (it now checks the
      mode like creation does).
    - Elimination suggestions were labelled one too high (a 5-letter game's
      best group showed "6"); they're now listed from most to least letters
      covered. Letters known from several guesses were counted twice, and
      the hints flagged letters as repeated when they weren't.
    - Running out of tries reported `INVALID_WORD` instead of
      `NO_TRIES_REMAINING`.
    - The shipped `MAX_SESSIONS` was 5: a sixth concurrent game was refused.
      It's now 200, and a full store evicts the least recently active
      session instead of refusing new ones.
    - On Render every visitor shared one rate-limit budget (Render's proxy
      address); limits are now per visitor once
      `AUTOWORDLE_CLIENT_IP_HEADER=CF-Connecting-IP` is set in the service's
      Environment tab (see `client_ip_header` below).
      Only a header holding an IP address is used, and the limiter tracks at
      most 10,000 visitors at once, so forged headers can't exhaust memory.
      Rate-limit windows no longer jump with the system clock.
    - Huge word lengths are refused (a length of 21 exhausted the server's
      memory): see `min_word_length`/`max_word_length` below.
    - Startup crashed on a language file name containing an underscore
      (`en_gb.txt`), and `en` picked up `ten`'s solver data.
    - Solver data is written atomically (a crash or another worker can no
      longer leave or read a half-written file), and SQLite updates (session
      limit, build queue) run in real transactions.
    - A build left stuck by a crashed worker no longer blocks the queue,
      solver data built by another worker is seen without a restart, and
      a failed build no longer sends internal error details to the browser.
    - Log files: each process writes its own `autoWordle.<pid>.log` (workers
      used to race on one file's rotation). An unexpected error's traceback
      is logged once (by the server), not twice.
    - The self-play script's median and failure counts were wrong.
    - A `default_word_lengths` length a word list has no word of (`6` with
      `wordle.txt`) stopped startup: that list now just doesn't offer it
      (logged).
    - With `use_compendium`, the compendium's database connections were
      never closed (the test suite failed with `ResourceWarning` on Python
      3.13 and 3.14): they're now closed at shutdown. A failing compendium
      lookup ("database is locked") no longer reads as "no candidate left".
    - Stopping the server while a build restarted by a progress stream was
      running could close the build queue's database under it: shutdown now
      waits for the build.
    - A build presumed dead (reclaimed as stale) that was in fact still
      running could, when it finished, mark its failed job done and start
      the next queued build while another one ran. Each build now owns its
      job: a reclaimed or restarted build's progress and result are dropped,
      and two builds of one word list no longer share a temporary file.
    - An expired session stayed playable until someone created a game or
      opened the setup screen (which purge them): it's now refused as
      `SESSION_NOT_FOUND` as soon as it's idle for `SESSION_TTL_SECONDS`.
      Only a guess, a Reset or a Solve guess counts as activity: opening or
      reloading the page doesn't keep a game alive.
    - Many simultaneous solver requests could exhaust a 512 MB instance
      (40 full-list rankings on `fr.txt` at 8 letters: +579 MB): at most one
      ranking per usable CPU now runs at once, and pattern codes take half
      the memory (+69 MB with 2 CPUs, same total time). On Render, set
      `AUTOWORDLE_MAX_CONCURRENT_RANKINGS=1` (see INSTALL).
  - **API**: CORS removed (the frontend is same-origin). New error codes
    `SESSION_NOT_FOUND`, `SESSION_CONFLICT` (two overlapping requests on one
    session), `WORD_LENGTH_OUT_OF_RANGE` and `INVALID_LENGTH`. Refusals that
    sent free text now send a code too (`UNAVAILABLE_LANGUAGE_LENGTH`,
    `SOLVER_DATA_MISSING`, `SUBMIT_IN_SOLVE_MODE`, `UNKNOWN_LANGUAGE`, and
    `BUILD_FAILED`/`BUILD_STALLED` for a build), `INVALID_WORD` no longer
    echoes the word, and the frontend shows a sentence for every code.
    `/get_app_sources` no longer sends the server's `config`. Unexpected
    errors are HTTP 500 with `{"status": "ERROR", "error": "INTERNAL_ERROR"}`,
    invalid requests (including malformed patterns and `max_tries` over 50)
    HTTP 422. `/get_word_to_guess` answers in every mode (a deliberate
    debug cheat). `/get_app_sources` lists each language's `word_lengths`,
    and a Play game at a length not loaded at startup loads it instead of
    answering `UNAVAILABLE_LANGUAGE_LENGTH`. `/create_game_session` answers
    the new session's `session_stats`, `/submit_guess` the session's
    `current_tries`, and the hints (`guess_stats`) gain `pool_size` and
    `elimination_counts` while `pool_words` and `elimination_suggestions`
    keep only what the panel shows. Every answer carries a `Cache-Control`
    header (API answers `no-store`). `/docs` shows the real version. See
    [API](README.md#api).
  - **Config** (see [config.json reference](INSTALL.md#configjson-reference)):
    new `min_word_length`/`max_word_length` (default 4-8),
    `client_ip_header` (default and shipped `null`; on Render set
    `AUTOWORDLE_CLIENT_IP_HEADER=CF-Connecting-IP`), `max_concurrent_rankings`
    (default `null`: one per usable CPU) and `use_compendium`. Every key can
    be overridden by an `AUTOWORDLE_<KEY>` environment variable or a `.env`
    line next to `config.json` (environment > `.env` > `config.json` >
    defaults; see `.env.example`), with the same validation. New runtime
    dependency: `pydantic-settings`. Unknown keys are now
    rejected at startup (remove `compute_best_opening` from an old
    `config.json`), and so is an invalid `logging_level`.
  - **Deployment and tooling**: `uvicorn` is a declared dependency,
    `fastapi-cli` moved to the `[dev]` extras (the app never needed it at
    runtime), runtime dependencies have upper bounds, and INSTALL documents the Render setup
    (one worker; data lost on restart). Dev tools now include
    `basedpyright`, `pylint`, `radon`, `vulture` and `httpx2` (replacing
    `httpx`); warnings fail the test suite, and convention tests check
    docstrings, dead code, duplication and complexity. The license is
    declared as an SPDX expression (`GPL-3.0-only`; building needs
    setuptools 77.0.3+, which pip fetches itself), which silences
    setuptools' deprecation warning, and `build/` (left by `pip install .`)
    is git-ignored. pylint leaves line length to ruff.
  - **Frontend tooling and code** (tooling for development only; Render's build is unchanged):
    ESLint (`package.json`, `eslint.config.js`: recommended rules plus
    complexity, size, `eqeqeq` and `prefer-const` limits), Node unit tests
    of the frontend modules (`tests/js/`, run by `pytest` too), end-to-end
    tests in Chromium (`tests/e2e/`, marked `e2e`, with `pytest-playwright`
    in the `[dev]` extras), and a GitHub Actions CI running every check and
    suite. The stylesheet is split by screen (`frontend/css/base.css`,
    `setup.css`, `game.css`, `solve.css`, `hints.css`, `modal.css`) with one
    light/dark palette (`light-dark()`), and the game screen's guess flow,
    the hints panel, board, keyboard, precompute progress and API error
    handling were split into smaller functions for the limits (ESLint has
    no exception left); unused status constants were dropped.
  - **Frontend fixes** (found playing the real app in a browser):
    - Pressing Enter after clicking a button (Reset, New Game, the layout
      toggle, "?") also clicked it again: a guess typed after a Reset reset
      the game a second time. Enter now always submits the guess on the
      game screen (Space still activates a focused button), and on-screen
      keys no longer keep the focus.
    - Letters typed while the "How to play" guide was open landed on the
      board; the guide now keeps the keyboard (Tab stays inside it) and
      gives the focus back when closed.
    - An Enter pressed while a guess was flipping was lost; it's now sent
      right after it.
    - In Solve, Enter on a pattern tile changed its color instead of
      submitting the guess.
    - A game that no longer exists on the server (expired, or ended in
      another tab) left every guess shaking forever; you're now told and
      sent back to the setup screen. A game also played in another tab is
      reloaded as the server has it instead of drifting out of step.
    - Error messages are now always sentences: a server error, an
      unreachable server, a timeout, too many requests or a cut-off answer
      no longer show "HTTP 500", "Failed to fetch" or raw parser errors, and
      invalid fields are named ("Max tries must be between 1 and 50").
    - Assisted: the hints could stop narrowing for good when loading them
      failed once, or when the page was reloaded at the wrong moment; a
      failed load is now retried and reported in the panel, and the hints
      catch up on the next guess or after a reload. After a reload the
      panel shows the current hints instead of an empty box.
    - Typing during a slow start of an Assisted game could be wiped out
      when the opening hints arrived.
    - Fast clicks after a Reset or New game could apply a stale answer to
      the new game, and a loss banner from before a Reset could appear on
      the new one. When the answer can't be fetched at the end of a lost
      game, the banner now says why. Letters typed while the winning guess
      flipped stayed on the board under the banner.
    - "Build solver data" left Start disabled after the build, never showed
      that it was done, kept reporting its progress after you picked another
      language or length (and even during a game), and showed "~0s left"
      before starting. Losing the server
      during a build or on page load left the setup screen stuck with a
      misleading message: it now says what happened and offers "Try again".
    - The setup screen only offered the configured default lengths: it now
      offers every length (4 to 8) the language's word list has, Play
      starting at once and Solve/Assisted offering to build their data.
    - A Max tries of 0 silently became 6, and over 50 showed
      "[object Object]", then an unclear server message; both are now
      refused with the allowed range.
    - The header's version and game count stayed empty when the page opened
      straight into a game.
    - A corrupt saved session broke the page's start; only the session ID
      is stored now (older entries are converted). Pressing Enter twice in
      the Resume field resumed the game twice.
    - Phones: the page was wider than the screen (320 to 375 px) and
      8-letter boards overflowed; tiles now size to the word length. The
      Solve hints got the same card look as Assisted's.
    - Accessibility: darker tile, key and button colors so letters stay
      readable (light theme yellow and green were 2.1:1 and 2.8:1), larger
      key letters, no animations under "reduce motion", tiles announced by
      screen readers, a labelled "?" button, and longer-lasting long
      messages.
    - The hints panel's "Information gained so far" was in fact the
      uncertainty left (log2 of the candidates): it's now labelled so, and
      the guide explains when "Best next guess" comes from the whole
      dictionary, what "×N" means, and that elimination suggestions aren't
      all candidates. The guide pointed to a "Resume a session" heading
      that didn't exist; it does now.
    - The server log spelled a refused Solve guess as letter codes.
  - **Faster pages and hints** (measured on a throttled phone profile:
    150 ms latency, 1.6 Mbps down, 4x slower CPU):
    - The hints answers carry only what the panel shows (the best 12
      candidates, the best 5 suggestions of each group, and how many there
      are): an `en.txt` 6-letter opening went from 282 KB to 1.2 KB,
      `wordle.txt`'s from 83 KB to 1.0 KB, and a guess's hints from up to
      142 KB to about 1 KB.
    - Starting an Assisted game shows its hints in 0.4 s instead of 1.0 s
      (`wordle.txt`) and 2.0 s (`en.txt`, 6 letters), and the board in
      0.2 s instead of 0.4 s: the game is created and shown in one request.
    - After a guess in Assisted mode, the hints are asked for while the
      tiles flip and appear as soon as they're done (1.6 s -> 1.3-1.4 s from
      Enter to updated hints).
    - The setup screen asks for the version, the game count and the
      languages at once instead of one after the other.
    - Stylesheets and modules are served under content-hashed URLs,
      cached for a year, with every module preloaded in parallel: the first
      visit is ready in 1.23 s instead of 1.49 s. The page itself is now
      always revalidated, so a deploy is never hidden behind a stale cache;
      that costs a returning visit one round trip (0.20 s -> 0.36 s, a
      reload is unchanged at 0.36 s). A proxy's weakened ETag (Cloudflare)
      still gets the short "not modified" answer.
- 0.3.1: Backend hardening and frontend polish.
  Every API route is now rate-limited per client IP (`DEFAULT_RATE_LIMIT_PER_MINUTE`,
  default 60/min), with a stricter dedicated limit on `POST /precompute`
  (`PRECOMPUTE_RATE_LIMIT_PER_MINUTE`, default 5/min) since a build can run
  for minutes of real CPU time - see [ARCHITECTURE](README.md#architecture).
  `precompute_jobs.sqlite` now prunes finished (`done`/`failed`) rows older
  than an hour, mirroring the existing session-expiry purge pattern, instead
  of accumulating them for the life of the process. The frontend gained a
  manual light/dark/auto theme toggle (persisted in `localStorage`, stacked
  on top of the existing `prefers-color-scheme` detection) and a PWA
  manifest + icon for installability (no offline support - the app still
  needs the backend for everything it does) - see
  [PLAYING THE GAME](README.md#playing-the-game). `api.js` also now surfaces
  the server's actual error detail (e.g. a 429's message) instead of a bare
  `HTTP <code>` for any non-2xx response.
- 0.3.0: Frontend - a full pure JS/HTML/CSS web UI (no framework, no build
  step) covering all three game modes, session persistence with a
  resume-by-ID fallback for browsers that clear `localStorage` on close, an
  in-browser trigger for the `POST /precompute` build with live progress,
  and a QWERTY/AZERTY on-screen keyboard toggle - see
  [PLAYING THE GAME](README.md#playing-the-game). `main.py` now serves
  `frontend/` directly instead of a leftover `frontend/.output/public/`
  convention from before the "no build tooling" decision.
  `reset_game_session` now returns the freshly-reset session state
  (`session_stats`) directly instead of requiring a separate
  `get_game_session_stats` call afterward, closing a window where a network
  hiccup between the two could leave a client's view of a session out of
  sync with the server post-reset.
  `create_game_session` now purges expired sessions before checking the
  `MAX_SESSIONS` cap, same as `get_active_games` already did - previously
  only `get_active_games` triggered that cleanup, so the cap could reject a
  new session based on others that were already expired but not yet swept.
  The running version is now read from installed package metadata
  (`importlib.metadata`) instead of being duplicated in `config.json`.
  Also fixes a Windows-only bug where `word_codec.save_words_information`
  wrote CSV rows with doubled line endings (missing `newline=''`),
  corrupting `*_info.csv` sidecars on that platform.
- 0.2.2: Exhaustive-data precomputation can now be triggered on demand
  through the API (`POST /precompute`) instead of only at process startup or
  via a manual CLI command, with live progress/ETA over Server-Sent Events
  (`GET /precompute_progress`) - see [THE SOLVER](README.md#the-solver).
- 0.2.0: Backend refresh - package restructure, Pydantic-based API contracts,
  several bugfixes (see below), SQLite/multiprocessing optimizations, ruff
  linting, a real pytest suite, `pyproject.toml` packaging, real `logging`
  (rotating file + console) instead of bare `print()`, and SQLite-backed
  session persistence (survives restarts, safe across multiple workers)
  instead of a process-local in-memory dict.
  Pattern-compendium precomputation now streams straight to the
  SQLite cache instead of materializing the full `O(n**2)` compendium in
  memory first, and computes each guess's patterns against the whole pool as
  a batch of vectorized numpy array operations instead of one Python call per
  pair - ~10x lower peak RSS and ~2x faster at real dictionary scale (see
  [THE SOLVER](README.md#the-solver)). Also fixes a scoring bug in
  `compute_pattern` for guesses with a repeated letter where one occurrence
  is an exact match (e.g. guessing "jelly" against "allay" incorrectly
  scored the second "l" as black instead of yellow) - existing precomputed
  sidecars need regenerating.
- 0.1.0-alpha: First release