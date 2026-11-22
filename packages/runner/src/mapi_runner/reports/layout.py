"""Where the tiles and the cards of a page go: one arrangement for both file formats.

A page of key numbers is a grid of **tiles** and a summary or a page of recommendations is
a column of **cards**. This module turns them into rectangles and blocks of text inside the
body of a page (an :class:`Area`, in points, the origin at the top left). The two writers
draw what they get, so a PowerPoint slide and a PDF page hold the same arrangement. A writer
gives its own way to break text into lines (a :data:`Measure`): the PDF writer knows its
fonts, and the PowerPoint writer counts characters. Every size is a multiple of the body
type of the page, so there is one type scale.

**Tiles.** A page holds at most six tiles, in at most three columns: as many columns as
tiles of 12 body-type widths fit, and as many rows as tiles of 11.2 body-type heights fit
(a 16:9 slide: three columns, two rows; a small page: fewer, and at least one tile). The
tiles of a page are spread over the fewest rows, the rows as even as they can be (four
tiles: two and two; five: three and two), and each row is as wide as the body, so the grid
has no hole. In a tile, from the top: the name (two lines at most, then an ellipsis), the
value, what it means (three lines at most, then an ellipsis) and, at the bottom, the signal
(a shape and a word). The names of a row end at one height and its values start at one
height. All values of a page have one size: the largest at which each of them is one line.
A value is never cut: one that is too long even at the smallest size is set in body type
on up to three lines.

**Cards.** One column of cards, each as wide as the body and as tall as its text, with its
number in a circle. A page holds as many whole cards as fit (:func:`card_pages`), and the
pages of a continuation hold about the same number. A card that is taller than a whole page
continues as a card with the same number on the next page: no word is left out.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from mapi_runner.reports.content import SIGNAL_WORDS, Card, Para, Tile

__all__ = [
    "MAX_TILES",
    "Area",
    "Block",
    "BlockKind",
    "Measure",
    "Text",
    "Tone",
    "card_pages",
    "full_page_type",
    "lay_cards",
    "lay_tiles",
    "tile_rows",
    "tiles_per_page",
]

Measure = Callable[[str, float, bool, float], list[str]]
"""``(text, size in points, bold, width in points)`` to the lines the text takes."""
BlockKind = Literal["surface", "badge", "pass", "warn", "fail"]
Tone = Literal["ink", "quiet"]
Anchor = Literal["top", "middle", "bottom"]

MAX_TILES: Final = 6
_COLUMNS: Final = 3
_ROWS: Final = 3
_MIN_TYPE: Final = 6.0
# every size below is in units of the body type
_GAP: Final = 0.75
_TILE_MIN_W: Final = 12.0
_TILE_MIN_H: Final = 11.2
_TILE_LEAST_H: Final = 9.5
_TILE_PAD: Final = 0.9
_LABEL: Final = 0.82
_LABEL_LINES: Final = 2
_MEANING: Final = 0.78
_MEANING_LINES: Final = 3
_VALUE: Final = 2.3
_VALUE_ONE_ROW: Final = 3.0
_VALUE_FLOOR: Final = 1.5
_VALUE_LINES: Final = 3
_VALUE_STEP: Final = 0.9
_SIGNAL: Final = 0.78
_SIGNAL_MARK: Final = 0.8
_SIGNAL_ROOM: Final = 1.8
_LABEL_GAP: Final = 0.25
_MEANING_GAP: Final = 0.4
_LEAD: Final = 1.28
_VALUE_LEAD: Final = 1.15
_CARD_TYPE: Final = 1.0
_CARD_PAD: Final = 0.8
_CARD_LEAD: Final = 1.38
_BADGE: Final = 1.7
_BADGE_GAP: Final = 0.75
_NOTE: Final = 0.8
_RADIUS: Final = 0.5
_ELLIPSIS: Final = "…"


@dataclass(frozen=True, slots=True)
class Area:
    """A rectangle of the page, in points from its top left corner."""

    x: float
    y: float
    w: float
    h: float


@dataclass(frozen=True, slots=True)
class Block:
    """A shape to draw: the surface of a tile or card (a rectangle with round corners of
    ``radius``), the circle of a card's number (a tint of the text colour; ``text`` is the
    number), or the shape of a signal (a circle, a triangle or a diamond)."""

    kind: BlockKind
    name: str
    x: float
    y: float
    w: float
    h: float
    radius: float = 0.0
    text: str = ""
    size: float = 0.0


@dataclass(frozen=True, slots=True)
class Text:
    """Text to draw in a box: its lines (already cut to the box), the type size and the
    distance between two lines, and where the lines stand in the height of the box."""

    name: str
    x: float
    y: float
    w: float
    h: float
    lines: tuple[str, ...]
    size: float
    leading: float
    tone: Tone = "ink"
    bold: bool = False
    anchor: Anchor = "top"


def _cut(lines: list[str], limit: int) -> list[str]:
    """``lines`` cut to ``limit`` lines, the last one with an ellipsis when it was cut."""
    if len(lines) <= limit:
        return lines
    kept = lines[: max(limit, 0)]
    if kept:
        kept[-1] = kept[-1].rstrip(" ,;:.-") + _ELLIPSIS
    return kept


# ------------------------------------------------------------------------------------ tiles


def _tile_type(area: Area, body: float) -> float:
    """The body type of the tiles in ``area``: ``body``, or less when the area is smaller
    than one tile at that size."""
    return max(min(body, area.w / _TILE_MIN_W, area.h / _TILE_MIN_H), _MIN_TYPE)


def _grid(area: Area, body: float) -> tuple[int, int]:
    """``(columns, rows)`` of tiles that fit in ``area``."""
    gap = body * _GAP
    columns = int((area.w + gap) / (body * _TILE_MIN_W + gap))
    rows = int((area.h + gap) / (body * _TILE_MIN_H + gap))
    return min(max(columns, 1), _COLUMNS), min(max(rows, 1), _ROWS)


def tiles_per_page(area: Area, body: float) -> int:
    """How many tiles one page holds in ``area`` at the body type ``body``: at most six,
    at least one."""
    columns, rows = _grid(area, _tile_type(area, body))
    return min(columns * rows, MAX_TILES)


def full_page_type(area: Area) -> float:
    """The largest body type at which a full page of six tiles (three columns, two rows)
    fits in ``area``."""
    across = _COLUMNS * _TILE_MIN_W + (_COLUMNS - 1) * _GAP
    down = 2 * _TILE_MIN_H + _GAP
    return min(area.w / across, area.h / down)


def tile_rows(count: int, columns: int) -> list[int]:
    """How many tiles each row holds, for ``count`` tiles in at most ``columns`` columns:
    the fewest rows, the first ones the fullest (five in three columns: three and two)."""
    if count <= 0:
        return []
    rows = -(-count // max(columns, 1))
    size, extra = divmod(count, rows)
    return [size + (1 if i < extra else 0) for i in range(rows)]


def _value_size(
    values: Sequence[str], width: float, top: float, floor: float, measure: Measure
) -> float:
    """The one size of the values of a page: the largest step from ``top`` down to
    ``floor`` at which every value is one line in ``width``. A value that is too long even
    at ``floor`` does not count (it is set in body type on several lines)."""
    short = [v for v in values if len(measure(v, floor, True, width)) <= 1]
    size = top
    while size > floor and any(len(measure(v, size, True, width)) > 1 for v in short):
        size *= _VALUE_STEP
    return max(size, floor)


@dataclass(frozen=True, slots=True)
class _TileText:
    label: list[str]
    value: list[str]
    value_size: float
    value_h: float
    meaning: list[str]


def _tile_text(tile: Tile, width: float, body: float, size: float, measure: Measure) -> _TileText:
    label = _cut(measure(tile.label, body * _LABEL, False, width), _LABEL_LINES)
    value = measure(tile.value, size, True, width)
    if len(value) > 1:  # too long for one line at the size of the page: body type, wrapped
        for size in (body, body * _LABEL):
            value = measure(tile.value, size, True, width)
            if len(value) <= _VALUE_LINES:
                break
        value = _cut(value, _VALUE_LINES)
        value_h = len(value) * size * _LEAD
    else:
        value_h = size * _VALUE_LEAD
    meaning = measure(tile.meaning, body * _MEANING, False, width) if tile.meaning else []
    return _TileText(label, value, size, value_h, _cut(meaning, _MEANING_LINES))


def lay_tiles(
    tiles: Sequence[Tile], area: Area, body: float, measure: Measure
) -> list[Block | Text]:
    """The tiles of one page in ``area``, in the order they are drawn: for each tile its
    surface, its name, its value, what it means, and the shape and the word of its signal.
    The shapes of tile ``n`` have the names ``Tile n``, ``Tile n label``, ``Tile n value``,
    ``Tile n meaning``, ``Tile n signal`` and ``Tile n signal word``."""
    if not tiles:
        return []
    b = _tile_type(area, body)
    gap, pad = b * _GAP, b * _TILE_PAD
    columns, _rows = _grid(area, b)
    rows = tile_rows(len(tiles), columns)
    share = (area.h - gap * (len(rows) - 1)) / len(rows)
    narrowest = (area.w - gap * (max(rows) - 1)) / max(rows) - 2 * pad
    top = b * (_VALUE_ONE_ROW if len(rows) == 1 else _VALUE)
    size = _value_size([t.value for t in tiles], narrowest, top, b * _VALUE_FLOOR, measure)
    label_size, meaning_size = b * _LABEL, b * _MEANING
    line = meaning_size * _LEAD
    widths = [(area.w - gap * (n - 1)) / n for n in rows for _ in range(n)]
    texts = [
        _tile_text(tile, width - 2 * pad, b, size, measure)
        for tile, width in zip(tiles, widths, strict=True)
    ]
    # one tile for the whole page: every name ends, every value starts and every signal
    # stands at the same height in its tile, and all tiles are as tall as the tallest
    label_h = max(len(t.label) for t in texts) * label_size * _LEAD
    value_h = max(t.value_h for t in texts)
    signal_h = b * _SIGNAL_ROOM if any(tile.signal for tile in tiles) else 0.0
    fixed = 2 * pad + label_h + b * _LABEL_GAP + value_h + signal_h
    wanted = max(len(t.meaning) for t in texts)
    natural = fixed + (b * _MEANING_GAP + wanted * line if wanted else 0.0)
    height = min(max(natural, b * _TILE_LEAST_H), share)
    fit = max(int((height - fixed - b * _MEANING_GAP + 0.01) / line), 0)
    out: list[Block | Text] = []
    y, first = area.y, 0
    for in_row in rows:
        for k in range(first, first + in_row):
            tile, text, width = tiles[k], texts[k], widths[k]
            inner = width - 2 * pad
            name = f"Tile {k + 1}"
            x = area.x + (k - first) * (width + gap)
            out.append(Block("surface", name, x, y, width, height, radius=b * _RADIUS))
            at = y + pad
            out.append(
                Text(
                    f"{name} label",
                    x + pad,
                    at,
                    inner,
                    label_h,
                    tuple(text.label),
                    label_size,
                    label_size * _LEAD,
                    anchor="bottom",
                )
            )
            at += label_h + b * _LABEL_GAP
            lead = text.value_size * (_LEAD if len(text.value) > 1 else _VALUE_LEAD)
            out.append(
                Text(
                    f"{name} value",
                    x + pad,
                    at,
                    inner,
                    value_h,
                    tuple(text.value),
                    text.value_size,
                    lead,
                    bold=True,
                )
            )
            at += value_h + b * _MEANING_GAP
            meaning = _cut(list(text.meaning), fit)
            if meaning:
                out.append(
                    Text(
                        f"{name} meaning",
                        x + pad,
                        at,
                        inner,
                        len(meaning) * line,
                        tuple(meaning),
                        meaning_size,
                        line,
                        tone="quiet",
                    )
                )
            if tile.signal is not None:
                mark, word = b * _SIGNAL_MARK, b * _SIGNAL * _LEAD
                low = y + height - pad
                out.append(
                    Block(
                        tile.signal, f"{name} signal", x + pad, low - (word + mark) / 2, mark, mark
                    )
                )
                out.append(
                    Text(
                        f"{name} signal word",
                        x + pad + mark + b * 0.45,
                        low - word,
                        inner - mark - b * 0.45,
                        word,
                        (SIGNAL_WORDS[tile.signal],),
                        b * _SIGNAL,
                        word,
                        bold=True,
                        anchor="middle",
                    )
                )
        y += height + gap
        first += in_row
    return out


# ------------------------------------------------------------------------------------ cards


def _card_text_box(area: Area, body: float) -> tuple[float, float]:
    """``(x offset, width)`` of the text of a card in ``area``."""
    offset = body * (_CARD_PAD + _BADGE + _BADGE_GAP)
    return offset, max(area.w - offset - body * _CARD_PAD, body * 4)


def _card_height(lines: int, body: float) -> float:
    """The height of a card of ``lines`` lines (a card of one line is as tall as the circle
    of its number and the space around it)."""
    lead = body * _CARD_TYPE * _CARD_LEAD
    return body * (_BADGE + 2 * _CARD_PAD) + (max(lines, 1) - 1) * lead


def _note_lines(notes: Sequence[Para], area: Area, body: float, measure: Measure) -> list[str]:
    lines: list[str] = []
    for note in notes:
        lines.extend(measure(note.text, body * _NOTE, False, area.w))
    return lines


def _pack(heights: Sequence[float], room: float, gap: float, most: int) -> list[int]:
    """How many of the cards go on each page: whole cards, top down, while they fit in
    ``room`` and a page holds at most ``most``."""
    pages: list[int] = []
    count, used = 0, 0.0
    for height in heights:
        need = height + (gap if count else 0.0)
        if count and (used + need > room + 0.01 or count >= most):
            pages.append(count)
            count, used, need = 0, 0.0, height
        count += 1
        used += need
    if count:
        pages.append(count)
    return pages


def card_pages(
    cards: Sequence[Card], notes: Sequence[Para], area: Area, body: float, measure: Measure
) -> list[list[Card]]:
    """The cards of each page, for ``cards`` in ``area`` with ``notes`` as quiet lines
    under the last card. A card stays whole; one that is taller than a whole page is cut at
    a line into several cards with its number. The pages of a continuation hold about the
    same number of cards."""
    _offset, width = _card_text_box(area, body)
    gap = body * _GAP
    kept = _note_lines(notes, area, body, measure)
    under = len(kept) * body * _NOTE * _LEAD + (gap if kept else 0.0)
    room = max(area.h - under, _card_height(1, body))
    lead = body * _CARD_TYPE * _CARD_LEAD
    most = max(int((room - _card_height(1, body)) / lead) + 1, 1)
    pieces: list[Card] = []
    heights: list[float] = []
    for card in cards:
        lines = measure(card.text, body * _CARD_TYPE, False, width)
        if len(lines) <= most:
            pieces.append(card)
            heights.append(_card_height(len(lines), body))
            continue
        for start in range(0, len(lines), most):
            part = lines[start : start + most]
            pieces.append(Card(" ".join(part), card.number))
            heights.append(_card_height(len(part), body))
    packed = _pack(heights, room, gap, len(pieces))
    if len(packed) > 1:  # the same number of pages, with the cards spread evenly
        even = _pack(heights, room, gap, -(-len(pieces) // len(packed)))
        if len(even) == len(packed):
            packed = even
    pages: list[list[Card]] = []
    start = 0
    for count in packed:
        pages.append(pieces[start : start + count])
        start += count
    return pages or [[]]


def lay_cards(
    cards: Sequence[Card], notes: Sequence[Para], area: Area, body: float, measure: Measure
) -> list[Block | Text]:
    """The cards of one page in ``area``, top down, and ``notes`` as quiet lines under the
    last one. The shapes of the card with number ``n`` have the names ``Card n``,
    ``Card n number`` and ``Card n text``."""
    offset, width = _card_text_box(area, body)
    pad, badge = body * _CARD_PAD, body * _BADGE
    size = body * _CARD_TYPE
    lead = size * _CARD_LEAD
    out: list[Block | Text] = []
    y = area.y
    for card in cards:
        lines = measure(card.text, size, False, width)
        height = _card_height(len(lines), body)
        name = f"Card {card.number}"
        out.append(Block("surface", name, area.x, y, area.w, height, radius=body * _RADIUS))
        # the number and the text stand in the middle of the height of the card
        out.append(
            Block(
                "badge",
                f"{name} number",
                area.x + pad,
                y + (height - badge) / 2,
                badge,
                badge,
                text=str(card.number),
                size=body * 0.9,
            )
        )
        out.append(
            Text(
                f"{name} text",
                area.x + offset,
                y + pad,
                width,
                height - 2 * pad,
                tuple(lines),
                size,
                lead,
                anchor="middle",
            )
        )
        y += height + body * _GAP
    kept = _note_lines(notes, area, body, measure)
    if kept:
        size = body * _NOTE
        out.append(
            Text(
                "Note",
                area.x,
                y,
                area.w,
                len(kept) * size * _LEAD,
                tuple(kept),
                size,
                size * _LEAD,
                tone="quiet",
            )
        )
    return out
