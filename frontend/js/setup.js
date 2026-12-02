// Setup/lobby screen: language/length/mode pickers, precompute gating,
// session creation and resume.

import { getAppSources, createGameSession, getGameSessionStats, isSessionGone } from './api.js';
import { startPrecompute } from './precompute.js';
import { DEFAULT_MAX_TRIES, GameMode, MAX_TRIES_LIMIT, formatModeLabel } from './statics.js';
import { isSessionId, saveSessionId } from './storage.js';

const el = {
  lang: document.getElementById('setup-lang'),
  length: document.getElementById('setup-length'),
  mode: document.getElementById('setup-mode'),
  tries: document.getElementById('setup-tries'),
  start: document.getElementById('setup-start'),
  retry: document.getElementById('setup-retry'),
  error: document.getElementById('setup-error'),
  notice: document.getElementById('setup-notice'),
  precomputePanel: document.getElementById('precompute-panel'),
  precomputeStart: document.getElementById('precompute-start'),
  progressBar: document.getElementById('precompute-progress-bar'),
  progressFill: document.getElementById('precompute-progress-fill'),
  precomputeStatus: document.getElementById('precompute-status'),
  resumeUuid: document.getElementById('resume-uuid'),
  resumeStart: document.getElementById('resume-start'),
  resumeError: document.getElementById('resume-error'),
};

let appSources = null;
// Shows a session from its stats (app.js), once created or resumed here.
let onSession = null;
// The build whose progress the panel shows (startPrecompute's handle), or null.
let build = null;

function showMessage(target, message) {
  target.textContent = message;
  target.hidden = !message;
}

function replaceOptions(select, entries) {
  select.innerHTML = '';
  for (const [value, label] of entries) {
    const opt = document.createElement('option');
    opt.value = value;
    opt.textContent = label;
    select.appendChild(opt);
  }
}

function selectIfOffered(select, value) {
  if ([...select.options].some((o) => o.value === value)) select.value = value;
}

function isExhaustiveDataAvailable(lang, length) {
  return Boolean(appSources.langs[lang]?.pre_computed?.[String(length)]?.has_exhaustive_data);
}

// Every length the language's word list has words of, within the server's range.
function populateLengths() {
  const current = el.length.value;
  const lengths = appSources.langs[el.lang.value]?.word_lengths ?? [];
  replaceOptions(el.length, lengths.map((length) => [String(length), String(length)]));
  selectIfOffered(el.length, current);
}

function currentSelection() {
  return { lang: el.lang.value, length: el.length.value, mode: el.mode.value };
}

// Repopulating the selects resets each one to its first option: put the previous choice back.
function populate(selection) {
  replaceOptions(el.lang, Object.keys(appSources.langs).sort().map((lang) => [lang, lang]));
  replaceOptions(el.mode, Object.values(appSources.game_modes).map((mode) => [mode, formatModeLabel(mode)]));
  selectIfOffered(el.lang, selection.lang);
  populateLengths();
  selectIfOffered(el.length, selection.length);
  selectIfOffered(el.mode, selection.mode);
}

function resetPrecomputeUI() {
  el.progressBar.hidden = true;
  el.progressFill.style.width = '0%';
  el.precomputeStatus.textContent = '';
  el.precomputeStart.disabled = false;
}

// Stop following a build (it goes on server-side; Build again picks it back up).
function stopFollowingBuild() {
  if (build) build.close();
  build = null;
  resetPrecomputeUI();
}

/** Leave the setup screen: nothing of it keeps running behind another screen. */
export function leaveSetup() {
  stopFollowingBuild();
}

function updateAvailabilityGate() {
  const { lang, length, mode } = currentSelection();
  const needsSolverData = mode !== GameMode.PLAY;
  const available = Boolean(length) && (!needsSolverData || isExhaustiveDataAvailable(lang, length));

  el.start.disabled = !available;
  el.precomputePanel.hidden = !length || available;
}

function onSelectionChange() {
  showMessage(el.error, '');
  showMessage(el.notice, '');
  stopFollowingBuild();
  updateAvailabilityGate();
}

