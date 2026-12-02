// Thin fetch wrappers for every autoWordle/webapp/api_views.py route.
// Every response has {status, error, ...}; this layer turns every way a call
// can fail into one thrown error with a readable message, so callers only
// ever need one try/catch:
// - `ApiError`: the backend was reached and refused, with an error code
//   (a 200 reporting failure, or the HTTP 500 {status: "ERROR", error:
//   "INTERNAL_ERROR"} envelope);
// - `RequestError`: no usable answer - the server is unreachable, too slow,
//   answered an HTTP error without a code (429, 422...), or sent something
//   that isn't JSON (a proxy's error page, a body cut short).
// Callers that must tell "the session is gone" from "the server is
// unreachable right now" look at `ApiError.code` (see session_errors.js).

import { ErrorCode, MAX_TRIES_LIMIT, StatusFunction } from './statics.js';

const BASE = '/api/app';

// get_guess_stats runs real entropy computation server-side and can take a
// couple of seconds on a large pool - generous enough to cover that without
// leaving the UI stuck indefinitely if the server hangs entirely.
const REQUEST_TIMEOUT_MS = 20000;

const OK_STATUSES = new Set([StatusFunction.SUCCESS, StatusFunction.DONE, StatusFunction.ONGOING]);

// One readable sentence per backend error code (statics.ErrorCode in
// autoWordle/modules/statics.py - a test checks every code has one here).
const ERROR_MESSAGES = {
  SESSION_NOT_FOUND: 'This game no longer exists (it expired or was deleted)',
  SESSION_CONFLICT: 'The game changed meanwhile (another tab?) - try again',
  WORD_LENGTH_OUT_OF_RANGE: 'This word length is not allowed on this server',
  INVALID_LENGTH: "The guess or pattern doesn't have the game's word length",
  INVALID_WORD: 'Not in the word list',
  NO_TRIES_REMAINING: 'No tries left',
  UNAVAILABLE_LANGUAGE_LENGTH: "This language and word length aren't available",
  SOLVER_DATA_MISSING: 'This mode needs solver data: build it first',
  SUBMIT_IN_SOLVE_MODE: 'Solve mode takes each guess with its pattern',
  UNKNOWN_LANGUAGE: 'Unknown language',
  BUILD_FAILED: 'Building the solver data failed - see the server logs',
  BUILD_STALLED: 'Building the solver data stalled (the server stopped responding) - try again',
  INTERNAL_ERROR: 'Something went wrong on the server',
};

// How a request failed without a usable answer (RequestError.kind).
export const RequestFailure = {
  NETWORK: 'network',
  TIMEOUT: 'timeout',
  HTTP: 'http',
  MALFORMED: 'malformed',
};

const FAILURE_MESSAGES = {
  [RequestFailure.NETWORK]: 'Could not reach the server - check your connection, or whether it is running',
  [RequestFailure.TIMEOUT]: `The server took too long to answer (over ${REQUEST_TIMEOUT_MS / 1000}s) - try again`,
  [RequestFailure.MALFORMED]: 'The server sent an unreadable answer - try again',
};

// The request fields a 422 can name, as the setup screen labels them.
const FIELD_LABELS = {
  lang: 'Language',
  word_length: 'Word length',
  game_mode: 'Mode',
  max_tries: 'Max tries',
  session_uuid: 'Session ID',
  word: 'Guess',
  pattern: 'Pattern',
};

// Fields whose whole valid range is known here: one sentence for both bounds.
const FIELD_RANGES = {
  max_tries: [1, MAX_TRIES_LIMIT],
};

// The sentence for an error code; anything else (an older server's text) as is.
export function errorMessage(code) {
  return ERROR_MESSAGES[code] ?? code;
}

export class ApiError extends Error {
  constructor(code, status) {
    super(errorMessage(code));
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
  }
}

export class RequestError extends Error {
  constructor(kind, message, { httpStatus = null, cause } = {}) {
    super(message ?? FAILURE_MESSAGES[kind], { cause });
    this.name = 'RequestError';
    this.kind = kind;
    this.httpStatus = httpStatus;
  }
}

