// Guess grid: maxTries rows x wordLength tiles. One instance per active
// Play/Assisted game screen.

import { emojiToStatuses, statusLabel, describeGuess } from './statics.js';
import { announce } from './announce.js';

const REVEAL_STAGGER_MS = 150;
const WIN_POP_STAGGER_MS = 100;

const REVEAL_MS_PROPERTY = '--tile-reveal-ms';

// Single source of truth is the CSS custom property (--tile-reveal-ms in
// base.css's :root, 0 under prefers-reduced-motion), which also drives
// .tile.reveal's actual animation duration - reading it instead of a second
// hardcoded constant means the two can never drift out of sync. Read per
// board (once per game), so a changed motion preference applies to the next
// game; a missing stylesheet fails loudly instead of guessing a duration.
function revealDurationMs() {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(REVEAL_MS_PROPERTY).trim();
  const duration = Number(raw);
  if (raw === '' || !Number.isFinite(duration)) {
    throw new Error(`${REVEAL_MS_PROPERTY} is not set: is the stylesheet loaded?`);
  }
  return duration;
}

/** Size the tiles of `container` for words of `wordLength` letters (see the CSS's --tile-size). */
export function setWordLength(container, wordLength) {
  container.style.setProperty('--word-length', String(wordLength));
}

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

/** Show `letter` on `tile`, its status spelled out for screen readers. */
export function labelTile(tile, letter, status) {
  tile.textContent = letter;
  // A plain div's aria-label is ignored by screen readers: the role makes it read.
  tile.setAttribute('role', 'img');
  tile.setAttribute('aria-label', `${letter}: ${statusLabel(status)}`);
}

// Flips the tiles one after the other; resolves once the last flip has finished.
// No animation (reduced motion): every tile turns at once.
function revealTiles(tiles, word, statuses, revealMs) {
  const stagger = revealMs > 0 ? REVEAL_STAGGER_MS : 0;
  tiles.forEach((tile, i) => {
    labelTile(tile, word[i], statuses[i]);
    setTimeout(() => {
      tile.classList.add('reveal', `status-${statuses[i]}`);
    }, i * stagger);
  });

  const totalMs = (tiles.length - 1) * stagger + revealMs;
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

// The guess grid of one game. A guess sent to the server leaves its row at
// once (takeGuess), so letters typed while it's checked go to the next row;
// the server's answer then reveals it (commitGuess) or hands it back (returnGuess).
class Board {
  constructor(container, wordLength, maxTries) {
    this.revealMs = revealDurationMs();
    setWordLength(container, wordLength);
    this.rows = buildRows(container, wordLength, maxTries);
    this.wordLength = wordLength;
    this.currentRow = 0;
    this.currentGuess = [];
    // The row of the guess sent and not answered yet, or null.
    this.sentRow = null;
    this.lastRevealedRow = null;
  }

  // Every row used: nothing more can be typed.
  isFull() {
    return this.currentRow >= this.rows.length;
  }

  renderCurrentRow() {
    if (!this.isFull()) showTyped(this.rows[this.currentRow].tiles, this.currentGuess);
  }

  getCurrentGuess() {
    return this.currentGuess.join('');
  }

  isCurrentRowFull() {
    return this.currentGuess.length === this.wordLength;
  }

  typeLetter(letter) {
    if (this.isFull() || this.currentGuess.length >= this.wordLength) return;
    this.currentGuess.push(letter);
    this.renderCurrentRow();
  }

  backspace() {
    if (this.isFull() || this.currentGuess.length === 0) return;
    this.currentGuess.pop();
    this.renderCurrentRow();
  }

  /** Clear the letters typed on the current row (the game ended under them). */
  clearTyped() {
    this.currentGuess = [];
    this.renderCurrentRow();
  }

  shakeCurrentRow() {
    if (!this.isFull()) restartShake(this.rows[this.currentRow].el);
  }

  /** Send the typed guess: its row stays as is, typing moves to the next row. Returns the word. */
  takeGuess() {
    const word = this.getCurrentGuess();
    this.sentRow = this.currentRow;
    this.currentRow += 1;
    this.currentGuess = [];
    return word;
  }

  /** The sent guess was refused: back on its row to fix it; letters typed ahead are dropped. */
  returnGuess() {
    this.currentGuess = [];
    this.renderCurrentRow();
    this.currentRow = this.sentRow;
    this.currentGuess = [...this.rows[this.sentRow].tiles.map((tile) => tile.textContent).join('')];
    this.sentRow = null;
  }

  /** Reveals `word`/`pattern` (emoji string) on the sent row. Resolves with per-letter statuses once the flip animation finishes. */
  async commitGuess(word, pattern) {
    const statuses = emojiToStatuses(pattern);
    this.lastRevealedRow = this.sentRow;
    this.sentRow = null;
    const revealed = revealTiles(this.rows[this.lastRevealedRow].tiles, word, statuses, this.revealMs);
    announce(`Guess ${word}: ${describeGuess(word, pattern)}.`);
    await revealed;
    return statuses;
  }

  popWinningRow() {
    popTiles(this.rows[this.lastRevealedRow].tiles);
  }

  /** Replays past guesses/patterns instantly (no animation) - used to resume a session. */
  rehydrate(guesses, patterns) {
    guesses.forEach((word, idx) => paintTiles(this.rows[idx].tiles, word, emojiToStatuses(patterns[idx])));
    this.currentRow = guesses.length;
    this.currentGuess = [];
  }
}

export function createBoard(container, wordLength, maxTries) {
  return new Board(container, wordLength, maxTries);
}
