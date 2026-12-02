// The header's badges: the server's version and how many games are active.

import { getVersion, getActiveGames } from './api.js';

const el = {
  version: document.getElementById('meta-version'),
  activeGames: document.getElementById('meta-active-games'),
};

/** Refresh the header badges; an unreachable server just leaves them empty (and hidden). */
export async function refreshMeta() {
  try {
    const [version, activeGames] = await Promise.all([getVersion(), getActiveGames()]);
    el.version.textContent = version.version ? `v${version.version}` : '';
    el.activeGames.textContent = `${activeGames.active_games} active game(s)`;
  } catch {
    // The screen's own calls report the server being unreachable, in context.
    el.version.textContent = '';
    el.activeGames.textContent = '';
  }
}
