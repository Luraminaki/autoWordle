// board.js: typing bounds, the staged reveal of a guess and the replay of a saved game.
import assert from 'node:assert/strict';
import { afterEach, beforeEach, mock, test } from 'node:test';

import { FakeElement, installFakeDom } from './support/fake_dom.mjs';

const document = installFakeDom();
const { createBoard } = await import('../../frontend/js/board.js');
const { StatusLetter } = await import('../../frontend/js/statics.js');

// Board size: a short word keeps the expected tile lists readable.
const WORD_LENGTH = 3;
const MAX_TRIES = 2;
// A guess and its feedback, one emoji per letter.
const GUESS = 'abc';
const PATTERN = '🟩⬛🟨';
// The stylesheet's flip duration (--tile-reveal-ms), and 0 as under prefers-reduced-motion.
const REVEAL_MS_PROPERTY = '--tile-reveal-ms';
const REVEAL_MS = 500;
const NO_MOTION_MS = 0;
// Far past the longest staged animation timer (the reveal, under a second): moving the mocked
// clock this far fires every one. `mock.timers.runAll()` can stop short of the last timer.
const PAST_EVERY_ANIMATION_MS = 10_000;

let container;
let board;

/**
 * The tiles of one row.
 *
 * @param {number} row Row index, from the top.
 * @returns {FakeElement[]} Its tiles.
 */
function tiles(row) {
  return container.children[row].children;
}

/**
 * The letters shown on one row.
 *
 * @param {number} row Row index, from the top.
 * @returns {string} Its letters, an empty tile as nothing.
 */
function letters(row) {
  return tiles(row).map((tile) => tile.textContent).join('');
}

/**
 * Type every letter of `word` on the current row.
 *
 * @param {string} word Letters to type.
 */
function type(word) {
  [...word].forEach((letter) => board.typeLetter(letter));
}

/**
 * Type `word` and send it: its row waits for the server's answer.
 *
 * @param {string} word The guess.
 */
function send(word) {
  type(word);
  assert.equal(board.takeGuess(), word);
}

beforeEach(() => {
  // The reveal is staged on timers: the test moves time instead of waiting for it.
  mock.timers.enable({ apis: ['setTimeout'] });
  document.documentElement.style.setProperty(REVEAL_MS_PROPERTY, String(REVEAL_MS));
  container = new FakeElement('div');
  board = createBoard(container, WORD_LENGTH, MAX_TRIES);
});

afterEach(() => {
  mock.timers.reset();
});

test('the board has one row of empty tiles per try', () => {
  assert.equal(container.children.length, MAX_TRIES);
  assert.deepEqual(container.children.map((row) => row.children.length), [WORD_LENGTH, WORD_LENGTH]);
});

test('typing stops at the word length', () => {
  type('abcd');
  assert.equal(board.getCurrentGuess(), 'abc');
  assert.equal(board.isCurrentRowFull(), true);
  assert.equal(letters(0), 'abc');
});

test('backspace removes the last letter, and nothing on an empty row', () => {
  type('ab');
  board.backspace();
  board.backspace();
  board.backspace();
  assert.equal(board.getCurrentGuess(), '');
  assert.equal(tiles(0)[0].classList.contains('filled'), false);
});

test('a committed guess resolves with its statuses once every tile is revealed', async () => {
  send(GUESS);
  const revealed = board.commitGuess(GUESS, PATTERN);
  mock.timers.tick(PAST_EVERY_ANIMATION_MS);
  assert.deepEqual(await revealed, [StatusLetter.EXACT, StatusLetter.MISS, StatusLetter.MISPLACED]);
  assert.deepEqual(tiles(0).map((tile) => tile.className), ['tile filled reveal status-3', 'tile filled reveal status-1', 'tile filled reveal status-2']);
  assert.equal(tiles(0)[1].getAttribute('aria-label'), 'b: not in word');
  assert.equal(tiles(0)[1].getAttribute('role'), 'img');
});

test('the flip is not over before its last tile has turned', async () => {
  send(GUESS);
  let done = false;
  board.commitGuess(GUESS, PATTERN).then(() => {
    done = true;
  });
  mock.timers.tick(REVEAL_MS);
  await Promise.resolve();
  assert.equal(done, false);
});

test('without motion, every tile turns at once and the guess resolves at once', async () => {
  document.documentElement.style.setProperty(REVEAL_MS_PROPERTY, String(NO_MOTION_MS));
  board = createBoard(container, WORD_LENGTH, MAX_TRIES);
  send(GUESS);
  const revealed = board.commitGuess(GUESS, PATTERN);
  mock.timers.tick(NO_MOTION_MS);
  assert.deepEqual(await revealed, [StatusLetter.EXACT, StatusLetter.MISS, StatusLetter.MISPLACED]);
  assert.equal(tiles(0).every((tile) => tile.classList.contains('reveal')), true);
});

test('a board without its stylesheet fails loudly instead of guessing the flip duration', () => {
  document.documentElement.style.setProperty(REVEAL_MS_PROPERTY, '');
  assert.throws(() => createBoard(container, WORD_LENGTH, MAX_TRIES), /--tile-reveal-ms is not set/);
});

test('the board sizes its tiles for its word length', () => {
  assert.equal(container.style.getPropertyValue('--word-length'), String(WORD_LENGTH));
});

test('typing while a sent guess is checked goes to the next row', () => {
  send(GUESS);
  type('d');
  assert.equal(letters(0), GUESS);
  assert.equal(letters(1), 'd');
  assert.equal(board.getCurrentGuess(), 'd');
});

test('a refused guess takes its row back, dropping the letters typed ahead', () => {
  send(GUESS);
  type('d');
  board.returnGuess();
  assert.equal(board.getCurrentGuess(), GUESS);
  assert.equal(letters(1), '');
  board.backspace();
  assert.equal(letters(0), 'ab');
});

test('no letter is taken once every row is used', () => {
  board.rehydrate([GUESS, GUESS], [PATTERN, PATTERN]);
  type('d');
  assert.equal(board.getCurrentGuess(), '');
});

test('a resumed game shows its guesses at once, with their statuses', () => {
  board.rehydrate([GUESS], [PATTERN]);
  assert.equal(letters(0), GUESS);
  assert.deepEqual(tiles(0).map((tile) => tile.className), ['tile filled status-3', 'tile filled status-1', 'tile filled status-2']);
  type('d');
  assert.equal(letters(1), 'd');
});

test('the winning row pops tile by tile', () => {
  send(GUESS);
  board.commitGuess(GUESS, PATTERN);
  board.popWinningRow();
  mock.timers.tick(PAST_EVERY_ANIMATION_MS);
  assert.equal(tiles(0).every((tile) => tile.classList.contains('win-pop')), true);
});

test('a shake restarts on the current row', () => {
  board.shakeCurrentRow();
  assert.equal(container.children[0].classList.contains('shake'), true);
});
