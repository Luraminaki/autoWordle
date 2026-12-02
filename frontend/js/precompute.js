// Triggers a POST /precompute build and drives a progress bar off its SSE
// GET /precompute_progress stream. Used by the setup screen.

import { requestPrecompute, precomputeProgressUrl, errorMessage } from './api.js';
import { PrecomputeStatus } from './statics.js';

// Not PrecomputeStatus members on the Python side either (the same-named
// constants of webapp/precompute_views.py; a test keeps them equal) - both mean
// the stream itself couldn't report real job state:
// 'not_found' means no job record exists at all for this lang/word_length;
// 'error' means the stream was refused or hit an unexpected server-side exception.
const SSE_JOB_NOT_FOUND = 'not_found';
const SSE_STREAM_ERROR = 'error';

export function formatEta(seconds) {
  if (seconds === null || seconds === undefined) return '';
  if (seconds < 60) return `~${Math.ceil(seconds)}s left`;
  return `~${Math.ceil(seconds / 60)}min left`;
}

// The error a stream event ends the build with, or null when the build goes on (or is done).
function streamFailure(payload) {
  if (payload.status === SSE_JOB_NOT_FOUND) return 'The build was lost (the server restarted?) - build again';
  if (payload.status === SSE_STREAM_ERROR) {
    return payload.error ? errorMessage(payload.error) : "The build's progress couldn't be followed - try again";
  }
  if (payload.status === PrecomputeStatus.FAILED) {
    return payload.error ? errorMessage(payload.error) : 'Building the solver data failed';
  }
  return null;
}

// "45% ~30s left"; just "0%" until some work is done (no estimate yet worth showing).
function progressText(fractionDone, etaSeconds) {
  const pct = Math.round((fractionDone || 0) * 100);
  return fractionDone > 0 ? `${pct}% ${formatEta(etaSeconds)}`.trimEnd() : `${pct}%`;
}

function showQueued(payload, fillEl, statusEl) {
  // This job's own fraction_done/eta_seconds are meaningless placeholders
  // (nothing updates them until it starts running). The backend instead
  // sends whichever job *is* currently running (`current_job`) when one
  // exists - showing its real, live-moving progress proves the server
  // hasn't hung, and for whoever's next in line it doubles as their own
  // wait estimate for free.
  const position = payload.position ? ` (position ${payload.position})` : '';

  if (!payload.current_job) {
    // Momentary gap between one job finishing and the next being claimed.
    fillEl.style.width = '0%';
    statusEl.textContent = `Queued${position} - waiting for another build to finish`;
    return;
  }
  const { lang: currentLang, word_length: currentWordLength, fraction_done, eta_seconds } = payload.current_job;
  fillEl.style.width = `${Math.round((fraction_done || 0) * 100)}%`;
  statusEl.textContent =
    `Queued${position} - currently building ${currentLang}/${currentWordLength}: ${progressText(fraction_done, eta_seconds)}`;
}

function showRunning(payload, fillEl, statusEl) {
  fillEl.style.width = `${Math.round((payload.fraction_done || 0) * 100)}%`;
  statusEl.textContent = `Running - ${progressText(payload.fraction_done, payload.eta_seconds)}`;
}

// Drives the progress widgets off one stream event; closes the stream once the build ended.
function handleProgressEvent(source, event, { fillEl, statusEl, onDone, onError }) {
  let payload;
  try {
    payload = JSON.parse(event.data);
  } catch {
    source.close();
    onError('The server sent an unreadable progress update - try again');
    return;
  }

  const failure = streamFailure(payload);
  if (failure) {
    source.close();
    onError(failure);
  } else if (payload.status === PrecomputeStatus.DONE) {
    fillEl.style.width = '100%';
    statusEl.textContent = 'Done';
    source.close();
    onDone();
  } else if (payload.status === PrecomputeStatus.QUEUED) {
    showQueued(payload, fillEl, statusEl);
  } else {
    showRunning(payload, fillEl, statusEl);
  }
}

// Follows the build's progress stream; `isClosed` tells when the caller stopped caring.
function followProgress(lang, wordLength, ui, isClosed) {
  const source = new EventSource(precomputeProgressUrl(lang, wordLength));
  source.onmessage = (event) => {
    if (!isClosed()) handleProgressEvent(source, event, ui);
  };
  source.onerror = () => {
    if (isClosed()) return;
    // EventSource retries automatically on a transient drop (readyState
    // CONNECTING, not CLOSED) - the build itself keeps progressing
    // server-side regardless of this one connection's state, so only CLOSED
    // (the browser gave up) is an actual, unrecoverable failure.
    if (source.readyState !== EventSource.CLOSED) {
      ui.statusEl.textContent = 'Connection to the server lost - reconnecting…';
      return;
    }
    source.close();
    ui.onError('Lost the connection to the server during the build - try again');
  };
  return source;
}

/**
 * Ask for a build of `lang`/`wordLength` and drive `ui`'s progress widgets
 * until it ends (`ui.onDone` / `ui.onError`).
 *
 * @param {string} lang Language.
 * @param {number} wordLength Word length.
 * @param {object} ui `barEl`, `fillEl`, `statusEl`, `onDone()` and `onError(message)`.
 * @returns {{close: () => void, ready: Promise<void>}} `close` stops following the
 *     build (the widgets and callbacks are left alone from then on; the build itself
 *     goes on server-side); `ready` settles once the request is answered (and the
 *     progress stream opened, if any).
 */
export function startPrecompute(lang, wordLength, ui) {
  let closed = false;
  let source = null;
  const isClosed = () => closed;

  const ready = (async () => {
    let result;
    try {
      result = await requestPrecompute(lang, wordLength);
    } catch (err) {
      if (!closed) ui.onError(err.message);
      return;
    }
    if (closed) return;

    ui.barEl.hidden = false;
    if (result.job_status === PrecomputeStatus.DONE) {
      // The backend short-circuits a request for data that's already built
      // (e.g. another tab/process finished it since this screen last
      // refreshed) - no job was queued, so there's no stream to follow.
      ui.fillEl.style.width = '100%';
      ui.statusEl.textContent = 'Already built';
      ui.onDone();
      return;
    }
    ui.fillEl.style.width = '0%';
    ui.statusEl.textContent = result.queue_position ? `Queued (position ${result.queue_position})...` : 'Starting...';
    source = followProgress(lang, wordLength, ui, isClosed);
  })();

  return {
    close() {
      closed = true;
      if (source) source.close();
    },
    ready,
  };
}
