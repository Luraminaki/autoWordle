// statics.js: mode labels and the status <-> emoji pattern mapping shared with the backend.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  GameMode,
  StatusLetter,
  describeGuess,
  emojiToStatus,
  emojiToStatuses,
  formatModeLabel,
  isWinningPattern,
  patternToEmoji,
  statusLabel,
} from '../../frontend/js/statics.js';

test('a game mode reads as its capitalized name, without the prefix', () => {
  assert.equal(formatModeLabel(GameMode.PLAY), 'Play');
  assert.equal(formatModeLabel(GameMode.ASSISTED), 'Assisted');
});

test('a value without the mode prefix is capitalized as is', () => {
  assert.equal(formatModeLabel('CUSTOM'), 'Custom');
});

test('statuses turn into the emoji pattern the backend sends', () => {
  const statuses = [StatusLetter.MISS, StatusLetter.MISPLACED, StatusLetter.EXACT];
  assert.equal(patternToEmoji(statuses), '⬛🟨🟩');
});

test('an emoji pattern turns back into one status per letter', () => {
  assert.deepEqual(emojiToStatuses('🟩⬛🟨'), [StatusLetter.EXACT, StatusLetter.MISS, StatusLetter.MISPLACED]);
});

test('an emoji outside the three feedback colors has no status', () => {
  assert.equal(emojiToStatus('🟥'), undefined);
});

test('only an all-green pattern wins', () => {
  assert.equal(isWinningPattern('🟩🟩🟩🟩🟩'), true);
  assert.equal(isWinningPattern('🟩🟩🟩🟩🟨'), false);
});

test('each status has a screen-reader label', () => {
  assert.equal(statusLabel(StatusLetter.MISS), 'not in word');
  assert.equal(statusLabel(StatusLetter.MISPLACED), 'wrong spot');
  assert.equal(statusLabel(StatusLetter.EXACT), 'correct spot');
});

test('a guess is described letter by letter for screen readers', () => {
  assert.equal(describeGuess('abc', '🟩⬛🟨'), 'a correct spot, b not in word, c wrong spot');
});
