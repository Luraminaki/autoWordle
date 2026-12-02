// hints_sync.js: an Assisted game's hints panel catching up with its guesses, on the fake DOM.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { FakeElement, installFakeDom, textsOfClass } from './support/fake_dom.mjs';

installFakeDom();
const { createHintsSync } = await import('../../frontend/js/hints_sync.js');
const { StatusFunction } = await import('../../frontend/js/statics.js');

// The session the requests name.
const SESSION_UUID = '123e4567-e89b-12d3-a456-426614174000';
// Two guesses and their feedback.
const HISTORY = { words: ['crane', 'slate'], patterns: ['⬛⬛🟨⬛🟩', '⬛🟨⬛⬛🟩'] };
// Candidates left after each guess, to tell which answer the panel shows.
const POOL_AFTER = { crane: [{ table: 1 }, { cable: 1 }, { fable: 1 }], slate: [{ table: 0 }] };

/**
 * A `guess_stats` payload whose candidate list tells which guess it answers.
 *
 * @param {string} word The guess.
 * @returns {object} The payload.
 */
function statsAfter(word) {
  return {
    pool_size: POOL_AFTER[word].length,
    pool_words: POOL_AFTER[word],
    information: 0,
    best_guess: null,
    pool_letters: [],
    pool_letters_dupes: {},
    elimination_suggestions: {},
  };
}

/**
 * Replace `fetch` for one test: answer each guess's statistics, failing the first `failures`
 * calls without an answer (the network).
 *
 * @param {import('node:test').TestContext} t The test, which restores `fetch` when it ends.
 * @param {number} failures Calls that fail before the answers come.
 * @param {(word: string) => Promise<void>|void} [beforeAnswer] Runs as each call arrives,
 *     before it's answered (to leave the game, or hold one answer back).
 * @returns {string[]} The guesses asked for, in order (a failed call included).
 */
function serveStats(t, failures = 0, beforeAnswer = () => {}) {
  const asked = [];
  let left = failures;
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    const { word } = JSON.parse(init.body);
    asked.push(word);
    await beforeAnswer(word);
    if (left > 0) {
      left -= 1;
      throw new TypeError('Failed to fetch');
    }
    return new Response(JSON.stringify({ status: StatusFunction.SUCCESS, guess_stats: statsAfter(word) }));
  });
  return asked;
}

let panel;
let current;

/**
 * Create the keeper under test.
 *
 * @param {number} hinted Guesses whose statistics the server already applied.
 * @returns {object} The keeper.
 */
function keeper(hinted) {
  return createHintsSync(panel, SESSION_UUID, {
    hinted,
    isCurrent: () => current,
    onSessionError: async () => false,
  });
}

/**
 * The candidates the panel lists.
 *
 * @returns {string[]} Their chips' texts.
 */
function candidates() {
  return textsOfClass(panel, 'chip');
}

beforeEach(() => {
  panel = new FakeElement('div');
  panel.hidden = true;
  current = true;
});

test('a resumed game asks again for its last guess only, and shows it', async (t) => {
  const asked = serveStats(t);
  await keeper(HISTORY.words.length - 1).sync(HISTORY);
  assert.deepEqual(asked, ['slate']);
  assert.deepEqual(candidates(), ['table']);
});

test('a statistics call failing once is retried, and the panel shows the answer', async (t) => {
  const asked = serveStats(t, 1);
  await keeper(1).sync(HISTORY);
  assert.deepEqual(asked, ['slate', 'slate']);
  assert.deepEqual(candidates(), ['table']);
});

test('a statistics call failing twice is shown in the panel, then caught up after the next guess', async (t) => {
  const asked = serveStats(t, 2);
  const sync = keeper(0);
  await sync.sync({ words: HISTORY.words.slice(0, 1), patterns: HISTORY.patterns.slice(0, 1) });
  assert.deepEqual(textsOfClass(panel, 'hint-text'), [
    'Could not load the hints: Could not reach the server - check your connection, or whether it is running. ' +
      'They catch up after your next guess.',
  ]);

  await sync.sync(HISTORY);
  assert.deepEqual(asked, ['crane', 'crane', 'crane', 'slate']);
  assert.deepEqual(candidates(), ['table']);
});

test('the panel says hints are coming while nothing is shown yet', async (t) => {
  serveStats(t);
  const done = keeper(1).sync(HISTORY);
  assert.equal(panel.hidden, false);
  assert.deepEqual(textsOfClass(panel, 'hint-text'), ['Loading hints…']);
  await done;
});

test('a game left while its hints load draws nothing more', async (t) => {
  const asked = serveStats(t, 0, () => {
    current = false;
  });
  await keeper(1).sync(HISTORY);
  assert.deepEqual(asked, ['slate']);
  assert.deepEqual(candidates(), []);
});

test("a slow guess's hints don't draw the next guess's hints before its flip is over", async (t) => {
  let releaseFirst;
  const firstHeld = new Promise((resolve) => {
    releaseFirst = resolve;
  });
  serveStats(t, 0, (word) => (word === HISTORY.words[0] ? firstHeld : undefined));
  let secondFlipOver;
  const secondFlip = new Promise((resolve) => {
    secondFlipOver = resolve;
  });
  const history = { words: HISTORY.words.slice(0, 1), patterns: HISTORY.patterns.slice(0, 1) };
  const sync = keeper(0);
  const first = sync.sync(history);
  history.words.push(HISTORY.words[1]);
  history.patterns.push(HISTORY.patterns[1]);
  const second = sync.sync(history, secondFlip);

  releaseFirst();
  await first;
  assert.deepEqual(candidates(), ['table', 'cable', 'fable']);

  secondFlipOver();
  await second;
  assert.deepEqual(candidates(), ['table']);
});

test("a guess's hints are asked for during its flip, and shown only once it's over", async (t) => {
  const asked = serveStats(t);
  let flipOver;
  const flip = new Promise((resolve) => {
    flipOver = resolve;
  });
  const done = keeper(1).sync(HISTORY, flip);
  // Let the request go out and its answer come back while the flip still runs.
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(asked, ['slate']);
  assert.deepEqual(candidates(), []);

  flipOver();
  await done;
  assert.deepEqual(candidates(), ['table']);
});
