// toast.js: a message stays long enough to be read to the end.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { installFakeDom } from './support/fake_dom.mjs';

installFakeDom();
const { toastDuration } = await import('../../frontend/js/toast.js');

test('a short message stays the minimum time', () => {
  assert.equal(toastDuration('Not enough letters'), 2500);
});

test('a long message stays longer, by its length', () => {
  assert.equal(toastDuration('x'.repeat(100)), 6500);
});

test('a very long message stays at most ten seconds', () => {
  assert.equal(toastDuration('x'.repeat(1000)), 10000);
});
