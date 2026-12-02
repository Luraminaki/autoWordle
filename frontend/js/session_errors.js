// What the game and Solve screens do when the server says their session is
// gone or no longer matches what they show (another tab played, a reset...).

import { ApiError, errorMessage, getGameSessionStats, isSessionGone } from './api.js';
import { ErrorCode } from './statics.js';
import { clearSession } from './storage.js';
import { showToast } from './toast.js';

// Refusals meaning the screen is behind the server's session: reload it from there.
const RESYNC_CODES = new Set([ErrorCode.SESSION_CONFLICT, ErrorCode.NO_TRIES_REMAINING, ErrorCode.SUBMIT_IN_SOLVE_MODE]);

// Forget a session the server no longer has, say so, and go back to setup.
function leaveGoneSession(onGone) {
  clearSession();
  showToast(`${errorMessage(ErrorCode.SESSION_NOT_FOUND)}. Start a new game.`);
  onGone();
}

/**
 * Reload the session from the server and hand its stats to `onResync`, which
 * shows it again; a session gone meanwhile goes back to setup instead.
 *
 * @param {string} sessionUuid The session.
 * @param {{onGone: Function, onResync: Function}} navigation Where to go next.
 * @param {string} reason What the toast says happened.
 */
export async function resyncSession(sessionUuid, { onGone, onResync }, reason) {
  let response;
  try {
    response = await getGameSessionStats(sessionUuid);
  } catch (err) {
    if (isSessionGone(err)) leaveGoneSession(onGone);
    else showToast(`Could not reload the game: ${err.message}`);
    return;
  }
  showToast(reason);
  onResync(response.session_stats);
}

/**
 * React to an error about the session itself: gone (back to setup) or out of
 * date (reloaded from the server).
 *
 * @param {Error} err What a session call threw.
 * @param {string} sessionUuid The session.
 * @param {{onGone: Function, onResync: Function}} navigation Where to go next.
 * @returns {Promise<boolean>} Whether it was handled; when not, the error is the caller's to show.
 */
export async function handleSessionError(err, sessionUuid, navigation) {
  if (isSessionGone(err)) {
    leaveGoneSession(navigation.onGone);
    return true;
  }
  if (!(err instanceof ApiError) || !RESYNC_CODES.has(err.code)) return false;
  await resyncSession(sessionUuid, navigation, 'This game changed elsewhere (another tab?) - showing where it is now');
  return true;
}
