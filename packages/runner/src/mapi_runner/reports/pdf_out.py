"""The pages of a report as a PDF file, over the background pages of a template.

The template is a checked PDF file of background pages (a built-in one or the checked copy
of an upload): 1 page is the background of every page; with 2 pages the first is the cover
and the second everything else; with 3 the third is the closing page. The page size and the
orientation are the template's (decision D2), so a portrait template gives a portrait
report with the same code.

The content is drawn with reportlab inside the margins of
:class:`~mapi_spec.reports.PdfOptions` (percent of the page), in dark or light text, in the
Inter fonts that ship with the runner (a PDF file's built-in fonts hold Western European
letters only). Lines are broken by the real widths of the letters, so the text budget of a
PDF page is exact. pypdf then puts each content page over its background page; a background
that is used on many pages is stored once.

The tiles of the key numbers and the cards of the summary and of the recommendations are
drawn where :mod:`.layout` puts them, the same places as on a slide. Nothing is known of
the colours of a template's background pages but the tone of the text that reads on them,
so a surface is that text colour, almost see-through: a light tint on a light page and on
a dark one. Only the signal of a tile has a fixed colour, and it always comes with a shape
and a word.

The same pages, template and options give the same bytes: no clock and no random id is
written.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from mapi_spec.reports import PdfOptions

from mapi_runner.reports import assets
from mapi_runner.reports import layout as grid
from mapi_runner.reports.content import (
    Budget,
    Card,
    Page,
    Para,
    ParaStyle,
    ReportPlan,
    paginate,
)
from mapi_runner.reports.geometry import fit_inside

__all__ = ["render_pdf"]

_TONES: Final = {
    # text, quiet text, hair lines
    "dark": ((0.11, 0.11, 0.12), (0.36, 0.37, 0.40), (0.72, 0.73, 0.76)),
    "light": ((0.96, 0.96, 0.97), (0.72, 0.73, 0.76), (0.40, 0.41, 0.44)),
}
_LEADING: Final = 1.38
_TITLE_BAND: Final = 0.19
_FOOTER_BAND: Final = 0.07
_COVER_WIDTH: Final = 0.60
_TOP_SHARE: Final = 0.60
"""Cover text stays in the left 60 percent of the content area, and the text of a headline
or closing page in its top 60 percent (the art of a template is on the other side)."""
_INDENT: Final = 1.1
_TAKEAWAY_LINES: Final = 5
"""The most lines of the "so what" under a chart picture (400 characters take about four)."""
_TAKEAWAY_PAD: Final = 0.7
"""The space between a chart picture and the "so what" under it, in units of the body type."""
_UNDER_SHARE: Final = 0.45
"""The most of the body of a chart page that the texts under the picture take together."""
_TABLE_SHARES: Final = {2: (0.60, 0.40), 3: (0.30, 0.20, 0.50)}
"""The share of the width each column of a table takes, by the number of columns."""
_SURFACE_ALPHA: Final = {"dark": (0.05, 0.13, 0.12), "light": (0.09, 0.18, 0.2)}
"""How much of the text colour the fill and the outline of a tile or card, and the circle
of a card's number, have, by the tone of the text."""
_SIGNAL_RGB: Final = {
    "pass": (12 / 255, 163 / 255, 12 / 255),
    "warn": (250 / 255, 178 / 255, 25 / 255),
    "fail": (208 / 255, 59 / 255, 59 / 255),
}
"""The colours of a signal: fixed, the same on every template, never the only sign."""
_CAP_MIDDLE: Final = 0.36
"""From the baseline to the middle of a capital letter, in units of the type size."""
_registered = False


def _fonts() -> None:
    global _registered
    if _registered:
        return
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for name, path in assets.font_files().items():
        pdfmetrics.registerFont(TTFont(name, str(path)))
    _registered = True


