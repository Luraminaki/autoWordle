// On-screen QWERTY/AZERTY keyboard + physical keydown listener. One instance
// per active Play/Assisted game screen; call destroy() when leaving the screen.
//
// This only rearranges the on-screen buttons - physical typing already
// respects whichever layout the OS/browser is actually using, since
// `onPhysicalKeydown` reads the resulting `event.key` character rather than
// a physical scan code.
//
// On the game screen, typed letters, Backspace and Enter always play: Enter
// submits the guess even when a toolbar button has the focus (a focused
// button is activated with Space instead), so a guess typed after clicking
// Reset can't reset the game again. Only text fields keep their keys, and
// the help modal swallows every key while it's open (see help.js).

import { StatusLetter, statusLabel } from './statics.js';

export const KeyboardLayout = {
  QWERTY: 'qwerty',
  AZERTY: 'azerty',
};

// How long a key shows as pressed (its `.pressed` scale-down, see the CSS transition).
const PRESS_FLASH_MS = 120;

// Elements that take typed text themselves.
const TEXT_ENTRY_TAGS = new Set(['INPUT', 'SELECT', 'TEXTAREA']);

const LAYOUT_ROWS = {
  [KeyboardLayout.QWERTY]: [
    ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'],
    ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l'],
    ['enter', 'z', 'x', 'c', 'v', 'b', 'n', 'm', 'backspace'],
  ],
  [KeyboardLayout.AZERTY]: [
    ['a', 'z', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'],
    ['q', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', 'm'],
    ['enter', 'w', 'x', 'c', 'v', 'b', 'n', 'backspace'],
  ],
};

function keyLabel(key) {
  if (key === 'backspace') return '⌫';
  return key === 'enter' ? 'Enter' : key;
}

// Builds the layout's buttons, each calling `onKey` with its key name. Returns the buttons by key.
function buildKeys(container, layout, onKey) {
  container.innerHTML = '';
  const allKeyEls = new Map();

  for (const row of LAYOUT_ROWS[layout] || LAYOUT_ROWS[KeyboardLayout.QWERTY]) {
    const rowEl = document.createElement('div');
    rowEl.className = 'keyboard-row';

    for (const key of row) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'key';
      if (key === 'enter' || key === 'backspace') btn.classList.add('wide');
      btn.textContent = keyLabel(key);
      // A click must not leave the focus on the key: it would show a focus ring
      // and make the next Space press it again. Tab still reaches every key.
      btn.addEventListener('mousedown', (event) => event.preventDefault());
      btn.addEventListener('click', () => onKey(key));
      rowEl.appendChild(btn);
      allKeyEls.set(key, btn);
    }

    container.appendChild(rowEl);
  }
  return allKeyEls;
}

function isTextEntry(target) {
  return Boolean(target && (TEXT_ENTRY_TAGS.has(target.tagName) || target.isContentEditable));
}

// The on-screen key name of a physical key, or null when the game has no use for it.
function gameKey(eventKey) {
  const key = eventKey.toLowerCase();
  if (key === 'enter' || key === 'backspace' || /^[a-z]$/.test(key)) return key;
  return null;
}

export function createKeyboard(container, { onLetter, onEnter, onBackspace }, layout = KeyboardLayout.QWERTY) {
  // handleKey is a function declaration below: hoisted, so already callable here.
  const allKeyEls = buildKeys(container, layout, handleKey);
  const keyEls = new Map([...allKeyEls].filter(([key]) => key.length === 1));

  // Physical key presses don't trigger the on-screen button's own `:active`
  // state, and a fast click's `:active` window is often too short to
  // register visually - so press feedback is driven explicitly here instead,
  // covering both input paths the same way.
  function flashPress(key) {
    const btn = allKeyEls.get(key);
    if (!btn) return;

    btn.classList.add('pressed');
    window.setTimeout(() => btn.classList.remove('pressed'), PRESS_FLASH_MS);
  }

  function handleKey(key) {
    flashPress(key);
    if (key === 'enter') onEnter();
    else if (key === 'backspace') onBackspace();
    else onLetter(key);
  }

  function onPhysicalKeydown(event) {
    if (event.metaKey || event.ctrlKey || event.altKey || isTextEntry(event.target)) return;
    const key = gameKey(event.key);
    if (!key) return;

    // Without this, Enter would also click a focused button (Reset, New Game...).
    event.preventDefault();
    handleKey(key);
  }

  document.addEventListener('keydown', onPhysicalKeydown);

  return {
    setKeyStatus(letter, status) {
      const btn = keyEls.get(letter);
      if (!btn) return;

      // StatusLetter's own values (MISS:1, MISPLACED:2, EXACT:3) already are
      // the rank order, so the raw status doubles as its own priority - no
      // separate lookup table needed.
      const current = Object.values(StatusLetter).find((s) => btn.classList.contains(`status-${s}`));
      if (current && current >= status) return;

      if (current) btn.classList.remove(`status-${current}`);
      btn.classList.add(`status-${status}`);
      btn.setAttribute('aria-label', `${letter}: ${statusLabel(status)}`);
    },
    destroy() {
      document.removeEventListener('keydown', onPhysicalKeydown);
    },
  };
}
