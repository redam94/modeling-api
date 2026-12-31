"""The pages of a report as a PowerPoint file, on the layouts of a template.

The template is a checked ``.pptx`` file (a built-in one or the checked copy of an upload).
Each page becomes a slide on the layout of its role (:func:`~.template.resolve_layouts`),
and each piece of the page goes into the placeholder of its kind:

* title, subtitle and body text into the title, subtitle and body placeholders;
* a chart picture **inside** the picture placeholder's area (else the body's area): it is
  made as large as fits, centred, and never stretched or cut. python-pptx's own "insert
  picture" crops to fill, so the placeholder gives its area and is then removed;
* the tiles of the key numbers and the cards of the summary and of the recommendations as
  shapes of the file's own kind (rounded rectangles, text boxes, a circle, a triangle or a
  diamond for a signal), inside the largest content area of the layout. :mod:`.layout`
  says where each one goes. Their fills and their text name the text colour of the
  template's theme (a fill is a light tint of it), and their text has no font of its own,
  so they take the colours and the fonts of the template, light or dark, and the text
  always reads on its surface. Only the signal of a tile has a fixed colour, and it always
  comes with a shape and a word;
* a table in the table placeholder's area (else the body's);
* the report title, the date and the slide number into the footer, date and slide number
  placeholders, when the layout has them.

Where the layout has no placeholder for a piece, the piece goes into a text box at its
standard position (:mod:`.geometry`). Placeholders that stay empty are removed from the
slide, so no "Click to add text" is left in the file.

Text is never fitted by a font: this module cannot know which fonts the computer that opens
the file has. The room of a placeholder is counted in characters and lines from its size
and its font size (a fixed budget, :func:`budget_for`), and text that is longer continues
on the next slide.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from mapi_spec.reports import ReportLayoutRole

from mapi_runner.reports import layout as grid
from mapi_runner.reports.content import (
    Budget,
    Card,
    Page,
    Para,
    ReportPlan,
    char_wrap,
    paginate,
)
from mapi_runner.reports.geometry import DEFAULT_BOXES, FOOTER_BOXES, fit_inside
from mapi_runner.reports.template import (
    ROLES,
    ResolvedLayout,
    drop_slides,
    resolve_layouts,
    save_presentation,
    summary_layout,
)

__all__ = ["budget_for", "render_pptx"]

_EMU_PER_PT: Final = 12_700
_CHAR_WIDTH: Final = 0.55
"""The width of an average character, in units of the font size: a careful value for the
sans-serif fonts of presentations (text that is a little short is better than text that
runs off the slide)."""
_LINE_HEIGHT: Final = 1.2
_BODY_LINE_HEIGHT: Final = 1.45
"""Body lines carry the space between paragraphs too."""
_DEFAULT_PT: Final = {"cover_title": 40.0, "title": 28.0, "second": 18.0, "body": 16.0}
_CAPTION_PT: Final = 12.0
_TAKEAWAY_PT: Final = 14.0
"""The "so what" under a chart: larger than the caption line, smaller than body text."""
_UNDER_SHARE: Final = 0.45
"""The most of a chart's area that the texts under the picture take together."""
_TABLE_PT: Final = 14.0
_TABLE_ROW_PT: Final = _TABLE_PT * 3.2
"""The height of a table row: two lines of text and the cell margins."""
_CAPTION_SHARE: Final = 0.14
_BOLD_WIDTH: Final = 0.62
"""The width of an average bold character or digit, in units of the font size."""
_SHAPE_PT: Final = (12.0, 18.0)
"""The least and the most body type of tiles and cards, whatever the template's own."""
_SURFACE_ALPHA: Final = 7
"""How much of the text colour the surface of a tile or card has, in percent: a light
tint on a light template and on a dark one, whatever its background."""
_EDGE_ALPHA: Final = 16
_BADGE_ALPHA: Final = 16
"""The circle of a card's number: a little more of the text colour than the card has."""
_QUIET_ALPHA: Final = 72
_SIGNAL_RGB: Final = {"pass": (12, 163, 12), "warn": (250, 178, 25), "fail": (208, 59, 59)}
"""The colours of a signal: fixed, the same on every template, never the only sign."""
_SIGNAL_SHAPE: Final = {"pass": "OVAL", "warn": "ISOSCELES_TRIANGLE", "fail": "DIAMOND"}
_NS: Final = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
_SLIDE_NUMBER_FIELD: Final = "{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}"


