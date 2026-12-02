// precompute.js: the build request, then the progress bar driven by the SSE stream.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { FakeElement } from './support/fake_dom.mjs';
import { formatEta, startPrecompute } from '../../frontend/js/precompute.js';
import { PrecomputeStatus, StatusFunction } from '../../frontend/js/statics.js';

// Language and word length of the build under test.
const LANG = 'mini';
const WORD_LENGTH = 5;
// The backend's status of a build in progress: precompute.js has no name for it, it shows
// every status it doesn't know as progress.
const RUNNING = 'running';

/** `EventSource` stand-in: records the streams opened, lets a test push events into them. */
class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  static opened = [];

  constructor(url) {
    this.url = url;
    this.readyState = FakeEventSource.OPEN;
    this.onmessage = null;
    this.onerror = null;
    FakeEventSource.opened.push(this);
  }

  close() {
    this.readyState = FakeEventSource.CLOSED;
  }

  /** Deliver one SSE message; objects are sent as JSON, strings as is. */
  emit(data) {
    this.onmessage({ data: typeof data === 'string' ? data : JSON.stringify(data) });
  }

  /** Report a connection error, the stream now in `readyState`. */
  fail(readyState) {
    this.readyState = readyState;
    this.onerror();
  }
}

/** The progress widgets and callbacks startPrecompute drives, recording the outcome. */
class ProgressUi {
  constructor() {
    this.barEl = new FakeElement('div');
    this.barEl.hidden = true;
    this.fillEl = new FakeElement('div');
    this.statusEl = new FakeElement('p');
    this.done = 0;
    this.errors = [];
    this.onDone = () => {
      this.done += 1;
    };
    this.onError = (message) => this.errors.push(message);
  }
}

let ui;
let build;

/**
 * Answer the build request with `body`, start the build and return its progress stream.
 *
 * @param {import('node:test').TestContext} t The test, which restores `fetch` when it ends.
 * @param {object} body The `/precompute` answer.
 * @returns {Promise<FakeEventSource|undefined>} The stream opened, if any.
 */
async function start(t, body) {
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify(body)));
  build = startPrecompute(LANG, WORD_LENGTH, ui);
  await build.ready;
  return FakeEventSource.opened.at(-1);
}

/**
 * Start a build the backend queued, and return its progress stream.
 *
 * @param {import('node:test').TestContext} t The test.
 * @returns {Promise<FakeEventSource>} The stream.
 */
function startQueued(t) {
  return start(t, { status: StatusFunction.SUCCESS, job_status: PrecomputeStatus.QUEUED, queue_position: 0 });
}

beforeEach(() => {
  globalThis.EventSource = FakeEventSource;
  FakeEventSource.opened = [];
  ui = new ProgressUi();
});

test('no estimate reads as nothing', () => {
  assert.equal(formatEta(null), '');
  assert.equal(formatEta(undefined), '');
});

test('an estimate under a minute counts whole seconds, rounded up', () => {
  assert.equal(formatEta(0), '~0s left');
  assert.equal(formatEta(41.2), '~42s left');
});

test('an estimate of a minute or more counts whole minutes, rounded up', () => {
  assert.equal(formatEta(60), '~1min left');
  assert.equal(formatEta(61), '~2min left');
});

test('data already built finishes at once, without a stream', async (t) => {
  const stream = await start(t, { status: StatusFunction.SUCCESS, job_status: PrecomputeStatus.DONE });
  assert.equal(stream, undefined);
  assert.equal(ui.barEl.hidden, false);
  assert.equal(ui.fillEl.style.width, '100%');
  assert.equal(ui.statusEl.textContent, 'Already built');
  assert.equal(ui.done, 1);
});

test('a refused build request reports its error, without a stream', async (t) => {
  const stream = await start(t, { status: 'FAIL', error: 'UNKNOWN_LANGUAGE' });
  assert.equal(stream, undefined);
  assert.deepEqual(ui.errors, ['Unknown language']);
});

test('a queued build shows its position and opens its progress stream', async (t) => {
  const stream = await start(t, { status: StatusFunction.SUCCESS, job_status: PrecomputeStatus.QUEUED, queue_position: 2 });
  assert.equal(ui.statusEl.textContent, 'Queued (position 2)...');
  assert.equal(stream.url, '/api/app/precompute_progress?lang=mini&word_length=5');
});

test('a build starting right away says so', async (t) => {
  await startQueued(t);
  assert.equal(ui.barEl.hidden, false);
  assert.equal(ui.fillEl.style.width, '0%');
  assert.equal(ui.statusEl.textContent, 'Starting...');
});

test('a running build moves the bar and shows its estimate', async (t) => {
  (await startQueued(t)).emit({ status: RUNNING, fraction_done: 0.456, eta_seconds: 30 });
  assert.equal(ui.fillEl.style.width, '46%');
  assert.equal(ui.statusEl.textContent, 'Running - 46% ~30s left');
});