// Without sources there is nothing to start: say why, and offer to try again.
function showSourcesError(err) {
  appSources = null;
  [el.lang, el.length, el.mode].forEach((select) => replaceOptions(select, []));
  el.start.disabled = true;
  el.precomputePanel.hidden = true;
  showMessage(el.error, `Could not load the languages: ${err.message}`);
  el.retry.hidden = false;
}

export async function refreshSetup(selection = currentSelection()) {
  showMessage(el.error, '');
  el.retry.hidden = true;
  el.start.disabled = true;

  let response;
  try {
    response = await getAppSources();
  } catch (err) {
    showSourcesError(err);
    return;
  }

  appSources = response.app_sources;
  el.resumeStart.disabled = false;
  showMessage(el.resumeError, '');

  populate(selection);
  updateAvailabilityGate();
}

// The typed Max tries, or null when it isn't a whole number in range.
function readMaxTries() {
  const tries = Number(el.tries.value);
  return Number.isInteger(tries) && tries >= 1 && tries <= MAX_TRIES_LIMIT ? tries : null;
}

async function startGame() {
  showMessage(el.error, '');
  const maxTries = readMaxTries();
  if (maxTries === null) {
    showMessage(el.error, `Max tries must be a whole number between 1 and ${MAX_TRIES_LIMIT}`);
    el.tries.focus();
    return;
  }

  el.start.disabled = true;
  try {
    const response = await createGameSession(el.lang.value, Number(el.length.value), el.mode.value, maxTries);
    saveSessionId(response.session_uuid);
    // The answer carries the new session's stats: shown without another call.
    onSession(response.session_stats);
  } catch (err) {
    showMessage(el.error, err.message);
  } finally {
    // Back on setup later, the gate decides again.
    updateAvailabilityGate();
  }
}

function buildSolverData() {
  const built = currentSelection();
  el.precomputeStart.disabled = true;
  showMessage(el.notice, '');
  build = startPrecompute(built.lang, Number(built.length), {
    barEl: el.progressBar,
    fillEl: el.progressFill,
    statusEl: el.precomputeStatus,
    onDone: async () => {
      build = null;
      await refreshSetup(built);
      // The panel hides once the data is there: confirm it outside of it.
      showMessage(el.notice, `Solver data built for ${built.lang} at ${built.length} letters - you can start.`);
    },
    onError: (message) => {
      build = null;
      el.precomputeStart.disabled = false;
      el.precomputeStatus.textContent = `Error: ${message}`;
    },
  });
}

async function resumeSession() {
  // Enter in the field bypasses the button: the same guard covers both.
  if (el.resumeStart.disabled) return;
  const uuid = el.resumeUuid.value.trim();
  showMessage(el.resumeError, '');

  if (!isSessionId(uuid)) {
    showMessage(el.resumeError, uuid ? "That doesn't look like a session ID" : 'Enter a session ID first');
    return;
  }

  el.resumeStart.disabled = true;
  try {
    const response = await getGameSessionStats(uuid);
    el.resumeUuid.value = '';
    onSession(response.session_stats);
  } catch (err) {
    showMessage(
      el.resumeError,
      isSessionGone(err) ? 'No session found with that ID - double check it and try again' : err.message,
    );
  } finally {
    el.resumeStart.disabled = false;
  }
}

export function mountSetup(showSession) {
  onSession = showSession;
  el.tries.max = String(MAX_TRIES_LIMIT);
  el.tries.value = String(DEFAULT_MAX_TRIES);

  el.lang.addEventListener('change', () => {
    populateLengths();
    onSelectionChange();
  });
  el.length.addEventListener('change', onSelectionChange);
  el.mode.addEventListener('change', onSelectionChange);
  el.retry.addEventListener('click', () => refreshSetup());
  el.start.addEventListener('click', startGame);
  el.precomputeStart.addEventListener('click', buildSolverData);
  el.resumeStart.addEventListener('click', resumeSession);
  el.resumeUuid.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') resumeSession();
  });
}