@dataclass(frozen=True, slots=True)
class _Rect:
    left: int
    top: int
    width: int
    height: int


def _default_rect(role: ReportLayoutRole, slot: str, size: tuple[int, int]) -> _Rect:
    boxes = DEFAULT_BOXES[role]
    x, y, w, h = boxes.get(slot) or FOOTER_BOXES[slot]
    return _Rect(round(x * size[0]), round(y * size[1]), round(w * size[0]), round(h * size[1]))


def _rect_of(shape: Any) -> _Rect | None:
    box = (shape.left, shape.top, shape.width, shape.height)
    if any(v is None for v in box) or not box[2] or not box[3]:
        return None
    return _Rect(*(int(v) for v in box))


def _layout_placeholder(layout: ResolvedLayout, slot: str) -> Any | None:
    idx = layout.slots.get(slot)
    if idx is None:
        return None
    return next(
        (ph for ph in layout.layout.placeholders if int(ph.placeholder_format.idx) == idx), None
    )


def _font_pt(placeholder: Any | None, default: float, title: bool) -> float:
    """The font size a placeholder gives its first level of text: its own list style, else
    its master placeholder's, else the master's text styles, else ``default``."""
    if placeholder is None:
        return default
    own = "./p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr/@sz"
    try:
        sizes = list(placeholder._element.xpath(own))
        base = getattr(placeholder, "_base_placeholder", None)
        if not sizes and base is not None:
            sizes = list(base._element.xpath(own))
        if not sizes:
            master = placeholder.part.slide_layout.slide_master._element
            style = "titleStyle" if title else "bodyStyle"
            sizes = list(master.xpath(f"./p:txStyles/p:{style}/a:lvl1pPr/a:defRPr/@sz"))
        pt = int(sizes[0]) / 100 if sizes else default
    except (AttributeError, ValueError, TypeError, IndexError, KeyError):
        return default
    return min(max(pt, 8.0), 96.0)


def _room(rect: _Rect, pt: float, line_height: float = _LINE_HEIGHT) -> tuple[int, int]:
    """``(characters per line, lines)`` of text at ``pt`` points in ``rect``."""
    chars = int(rect.width / _EMU_PER_PT / (pt * _CHAR_WIDTH))
    lines = int(rect.height / _EMU_PER_PT / (pt * line_height))
    return max(chars, 12), max(lines, 1)


def _lines(text: str, rect: _Rect, pt: float) -> int:
    """How many lines ``text`` takes at ``pt`` points in the width of ``rect``."""
    chars, _n = _room(rect, pt)
    return len(char_wrap(chars)(text, "body")) if text else 0


def _height(lines: int, pt: float) -> int:
    """The height of a text box of ``lines`` lines at ``pt`` points, with its inner margins."""
    return round((lines * pt * _LINE_HEIGHT + pt) * _EMU_PER_PT) if lines else 0


