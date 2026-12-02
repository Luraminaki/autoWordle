// Guess grid: maxTries rows x wordLength tiles. One instance per active
// Play/Assisted game screen.

import { emojiToStatuses, statusLabel, describeGuess } from './statics.js';
import { announce } from './announce.js';

const REVEAL_STAGGER_MS = 150;
const WIN_POP_STAGGER_MS = 100;

// Single source of truth is the CSS custom property (--tile-reveal-ms in
// style.css's :root), which also drives .tile.reveal's actual animation
// duration - reading it here instead of a second hardcoded constant means
// the two can never drift out of sync.
const REVEAL_DURATION_MS = Number(
  getComputedStyle(document.documentElement).getPropertyValue('--tile-reveal-ms'),
) || 500;

function buildRows(container, wordLength, maxTries) {
  container.innerHTML = '';
  const rows = [];

  for (let r = 0; r < maxTries; r += 1) {
    const rowEl = document.createElement('div');
    rowEl.className = 'board-row';
    const tiles = [];

    for (let c = 0; c < wordLength; c += 1) {
      const tile = document.createElement('div');
      tile.className = 'tile';
      rowEl.appendChild(tile);
      tiles.push(tile);
    }

    container.appendChild(rowEl);
    rows.push({ el: rowEl, tiles });
  }
  return rows;
}

function labelTile(tile, letter, status) {
  tile.textContent = letter;
  tile.setAttribute('aria-label', `${letter}: ${statusLabel(status)}`);
}

// Flips the tiles one after the other; resolves once the last flip has finished.
function revealTiles(tiles, word, statuses) {
  tiles.forEach((tile, i) => {
    labelTile(tile, word[i], statuses[i]);
    setTimeout(() => {
      tile.classList.add('reveal', `status-${statuses[i]}`);
    }, i * REVEAL_STAGGER_MS);
  });

  const totalMs = (tiles.length - 1) * REVEAL_STAGGER_MS + REVEAL_DURATION_MS;
  return new Promise((resolve) => setTimeout(resolve, totalMs));
}

function paintTiles(tiles, word, statuses) {
  tiles.forEach((tile, i) => {
    labelTile(tile, word[i], statuses[i]);
    tile.classList.add('filled', `status-${statuses[i]}`);
  });
}

function popTiles(tiles) {
  tiles.forEach((tile, i) => {
    setTimeout(() => tile.classList.add('win-pop'), i * WIN_POP_STAGGER_MS);
  });
}

function restartShake(rowEl) {
  rowEl.classList.remove('shake');
  void rowEl.offsetWidth; // restart animation
  rowEl.classList.add('shake');
}

// Shows the letters typed so far on a row's tiles, the rest empty.
function showTyped(tiles, letters) {
  tiles.forEach((tile, i) => {
    tile.textContent = letters[i] || '';
    tile.classList.toggle('filled', Boolean(letters[i]));
  });
}

export function createBoard(container, wordLength, maxTries) {
  const rows = buildRows(container, wordLength, maxTries);
  let currentRow = 0;
  let currentGuess = [];

  function renderCurrentRow() {
    showTyped(rows[currentRow].tiles, currentGuess);
  }

  // Internal only - no caller outside this module needs to know the row
  // count directly, they call typeLetter/backspace/commitGuess and let the
  // board enforce its own bounds.
  function isGameOver() {
    return currentRow >= maxTries;
  }

  return {
    getCurrentGuess() {
      return currentGuess.join('');
    },

    isCurrentRowFull() {
      return currentGuess.length === wordLength;
    },

    typeLetter(letter) {
      if (isGameOver() || currentGuess.length >= wordLength) return;
      currentGuess.push(letter);
      renderCurrentRow();
    },

    backspace() {
      if (isGameOver() || currentGuess.length === 0) return;
      currentGuess.pop();
      renderCurrentRow();
    },

    shakeCurrentRow() {
      restartShake(rows[currentRow].el);
    },

    /** Reveals `word`/`pattern` (emoji string) on the current row, then advances. Resolves with per-letter statuses once the flip animation finishes. */
    async commitGuess(word, pattern) {
      const statuses = emojiToStatuses(pattern);
      const revealed = revealTiles(rows[currentRow].tiles, word, statuses);
      announce(`Guess ${word}: ${describeGuess(word, pattern)}.`);

      currentRow += 1;
      currentGuess = [];

      await revealed;
      return statuses;
    },

    popWinningRow() {
      popTiles(rows[currentRow - 1].tiles);
    },

    /** Replays past guesses/patterns instantly (no animation) - used to resume a session. */
    rehydrate(guesses, patterns) {
      guesses.forEach((word, idx) => paintTiles(rows[idx].tiles, word, emojiToStatuses(patterns[idx])));
      currentRow = guesses.length;
      currentGuess = [];
    },
  };
}