def _split(text: str, font: str, size: float, width: float) -> list[str]:
    """``text`` as lines no wider than ``width`` (a word wider than a whole line is cut)."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    lines: list[str] = []
    for piece in text.split("\n"):
        current = ""
        for word in piece.split():
            while len(word) > 1 and stringWidth(word, font, size) > width:
                if current:
                    lines.append(current)
                    current = ""
                low, high = 1, len(word) - 1
                while low < high:  # the longest start of the word that fits
                    middle = (low + high + 1) // 2
                    if stringWidth(word[:middle], font, size) <= width:
                        low = middle
                    else:
                        high = middle - 1
                lines.append(word[:low])
                word = word[low:]
            trial = f"{current} {word}" if current else word
            if not current or stringWidth(trial, font, size) <= width:
                current = trial
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines or [""]


def _measure(text: str, size: float, bold: bool, width: float) -> list[str]:
    """The lines of ``text`` at ``size`` points in ``width`` points, by its real widths."""
    return _split(text, assets.FONT_BOLD if bold else assets.FONT_REGULAR, size, width)


def _ellipsis(lines: list[str], limit: int) -> list[str]:
    if len(lines) <= limit:
        return lines
    kept = lines[:limit]
    kept[-1] = kept[-1].rstrip(" ,;:.-") + "…"
    return kept


@dataclass(frozen=True, slots=True)
class _Sheet:
    """The page: its size, the content area inside the margins, and the type sizes."""

    width: float
    height: float
    left: float
    bottom: float
    inner_w: float
    inner_h: float
    body: float
    tone: str

    @classmethod
    def of(cls, width: float, height: float, options: PdfOptions) -> _Sheet:
        m = options.margins
        left = width * m.left / 100
        bottom = height * m.bottom / 100
        inner_w = max(width - left - width * m.right / 100, 72.0)
        inner_h = max(height - bottom - height * m.top / 100, 72.0)
        return cls(width, height, left, bottom, inner_w, inner_h,
                   max(inner_w / 62, 9.5), options.text_tone)  # fmt: skip

    @property
    def top(self) -> float:
        return self.bottom + self.inner_h

    @property
    def title(self) -> float:
        return self.body * 1.75

    @property
    def small(self) -> float:
        return self.body * 0.8

    @property
    def body_top(self) -> float:
        return self.top - self.inner_h * _TITLE_BAND

    @property
    def body_bottom(self) -> float:
        return self.bottom + self.inner_h * _FOOTER_BAND

    @property
    def body_lines(self) -> int:
        return max(int((self.body_top - self.body_bottom) / (self.body * _LEADING)), 3)

    @property
    def area(self) -> grid.Area:
        """The body of a content page, for its tiles and cards (from the top left)."""
        return grid.Area(
            self.left, self.height - self.body_top, self.inner_w, self.body_top - self.body_bottom
        )

    def card_pages(self, cards: Sequence[Card], notes: Sequence[Para]) -> list[list[Card]]:
        return grid.card_pages(cards, notes, self.area, self.body, _measure)

    def wrap(self, text: str, style: ParaStyle) -> list[str]:
        font = assets.FONT_BOLD if style == "heading" else assets.FONT_REGULAR
        width = self.inner_w - (self.body * _INDENT if style == "item" else 0)
        return _split(text, font, self.body, width)

    def budget(self) -> Budget:
        per_line = max(int(self.inner_w / (self.body * 0.5)), 20)
        return Budget(
            title_chars=int(per_line * 0.9),  # two lines at the size of a title
            second_chars=per_line * 2,
            body_lines=self.body_lines,
            caption_chars=per_line * 3,
            wrap=self.wrap,
            cell_chars=(per_line // 2, per_line // 4, per_line),
            table_rows=self.table_rows,
            takeaway_chars=per_line * _TAKEAWAY_LINES,
            tiles_per_page=grid.tiles_per_page(self.area, self.body),
            card_pages=self.card_pages,
        )

    def takeaway_lines(self, text: str, strip: float) -> list[str]:
        """The lines of the "so what" under a chart picture, over a caption ``strip`` high:
        a few lines of body type, and fewer on a small page, so that the texts under the
        picture take at most :data:`_UNDER_SHARE` of the body (at least one line is drawn,
        and a text that is cut ends with an ellipsis)."""
        room = (self.body_top - self.body_bottom) * _UNDER_SHARE - strip
        fit = int((room - self.body * _TAKEAWAY_PAD) / (self.body * _LEADING))
        limit = min(max(fit, 1), _TAKEAWAY_LINES)
        return _ellipsis(_split(text, assets.FONT_REGULAR, self.body, self.inner_w), limit)

    def row_cells(self, row: tuple[str, ...], header: bool) -> list[list[str]]:
        """The lines of each cell of one table row."""
        shares = _TABLE_SHARES[len(row)]
        font = assets.FONT_BOLD if header else assets.FONT_REGULAR
        pad = self.body * 0.5
        return [
            _ellipsis(_split(cell, font, self.body, self.inner_w * shares[c] - pad), 3)
            for c, cell in enumerate(row)
        ]

    def row_height(self, cells: list[list[str]]) -> float:
        return max(len(lines) for lines in cells) * self.body * _LEADING + self.body * 0.45

    def table_rows(self, rows: Sequence[tuple[str, ...]]) -> int:
        """How many of ``rows`` (the header first) fit in the body of one page."""
        y = self.body_top - self.body
        for count, row in enumerate(rows):
            y -= self.row_height(self.row_cells(row, header=count == 0))
            if y < self.body_bottom - self.body:
                return max(count, 2)
        return len(rows)


class _Drawer:
    def __init__(self, pdf: Any, sheet: _Sheet) -> None:
        self.pdf = pdf
        self.sheet = sheet
        self.ink, self.quiet, self.line = _TONES[sheet.tone]

    def _lines(self, lines: list[str], font: str, size: float, x: float, y: float,
               colour: tuple[float, float, float]) -> float:  # fmt: skip
        """Draw ``lines`` down from the baseline ``y``; returns the next baseline."""
        self.pdf.setFont(font, size)
        self.pdf.setFillColorRGB(*colour)
        for line in lines:
            self.pdf.drawString(x, y, line)
            y -= size * _LEADING
        return y

    def title_page(self, page: Page) -> None:
        s = self.sheet
        cover = page.role == "cover"
        width = s.inner_w * (_COVER_WIDTH if cover else 1.0)
        size = s.body * (2.6 if cover else 2.0)
        title = _ellipsis(_split(page.title, assets.FONT_BOLD, size, width), 3 if cover else 4)
        second: list[str] = []
        for line in page.second.split("\n"):
            if line:
                second.extend(_split(line, assets.FONT_REGULAR, s.body * 1.15, width))
        second = _ellipsis(second, 6 if cover else 3)
        block = len(title) * size * _LEADING + len(second) * s.body * 1.15 * _LEADING
        if cover:  # centred in the height of the content area
            y = s.bottom + (s.inner_h + block) / 2 - size
        else:  # in the top part of the content area
            y = s.top - max((s.inner_h * _TOP_SHARE - block) / 2, 0) - size
        y = self._lines(title, assets.FONT_BOLD, size, s.left, y, self.ink)
        self._lines(
            second, assets.FONT_REGULAR, s.body * 1.15, s.left, y - s.body * 0.4, self.quiet
        )

    def content_page(self, page: Page, number: int, total: int, footer: str) -> None:
        s = self.sheet
        title = _ellipsis(_split(page.title, assets.FONT_BOLD, s.title, s.inner_w), 2)
        self._lines(title, assets.FONT_BOLD, s.title, s.left, s.top - s.title, self.ink)
        if page.picture is not None:
            self._picture(page)
        elif page.tiles:
            self._shapes(grid.lay_tiles(page.tiles, s.area, s.body, _measure))
        elif page.cards:
            self._shapes(grid.lay_cards(page.cards, page.paras, s.area, s.body, _measure))
        elif page.table:
            self._table(page)
        else:
            self._paras(page.paras)
        self.pdf.setFont(assets.FONT_REGULAR, s.small)
        self.pdf.setFillColorRGB(*self.quiet)
        mark = f"{number} / {total}"
        from reportlab.pdfbase.pdfmetrics import stringWidth

        room = s.inner_w - stringWidth(mark, assets.FONT_REGULAR, s.small) - s.small * 2
        shown = _ellipsis(_split(footer, assets.FONT_REGULAR, s.small, room), 1)[0]
        self.pdf.drawString(s.left, s.bottom, shown)
        self.pdf.drawRightString(s.left + s.inner_w, s.bottom, mark)

    def _shapes(self, drawn: Sequence[grid.Block | grid.Text]) -> None:
        """Tiles or cards, as :mod:`.layout` placed them (its ``y`` runs down the page)."""
        for item in drawn:
            if isinstance(item, grid.Block):
                self._block(item)
            else:
                self._words(item)

    def _block(self, block: grid.Block) -> None:
        pdf = self.pdf
        x, y = block.x, self.sheet.height - block.y - block.h  # the bottom left corner
        pdf.saveState()
        if block.kind == "surface":
            fill, edge, _badge = _SURFACE_ALPHA[self.sheet.tone]
            pdf.setFillColorRGB(*self.ink)
            pdf.setStrokeColorRGB(*self.ink)
            pdf.setFillAlpha(fill)
            pdf.setStrokeAlpha(edge)
            pdf.setLineWidth(0.6)
            pdf.roundRect(x, y, block.w, block.h, block.radius, stroke=1, fill=1)
        elif block.kind in ("badge", "pass"):
            pdf.setFillColorRGB(*(self.ink if block.kind == "badge" else _SIGNAL_RGB["pass"]))
            if block.kind == "badge":
                pdf.setFillAlpha(_SURFACE_ALPHA[self.sheet.tone][2])
            pdf.circle(x + block.w / 2, y + block.h / 2, min(block.w, block.h) / 2,
                       stroke=0, fill=1)  # fmt: skip
        else:
            pdf.setFillColorRGB(*_SIGNAL_RGB[block.kind])
            path = pdf.beginPath()
            if block.kind == "warn":  # a triangle on its base
                corners = [(x, y), (x + block.w, y), (x + block.w / 2, y + block.h)]
            else:  # a diamond
                corners = [(x + block.w / 2, y), (x + block.w, y + block.h / 2),
                           (x + block.w / 2, y + block.h), (x, y + block.h / 2)]  # fmt: skip
            path.moveTo(*corners[0])
            for corner in corners[1:]:
                path.lineTo(*corner)
            path.close()
            pdf.drawPath(path, stroke=0, fill=1)
        pdf.restoreState()
        if block.text:
            pdf.setFont(assets.FONT_BOLD, block.size)
            pdf.setFillColorRGB(*self.ink)
            pdf.drawCentredString(
                x + block.w / 2, y + block.h / 2 - block.size * _CAP_MIDDLE, block.text
            )

    def _words(self, text: grid.Text) -> None:
        """The lines of ``text`` in its box: each line in the middle of its own height."""
        top = self.sheet.height - text.y
        spare = text.h - len(text.lines) * text.leading
        if text.anchor == "bottom":
            top -= spare
        elif text.anchor == "middle":
            top -= spare / 2
        colour = self.quiet if text.tone == "quiet" else self.ink
        self.pdf.setFont(assets.FONT_BOLD if text.bold else assets.FONT_REGULAR, text.size)
        self.pdf.setFillColorRGB(*colour)
        for i, line in enumerate(text.lines):
            y = top - text.leading * (i + 0.5) - text.size * _CAP_MIDDLE
            self.pdf.drawString(text.x, y, line)

    def _paras(self, paras: tuple[Para, ...]) -> None:
        s = self.sheet
        step = s.body * _LEADING
        y = s.body_top - s.body
        first = True
        for para in paras:
            if para.style == "heading" and not first:
                y -= step
            first = False
            item = para.style == "item"
            x = s.left + (s.body * _INDENT if item else 0)
            font = assets.FONT_BOLD if para.style == "heading" else assets.FONT_REGULAR
            colour = self.quiet if para.style == "muted" else self.ink
            if item:
                self._lines(["•"], assets.FONT_REGULAR, s.body, s.left, y, self.quiet)
            y = self._lines(s.wrap(para.text, para.style), font, s.body, x, y, colour)

    def _picture(self, page: Page) -> None:
        from reportlab.lib.utils import ImageReader

        s = self.sheet
        assert page.picture is not None
        caption = _ellipsis(_split(page.caption, assets.FONT_REGULAR, s.small, s.inner_w), 3)
        caption = caption if page.caption else []
        strip = len(caption) * s.small * _LEADING + (s.small if caption else 0)
        # the "so what" of the chart stands over the caption line, in the body type
        takeaway = s.takeaway_lines(page.takeaway, strip) if page.takeaway else []
        above = len(takeaway) * s.body * _LEADING + (s.body * _TAKEAWAY_PAD if takeaway else 0)
        box_h = s.body_top - s.body_bottom - strip - above
        width, height = fit_inside(page.picture.width, page.picture.height, s.inner_w, box_h)
        x = s.left + (s.inner_w - width) / 2
        y = s.body_bottom + strip + above + (box_h - height) / 2
        self.pdf.drawImage(ImageReader(io.BytesIO(page.picture.png)), x, y, width, height,
                           mask="auto")  # fmt: skip
        if takeaway:
            # a clear gap under the picture, then the first line
            top = s.body_bottom + strip + above - s.body * (_TAKEAWAY_PAD + 0.85)
            self._lines(takeaway, assets.FONT_REGULAR, s.body, s.left, top, self.ink)
        if caption:
            top = s.body_bottom + strip - s.small * 1.6
            self._lines(caption, assets.FONT_REGULAR, s.small, s.left, top, self.quiet)

    def _table(self, page: Page) -> None:
        s = self.sheet
        shares = _TABLE_SHARES[len(page.table[0])]
        y = s.body_top - s.body
        for r, row in enumerate(page.table):  # the rows of one page: paginate() cut the table
            font = assets.FONT_BOLD if r == 0 else assets.FONT_REGULAR
            cells = s.row_cells(row, header=r == 0)
            x = s.left
            for c, lines in enumerate(cells):
                self._lines(lines, font, s.body, x, y, self.quiet if r == 0 else self.ink)
                x += s.inner_w * shares[c]
            y -= s.row_height(cells)
            self.pdf.setStrokeColorRGB(*self.line)
            self.pdf.setLineWidth(0.5)
            self.pdf.line(s.left, y + s.body, s.left + s.inner_w, y + s.body)


def _background_index(role: str, pages: int) -> int:
    if pages == 1 or role == "cover":
        return 0
    return 2 if role == "closing" and pages >= 3 else 1


def render_pdf(template: bytes, plan: ReportPlan, options: PdfOptions) -> tuple[bytes, int]:
    """``plan`` as a PDF file over the background pages of ``template`` (the bytes of a
    checked PDF template). Returns the file and its number of pages."""
    from pypdf import PdfReader, PdfWriter
    from reportlab import rl_config
    from reportlab.pdfgen import canvas

    _fonts()
    rl_config.useA85 = 0
    backgrounds = PdfReader(io.BytesIO(template))
    first = backgrounds.pages[0]
    width, height = float(first.mediabox.width), float(first.mediabox.height)
    sheet = _Sheet.of(width, height, options)
    budget = sheet.budget()
    pages = [page for logical in plan.pages for page in paginate(logical, budget)]

    buf = io.BytesIO()
    pdf = canvas.Canvas(
        buf,
        pagesize=(width, height),
        invariant=1,
        pageCompression=1,
        initialFontName=assets.FONT_REGULAR,  # no built-in (Western European only) font
    )
    drawer = _Drawer(pdf, sheet)
    for number, page in enumerate(pages, start=1):
        if page.role == "content":
            drawer.content_page(page, number, len(pages), plan.title)
        else:
            drawer.title_page(page)
        pdf.showPage()
    pdf.save()

    drawn = PdfReader(io.BytesIO(buf.getvalue()))
    writer = PdfWriter()
    count = len(backgrounds.pages)
    for i, page in enumerate(pages):
        sheet_page = writer.add_blank_page(width, height)
        sheet_page.merge_page(backgrounds.pages[_background_index(page.role, count)])
        sheet_page.merge_page(drawn.pages[i])
    writer.add_metadata(
        {
            "/Title": plan.title,
            "/Subject": "Model report",
            "/Producer": "modeling-api",
            "/CreationDate": f"D:{plan.date.replace('-', '')}000000Z",
        }
    )
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), len(pages)
