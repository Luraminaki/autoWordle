"""Compendium-backed solver path, kept behind the `use_compendium` config key.

The default solver (`autoWordle.modules.solver`) computes everything on the
fly with numpy. This package keeps the previous design working when
`use_compendium` is enabled: every `(guess, word)` pattern precomputed into a
per-language SQLite compendium, entropy ranked from it in worker processes.
"""
