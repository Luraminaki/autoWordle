// Keeps an Assisted game's hints panel in step with its guesses.
//
// The server narrows an Assisted game's candidate pool only when asked for a
// guess's statistics (get_guess_stats, separate from submit_guess). If that
// second call fails, or the page reloads between the two, the pool misses a
// guess. get_guess_stats is idempotent in Assisted mode (narrowing by a guess
// already applied changes nothing), so every guess not known to be applied is
// simply requested (again), in order, before the panel shows the latest one.

import { getGuessStats, getInitialHints, retryOnce } from './api.js';
import { renderHints, showHintsMessage } from './hints.js';

/**
 * Create the panel keeper of one game.
 *
 * @param {HTMLElement} container The hints panel.
 * @param {string} sessionUuid The game's session.
 * @param {object} options How it ties into the game.
 * @param {number} options.hinted Guesses whose statistics the server is known to have applied.
 * @param {() => boolean} options.isCurrent False once the game was left or replaced: stop drawing.
 * @param {(err: Error) => Promise<boolean>} options.onSessionError Handles a session-level
 *     error (gone, out of date), telling whether it did.
 * @returns {{sync: (history: {words: string[], patterns: string[]}) => Promise<void>}} `sync`
 *     brings the panel up to `history` (read when its turn comes); calls run one after the other.
 */
export function createHintsSync(container, sessionUuid, { hinted, isCurrent, onSessionError }) {
  let hintedCount = hinted;
  let queue = Promise.resolve();

  // The call's answer, or null once its failure is shown (retried once first: it's idempotent).
  async function fetchHints(call) {
    try {
      return await retryOnce(call);
    } catch (err) {
      if (isCurrent() && !(await onSessionError(err))) {
        showHintsMessage(container, `Could not load the hints: ${err.message}. They catch up after your next guess.`);
      }
      return null;
    }
  }

  function show(guessStats) {
    if (guessStats) renderHints(container, guessStats);
    else showHintsMessage(container, 'No solver hints for this position.');
  }

  async function catchUp({ words, patterns }) {
    if (!isCurrent()) return;
    if (words.length === 0) {
      const response = await fetchHints(() => getInitialHints(sessionUuid));
      if (response && isCurrent()) show(response.guess_stats);
      return;
    }
    while (hintedCount < words.length) {
      const index = hintedCount;
      const response = await fetchHints(() => getGuessStats(sessionUuid, words[index], patterns[index]));
      if (!response || !isCurrent()) return;
      hintedCount = index + 1;
      if (hintedCount === words.length) show(response.guess_stats);
    }
  }

  return {
    sync(history) {
      // Nothing shown yet (a new or resumed game): say hints are coming.
      if (container.hidden) showHintsMessage(container, 'Loading hints…');
      queue = queue.then(() => catchUp(history));
      return queue;
    },
  };
}
