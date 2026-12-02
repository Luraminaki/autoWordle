// Renders a schemas.GuessStats-shaped object into a solver-hints panel.
// Shared by Assisted (game.js) and Solve (solve.js) screens.
//
// The server sends only the words the panel shows (HINT_CANDIDATES_SHOWN
// candidates, HINT_SUGGESTIONS_SHOWN per elimination group) with the full
// counts beside them (`pool_size`, `elimination_counts`); the rest is "+N more".

import { HINT_CANDIDATES_SHOWN, HINT_SUGGESTIONS_SHOWN } from './statics.js';

function firstEntry(dictEntry) {
  const [word, information] = Object.entries(dictEntry)[0];
  return { word, information };
}

// textContent throughout (not innerHTML+template-literal interpolation) so a
// word or number from the API can never be parsed as markup - the backend
// only ever returns alphabetic word-list entries today, but this doesn't
// depend on that staying true.
function addHintsRow(container, label, value) {
  const row = document.createElement('div');
  row.className = 'hints-row';

  const labelEl = document.createElement('span');
  labelEl.textContent = label;
  const valueEl = document.createElement('strong');
  valueEl.textContent = value;

  row.append(labelEl, valueEl);
  container.appendChild(row);
}

function addHeading(container, tag, text) {
  const heading = document.createElement(tag);
  heading.textContent = text;
  container.appendChild(heading);
}

function chip(text) {
  const el = document.createElement('span');
  el.className = 'chip';
  el.textContent = text;
  return el;
}

// A wrapping row of chips, one per text.
function chipList(texts) {
  const chips = document.createElement('div');
  chips.className = 'chip-list';
  chips.append(...texts.map(chip));
  return chips;
}

// One chip per `{word: information}` entry, up to `limit`, then a "+N more"
// chip for the rest of the `total` the list was cut from.
function wordChips(entries, limit, total) {
  const shown = entries.slice(0, limit).map(firstEntry);
  const more = total > shown.length ? [`+${total - shown.length} more`] : [];
  const chips = chipList([...shown.map(({ word }) => word), ...more]);
  shown.forEach(({ information }, i) => {
    chips.children[i].title = `${information.toFixed(2)} bits`;
  });
  return chips;
}

function addSummary(container, guessStats) {
  addHintsRow(container, 'Candidates remaining', String(guessStats.pool_size));
  // log2 of the candidates left: 0 once the answer is known, lower is better.
  addHintsRow(container, 'Uncertainty left', `${guessStats.information.toFixed(2)} bits`);

  if (guessStats.best_guess) {
    const { word, information } = firstEntry(guessStats.best_guess);
    addHintsRow(container, 'Best next guess', `${word} (${information.toFixed(2)} bits)`);
  }
}

function addLetters(container, guessStats) {
  if (!guessStats.pool_letters.length) return;
  addHeading(container, 'h4', 'Letters still possible');

  // "×N": some candidates hold up to N copies of the letter.
  const labels = guessStats.pool_letters.map((letter) => {
    const dupes = guessStats.pool_letters_dupes[letter];
    return dupes > 1 ? `${letter} ×${dupes}` : letter;
  });
  container.appendChild(chipList(labels));
}

function addCandidates(container, guessStats) {
  if (!guessStats.pool_words.length) return;
  addHeading(container, 'h4', 'Candidate words');
  container.appendChild(wordChips(guessStats.pool_words, HINT_CANDIDATES_SHOWN, guessStats.pool_size));
}

function addEliminationSuggestions(container, guessStats) {
  const rankKeys = Object.keys(guessStats.elimination_suggestions);
  if (!rankKeys.length) return;
  addHeading(container, 'h4', 'Elimination suggestions');

  for (const rank of rankKeys.sort((a, b) => Number(b) - Number(a))) {
    const group = document.createElement('div');
    group.className = 'elimination-group';
    addHeading(group, 'h4', `Covers ${rank} unknown letter${rank === '1' ? '' : 's'}`);
    const suggestions = guessStats.elimination_suggestions[rank];
    group.appendChild(wordChips(suggestions, HINT_SUGGESTIONS_SHOWN, guessStats.elimination_counts[rank]));
    container.appendChild(group);
  }
}

/** Show the panel with only a sentence under its heading (loading, or why there are no hints). */
export function showHintsMessage(container, message) {
  container.innerHTML = '';
  container.hidden = false;
  addHeading(container, 'h3', 'Solver hints');
  const text = document.createElement('p');
  text.className = 'hint-text';
  text.textContent = message;
  container.appendChild(text);
}

export function renderHints(container, guessStats) {
  container.innerHTML = '';
  if (!guessStats) {
    container.hidden = true;
    return;
  }

  container.hidden = false;
  addHeading(container, 'h3', 'Solver hints');
  addSummary(container, guessStats);
  addLetters(container, guessStats);
  addCandidates(container, guessStats);
  addEliminationSuggestions(container, guessStats);
}
