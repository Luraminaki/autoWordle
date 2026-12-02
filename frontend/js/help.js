// Wires the header's "?" button to the static how-to-play modal in
// index.html. The modal's content is authored directly in the HTML (it never
// changes at runtime) - this only handles show/hide, focus, and dismissal.

const toggle = document.getElementById('help-toggle');
const overlay = document.getElementById('help-modal-overlay');
const modal = document.getElementById('help-modal');
const closeBtn = document.getElementById('help-modal-close');

// What Tab can reach inside the modal.
const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

let lastFocused = null;

function openModal() {
  lastFocused = document.activeElement;
  overlay.hidden = false;
  closeBtn.focus();
  // Capture phase, on the document: it runs before the game's own keydown
  // listener (bubble phase, also on the document), which never sees the key.
  document.addEventListener('keydown', onKeydown, true);
}

function closeModal() {
  overlay.hidden = true;
  document.removeEventListener('keydown', onKeydown, true);
  // Restore focus to whatever opened the modal (the "?" button, normally) -
  // without this, focus silently drops to <body> and keyboard users lose
  // their place.
  if (lastFocused instanceof HTMLElement) lastFocused.focus();
}

// Keeps Tab and Shift+Tab cycling inside the modal.
function trapFocus(event) {
  const focusables = [...modal.querySelectorAll(FOCUSABLE)];
  const first = focusables[0];
  const last = focusables.at(-1);
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

function onKeydown(event) {
  // The modal owns the keyboard while it's open: letters typed while reading
  // must not land on the board behind it.
  event.stopImmediatePropagation();
  if (event.key === 'Escape') {
    event.preventDefault();
    closeModal();
  } else if (event.key === 'Tab') {
    trapFocus(event);
  }
}

export function initHelp() {
  toggle.addEventListener('click', openModal);
  closeBtn.addEventListener('click', closeModal);
  overlay.addEventListener('click', (event) => {
    // Only the backdrop itself should dismiss on click - clicking inside the
    // modal card (including text selection) must not close it.
    if (event.target === overlay) closeModal();
  });
}
