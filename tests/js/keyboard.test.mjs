// keyboard.js: layouts, key status priority and physical key routing, on the fake DOM.
import assert from 'node:assert/strict';
import { afterEach, beforeEach, mock, test } from 'node:test';

import { FakeElement, descendants, installFakeDom } from './support/fake_dom.mjs';

const document = installFakeDom();
const { KeyboardLayout, createKeyboard } = await import('../../frontend/js/keyboard.js');
const { StatusLetter } = await import('../../frontend/js/statics.js');

// Far past the key press flash timer (a fraction of a second): moving the mocked clock this
// far clears it. `mock.timers.runAll()` can stop short of the last timer.
const PAST_EVERY_ANIMATION_MS = 10_000;

let container;
let calls;
let keyboard;

/**
 * Build the keyboard under test; `afterEach` destroys it, so no test hears another's keys.
 *
 * @param {string} [layout] Layout to show (createKeyboard's default when omitted).
 * @returns {object} The keyboard.
 */
function mount(layout) {
  keyboard = createKeyboard(container, recordingCallbacks(), layout);
  return keyboard;
}

/**
 * Callbacks recording what the keyboard asked for, in order.
 *
 * @returns {{onLetter: Function, onEnter: Function, onBackspace: Function}} The callbacks.
 */
function recordingCallbacks() {
  return {
    onLetter: (letter) => calls.push(letter),
    onEnter: () => calls.push('enter'),
    onBackspace: () => calls.push('backspace'),
  };
}

/**
 * The on-screen key showing `label`.
 *
 * @param {string} label Its text.
 * @returns {FakeElement} The key.
 */
function key(label) {
  return descendants(container).find((el) => el.tagName === 'BUTTON' && el.textContent === label);
}

/**
 * A keydown event as the browser sends it, recording whether its default action was prevented.
 *
 * @param {string} pressed The event's `key`.
 * @param {object} [extra] More fields (`target`, `ctrlKey`...).
 * @returns {object} The event.
 */
function keydown(pressed, extra = {}) {
  return {
    key: pressed,
    target: document.body,
    defaultPrevented: false,
    preventDefault() {
      this.defaultPrevented = true;
    },
    ...extra,
  };
}

/**
 * Press a physical key.
 *
 * @param {string} pressed The event's `key`.
 * @param {object} [extra] More fields (`target`, `ctrlKey`...).
 * @returns {object} The event, once handled.
 */
function press(pressed, extra) {
  const event = keydown(pressed, extra);
  document.dispatch('keydown', event);
  return event;
}

/**
 * The texts of the first row's keys.
 *
 * @returns {string[]} Their labels, left to right.
 */
function firstRow() {
  return container.children[0].children.map((btn) => btn.textContent);
}

beforeEach(() => {
  // The press flash clears itself on a timer: keep it from outliving the test.
  mock.timers.enable({ apis: ['setTimeout'] });
  container = new FakeElement('div');
  calls = [];
});

afterEach(() => {
  keyboard.destroy();
  mock.timers.reset();
});

test('the QWERTY layout is the default', () => {
  mount();
  assert.deepEqual(firstRow(), ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p']);
});

test('the AZERTY layout swaps the keys', () => {
  mount(KeyboardLayout.AZERTY);
  assert.deepEqual(firstRow(), ['a', 'z', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p']);
});

test('an unknown layout falls back to QWERTY', () => {
  mount('dvorak');
  assert.equal(firstRow()[0], 'q');
});

test('clicking keys calls the matching callbacks', () => {
  mount();
  key('a').click();
  key('Enter').click();
  key('⌫').click();
  assert.deepEqual(calls, ['a', 'enter', 'backspace']);
});

test('a key status never downgrades: exact beats a later miss', () => {
  mount();
  keyboard.setKeyStatus('a', StatusLetter.EXACT);
  keyboard.setKeyStatus('a', StatusLetter.MISS);
  assert.equal(key('a').className, `key status-${StatusLetter.EXACT}`);
  assert.equal(key('a').getAttribute('aria-label'), 'a: correct spot');
});

test('a better status replaces a worse one', () => {
  mount();
  keyboard.setKeyStatus('a', StatusLetter.MISPLACED);
  keyboard.setKeyStatus('a', StatusLetter.EXACT);
  assert.equal(key('a').className, `key status-${StatusLetter.EXACT}`);
});

test('a status for a letter without a key is ignored', () => {
  mount();
  keyboard.setKeyStatus('é', StatusLetter.EXACT);
  assert.equal(descendants(container).some((el) => el.className.includes('status-')), false);
});

test('physical letters, Enter and Backspace are routed, case-insensitively', () => {
  mount();
  for (const pressed of ['A', 'Enter', 'Backspace']) press(pressed);
  assert.deepEqual(calls, ['a', 'enter', 'backspace']);
});

test('a key the game takes has its default action prevented: Enter clicks no focused button', () => {
  mount();
  const focusedButton = new FakeElement('button');
  assert.equal(press('Enter', { target: focusedButton }).defaultPrevented, true);
  assert.deepEqual(calls, ['enter']);
});

test('modified and non-letter key presses are ignored, their default action kept', () => {
  mount();
  const events = [
    press('a', { ctrlKey: true }),
    press('a', { metaKey: true }),
    press('1'),
    press('Shift'),
    press(' '),
  ];
  assert.deepEqual(calls, []);
  assert.equal(events.some((event) => event.defaultPrevented), false);
});

test('keys typed into a text field stay there', () => {
  mount();
  for (const tag of ['input', 'select', 'textarea']) press('a', { target: new FakeElement(tag) });
  press('a', { target: Object.assign(new FakeElement('div'), { isContentEditable: true }) });
  assert.deepEqual(calls, []);
});

test('a clicked on-screen key does not take the focus', () => {
  mount();
  const event = keydown('a');
  key('a').dispatch('mousedown', event);
  assert.equal(event.defaultPrevented, true);
});

test('a pressed key flashes, then clears', () => {
  mount();
  key('a').click();
  assert.equal(key('a').classList.contains('pressed'), true);
  mock.timers.tick(PAST_EVERY_ANIMATION_MS);
  assert.equal(key('a').classList.contains('pressed'), false);
});

test('a destroyed keyboard stops listening to physical keys', () => {
  mount().destroy();
  press('a');
  assert.deepEqual(calls, []);
});
