// Solve screen controller: manual word + pattern entry for an external
// puzzle, guess history, solver hints.

import { getGuessStats } from './api.js';
import { labelTile, setWordLength } from './board.js';
import { renderHints, showHintsMessage } from './hints.js';
import { StatusLetter, patternToEmoji, emojiToStatuses, statusLabel, describeGuess } from './statics.js';
import { saveSessionId } from './storage.js';
import { announce } from './announce.js';
import { handleSessionError } from './session_errors.js';
import { wireCopyButton, wireNewGameButton } from './session_actions.js';

const el = {
  screen: document.getElementById('screen-solve'),
  badgeLang: document.getElementById('solve-badge-lang'),
  newGame: document.getElementById('solve-new'),
  sessionId: document.getElementById('solve-session-id'),
  copySessionId: document.getElementById('solve-copy-session-id'),
  history: document.getElementById('solve-history'),
  inputRow: document.getElementById('solve-input-row'),
  patternRow: document.getElementById('solve-pattern-row'),
  submit: document.getElementById('solve-submit'),
  error: document.getElementById('solve-error'),
  hints: document.getElementById('solve-hints-panel'),
};

const NEXT_STATUS = {
  [StatusLetter.MISS]: StatusLetter.MISPLACED,
  [StatusLetter.MISPLACED]: StatusLetter.EXACT,
  [StatusLetter.EXACT]: StatusLetter.MISS,
};

// The solve session on screen, or null off this screen. Replaced by every
// showSolve(): a getGuessStats() answer arriving for an older one is dropped.
let solve = null;
let letterInputs = [];
let patternTiles = [];
let patternStatuses = [];
// {onExit, onGone, onResync} from app.js.
let navigation = null;

function showError(message) {
  el.error.textContent = message;
  el.error.hidden = false;
}

function buildInputRow(wordLength) {
  el.inputRow.innerHTML = '';
  letterInputs = [];

  for (let i = 0; i < wordLength; i += 1) {
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'solve-letter';
    input.maxLength = 1;
    input.setAttribute('aria-label', `Letter ${i + 1}`);

    input.addEventListener('input', () => {
      input.value = input.value.replace(/[^a-zA-Z]/g, '').toLowerCase();
      if (input.value && i < wordLength - 1) letterInputs[i + 1].focus();
    });

    input.addEventListener('keydown', (event) => {
      if (event.key === 'Backspace' && !input.value && i > 0) {
        letterInputs[i - 1].focus();
      } else if (event.key === 'Enter') {
        handleSubmit();
      }
    });

    el.inputRow.appendChild(input);
    letterInputs.push(input);
  }
}

function setPatternStatus(tile, index, status) {
  patternStatuses[index] = status;
  tile.className = `pattern-tile status-${status}`;
  tile.setAttribute('aria-label', `Letter ${index + 1} pattern: ${statusLabel(status)}`);
}

function buildPatternRow(wordLength) {
  el.patternRow.innerHTML = '';
  patternTiles = [];
  patternStatuses = new Array(wordLength).fill(StatusLetter.MISS);

  for (let i = 0; i < wordLength; i += 1) {
    const tile = document.createElement('button');
    tile.type = 'button';
    tile.title = 'Click (or Space) to cycle: miss / misplaced / exact';
    setPatternStatus(tile, i, StatusLetter.MISS);
    tile.addEventListener('click', () => setPatternStatus(tile, i, NEXT_STATUS[patternStatuses[i]]));
    // Enter submits from anywhere in the entry, as from the letter boxes; a
    // tile cycles with a click or Space only.
    tile.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      handleSubmit();
    });
    el.patternRow.appendChild(tile);
    patternTiles.push(tile);
  }
}

function resetInputs() {
  letterInputs.forEach((input) => {
    input.value = '';
  });
  patternTiles.forEach((tile, i) => setPatternStatus(tile, i, StatusLetter.MISS));
  if (letterInputs[0]) letterInputs[0].focus();
}

function appendHistoryRow(word, pattern) {
  const statuses = emojiToStatuses(pattern);
  const row = document.createElement('div');
  row.className = 'solve-history-row';

  [...word].forEach((letter, i) => {
    const tile = document.createElement('div');
    tile.className = `tile filled status-${statuses[i]}`;
    labelTile(tile, letter, statuses[i]);
    row.appendChild(tile);
  });

  el.history.appendChild(row);
}

function showGuessStats(word, pattern, guessStats) {
  appendHistoryRow(word, pattern);
  announce(`Guess ${word}: ${describeGuess(word, pattern)}. ${guessStats.pool_words.length} candidates remaining.`);
  renderHints(el.hints, guessStats);
  resetInputs();
}

async function handleSubmit() {
  // The Enter key (from a letter box or a pattern tile) calls this directly,
  // bypassing the button - guard on its disabled state so a fast Enter-then-
  // click (or repeated Enter) can't send a second overlapping getGuessStats.
  if (el.submit.disabled) return;
  el.error.hidden = true;

  const current = solve;
  const word = letterInputs.map((input) => input.value).join('');
  if (word.length !== current.wordLength) {
    showError('Enter all letters before submitting');
    return;
  }
  const pattern = patternToEmoji(patternStatuses);

  el.submit.disabled = true;
  try {
    const response = await getGuessStats(current.uuid, word, pattern);
    if (solve !== current) return; // another session is shown now - drop the answer
    if (response.guess_stats) showGuessStats(word, pattern, response.guess_stats);
    else showError('No matching candidates - check the word and pattern');
  } catch (err) {
    if (solve === current && !(await handleSessionError(err, current.uuid, navigation))) showError(err.message);
  } finally {
    // Always: nothing else re-enables it for the next session.
    el.submit.disabled = false;
  }
}

/** Stop the solve session on screen: late answers find it gone. */
export function leaveSolve() {
  solve = null;
}

export function mountSolve(nav) {
  navigation = nav;
  el.submit.addEventListener('click', handleSubmit);
  wireNewGameButton(el.newGame, () => solve.uuid, { detach: leaveSolve, onExit: nav.onExit });
  wireCopyButton(el.copySessionId, () => solve.uuid);
}

/** Show a Solve session from its server stats (new, resumed or resynced). */
export function showSolve(stats) {
  solve = { uuid: stats.session_uuid, wordLength: stats.word_length };
  saveSessionId(solve.uuid);
  el.sessionId.textContent = solve.uuid;
  setWordLength(el.screen, solve.wordLength);

  el.badgeLang.textContent = `${stats.lang} · ${stats.word_length} letters`;
  el.error.hidden = true;
  // The hints of a resumed session aren't kept: the next guess brings them back
  // (asking for the last one again would record it twice in Solve mode).
  if (stats.guesses.length) showHintsMessage(el.hints, 'Enter your next guess to see the hints again.');
  else renderHints(el.hints, null);

  el.history.innerHTML = '';
  stats.guesses.forEach((word, idx) => appendHistoryRow(word, stats.patterns[idx]));

  buildInputRow(solve.wordLength);
  buildPatternRow(solve.wordLength);
  resetInputs();
}
