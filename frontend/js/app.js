// Entry point: resume-vs-setup routing, mounts whichever screen applies.

import { mountSetup, refreshSetup, leaveSetup } from './setup.js';
import { mountGame, showGame, leaveGame } from './game.js';
import { mountSolve, showSolve, leaveSolve } from './solve.js';
import { refreshMeta } from './meta.js';
import { getGameSessionStats, isSessionGone } from './api.js';
import { GameMode } from './statics.js';
import { loadSessionId, clearSession, getThemePreference } from './storage.js';
import { showToast } from './toast.js';
import { applyTheme, themeLabel, cycleTheme } from './theme.js';
import { initHelp } from './help.js';

const screens = {
  setup: { el: document.getElementById('screen-setup'), leave: leaveSetup },
  game: { el: document.getElementById('screen-game'), leave: leaveGame },
  solve: { el: document.getElementById('screen-solve'), leave: leaveSolve },
};

const themeToggle = document.getElementById('theme-toggle');

function initTheme() {
  const preference = getThemePreference();
  applyTheme(preference);
  themeToggle.textContent = themeLabel(preference);

  themeToggle.addEventListener('click', () => {
    themeToggle.textContent = themeLabel(cycleTheme());
  });
}

// Shows one screen; every other one is left (keyboard listener, build progress stream...).
function showScreen(name) {
  for (const [key, screen] of Object.entries(screens)) {
    if (key !== name) screen.leave();
    screen.el.hidden = key !== name;
  }
  refreshMeta();
}

async function goToSetup() {
  showScreen('setup');
  await refreshSetup();
}

/** Show a session from its server stats, on the screen of its mode. */
function showSession(stats) {
  if (stats.game_mode === GameMode.SOLVE) {
    showScreen('solve');
    showSolve(stats);
  } else {
    showScreen('game');
    showGame(stats);
  }
}

/** Load a session from the server and show it; back to setup when that fails. */
async function enterSession(sessionUuid) {
  let response;
  try {
    response = await getGameSessionStats(sessionUuid);
  } catch (err) {
    if (isSessionGone(err)) {
      // The backend says this session is gone (expired, evicted, deleted
      // elsewhere): the stored pointer is stale, discard it.
      clearSession();
      showToast('Your previous game has expired - start a new one.');
    } else {
      // Unreachable right now: the session may still be valid server-side, so
      // keep the only reference to it - a reload can resume it later.
      showToast(`Could not resume your game: ${err.message}. Reload the page to try again.`);
    }
    await goToSetup();
    return;
  }
  showSession(response.session_stats);
}

initTheme();
initHelp();

const navigation = { onExit: goToSetup, onGone: goToSetup, onResync: showSession };
mountSetup({ onSessionCreated: enterSession, onSessionResumed: showSession });
mountGame(navigation);
mountSolve(navigation);

const storedSessionId = loadSessionId();
if (storedSessionId) enterSession(storedSessionId);
else goToSetup();
