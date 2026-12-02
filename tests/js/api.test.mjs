// api.js: request shapes, and every way a call fails folded into one thrown error.
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

import {
  ApiError,
  RequestError,
  RequestFailure,
  createGameSession,
  errorMessage,
  getVersion,
  isSessionGone,
  precomputeProgressUrl,
  retryOnce,
  submitGuess,
} from '../../frontend/js/api.js';
import { ErrorCode, GameMode, StatusFunction } from '../../frontend/js/statics.js';

// A session UUID; the API layer passes it through untouched.
const SESSION_UUID = '123e4567-e89b-12d3-a456-426614174000';
// An error code api.js has a sentence for.
const KNOWN_CODE = 'INVALID_WORD';
// An error text from a server older than the codes: shown as is.
const UNKNOWN_CODE = 'some legacy error text';
// What the app answers an unexpected server error with (main.py's handler), as HTTP 500.
const INTERNAL_ERROR_BODY = { status: 'ERROR', error: 'INTERNAL_ERROR' };
// The rate limiter's 429 detail (api_views.TOO_MANY_REQUESTS_DETAIL).
const TOO_MANY_REQUESTS = 'Too many requests - please slow down and try again shortly.';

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

test("the app's HTTP 500 envelope is a coded ApiError, not a bare status", async (t) => {
  answerWith(t, INTERNAL_ERROR_BODY, 500);
  const error = await submitGuess(SESSION_UUID, 'crane').catch((err) => err);
  assert.ok(error instanceof ApiError);
  assert.equal(error.code, 'INTERNAL_ERROR');
  assert.equal(error.message, 'Something went wrong on the server');
});

test('a rate-limited call shows the server sentence, as an HTTP failure', async (t) => {
  answerWith(t, { detail: TOO_MANY_REQUESTS }, 429);
  const error = await getVersion().catch((err) => err);
  assert.ok(error instanceof RequestError);
  assert.equal(error.kind, RequestFailure.HTTP);
  assert.equal(error.httpStatus, 429);
  assert.equal(error.message, TOO_MANY_REQUESTS);
});

test('an invalid Max tries names the field and its range', async (t) => {
  answerWith(t, { detail: [{ loc: ['body', 'max_tries'], msg: 'Input should be less than or equal to 50' }] }, 422);
  await assert.rejects(getVersion(), { message: 'Max tries must be between 1 and 50' });
});

test('an invalid field without a known range is named with its message', async (t) => {
  answerWith(t, { detail: [{ loc: ['body', 'word'], msg: 'String should have at least 1 character' }] }, 422);
  await assert.rejects(getVersion(), { message: 'Guess: String should have at least 1 character' });
});

test('an HTTP error without a JSON body gives its status code', async (t) => {
  answerWith(t, 'Bad Gateway', 502);
  await assert.rejects(submitGuess(SESSION_UUID, 'crane'), {
    name: 'RequestError',
    message: 'The server answered with an error (HTTP 502) - try again',
  });
});

test('a 200 that is not JSON (a proxy page) is an unreadable answer', async (t) => {
  answerWith(t, '<html>Maintenance</html>');
  const error = await getVersion().catch((err) => err);
  assert.equal(error.kind, RequestFailure.MALFORMED);
  assert.equal(error.message, 'The server sent an unreadable answer - try again');
});

test('a timeout says the server took too long, and for how long', async (t) => {
  failWith(t, new DOMException('signal timed out', 'TimeoutError'));
  const error = await getVersion().catch((err) => err);
  assert.equal(error.kind, RequestFailure.TIMEOUT);
  assert.equal(error.message, 'The server took too long to answer (over 20s) - try again');
});

test('a body cut by the timeout is a timeout too, not a raw error', async (t) => {
  const cut = new DOMException('signal timed out', 'TimeoutError');
  t.mock.method(globalThis, 'fetch', async () => ({
    ok: true,
    status: 200,
    json: async () => {
      throw cut;
    },
  }));
  await assert.rejects(getVersion(), { name: 'RequestError', kind: RequestFailure.TIMEOUT });
});

test('an unreachable server is a network failure, in words', async (t) => {
  failWith(t, new TypeError('Failed to fetch'));
  const error = await getVersion().catch((err) => err);
  assert.equal(error.kind, RequestFailure.NETWORK);
  assert.equal(error.message, 'Could not reach the server - check your connection, or whether it is running');
});

test('retryOnce runs a call failing without an answer a second time', async () => {
  const outcomes = [new RequestError(RequestFailure.NETWORK), 'second'];
  const call = mock.fn(async () => {
    const outcome = outcomes.shift();
    if (outcome instanceof Error) throw outcome;
    return outcome;
  });
  assert.equal(await retryOnce(call), 'second');
  assert.equal(call.mock.callCount(), 2);
});

test('retryOnce does not repeat a refusal from the backend', async () => {
  const call = mock.fn(async () => {
    throw new ApiError(KNOWN_CODE);
  });
  await assert.rejects(retryOnce(call), { name: 'ApiError' });
  assert.equal(call.mock.callCount(), 1);
});

test('only SESSION_NOT_FOUND means the session is gone', () => {
  assert.equal(isSessionGone(new ApiError(ErrorCode.SESSION_NOT_FOUND)), true);
  assert.equal(isSessionGone(new ApiError(ErrorCode.SESSION_CONFLICT)), false);
  assert.equal(isSessionGone(new RequestError(RequestFailure.NETWORK)), false);
});

test('every code the screens react to has its own sentence', () => {
  for (const code of Object.values(ErrorCode)) assert.notEqual(errorMessage(code), code);
});

test('the progress stream URL encodes its query values', () => {
  assert.equal(precomputeProgressUrl('en us', 5), '/api/app/precompute_progress?lang=en%20us&word_length=5');
});
