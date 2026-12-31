"""Block-letter HOTFIX CODER wordmark and animated ember gradient renderer.

The wordmark is composed from two tiny bitmap fonts instead of hand-typed rows, so
every variant (one line, stacked, 5-row, 3-row) is guaranteed to spell the same
letters with the same spacing:

- ``FONT_5``: 5 rows, 6 columns per letter, 2-column vertical strokes so letters
  look square in a terminal cell grid (cells are about twice as tall as wide).
- ``FONT_3``: 3 rows, 3 columns per letter, built from half blocks.

``choose_wordmark(width, height)`` picks the richest variant that fits both the
available columns and the row budget; ``render_wordmark`` paints it with the
traveling ember gradient.
"""

import math

from rich.text import Text

from hotfix_coder.neo_v7.tokens import BRAND_GRADIENT, lerp_hex

# "#" marks a full block in FONT_5; it is swapped for U+2588 when composed.
FONT_5 = {
    "H": ["##  ##", "##  ##", "######", "##  ##", "##  ##"],
    "O": [" #### ", "##  ##", "##  ##", "##  ##", " #### "],
    "T": ["######", "  ##  ", "  ##  ", "  ##  ", "  ##  "],
    "F": ["######", "##    ", "##### ", "##    ", "##    "],
    "I": ["######", "  ##  ", "  ##  ", "  ##  ", "######"],
    "X": ["##  ##", " #### ", "  ##  ", " #### ", "##  ##"],
    "C": [" #####", "##    ", "##    ", "##    ", " #####"],
    "D": ["##### ", "##  ##", "##  ##", "##  ##", "##### "],
    "E": ["######", "##    ", "##### ", "##    ", "######"],
    "R": ["##### ", "##  ##", "##### ", "## ## ", "##  ##"],
}

# Half-block 3-row font: U+2588 full, U+2580 upper half, U+2584 lower half.
_F = "\u2588"
_U = "\u2580"
_L = "\u2584"
FONT_3 = {
    "H": [_F + " " + _F, _F + _U + _F, _F + " " + _F],
    "O": [_F + _U + _F, _F + " " + _F, _F + _L + _F],
    "T": [_U + _F + _U, " " + _F + " ", " " + _F + " "],
    "F": [_F + _U + _U, _F + _U + " ", _F + "  "],
    "I": [_U + _F + _U, " " + _F + " ", _L + _F + _L],
    "X": [_U + _L + _U, " " + _F + " ", _L + _U + _L],
    "C": [_F + _U + _U, _F + "  ", _F + _L + _L],
    "D": [_F + _U + _L, _F + " " + _F, _F + _L + _U],
    "E": [_F + _U + _U, _F + _U + " ", _F + _L + _L],
    "R": [_F + _U + _L, _F + _U + _L, _F + " " + _F],
}

LETTER_GAP = 1
WORD_GAP = 4


def compose_word(word, font):
    """Return the rows for ``word`` drawn in ``font`` with ``LETTER_GAP`` between letters.

    Example: ``compose_word("HI", FONT_3)`` returns three strings of width 7.
    """
    height = len(next(iter(font.values())))
    rows = []
    gap = " " * LETTER_GAP
    for r in range(height):
        cells = [font[ch][r] for ch in word]
        rows.append(gap.join(cells).replace("#", _F))
    return rows


def compose_line(words, font):
    """Return rows with every word side by side, separated by ``WORD_GAP`` columns."""
    blocks = [compose_word(w, font) for w in words]
    gap = " " * WORD_GAP
    rows = []
    for r in range(len(blocks[0])):
        rows.append(gap.join(block[r] for block in blocks))
    return rows


def compose_stacked(words, font):
    """Return rows with each word on its own band, centered, one blank row between bands."""
    blocks = [compose_word(w, font) for w in words]
    width = max(len(block[0]) for block in blocks)
    rows = []
    for idx, block in enumerate(blocks):
        if idx > 0:
            rows.append(" " * width)
        for row in block:
            rows.append(row.center(width))
    return rows


_WORDS = ["HOTFIX", "CODER"]

HOTFIX_CODER_LINE_5 = compose_line(_WORDS, FONT_5)
HOTFIX_CODER_STACKED_5 = compose_stacked(_WORDS, FONT_5)
HOTFIX_CODER_LINE_3 = compose_line(_WORDS, FONT_3)
HOTFIX_CODER_STACKED_3 = compose_stacked(_WORDS, FONT_3)
HOTFIX_CODER_PLAIN = ["HOTFIX CODER"]

# Richest first; the first variant whose width and height both fit is used.
WORDMARK_VARIANTS = [
    HOTFIX_CODER_LINE_5,
    HOTFIX_CODER_STACKED_5,
    HOTFIX_CODER_LINE_3,
    HOTFIX_CODER_STACKED_3,
    HOTFIX_CODER_PLAIN,
]


def wordmark_size(lines):
    """Return ``(columns, rows)`` occupied by a wordmark variant."""
    return max(len(row) for row in lines), len(lines)


def choose_wordmark(width, height):
    """Return the richest wordmark variant that fits ``width`` columns and ``height`` rows.

    Prefer the stacked 5-row HOTFIX over CODER mark whenever it fits. Fall back
    to the one-line mark, then the smaller variants, when it does not.

    Example: ``choose_wordmark(120, 20)`` is the stacked 5-row mark;
    ``choose_wordmark(60, 8)`` uses a smaller variant; tiny spaces get plain text.
    """
    w = int(width or 80)
    h = int(height or 24)
    stacked_cols, stacked_rows = wordmark_size(HOTFIX_CODER_STACKED_5)
    if stacked_cols <= w and stacked_rows <= h:
        return HOTFIX_CODER_STACKED_5
    for lines in WORDMARK_VARIANTS:
        cols, rows = wordmark_size(lines)
        if cols <= w and rows <= h:
            return lines
    return HOTFIX_CODER_PLAIN


def render_wordmark(lines, stops=BRAND_GRADIENT, phase=0.0):
    """Render ``lines`` as a Rich ``Text`` with a traveling ember gradient.

    When ``phase`` advances, a smooth cosine wave shifts the stop position
    column by column so heat appears to travel left to right across the logo.
    """
    out = Text(no_wrap=True)
    if not lines:
        return out
    cols = max(len(row) for row in lines)
    palette = list(stops or BRAND_GRADIENT)
    segments = max(len(palette) - 1, 1)
    for r_idx, row in enumerate(lines):
        if r_idx > 0:
            out.append("\n")
        for c_idx, ch in enumerate(row):
            if ch == " ":
                out.append(" ")
                continue
            norm = (c_idx / float(max(cols - 1, 1))) - float(phase)
            wave = 0.5 * (1.0 - math.cos(2.0 * math.pi * (norm % 1.0)))
            pos = wave * segments
            seg = min(int(pos), segments - 1)
            frac = pos - seg
            color = palette[0] if len(palette) == 1 else lerp_hex(palette[seg], palette[seg + 1], frac)
            out.append(ch, style="bold " + color)
    return out
