// hints.js: the solver-hints panel built from a `guess_stats` payload, on the fake DOM.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { FakeElement, descendants, installFakeDom, textsOfClass } from './support/fake_dom.mjs';

installFakeDom();
const { renderHints, showHintsMessage } = await import('../../frontend/js/hints.js');

// Candidate words the answer lists before the rest is only counted.
const CANDIDATES_SHOWN = 12;
// Elimination suggestions listed per rank before the "+N more" chip.
const SUGGESTIONS_SHOWN = 5;

/**
 * A `{word: information}` entry per word, as the API sends candidate lists.
 *
 * @param {number} count How many words.
 * @param {string} prefix Start of every word, to tell lists apart.
 * @returns {Array<Record<string, number>>} The entries; word `i` carries `i` bits.
 */
function entries(count, prefix) {
  return Array.from({ length: count }, (_, i) => ({ [`${prefix}${i}`]: i }));
}

/**
 * A `guess_stats` payload with every section filled, overridable field by field.
 *
 * @param {object} overrides Fields replacing the defaults.
 * @returns {object} The payload.
 */
function guessStats(overrides = {}) {
  return {
    pool_size: 2,
    pool_words: [{ table: 3.25 }, { cable: 1.5 }],
    information: 4.567,
    best_guess: { slate: 5.123 },
    pool_letters: ['a', 'b', 'l'],
    pool_letters_dupes: { a: 1, b: 1, l: 2 },
    elimination_suggestions: { 1: entries(1, 'one'), 3: entries(2, 'three') },
    elimination_counts: { 1: 1, 3: 2 },
    ...overrides,
  };
}

/**
 * The panel's label/value rows, as `label: value` lines.
 *
 * @param {FakeElement} panel The rendered panel.
 * @returns {string[]} One line per row.
 */
function rows(panel) {
  return descendants(panel)
    .filter((el) => el.className === 'hints-row')
    .map((row) => row.children.map((cell) => cell.textContent).join(': '));
}

/**
 * The texts of the panel's headings, in order.
 *
 * @param {FakeElement} panel The rendered panel.
 * @returns {string[]} Their texts.
 */
function headings(panel) {
  return descendants(panel)
    .filter((el) => el.tagName.startsWith('H'))
    .map((el) => el.textContent);
}

let panel;

beforeEach(() => {
  panel = new FakeElement('div');
});

test('no stats hide and empty the panel', () => {
  renderHints(panel, guessStats());
  renderHints(panel, null);
  assert.equal(panel.hidden, true);
  assert.deepEqual(panel.children, []);
});

test('the summary rows show the pool size, the information and the best guess', () => {
  renderHints(panel, guessStats());
  assert.equal(panel.hidden, false);
  assert.deepEqual(rows(panel), [
    'Candidates remaining: 2',
    'Uncertainty left: 4.57 bits',
    'Best next guess: slate (5.12 bits)',
  ]);
});

test('every section gets its heading, ranks from the most letters covered', () => {
  renderHints(panel, guessStats());
  assert.deepEqual(headings(panel), [
    'Solver hints',
    'Letters still possible',
    'Candidate words',
    'Elimination suggestions',
    'Covers 3 unknown letters',
    'Covers 1 unknown letter',
  ]);
});

test('a letter known to repeat shows its count', () => {
  renderHints(panel, guessStats({ pool_words: [], elimination_suggestions: {} }));
  assert.deepEqual(textsOfClass(panel, 'chip'), ['a', 'b', 'l ×2']);
});

test('a candidate chip carries its information as a tooltip', () => {
  renderHints(panel, guessStats({ pool_letters: [], elimination_suggestions: {} }));
  const chips = descendants(panel).filter((el) => el.className === 'chip');
  assert.deepEqual(chips.map((chip) => [chip.textContent, chip.title]), [['table', '3.25 bits'], ['cable', '1.50 bits']]);
});

test('candidates the answer only counts are shown as one last chip', () => {
  const stats = guessStats({
    pool_size: CANDIDATES_SHOWN + 3,
    pool_words: entries(CANDIDATES_SHOWN, 'w'),
    pool_letters: [],
    elimination_suggestions: {},
  });
  renderHints(panel, stats);
  const chips = textsOfClass(panel, 'chip');
  assert.equal(chips.length, CANDIDATES_SHOWN + 1);
  assert.equal(chips.at(-1), '+3 more');
});

test('suggestions the answer only counts are shown as one last chip per group', () => {
  const stats = guessStats({
    pool_size: 0,
    pool_words: [],
    pool_letters: [],
    elimination_suggestions: { 2: entries(SUGGESTIONS_SHOWN, 's') },
    elimination_counts: { 2: SUGGESTIONS_SHOWN + 2 },
  });
  renderHints(panel, stats);
  const chips = textsOfClass(panel, 'chip');
  assert.equal(chips.length, SUGGESTIONS_SHOWN + 1);
  assert.equal(chips.at(-1), '+2 more');
});

test('empty sections and a missing best guess are left out', () => {
  renderHints(panel, guessStats({ pool_size: 0, pool_words: [], best_guess: null, pool_letters: [], elimination_suggestions: {} }));
  assert.deepEqual(headings(panel), ['Solver hints']);
  assert.deepEqual(rows(panel), ['Candidates remaining: 0', 'Uncertainty left: 4.57 bits']);
});

test('a new render replaces the previous one', () => {
  renderHints(panel, guessStats());
  renderHints(panel, guessStats({ pool_words: [], best_guess: null, pool_letters: [], elimination_suggestions: {} }));
  assert.deepEqual(headings(panel), ['Solver hints']);
});

test('a message shows the panel with only its heading and the sentence', () => {
  renderHints(panel, guessStats());
  showHintsMessage(panel, 'Loading hints…');
  assert.equal(panel.hidden, false);
  assert.deepEqual(headings(panel), ['Solver hints']);
  assert.deepEqual(textsOfClass(panel, 'hint-text'), ['Loading hints…']);
});