// One readable sentence per invalid field of a 422 (FastAPI's [{loc, msg}, ...]).
function validationMessage(entries) {
  return entries
    .map((entry) => {
      const field = Array.isArray(entry.loc) ? entry.loc.at(-1) : undefined;
      const label = FIELD_LABELS[field];
      const range = FIELD_RANGES[field];
      if (label && range) return `${label} must be between ${range[0]} and ${range[1]}`;
      return label ? `${label}: ${entry.msg}` : entry.msg;
    })
    .join('; ');
}

// The error of a non-2xx answer whose body was read as `data` (null when it isn't JSON).
function httpError(status, data) {
  // The app's own error envelope (an HTTP 500 INTERNAL_ERROR): a coded refusal.
  if (data?.error) return new ApiError(data.error, data.status);
  if (Array.isArray(data?.detail)) {
    return new RequestError(RequestFailure.HTTP, validationMessage(data.detail), { httpStatus: status });
  }
  // FastAPI's {detail: "..."} (the rate limiter's 429 sentence, for one).
  if (typeof data?.detail === 'string' && data.detail) {
    return new RequestError(RequestFailure.HTTP, data.detail, { httpStatus: status });
  }
  return new RequestError(RequestFailure.HTTP, `The server answered with an error (HTTP ${status}) - try again`, {
    httpStatus: status,
  });
}

// A failure before any usable byte arrived: the timeout's abort, or the network.
function transportError(err) {
  const kind = err.name === 'TimeoutError' ? RequestFailure.TIMEOUT : RequestFailure.NETWORK;
  return new RequestError(kind, undefined, { cause: err });
}

// The answer's JSON body, or null when it isn't JSON. The body can still be
// cut by the timeout or the network while it streams in: that is a transport error.
async function readJson(res) {
  try {
    return await res.json();
  } catch (err) {
    if (err instanceof SyntaxError) return null;
    throw transportError(err);
  }
}

async function request(method, path, body) {
  let res;
  try {
    res = await fetch(`${BASE}${path}`, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch (err) {
    throw transportError(err);
  }

  const data = await readJson(res);
  if (!res.ok) throw httpError(res.status, data);
  if (data === null || typeof data !== 'object') throw new RequestError(RequestFailure.MALFORMED);
  if (!OK_STATUSES.has(data.status)) {
    throw new ApiError(data.error || `${method} ${path} reported status ${data.status}`, data.status);
  }
  return data;
}

/**
 * Run `call`, and run it once more if it failed without an answer from the
 * backend (network, timeout, HTTP error). Only for idempotent calls.
 */
export async function retryOnce(call) {
  try {
    return await call();
  } catch (err) {
    if (!(err instanceof RequestError)) throw err;
    return call();
  }
}

/** Tell whether `err` is the backend saying this session doesn't exist (any more). */
export function isSessionGone(err) {
  return err instanceof ApiError && err.code === ErrorCode.SESSION_NOT_FOUND;
}

const get = (path) => request('GET', path);
const post = (path, body) => request('POST', path, body);

export const getVersion = () => get('/version');
export const getActiveGames = () => get('/get_active_games');
export const getAppSources = () => get('/get_app_sources');

export const createGameSession = (lang, wordLength, gameMode, maxTries) =>
  post('/create_game_session', { lang, word_length: wordLength, game_mode: gameMode, max_tries: maxTries });

export const resetGameSession = (sessionUuid, gameMode, maxTries) =>
  post('/reset_game_session', { session_uuid: sessionUuid, game_mode: gameMode, max_tries: maxTries });

export const deleteGameSession = (sessionUuid) =>
  post('/delete_game_session', { session_uuid: sessionUuid });

export const getGameSessionStats = (sessionUuid) =>
  post('/get_game_session_stats', { session_uuid: sessionUuid });

export const getWordToGuess = (sessionUuid) =>
  post('/get_word_to_guess', { session_uuid: sessionUuid });

export const getGuessStats = (sessionUuid, word, pattern) =>
  post('/get_guess_stats', { session_uuid: sessionUuid, word, pattern });

export const getInitialHints = (sessionUuid) =>
  post('/get_initial_hints', { session_uuid: sessionUuid });

export const submitGuess = (sessionUuid, word) =>
  post('/submit_guess', { session_uuid: sessionUuid, word });

export const requestPrecompute = (lang, wordLength) =>
  post('/precompute', { lang, word_length: wordLength });

export const precomputeProgressUrl = (lang, wordLength) =>
  `${BASE}/precompute_progress?lang=${encodeURIComponent(lang)}&word_length=${encodeURIComponent(wordLength)}`;
