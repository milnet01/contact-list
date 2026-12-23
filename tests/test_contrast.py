"""Text can be read in every theme (CL-0340): WCAG 2's contrast ratio, worked out
from the colours in static/style.css."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = (Path(__file__).resolve().parent.parent / 'static' / 'style.css').read_text(encoding='utf-8')
Colour = tuple[float, ...]


def _themes() -> dict[str, dict[str, str]]:
    """Each block that sets --bg, by its selector."""
    blocks = re.findall(r'([^\n{}]+) \{\n(\s+--bg:[^}]+)\}', CSS)
    return {name.strip(): dict(re.findall(r'--([\w-]+):\s*([^;]+);', body))
            for name, body in blocks}


THEMES = _themes()


def _colour(text: str, under: Colour = (0, 0, 0)) -> Colour:
    if text.startswith('#'):
        return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5))
    *rgb, alpha = map(float, text.removeprefix('rgba(').removesuffix(')').split(','))
    return tuple(c * alpha + u * (1 - alpha) for c, u in zip(rgb, under, strict=True))


def _luminance(colour: Colour) -> float:
    parts = [c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4
             for c in colour]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def _ratio(a: Colour, b: Colour) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# (text, background, what a see-through background lies on)
_PAGE = ('bg', 'surface', 'surface-hover')
PAIRS = [
    *((text, page, page) for page in _PAGE for text in (
        'text', 'text-muted', 'text-faint', 'primary', 'primary-hover', 'warning-text')),
    *((text, 'primary-soft', page) for page in ('bg', 'surface')
      for text in ('primary-text', 'primary-hover', 'text')),
    *((f'{kind}-text', f'{kind}-bg', 'bg') for kind in ('success', 'error', 'warning')),
    *(('on-accent', button, 'bg')
      for button in ('primary', 'primary-hover', 'danger', 'danger-hover')),
]


def test_every_theme_is_found():
    assert len(THEMES) == 9      # :root, dark by the system, and seven to choose


@pytest.mark.parametrize('theme', THEMES)
def test_text_can_be_read(theme):
    values = THEMES[theme]
    low = {}
    for text, back, under in PAIRS:
        ratio = _ratio(_colour(values[text]), _colour(values[back], _colour(values[under])))
        if ratio < 4.5:
            low[f'{text} on {back} over {under}'] = round(ratio, 2)
    assert low == {}


@pytest.mark.parametrize('kind', ['individual', 'company', 'google'])
def test_badges_can_be_read(kind):
    back = re.search(rf'\.badge-{kind}\s+\{{ background: ([^;]+); \}}', CSS)[1]
    for values in THEMES.values():
        for page in _PAGE:
            tint = values['primary-soft'] if back.startswith('var') else back
            under = _colour(values[page])
            assert _ratio(_colour(values['text']), _colour(tint, under)) >= 4.5


def test_initials_can_be_read():
    colours = re.findall(r'\.avatar-\w+ \{ background: (#\w{6}); \}', CSS)
    assert len(colours) == 14
    assert [c for c in colours if _ratio(_colour(c), (255, 255, 255)) < 4.5] == []
