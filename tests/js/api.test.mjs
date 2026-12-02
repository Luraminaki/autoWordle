// api.js: request shapes, and every way a call fails folded into one thrown error.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  ApiError,
  createGameSession,
  errorMessage,
  getVersion,
  precomputeProgressUrl,
  submitGuess,
} from '../../frontend/js/api.js';
import { GameMode, StatusFunction } from '../../frontend/js/statics.js';

// A session UUID; the API layer passes it through untouched.
const SESSION_UUID = '123e4567-e89b-12d3-a456-426614174000';
// An error code api.js has a sentence for.
const KNOWN_CODE = 'INVALID_WORD';
// An error text from a server older than the codes: shown as is.
const UNKNOWN_CODE = 'some legacy error text';

/**
 * Replace `fetch` for one test with a stub answering `body` with HTTP `status`.
 *
 * @param {import('node:test').TestContext} t The test, which restores `fetch` when it ends.
 * @param {unknown} body JSON body of the answer, or a string sent as is.
 * @param {number} status HTTP status of the answer.
 * @returns {import('node:test').Mock<typeof fetch>} The stub, to inspect its calls.
 */
function answerWith(t, body, status = 200) {
  const text = typeof body === 'string' ? body : JSON.stringify(body);
  return t.mock.method(globalThis, 'fetch', async () => new Response(text, { status }));
}

/**
 * Replace `fetch` for one test with a stub that fails before any answer.
 *
 * @param {import('node:test').TestContext} t The test, which restores `fetch` when it ends.
 * @param {Error} error What the call rejects with.
 */
function failWith(t, error) {
  t.mock.method(globalThis, 'fetch', async () => {
    throw error;
  });
}

test('a GET goes to the API prefix without a body', async (t) => {
  const fetch = answerWith(t, { status: StatusFunction.SUCCESS, version: '1.0.0' });
  const data = await getVersion();
  assert.equal(data.version, '1.0.0');
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, '/api/app/version');
  assert.equal(init.method, 'GET');
  assert.equal(init.body, undefined);
  assert.equal(init.headers, undefined);
});

test('a POST sends its fields as JSON, in the API naming', async (t) => {
  const fetch = answerWith(t, { status: StatusFunction.SUCCESS, session_uuid: SESSION_UUID });
  await createGameSession('mini', 5, GameMode.PLAY, 6);
  const [url, init] = fetch.mock.calls[0].arguments;
  assert.equal(url, '/api/app/create_game_session');
  assert.equal(init.method, 'POST');
  assert.deepEqual(init.headers, { 'Content-Type': 'application/json' });
  assert.deepEqual(JSON.parse(init.body), {
    lang: 'mini',
    word_length: 5,
    game_mode: 'GAME_MODE_PLAY',
    max_tries: 6,
  });
});

test('an ongoing or done status is a success too', async (t) => {
  answerWith(t, { status: StatusFunction.ONGOING, pattern: '⬛⬛⬛⬛⬛' });
  assert.equal((await submitGuess(SESSION_UUID, 'crane')).pattern, '⬛⬛⬛⬛⬛');
});

test('a refusal from the backend throws an ApiError with its sentence and code', async (t) => {
  answerWith(t, { status: 'FAIL', error: KNOWN_CODE });
  const error = await submitGuess(SESSION_UUID, 'zzzzz').catch((err) => err);
  assert.ok(error instanceof ApiError);
  assert.equal(error.message, 'Not in the word list');
  assert.equal(error.code, KNOWN_CODE);
  assert.equal(error.status, 'FAIL');
});

test('a refusal without an error code names the call and its status', async (t) => {
  answerWith(t, { status: 'FAIL' });
  await assert.rejects(getVersion(), { name: 'ApiError', message: 'GET /version reported status FAIL' });
});

test('an unknown error code is shown as is', () => {
  assert.equal(errorMessage(UNKNOWN_CODE), UNKNOWN_CODE);
});

test("an HTTP error shows FastAPI's detail, as a plain Error", async (t) => {
  answerWith(t, { detail: 'Too many requests' }, 429);
  const error = await getVersion().catch((err) => err);
  assert.equal(error.message, 'Too many requests');
  assert.equal(error instanceof ApiError, false);
});

test('a validation error lists every invalid field', async (t) => {
  answerWith(t, { detail: [{ msg: 'too short' }, { msg: 'not a mode' }] }, 422);
  await assert.rejects(getVersion(), { message: 'too short; not a mode' });
});

test('an HTTP error without a JSON body names the call and its status code', async (t) => {
  answerWith(t, 'Internal Server Error', 500);
  await assert.rejects(submitGuess(SESSION_UUID, 'crane'), { message: 'POST /submit_guess failed: HTTP 500' });
});

test('a timeout says which call timed out and after how long', async (t) => {
  failWith(t, new DOMException('signal timed out', 'TimeoutError'));
  await assert.rejects(getVersion(), { message: 'GET /version timed out after 20s' });
});

test('a network failure is rethrown unchanged', async (t) => {
  const offline = new TypeError('fetch failed');
  failWith(t, offline);
  await assert.rejects(getVersion(), (err) => err === offline);
});

test('the progress stream URL encodes its query values', () => {
  assert.equal(precomputeProgressUrl('en us', 5), '/api/app/precompute_progress?lang=en%20us&word_length=5');
});
