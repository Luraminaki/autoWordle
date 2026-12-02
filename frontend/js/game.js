// Play/Assisted screen controller: wires board + keyboard [+ hints panel].
//
// Everything about the game on screen lives in one object, `game`. Showing
// another game (a Reset, a resync) or leaving the screen replaces it, so any
// request still in flight compares `game` to the object it started with and
// drops its answer when they differ - it never draws on a newer game.

import { submitGuess, getWordToGuess, resetGameSession, ApiError } from './api.js';
import { createBoard } from './board.js';
import { createKeyboard, KeyboardLayout } from './keyboard.js';
import { createHintsSync } from './hints_sync.js';
import { ErrorCode, GameMode, isWinningPattern, emojiToStatus, formatModeLabel } from './statics.js';
import { saveSessionId, getKeyboardLayout, setKeyboardLayout } from './storage.js';
import { showToast } from './toast.js';
import { handleSessionError, resyncSession } from './session_errors.js';
import { wireCopyButton, wireNewGameButton } from './session_actions.js';

const el = {
  badgeMode: document.getElementById('game-badge-mode'),
  badgeLang: document.getElementById('game-badge-lang'),
  badgeTries: document.getElementById('game-badge-tries'),
  reset: document.getElementById('game-reset'),
  newGame: document.getElementById('game-new'),
  keyboardToggle: document.getElementById('game-keyboard-layout'),
  sessionId: document.getElementById('game-session-id'),
  copySessionId: document.getElementById('game-copy-session-id'),
  banner: document.getElementById('game-banner'),
  board: document.getElementById('board'),
  keyboard: document.getElementById('keyboard'),
  hints: document.getElementById('hints-panel'),
};

// The game on screen (see the top comment), or null off this screen.
let game = null;
// {onGone, onResync} from app.js: where a gone or out-of-date session leads.
let navigation = null;

function updateBadges(g) {
  el.badgeMode.textContent = formatModeLabel(g.mode);
  el.badgeLang.textContent = `${g.lang} · ${g.wordLength} letters`;
  el.badgeTries.textContent = `${g.tries}/${g.maxTries}`;
}

function showBanner(kind, message) {
  el.banner.hidden = false;
  el.banner.className = `banner ${kind}`;
  el.banner.textContent = message;
}

function applyKeyStatuses(g) {
  g.history.words.forEach((word, idx) => {
    [...g.history.patterns[idx]].forEach((emoji, i) => g.keyboard.setKeyStatus(word[i], emojiToStatus(emoji)));
  });
}

function updateKeyboardToggleLabel() {
  el.keyboardToggle.textContent = getKeyboardLayout() === KeyboardLayout.AZERTY ? 'AZERTY' : 'QWERTY';
}

function keyboardCallbacks(g) {
  return {
    onLetter: (letter) => !g.finished && g.board.typeLetter(letter),
    onEnter: () => handleEnter(g),
    onBackspace: () => !g.finished && g.board.backspace(),
  };
}

// The end of the game: the winning word, or the answer once the server tells it.
async function showEndBanner(g, won, lastWord) {
  if (won) {
    showBanner('win', `You won! The word was ${lastWord.toUpperCase()}.`);
    return;
  }
  let message;
  try {
    const response = await getWordToGuess(g.uuid);
    message = `Out of tries. The word was ${response.word.toUpperCase()}.`;
  } catch (err) {
    message = `Out of tries - the answer couldn't be fetched: ${err.message}`;
  }
  if (game === g) showBanner('lose', message);
}

function finish(g, won, lastWord) {
  g.finished = true;
  g.pendingEnter = false;
  // Letters typed during the last flip went to the next row: nothing more to play.
  g.board.clearTyped();
  if (won) g.board.popWinningRow();
  showEndBanner(g, won, lastWord);
}

// A refused guess: the session's problem (gone, changed elsewhere), or the word's.
async function onSubmitError(g, err) {
  g.pendingEnter = false;
  g.board.returnGuess();
  if (await handleSessionError(err, g.uuid, navigation)) return;
  if (err instanceof ApiError && err.code === ErrorCode.INVALID_WORD) g.board.shakeCurrentRow();
  showToast(err.message);
}

// Flips the row and records the guess everywhere it shows.
async function revealGuess(g, word, pattern) {
  const revealed = g.board.commitGuess(word, pattern);
  g.history.words.push(word);
  g.history.patterns.push(pattern);
  // The hints are asked for now, during the flip, and shown once it's over (not
  // awaited: the next guess can go while they load; they queue in order).
  if (g.hints) g.hints.sync(g.history, revealed);
  const statuses = await revealed;
  if (game !== g) return;
  statuses.forEach((status, i) => g.keyboard.setKeyStatus(word[i], status));
  g.tries += 1;
  updateBadges(g);
}

