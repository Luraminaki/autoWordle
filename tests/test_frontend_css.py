#!/usr/bin/env python3
"""The frontend's palette: readable tile and key letters in both themes, one definition each.

Reads `frontend/css/base.css`, where every color is a custom property, either one value or a
`light-dark(<light>, <dark>)` pair.
"""

import pathlib
import re

import pytest

from autoWordle import main

#: The stylesheet holding the palette.
BASE_CSS = pathlib.Path(__file__).parents[1] / main.FRONTEND_DIR / "css" / "base.css"
#: One custom property declaration of the palette: `--name: value;`.
_DECLARATION = re.compile(r"^\s*(--[a-z-]+):\s*([^;]+);", re.MULTILINE)
#: A `light-dark(#xxxxxx, #xxxxxx)` value.
_LIGHT_DARK = re.compile(r"light-dark\((#[0-9a-f]{6}),\s*(#[0-9a-f]{6})\)")
#: WCAG 2 minimum contrast of large text (bold 14pt and up: tile and key letters, banners).
LARGE_TEXT_CONTRAST = 3.0
#: WCAG 2 minimum contrast of normal text (a primary button's label).
TEXT_CONTRAST = 4.5
#: Background/letter pairs of the board and keyboard, as custom property names.
LETTER_PAIRS = [
    ("--tile-miss", "--tile-fg"),
    ("--tile-misplaced", "--tile-fg"),
    ("--tile-exact", "--tile-fg"),
    ("--key-bg", "--key-fg"),
]
#: The primary button: its white label on the accent color.
WHITE = "#ffffff"


def _declarations() -> list[tuple[str, str]]:
    """List every custom property declaration of `base.css`, in order.

    Returns:
        list[tuple[str, str]]: `(name, value)` pairs.
    """
    return _DECLARATION.findall(BASE_CSS.read_text(encoding="utf-8"))


def _palette() -> dict[str, tuple[str, str]]:
    """Read each color of the palette in both themes.

    Returns:
        dict[str, tuple[str, str]]: `(light, dark)` hex colors by property name.
    """
    palette: dict[str, tuple[str, str]] = {}
    for name, value in _declarations():
        if (pair := _LIGHT_DARK.fullmatch(value)) is not None:
            palette[name] = (pair.group(1), pair.group(2))
        elif value.startswith("#"):
            palette[name] = (value, value)
    return palette


def _luminance(color: str) -> float:
    """Compute a color's relative luminance (WCAG 2).

    Args:
        color (str): `#rrggbb`.

    Returns:
        float: Its luminance, 0 (black) to 1 (white).
    """
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first: str, second: str) -> float:
    """Compute the contrast ratio of two colors (WCAG 2).

    Args:
        first (str): `#rrggbb`.
        second (str): `#rrggbb`.

    Returns:
        float: The ratio, 1 to 21.
    """
    light, dark = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize(("background", "letters"), LETTER_PAIRS)
@pytest.mark.parametrize("theme", [0, 1], ids=["light", "dark"])
def test_tile_and_key_letters_are_readable(background: str, letters: str, theme: int) -> None:
    """Every tile and key color keeps its letters at 3:1 at least, in both themes."""
    palette = _palette()

    ratio = _contrast(palette[background][theme], palette[letters][theme])

    assert ratio >= LARGE_TEXT_CONTRAST, f"{background} vs {letters}: {ratio:.2f}"


def test_a_primary_button_label_is_readable() -> None:
    """White on the accent color reaches the normal-text 4.5:1."""
    light, dark = _palette()["--accent"]

    assert min(_contrast(light, WHITE), _contrast(dark, WHITE)) >= TEXT_CONTRAST


def test_each_color_is_defined_once() -> None:
    """No palette is repeated per theme: each property is declared once, light-dark() inside."""
    names = [name for name, _ in _declarations() if name != "--tile-reveal-ms"]

    assert sorted(names) == sorted(set(names))


def test_reduced_motion_turns_the_flip_off() -> None:
    """Under prefers-reduced-motion the flip lasts 0 ms (board.js reads the same property)."""
    css = BASE_CSS.read_text(encoding="utf-8")
    reduced = css[css.index("@media (prefers-reduced-motion: reduce)") :]

    assert re.search(r"--tile-reveal-ms:\s*0;", reduced) is not None