def _caption_strip(area: _Rect) -> int:
    """The height of the caption line under a picture in ``area``."""
    strip = max(round(area.height * _CAPTION_SHARE), round(_CAPTION_PT * 3 * _EMU_PER_PT))
    return min(strip, area.height // 3)


def _takeaway_room(area: _Rect) -> int:
    """The height a "so what" can take under a picture in ``area``, over the caption line:
    the texts take at most :data:`_UNDER_SHARE` of the area together."""
    return max(round(area.height * _UNDER_SHARE) - _caption_strip(area), 0)


def _takeaway_chars(area: _Rect) -> int:
    """The characters of a "so what" that fit under a picture in ``area``."""
    chars, _n = _room(area, _TAKEAWAY_PT)
    room = _takeaway_room(area) / _EMU_PER_PT
    lines = int((room - _TAKEAWAY_PT) / (_TAKEAWAY_PT * _LINE_HEIGHT))
    return max(chars * max(lines, 1), 60)


def _measure(text: str, size: float, bold: bool, width: float) -> list[str]:
    """The lines of ``text`` at ``size`` points in ``width`` points, by counted characters
    (the fonts of the computer that opens the file are not known here)."""
    chars = int(width / (size * (_BOLD_WIDTH if bold else _CHAR_WIDTH)))
    return char_wrap(chars)(text, "body")


def _shape_area(layout: ResolvedLayout, size: tuple[int, int]) -> grid.Area:
    """Where the tiles and cards of a slide on ``layout`` go, in points: the largest of its
    text, picture and table placeholders (the standard body where it has none)."""
    found = [_layout_placeholder(layout, slot) for slot in ("body", "picture", "table")]
    rects = [rect for ph in found if ph is not None and (rect := _rect_of(ph)) is not None]
    rect = max(rects, key=lambda r: r.width * r.height, default=None)
    rect = rect or _default_rect(layout.role, "body", size)
    return grid.Area(*(v / _EMU_PER_PT for v in (rect.left, rect.top, rect.width, rect.height)))


def _shape_pt(layout: ResolvedLayout) -> float:
    """The body type of the tiles and cards on ``layout``: its text placeholder's, kept
    between 12 and 18 points."""
    pt = _font_pt(_layout_placeholder(layout, "body"), _DEFAULT_PT["body"], title=False)
    return min(max(pt, _SHAPE_PT[0]), _SHAPE_PT[1])


def _tile_pt(layout: ResolvedLayout, area: grid.Area) -> float:
    """The body type of the tiles on ``layout``: as for the cards, or smaller (12 points
    at the least) when that puts the six key numbers of a report on one slide."""
    pt = _shape_pt(layout)
    if grid.tiles_per_page(area, pt) < grid.MAX_TILES:
        smaller = grid.full_page_type(area)
        if _SHAPE_PT[0] <= smaller < pt:
            return smaller
    return pt


def budget_for(layout: ResolvedLayout, size: tuple[int, int]) -> Budget:
    """The room of one role's slides: characters and lines counted from the size and the
    font size of the layout's placeholders (the standard boxes where there is none)."""
    role = layout.role

    def area(slot: str, default_slot: str, kind: str) -> tuple[_Rect, float]:
        ph = _layout_placeholder(layout, slot)
        rect = (_rect_of(ph) if ph is not None else None) or _default_rect(role, default_slot, size)
        return rect, _font_pt(ph, _DEFAULT_PT[kind], title=kind.endswith("title"))

    title_rect, title_pt = area("title", "title", "cover_title" if role == "cover" else "title")
    chars, lines = _room(title_rect, title_pt)
    title_chars = max(chars * min(lines, 3), 24)
    if role != "content":
        slot = "subtitle" if "subtitle" in layout.slots else "body"
        second_rect, second_pt = area(slot, "second", "second")
        second_chars, second_lines = _room(second_rect, second_pt)
        return Budget(
            title_chars=title_chars,
            second_chars=max(second_chars, 24),
            body_lines=max(second_lines, 1),
            caption_chars=0,
            wrap=char_wrap(second_chars),
        )
    body_rect, body_pt = area("body", "body", "body")
    body_chars, body_lines = _room(body_rect, body_pt, _BODY_LINE_HEIGHT)
    picture = _layout_placeholder(layout, "picture")
    caption_rect = body_rect if picture is not None else _default_rect(role, "body", size)
    caption_chars, _n = _room(caption_rect, _CAPTION_PT)
    if picture is not None:
        # the body placeholder holds the "so what" and the caption, at its own font size
        takeaway_chars = max(body_chars * max(body_lines - 2, 1), 60)
    else:
        takeaway_chars = _takeaway_chars(caption_rect)
    cell = int(body_rect.width / _EMU_PER_PT / (_TABLE_PT * _CHAR_WIDTH))
    rows = max(int(body_rect.height / (_TABLE_ROW_PT * _EMU_PER_PT)), 2)
    shapes, shape_pt = _shape_area(layout, size), _shape_pt(layout)

    def card_pages(cards: Sequence[Card], notes: Sequence[Para]) -> list[list[Card]]:
        return grid.card_pages(cards, notes, shapes, shape_pt, _measure)

    return Budget(
        title_chars=title_chars,
        second_chars=0,
        body_lines=max(body_lines, 3),
        caption_chars=max(caption_chars * 2, 60),
        wrap=char_wrap(body_chars),
        cell_chars=(
            max(int(cell * 0.30) * 2, 16),
            max(int(cell * 0.20), 10),
            max(int(cell * 0.50) * 2, 24),
        ),
        table_rows=lambda _rows: rows,
        takeaway_chars=takeaway_chars,
        tiles_per_page=grid.tiles_per_page(shapes, _tile_pt(layout, shapes)),
        card_pages=card_pages,
    )


# ----------------------------------------------------------------------------- one slide


def _write(frame: Any, paras: list[Para], *, pt: float | None, bullets: bool) -> None:
    """``paras`` into a text frame. ``pt`` sets the font size (a text box of ours; a
    placeholder keeps the size of its template). ``bullets``: write the mark of a list item
    ourselves (a text box has no list style)."""
    from pptx.util import Pt

    frame.clear()
    first = True
    for para in paras:
        for piece in para.text.split("\n"):
            paragraph = frame.paragraphs[0] if first else frame.add_paragraph()
            first = False
            run = paragraph.add_run()
            item = para.style == "item"
            run.text = f"• {piece}" if item and bullets else piece
            if item and not bullets:
                paragraph.level = 1
            if para.style == "heading":
                run.font.bold = True
            if para.style == "muted":
                run.font.italic = True
            if pt is not None:
                run.font.size = Pt(pt)


class _Slide:
    """One slide being filled: its placeholders by ``idx`` and which of them were used."""

    def __init__(self, prs: Any, layout: ResolvedLayout, size: tuple[int, int]) -> None:
        self.layout = layout
        self.size = size
        self.slide = prs.slides.add_slide(layout.layout)
        self._by_idx = {int(ph.placeholder_format.idx): ph for ph in self.slide.placeholders}
        self._used: set[int] = set()

    def placeholder(self, slot: str) -> Any | None:
        idx = self.layout.slots.get(slot)
        if idx is None or idx in self._used:
            return None
        return self._by_idx.get(idx)

    def rect(self, slot: str, default_slot: str) -> _Rect:
        ph = self.placeholder(slot)
        found = _rect_of(ph) if ph is not None else None
        return found or _default_rect(self.layout.role, default_slot, self.size)

    def text(self, slots: tuple[str, ...], default_slot: str, paras: list[Para], pt: float) -> None:
        """``paras`` into the first free placeholder of ``slots``, else into a text box at
        the standard position."""
        if not paras:
            return
        for slot in slots:
            ph = self.placeholder(slot)
            if ph is not None and ph.has_text_frame:
                self._used.add(self.layout.slots[slot])
                _write(ph.text_frame, paras, pt=None, bullets=False)
                return
        self.text_box(_default_rect(self.layout.role, default_slot, self.size), paras, pt)

    def text_box(self, rect: _Rect, paras: list[Para], pt: float) -> None:
        from pptx.util import Emu

        box = self.slide.shapes.add_textbox(
            Emu(rect.left), Emu(rect.top), Emu(rect.width), Emu(rect.height)
        )
        box.text_frame.word_wrap = True
        _write(box.text_frame, paras, pt=pt, bullets=True)

    def picture(self, page: Page) -> None:
        """The chart picture fitted inside its area, and under it the "so what" of the
        chart (when the narrative gives one) and the caption line."""
        from pptx.util import Emu

        assert page.picture is not None
        has_picture_slot = self.placeholder("picture") is not None
        area = self.rect("picture" if has_picture_slot else "body", "body")
        takeaway = [Para(page.takeaway)] if page.takeaway else []
        caption = [Para(page.caption, "muted")] if page.caption else []
        under = takeaway + caption
        if under and has_picture_slot and self.placeholder("body") is not None:
            self.text(("body",), "body", under, _CAPTION_PT)
        elif under:
            strip = _caption_strip(area) if caption else 0
            lines = _lines(page.takeaway, area, _TAKEAWAY_PT)
            # the "so what" has the room its lines need (the budget cut it to what fits)
            above = min(_height(lines, _TAKEAWAY_PT), _takeaway_room(area)) if takeaway else 0
            bottom = area.top + area.height
            if takeaway:
                self.text_box(
                    _Rect(area.left, bottom - strip - above, area.width, above),
                    takeaway,
                    _TAKEAWAY_PT,
                )
            if caption:
                self.text_box(
                    _Rect(area.left, bottom - strip, area.width, strip), caption, _CAPTION_PT
                )
            area = _Rect(area.left, area.top, area.width, area.height - strip - above)
        width, height = fit_inside(page.picture.width, page.picture.height, area.width, area.height)
        self.slide.shapes.add_picture(
            io.BytesIO(page.picture.png),
            Emu(round(area.left + (area.width - width) / 2)),
            Emu(round(area.top + (area.height - height) / 2)),
            Emu(max(round(width), 1)),
            Emu(max(round(height), 1)),
        )

    def blocks(self, page: Page) -> None:
        """The tiles or the cards of ``page`` as shapes, where :mod:`.layout` puts them."""
        area = _shape_area(self.layout, self.size)
        if page.tiles:
            drawn = grid.lay_tiles(page.tiles, area, _tile_pt(self.layout, area), _measure)
        else:
            drawn = grid.lay_cards(page.cards, page.paras, area, _shape_pt(self.layout), _measure)
        for item in drawn:
            if isinstance(item, grid.Block):
                self._block(item)
            else:
                self._words(item)

    def _block(self, block: grid.Block) -> None:
        from pptx.enum.dml import MSO_THEME_COLOR
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        from pptx.oxml.ns import qn
        from pptx.util import Pt

        kind = {"surface": "ROUNDED_RECTANGLE", "badge": "OVAL"}.get(block.kind)
        shape = self.slide.shapes.add_shape(
            getattr(MSO_SHAPE, kind or _SIGNAL_SHAPE[block.kind]), *_emu(block)
        )
        shape.name = block.name
        # no style of the theme: its fill, outline, shadow and text colour are not ours
        style = shape._element.find(qn("p:style"))
        if style is not None:
            shape._element.remove(style)
        shape.fill.solid()
        if block.kind == "surface":
            shape.adjustments[0] = min(block.radius / max(min(block.w, block.h), 1.0), 0.5)
            shape.fill.fore_color.theme_color = MSO_THEME_COLOR.TEXT_1
            _alpha(shape._element.spPr.find(qn("a:solidFill")), _SURFACE_ALPHA)
            shape.line.fill.solid()
            shape.line.fill.fore_color.theme_color = MSO_THEME_COLOR.TEXT_1
            shape.line.width = Pt(0.75)
            _alpha(shape._element.spPr.find(qn("a:ln")).find(qn("a:solidFill")), _EDGE_ALPHA)
            return
        shape.line.fill.background()
        if block.kind != "badge":
            from pptx.dml.color import RGBColor

            red, green, blue = _SIGNAL_RGB[block.kind]
            shape.fill.fore_color.rgb = RGBColor(red, green, blue)  # type: ignore[no-untyped-call]
            return
        shape.fill.fore_color.theme_color = MSO_THEME_COLOR.TEXT_1
        _alpha(shape._element.spPr.find(qn("a:solidFill")), _BADGE_ALPHA)
        frame = shape.text_frame
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        frame.word_wrap = False
        paragraph = frame.paragraphs[0]
        paragraph.alignment = PP_ALIGN.CENTER
        run = paragraph.add_run()
        run.text = block.text
        run.font.size, run.font.bold = Pt(_half(block.size)), True
        run.font.color.theme_color = MSO_THEME_COLOR.TEXT_1

    def _words(self, text: grid.Text) -> None:
        from pptx.enum.dml import MSO_THEME_COLOR
        from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
        from pptx.oxml.ns import qn
        from pptx.util import Pt

        box = self.slide.shapes.add_textbox(*_emu(text))
        box.name = text.name
        frame = box.text_frame
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.NONE
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        frame.vertical_anchor = getattr(MSO_ANCHOR, text.anchor.upper())
        run = frame.paragraphs[0].add_run()
        # one paragraph: the program that opens the file breaks the lines with its own font
        run.text = " ".join(text.lines)
        run.font.size, run.font.bold = Pt(_half(text.size)), text.bold
        run.font.color.theme_color = MSO_THEME_COLOR.TEXT_1
        if text.tone == "quiet":
            _alpha(run._r.find(qn("a:rPr")).find(qn("a:solidFill")), _QUIET_ALPHA)

    def table(self, page: Page) -> None:
        from pptx.util import Emu, Pt

        area = self.rect("table" if self.placeholder("table") is not None else "body", "body")
        rows, cols = len(page.table), len(page.table[0])
        row_height = min(round(_TABLE_ROW_PT * _EMU_PER_PT), area.height // max(rows, 1))
        frame = self.slide.shapes.add_table(
            rows, cols, Emu(area.left), Emu(area.top), Emu(area.width), Emu(row_height * rows)
        )
        shares = (0.30, 0.20, 0.50) if cols == 3 else (0.60, 0.40)
        for c, share in enumerate(shares):
            frame.table.columns[c].width = Emu(round(area.width * share))
        for r, row in enumerate(page.table):
            for c, text in enumerate(row):
                cell = frame.table.cell(r, c)
                cell.text = text
                for paragraph in cell.text_frame.paragraphs:
                    for run in paragraph.runs:
                        run.font.size = Pt(_TABLE_PT)

    def finish(self, footer: str, date: str) -> None:
        """Remove the placeholders that stayed empty, then add the footer, the date and the
        slide number where the layout has a place for them."""
        for idx, ph in self._by_idx.items():
            if idx not in self._used:
                ph._element.getparent().remove(ph._element)
        texts = {"footer": footer, "date": date, "slide_number": None}
        for slot, text in texts.items():
            source = _layout_placeholder(self.layout, slot)
            if source is not None:
                self._footer(source, slot, text)

    def _footer(self, source: Any, slot: str, text: str | None) -> None:
        from pptx.oxml import parse_xml
        from pptx.oxml.ns import qn

        tree = self.slide.shapes._spTree
        ids = [int(v) for v in tree.xpath("//p:cNvPr/@id") if str(v).isdigit()]
        shape = parse_xml(
            f'<p:sp {_NS}><p:nvSpPr><p:cNvPr id="{max(ids, default=1) + 1}" name=""/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph/></p:nvPr></p:nvSpPr>'
            "<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>"
        )
        shape.find(qn("p:nvSpPr")).find(qn("p:cNvPr")).set("name", f"Report {slot}")
        target = shape.find(qn("p:nvSpPr")).find(qn("p:nvPr")).find(qn("p:ph"))
        for key, value in source._element.xpath("./p:nvSpPr/p:nvPr/p:ph")[0].attrib.items():
            target.set(key, value)
        paragraph = shape.find(qn("p:txBody")).find(qn("a:p"))
        if text is None:
            run = parse_xml(
                f'<a:fld {_NS} id="{_SLIDE_NUMBER_FIELD}" type="slidenum"><a:rPr lang="en-US"/>'
                "<a:t>‹#›</a:t></a:fld>"
            )
        else:
            run = parse_xml(f'<a:r {_NS}><a:rPr lang="en-US"/><a:t/></a:r>')
            run.find(qn("a:t")).text = text
        paragraph.append(run)
        tree.append(shape)


def _emu(item: grid.Block | grid.Text) -> tuple[Any, Any, Any, Any]:
    """The box of ``item`` (points) in the units of a slide."""
    from pptx.util import Emu

    left, top = round(item.x * _EMU_PER_PT), round(item.y * _EMU_PER_PT)
    right = round((item.x + item.w) * _EMU_PER_PT)
    bottom = round((item.y + item.h) * _EMU_PER_PT)
    return Emu(left), Emu(top), Emu(max(right - left, 1)), Emu(max(bottom - top, 1))


def _half(pt: float) -> float:
    """``pt`` to the half point (the sizes a person can set in the program)."""
    return max(round(pt * 2) / 2, 1.0)


def _alpha(fill: Any, percent: int) -> None:
    """Make the colour of the solid ``fill`` see-through: ``percent`` of it stays."""
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement

    colour = fill[0]
    for old in colour.findall(qn("a:alpha")):
        colour.remove(old)
    alpha = OxmlElement("a:alpha")
    alpha.set("val", str(percent * 1000))
    colour.append(alpha)


def _add_slide(
    prs: Any, layout: ResolvedLayout, page: Page, plan: ReportPlan, size: tuple[int, int]
) -> None:
    slide = _Slide(prs, layout, size)
    title_pt = _DEFAULT_PT["cover_title" if page.role == "cover" else "title"]
    slide.text(("title",), "title", [Para(page.title, "heading")], title_pt)
    if page.role != "content":
        second = [Para(line) for line in page.second.split("\n") if line]
        slide.text(("subtitle", "body"), "second", second, _DEFAULT_PT["second"])
    elif page.picture is not None:
        slide.picture(page)
    elif page.tiles or page.cards:
        slide.blocks(page)
    elif page.table:
        slide.table(page)
    else:
        slide.text(("body",), "body", list(page.paras), _DEFAULT_PT["body"])
    slide.finish(plan.title, plan.date)


def render_pptx(template: bytes, plan: ReportPlan) -> tuple[bytes, int]:
    """``plan`` as a ``.pptx`` file on ``template`` (the bytes of a checked template).
    Returns the file and its number of slides. The same plan and template give the same
    bytes."""
    from pptx import Presentation

    prs = Presentation(io.BytesIO(template))
    drop_slides(prs)  # a checked copy has none; a report never keeps a template's slides
    size = (int(prs.slide_width or 0), int(prs.slide_height or 0))
    resolved = resolve_layouts(prs)
    budgets = {role: budget_for(resolved[role], size) for role in ROLES}
    # the optional layout of the summary page, with the room of its own placeholders
    summary = summary_layout(prs)
    summary_budget = budget_for(summary, size) if summary is not None else None
    count = 0
    for logical in plan.pages:
        own = summary is not None and logical.section == "summary"
        layout = summary if own and summary is not None else resolved[logical.role]
        budget = summary_budget if own and summary_budget is not None else budgets[logical.role]
        for page in paginate(logical, budget):
            _add_slide(prs, layout, page, plan, size)
            count += 1
    when = datetime.strptime(plan.date, "%Y-%m-%d")
    core = prs.core_properties
    core.title, core.subject = plan.title[:255], "Model report"
    core.author = core.last_modified_by = ""
    core.revision = 1
    core.created = core.modified = core.last_printed = when
    return save_presentation(prs), count