async function submitCurrentRow(g) {
  const word = g.board.takeGuess();
  let response;
  try {
    response = await submitGuess(g.uuid, word);
  } catch (err) {
    if (game === g) await onSubmitError(g, err);
    return;
  }
  if (game !== g) return;

  // The server counts this guess: any other count means another tab played too.
  if (response.current_tries !== g.tries + 1) {
    await resyncSession(g.uuid, navigation, 'This game was played in another tab - showing where it is now');
    return;
  }

  await revealGuess(g, word, response.pattern);
  if (game !== g) return;
  if (isWinningPattern(response.pattern)) finish(g, true, word);
  else if (g.tries >= g.maxTries) finish(g, false, word);
}

// Enter while a guess is still being checked or flipped is kept, and runs
// right after it - letters typed meanwhile already go to the next row (a
// refused guess takes its row back, dropping them).
async function handleEnter(g) {
  if (g.finished) return;
  if (g.busy) {
    g.pendingEnter = true;
    return;
  }
  if (!g.board.isCurrentRowFull()) {
    g.board.shakeCurrentRow();
    showToast('Not enough letters');
    return;
  }

  g.busy = true;
  try {
    await submitCurrentRow(g);
  } finally {
    g.busy = false;
  }
  if (game === g && g.pendingEnter) {
    g.pendingEnter = false;
    await handleEnter(g);
  }
}

function endState(stats) {
  const lastPattern = stats.patterns.at(-1);
  if (lastPattern && isWinningPattern(lastPattern)) return { finished: true, won: true };
  return { finished: stats.current_tries >= stats.max_tries, won: false };
}

/** Stop the game on screen: drop its keyboard listener; late answers find it gone. */
export function leaveGame() {
  if (game) game.keyboard.destroy();
  game = null;
}

async function resetGame() {
  const g = game;
  el.reset.disabled = true;
  try {
    // reset_game_session answers the reset session's stats: no second call.
    const response = await resetGameSession(g.uuid, g.mode, g.maxTries);
    if (game === g) showGame(response.session_stats);
  } catch (err) {
    if (game === g && !(await handleSessionError(err, g.uuid, navigation))) {
      showToast(`Could not reset the game: ${err.message}`);
    }
  } finally {
    el.reset.disabled = false;
  }
}

function switchKeyboardLayout() {
  const next = getKeyboardLayout() === KeyboardLayout.AZERTY ? KeyboardLayout.QWERTY : KeyboardLayout.AZERTY;
  setKeyboardLayout(next);
  updateKeyboardToggleLabel();

  game.keyboard.destroy();
  game.keyboard = createKeyboard(el.keyboard, keyboardCallbacks(game), next);
  applyKeyStatuses(game);
}

export function mountGame(nav) {
  navigation = nav;
  el.reset.addEventListener('click', resetGame);
  el.keyboardToggle.addEventListener('click', switchKeyboardLayout);
  wireNewGameButton(el.newGame, () => game.uuid, { detach: leaveGame, onExit: nav.onExit });
  wireCopyButton(el.copySessionId, () => game.uuid);
}

function showHints(g, hintedGuesses) {
  if (g.mode !== GameMode.ASSISTED) {
    el.hints.hidden = true;
    el.hints.innerHTML = '';
    return;
  }
  el.hints.hidden = true; // until sync() fills it with this game's hints
  g.hints = createHintsSync(el.hints, g.uuid, {
    hinted: hintedGuesses,
    isCurrent: () => game === g,
    onSessionError: (err) => handleSessionError(err, g.uuid, navigation),
  });
  g.hints.sync(g.history);
}

/** Show a Play/Assisted session from its server stats (new, resumed, reset or resynced). */
export function showGame(stats) {
  leaveGame();
  const g = {
    uuid: stats.session_uuid,
    mode: stats.game_mode,
    lang: stats.lang,
    wordLength: stats.word_length,
    maxTries: stats.max_tries,
    tries: stats.current_tries,
    history: { words: [...stats.guesses], patterns: [...stats.patterns] },
    board: createBoard(el.board, stats.word_length, stats.max_tries),
    finished: false,
    busy: false,
    pendingEnter: false,
    hints: null,
  };
  g.keyboard = createKeyboard(el.keyboard, keyboardCallbacks(g), getKeyboardLayout());
  game = g;

  saveSessionId(g.uuid);
  el.sessionId.textContent = g.uuid;
  el.banner.hidden = true;
  g.board.rehydrate(g.history.words, g.history.patterns);
  applyKeyStatuses(g);
  updateBadges(g);
  updateKeyboardToggleLabel();

  // A reload may have come between a guess and its hints: ask for the last one again.
  showHints(g, Math.max(0, g.history.words.length - 1));

  const { finished, won } = endState(stats);
  if (finished) {
    g.finished = true;
    showEndBanner(g, won, g.history.words.at(-1));
  }
}
