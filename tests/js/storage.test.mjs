// storage.js: the stored session and preferences, and a storage that refuses every access.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { beforeEach, test } from 'node:test';

import { KeyboardLayout } from '../../frontend/js/keyboard.js';
import {
  SESSION_KEY,
  THEME_KEY,
  ThemePreference,
  clearSession,
  getKeyboardLayout,
  getThemePreference,
  isSessionId,
  loadSessionId,
  saveSessionId,
  setKeyboardLayout,
  setThemePreference,
} from '../../frontend/js/storage.js';

// A session UUID, as the server hands them out.
const SESSION_UUID = '123e4567-e89b-12d3-a456-426614174000';
// What versions up to 0.4.0's first frontend stored: the UUID beside fields nothing read.
const LEGACY_ENTRY = JSON.stringify({ session_uuid: SESSION_UUID, lang: 'mini', word_length: 5, max_tries: 6 });
// The page whose inline script applies the stored theme before any module loads.
const INDEX_HTML = new URL('../../frontend/index.html', import.meta.url);
// A stored value no preference accepts (an older version's, or edited by hand).
const BOGUS = 'dvorak';

/** `localStorage` stand-in: an in-memory map, plus direct access to plant raw values. */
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

  /** Overwrite every stored value with `value`, whatever its key. */
  plantEverywhere(value) {
    for (const key of this.items.keys()) this.items.set(key, value);
  }
}

/** `localStorage` stand-in that throws on every access, like disabled or full storage. */
class RefusingStorage {
  getItem() {
    throw new Error('storage disabled');
  }

  setItem() {
    throw new Error('quota exceeded');
  }

  removeItem() {
    throw new Error('storage disabled');
  }
}

/**
 * Make `storage` the global `localStorage` (Node may define its own, configurable one).
 *
 * @param {object} storage The stand-in.
 * @returns {object} `storage`.
 */
function useStorage(storage) {
  Object.defineProperty(globalThis, 'localStorage', { value: storage, configurable: true, writable: true });
  return storage;
}

let storage;

beforeEach(() => {
  storage = useStorage(new MemoryStorage());
});

test('no stored session reads as null', () => {
  assert.equal(loadSessionId(), null);
});

test('a saved session ID reads back, stored as is', () => {
  saveSessionId(SESSION_UUID);
  assert.equal(loadSessionId(), SESSION_UUID);
  assert.equal(storage.getItem(SESSION_KEY), SESSION_UUID);
});

test("an older version's entry gives its UUID, and is rewritten as the bare UUID", () => {
  storage.setItem(SESSION_KEY, LEGACY_ENTRY);
  assert.equal(loadSessionId(), SESSION_UUID);
  assert.equal(storage.getItem(SESSION_KEY), SESSION_UUID);
});

for (const [what, raw] of [
  ['not JSON', '{not json'],
  ['an object without a session ID', JSON.stringify({ lang: 'mini' })],
  ['an object whose session ID is no UUID', JSON.stringify({ session_uuid: 42 })],
  ['JSON null', 'null'],
  ['text that is no UUID', 'hello'],
]) {
  test(`a stored session that is ${what} reads as null, and is dropped`, () => {
    storage.setItem(SESSION_KEY, raw);
    assert.equal(loadSessionId(), null);
    assert.equal(storage.getItem(SESSION_KEY), null);
  });
}

test('a session ID is a UUID, in any letter case', () => {
  assert.equal(isSessionId(SESSION_UUID.toUpperCase()), true);
  assert.equal(isSessionId(`${SESSION_UUID} `), false);
  assert.equal(isSessionId(''), false);
  assert.equal(isSessionId(undefined), false);
});

test('a cleared session reads as null', () => {
  saveSessionId(SESSION_UUID);
  clearSession();
  assert.equal(loadSessionId(), null);
});

test("the page's inline theme script reads the key storage.js writes", async () => {
  const html = await readFile(INDEX_HTML, 'utf8');
  assert.ok(html.includes(`localStorage.getItem('${THEME_KEY}')`));
});

test('the keyboard layout defaults to QWERTY and keeps a stored choice', () => {
  assert.equal(getKeyboardLayout(), KeyboardLayout.QWERTY);
  setKeyboardLayout(KeyboardLayout.AZERTY);
  assert.equal(getKeyboardLayout(), KeyboardLayout.AZERTY);
});

test('an unknown stored keyboard layout falls back to QWERTY', () => {
  setKeyboardLayout(KeyboardLayout.AZERTY);
  storage.plantEverywhere(BOGUS);
  assert.equal(getKeyboardLayout(), KeyboardLayout.QWERTY);
});

test('the theme defaults to auto and keeps a stored choice', () => {
  assert.equal(getThemePreference(), ThemePreference.AUTO);
  setThemePreference(ThemePreference.DARK);
  assert.equal(getThemePreference(), ThemePreference.DARK);
});

test('an unknown stored theme falls back to auto', () => {
  setThemePreference(ThemePreference.DARK);
  storage.plantEverywhere(BOGUS);
  assert.equal(getThemePreference(), ThemePreference.AUTO);
});

test('a storage refusing every access gives the defaults and never throws', () => {
  useStorage(new RefusingStorage());
  saveSessionId(SESSION_UUID);
  setKeyboardLayout(KeyboardLayout.AZERTY);
  setThemePreference(ThemePreference.DARK);
  clearSession();
  assert.equal(loadSessionId(), null);
  assert.equal(getKeyboardLayout(), KeyboardLayout.QWERTY);
  assert.equal(getThemePreference(), ThemePreference.AUTO);
});
