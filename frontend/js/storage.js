// localStorage wrapper for the one active session's UUID and small standalone
// UI preferences.

import { KeyboardLayout } from './keyboard.js';

export const SESSION_KEY = 'autowordle.session';
const LAYOUT_KEY = 'autowordle.keyboardLayout';
// index.html's inline script reads it too, before this module loads (a test keeps both equal).
export const THEME_KEY = 'autowordle.theme';

export const ThemePreference = { AUTO: 'auto', LIGHT: 'light', DARK: 'dark' };

// What the server hands out (str(uuid.uuid4())), in any letter case.
const SESSION_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Tell whether `value` has the shape of a session ID. */
export function isSessionId(value) {
  return typeof value === 'string' && SESSION_ID_PATTERN.test(value);
}

// localStorage can throw (private-browsing quirks, storage disabled by
// policy/extension) - reading then just finds nothing.
function tryGet(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

// Writes can throw too (quota exceeded as well) - none of that should crash
// whatever flow triggered the write, it just means the value won't persist.
function trySet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // best-effort - persistence is a nice-to-have, not a requirement to function
  }
}

// The UUID of an older version's entry, a JSON object holding it beside
// fields nothing reads ({session_uuid, lang, word_length, ...}); else null.
function legacySessionId(raw) {
  if (!raw.startsWith('{')) return null;
  let stored;
  try {
    stored = JSON.parse(raw);
  } catch {
    return null; // a corrupt entry (edited by hand, cut short)
  }
  return isSessionId(stored?.session_uuid) ? stored.session_uuid : null;
}

/**
 * The stored session's UUID, or null. An older version's entry is rewritten
 * as the bare UUID; anything else unusable is dropped.
 */
export function loadSessionId() {
  const raw = tryGet(SESSION_KEY);
  if (raw === null) return null;
  if (isSessionId(raw)) return raw;

  const migrated = legacySessionId(raw);
  if (migrated === null) clearSession();
  else saveSessionId(migrated);
  return migrated;
}

export function saveSessionId(sessionUuid) {
  trySet(SESSION_KEY, sessionUuid);
}

export function clearSession() {
  try {
    localStorage.removeItem(SESSION_KEY);
  } catch {
    // best-effort, see trySet
  }
}

export function getKeyboardLayout() {
  const stored = tryGet(LAYOUT_KEY);
  return Object.values(KeyboardLayout).includes(stored) ? stored : KeyboardLayout.QWERTY;
}

export function setKeyboardLayout(layout) {
  trySet(LAYOUT_KEY, layout);
}

export function getThemePreference() {
  const stored = tryGet(THEME_KEY);
  return Object.values(ThemePreference).includes(stored) ? stored : ThemePreference.AUTO;
}

export function setThemePreference(preference) {
  trySet(THEME_KEY, preference);
}