test('a build waiting behind another shows the running build', async (t) => {
  const running = { lang: 'en', word_length: 6, fraction_done: 0.25, eta_seconds: 90 };
  (await startQueued(t)).emit({ status: PrecomputeStatus.QUEUED, position: 1, current_job: running });
  assert.equal(ui.fillEl.style.width, '25%');
  assert.equal(ui.statusEl.textContent, 'Queued (position 1) - currently building en/6: 25% ~2min left');
});

test('a build waiting while no other runs says it waits', async (t) => {
  (await startQueued(t)).emit({ status: PrecomputeStatus.QUEUED });
  assert.equal(ui.fillEl.style.width, '0%');
  assert.equal(ui.statusEl.textContent, 'Queued - waiting for another build to finish');
});

test('a finished build fills the bar, closes the stream and reports done', async (t) => {
  const stream = await startQueued(t);
  stream.emit({ status: PrecomputeStatus.DONE });
  assert.equal(ui.fillEl.style.width, '100%');
  assert.equal(ui.statusEl.textContent, 'Done');
  assert.equal(stream.readyState, FakeEventSource.CLOSED);
  assert.equal(ui.done, 1);
});

/** Each stream event that ends the build in error, with the message the player gets. */
const FAILURES = [
  [{ status: PrecomputeStatus.FAILED, error: 'BUILD_FAILED' }, 'Building the solver data failed - see the server logs'],
  [{ status: PrecomputeStatus.FAILED }, 'Building the solver data failed'],
  [{ status: 'not_found' }, 'The build was lost (the server restarted?) - build again'],
  [{ status: 'error', error: 'BUILD_STALLED' }, 'Building the solver data stalled (the server stopped responding) - try again'],
  [{ status: 'error' }, "The build's progress couldn't be followed - try again"],
];

for (const [event, message] of FAILURES) {
  test(`a stream event ${JSON.stringify(event)} closes the stream with an error`, async (t) => {
    const stream = await startQueued(t);
    stream.emit(event);
    assert.equal(stream.readyState, FakeEventSource.CLOSED);
    assert.deepEqual(ui.errors, [message]);
  });
}

test('a malformed stream event closes the stream with an error', async (t) => {
  const stream = await startQueued(t);
  stream.emit('{not json');
  assert.equal(stream.readyState, FakeEventSource.CLOSED);
  assert.deepEqual(ui.errors, ['The server sent an unreadable progress update - try again']);
});

test('a connection blip the browser retries is not an error, but is shown', async (t) => {
  const stream = await startQueued(t);
  stream.fail(FakeEventSource.CONNECTING);
  assert.deepEqual(ui.errors, []);
  assert.equal(ui.statusEl.textContent, 'Connection to the server lost - reconnecting…');
  stream.emit({ status: RUNNING, fraction_done: 0.5, eta_seconds: 3 });
  assert.equal(ui.statusEl.textContent, 'Running - 50% ~3s left');
});

test('a connection the browser gave up on is an error', async (t) => {
  (await startQueued(t)).fail(FakeEventSource.CLOSED);
  assert.deepEqual(ui.errors, ['Lost the connection to the server during the build - try again']);
});

test('a build that has done nothing yet shows no time estimate', async (t) => {
  (await startQueued(t)).emit({ status: RUNNING, fraction_done: 0, eta_seconds: 0 });
  assert.equal(ui.statusEl.textContent, 'Running - 0%');
});

test('a queued build behind one that has done nothing yet shows no time estimate', async (t) => {
  const running = { lang: 'en', word_length: 6, fraction_done: 0, eta_seconds: 0 };
  (await startQueued(t)).emit({ status: PrecomputeStatus.QUEUED, position: 1, current_job: running });
  assert.equal(ui.statusEl.textContent, 'Queued (position 1) - currently building en/6: 0%');
});

test('a closed build closes its stream and leaves the widgets and callbacks alone', async (t) => {
  const stream = await startQueued(t);
  build.close();
  const status = ui.statusEl.textContent;
  stream.emit({ status: PrecomputeStatus.DONE });
  stream.fail(FakeEventSource.CLOSED);
  assert.equal(stream.readyState, FakeEventSource.CLOSED);
  assert.equal(ui.statusEl.textContent, status);
  assert.equal(ui.done, 0);
  assert.deepEqual(ui.errors, []);
});

test('a build closed before its request is answered opens no stream', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    new Response(JSON.stringify({ status: StatusFunction.SUCCESS, job_status: PrecomputeStatus.QUEUED })),
  );
  build = startPrecompute(LANG, WORD_LENGTH, ui);
  build.close();
  await build.ready;
  assert.deepEqual(FakeEventSource.opened, []);
  assert.equal(ui.barEl.hidden, true);
});
