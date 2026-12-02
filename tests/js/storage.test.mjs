// storage.js: the stored session and preferences, and a storage that refuses every access.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { KeyboardLayout } from '../../frontend/js/keyboard.js';
import {
  ThemePreference,
  clearSession,
  getKeyboardLayout,
  getThemePreference,
  loadSession,
  saveSession,
  setKeyboardLayout,
  setThemePreference,
} from '../../frontend/js/storage.js';

// What the game screen stores: enough to resume the session after a reload.
const SESSION = { session_uuid: '123e4567-e89b-12d3-a456-426614174000', lang: 'mini', word_length: 5 };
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
  assert.equal(loadSession(), null);
});

test('a saved session reads back equal', () => {
  saveSession(SESSION);
  assert.deepEqual(loadSession(), SESSION);
});

test('a stored session that is not JSON reads as null', () => {
  saveSession(SESSION);
  storage.plantEverywhere('{not json');
  assert.equal(loadSession(), null);
});

test('a cleared session reads as null', () => {
  saveSession(SESSION);
  clearSession();
  assert.equal(loadSession(), null);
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
  saveSession(SESSION);
  setKeyboardLayout(KeyboardLayout.AZERTY);
  setThemePreference(ThemePreference.DARK);
  clearSession();
  assert.equal(loadSession(), null);
  assert.equal(getKeyboardLayout(), KeyboardLayout.QWERTY);
  assert.equal(getThemePreference(), ThemePreference.AUTO);
});
