// ESLint flat config for the frontend (plain browser ES modules, no build step), its Node
// unit tests and this file. `npx eslint .` from the repository root lints all of them.
import js from '@eslint/js';
import globals from 'globals';

// Same limits as the Python side: radon grade C starts past 10, files stop at 500 lines,
// functions at about 50. Errors, not warnings: a warning never fails `eslint .`, so it would
// pile up unseen; a known offender gets its own exception below instead, with its reason.
const QUALITY_RULES = {
  complexity: ['error', 10],
  'max-lines': ['error', { max: 500 }],
  // Comments and blank lines don't count: the *why* comments must never be the ones cut.
  'max-lines-per-function': ['error', { max: 50, skipBlankLines: true, skipComments: true }],
  eqeqeq: 'error',
  'prefer-const': 'error',
  'no-unused-vars': 'error',
};

export default [
  {
    // Python virtualenvs hold vendored JavaScript (Playwright's driver), not ours.
    ignores: ['.venv/', 'venv/', 'build/', 'test-results/'],
  },
  js.configs.recommended,
  {
    languageOptions: { ecmaVersion: 'latest', sourceType: 'module' },
    rules: QUALITY_RULES,
  },
  {
    files: ['frontend/**/*.js'],
    languageOptions: { globals: globals.browser },
  },
  {
    // TODO(handleEnter): its stale-game checks after every await push it to 16. The guess
    // submission flow is being reworked; split it there, then drop this exception.
    files: ['frontend/js/game.js'],
    rules: { complexity: ['error', 16] },
  },
  {
    files: ['tests/js/**/*.mjs', 'eslint.config.js'],
    languageOptions: { globals: globals.node },
  },
];
