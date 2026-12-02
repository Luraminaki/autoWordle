// Transient messages at the bottom of the screen (#toast, an aria-live region).

const el = document.getElementById('toast');

// A short message ("Not enough letters") stays this long...
const MIN_TOAST_MS = 2500;
// ...a longer one this much longer per character, so an error sentence can be read
// to the end (about 15 characters a second, a slow reading pace)...
const TOAST_MS_PER_CHAR = 65;
// ...up to this.
const MAX_TOAST_MS = 10000;

let hideTimer = null;

/** How long a message stays on screen. */
export function toastDuration(message) {
  return Math.min(MAX_TOAST_MS, Math.max(MIN_TOAST_MS, message.length * TOAST_MS_PER_CHAR));
}

export function showToast(message) {
  el.textContent = message;
  el.hidden = false;
  clearTimeout(hideTimer);
  hideTimer = setTimeout(() => {
    el.hidden = true;
  }, toastDuration(message));
}
