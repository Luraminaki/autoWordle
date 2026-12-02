// The session buttons the game and Solve screens share: copy the session ID, New Game.

import { deleteGameSession } from './api.js';
import { copyToClipboard } from './clipboard.js';
import { clearSession } from './storage.js';
import { showToast } from './toast.js';

/**
 * Make `button` copy the current session's ID.
 *
 * @param {HTMLButtonElement} button The Copy button.
 * @param {() => string} currentUuid The session shown when it's clicked.
 */
export function wireCopyButton(button, currentUuid) {
  button.addEventListener('click', async () => {
    try {
      await copyToClipboard(currentUuid());
      showToast('Session ID copied to clipboard');
    } catch (err) {
      showToast(`Could not copy (${err.message}) - select the ID text and copy it manually`);
    }
  });
}

/**
 * Make `button` end the current session (deleted server-side when reachable) and go to setup.
 *
 * @param {HTMLButtonElement} button The New Game button.
 * @param {() => string} currentUuid The session shown when it's clicked.
 * @param {{detach: () => void, onExit: () => void}} steps `detach` stops the screen at once
 *     (a request still in flight must not draw on it any more); `onExit` goes to setup.
 */
export function wireNewGameButton(button, currentUuid, { detach, onExit }) {
  button.addEventListener('click', async () => {
    const sessionUuid = currentUuid();
    detach();
    button.disabled = true;
    try {
      await deleteGameSession(sessionUuid);
    } catch {
      // best-effort: an unreachable server expires the session itself
    }
    clearSession();
    button.disabled = false;
    onExit();
  });
}
