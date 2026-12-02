// session_errors.js: a session gone or out of date sends the screen to setup or reloads it.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { installFakeDom } from './support/fake_dom.mjs';

const document = installFakeDom();
const { ApiError, RequestError, RequestFailure } = await import('../../frontend/js/api.js');
const { handleSessionError } = await import('../../frontend/js/session_errors.js');
const { ErrorCode, StatusFunction } = await import('../../frontend/js/statics.js');
const { SESSION_KEY, saveSessionId } = await import('../../frontend/js/storage.js');

// The session the screen shows.
const SESSION_UUID = '123e4567-e89b-12d3-a456-426614174000';
// What the server says about it now: another tab played twice.
const SERVER_STATS = { session_uuid: SESSION_UUID, current_tries: 2, guesses: ['crane', 'slate'] };

/** `localStorage` stand-in: an in-memory map. */
class MemoryStorage {
  constructor() {
    this.items = new Map();
  }

  getItem(key) {
    return this.items.get(key) ?? null;
  }

  setItem(key, value) {
    this.items.set(key, String(value));
  }

  removeItem(key) {
    this.items.delete(key);
  }
}

let storage;
let gone;
let resynced;
let navigation;

/**
 * Replace `fetch` for one test with a stub answering `body`.
 *
 * @param {import('node:test').TestContext} t The test, which restores `fetch` when it ends.
 * @param {object} body The JSON answer.
 */
function answerWith(t, body) {
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify(body)));
}

/**
 * The toast's text.
 *
 * @returns {string} What it says.
 */
function toast() {
  return document.getElementById('toast').textContent;
}

beforeEach(() => {
  storage = new MemoryStorage();
  Object.defineProperty(globalThis, 'localStorage', { value: storage, configurable: true, writable: true });
  saveSessionId(SESSION_UUID);
  gone = 0;
  resynced = [];
  navigation = {
    onGone: () => {
      gone += 1;
    },
    onResync: (stats) => resynced.push(stats),
  };
});

test('a session the server lost is forgotten, said, and left for setup', async () => {
  const handled = await handleSessionError(new ApiError(ErrorCode.SESSION_NOT_FOUND), SESSION_UUID, navigation);
  assert.equal(handled, true);
  assert.equal(gone, 1);
  assert.equal(storage.getItem(SESSION_KEY), null);
  assert.equal(toast(), 'This game no longer exists (it expired or was deleted). Start a new game.');
});

for (const code of [ErrorCode.SESSION_CONFLICT, ErrorCode.NO_TRIES_REMAINING, ErrorCode.SUBMIT_IN_SOLVE_MODE]) {
  test(`${code} reloads the session from the server`, async (t) => {
    answerWith(t, { status: StatusFunction.SUCCESS, session_stats: SERVER_STATS });
    const handled = await handleSessionError(new ApiError(code), SESSION_UUID, navigation);
    assert.equal(handled, true);
    assert.deepEqual(resynced, [SERVER_STATS]);
    assert.equal(storage.getItem(SESSION_KEY), SESSION_UUID);
  });
}

test('a session lost while reloading it goes to setup', async (t) => {
  answerWith(t, { status: 'ERROR', error: ErrorCode.SESSION_NOT_FOUND });
  await handleSessionError(new ApiError(ErrorCode.SESSION_CONFLICT), SESSION_UUID, navigation);
  assert.deepEqual(resynced, []);
  assert.equal(gone, 1);
});

test("a guess's own refusal and a network failure are the caller's to show", async () => {
  for (const err of [new ApiError(ErrorCode.INVALID_WORD), new RequestError(RequestFailure.NETWORK)]) {
    assert.equal(await handleSessionError(err, SESSION_UUID, navigation), false);
  }
  assert.equal(gone, 0);
  assert.deepEqual(resynced, []);
  assert.equal(storage.getItem(SESSION_KEY), SESSION_UUID);
});
