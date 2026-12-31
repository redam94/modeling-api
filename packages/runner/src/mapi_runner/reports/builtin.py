"""The built-in report templates and the sample files of the template guide, made by code.

A built-in template is not a special case of the exporter: it is a real ``.pptx`` file with
the four named layouts, and a real PDF file with three background pages, built here from
the pictures in ``mapi_runner/report_templates/<name>/``. An export reads it back as it
reads the checked copy of an upload: through stage 1 of the template check, then with the
document libraries. A test runs the whole upload check (both stages and the sample report)
on every built-in file. The files are built when they are first needed (about 30 ms) and
kept for the life of the worker; the bytes are the same every time.

The sample files (``docs/assets/report-templates/``) are the same kind of file with flat
colours in place of the pictures. ``python -m mapi_runner.reports.builtin <folder>`` writes
them again.
"""

from __future__ import annotations

import io
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from mapi_spec.reports import LAYOUT_NAMES, ReportLayoutRole, builtin_template

from mapi_runner.reports import assets
from mapi_runner.reports.geometry import DEFAULT_BOXES, FOOTER_BOXES, Box
from mapi_runner.reports.template import FIXED_DATE, save_presentation

__all__ = [
    "SAMPLE_FILES",
    "TemplateStyle",
    "build_pdf_backgrounds",
    "build_pptx_template",
    "builtin_pdf",
    "builtin_pptx",
    "sample_backgrounds_pdf",
    "sample_pptx",
    "write_samples",
]

WIDE: Final = (12_192_000, 6_858_000)
"""16:9 in EMU (13.333 x 7.5 inches)."""
STANDARD: Final = (9_144_000, 6_858_000)
"""4:3 in EMU (10 x 7.5 inches)."""
PDF_WIDE: Final = (960.0, 540.0)
"""16:9 in points."""

# the layout of python-pptx's default file each role starts from, and the placeholder
# (by idx) removed from it
_SOURCE: Final[Mapping[ReportLayoutRole, tuple[str, int | None]]] = {
    "cover": ("Title Slide", None),
    "section": ("Section Header", None),
    "content": ("Title and Content", None),
    "closing": ("Content with Caption", 1),
}
_BACKGROUND_OF: Final[Mapping[ReportLayoutRole, assets.BackgroundImage]] = {
    "cover": "cover",
    "section": "section",
    "content": "content",
    "closing": "section",
}
_A: Final = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS: Final = (
    f'xmlns:a="{_A}" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)


@dataclass(frozen=True, slots=True)
class TemplateStyle:
    """How a template made by code looks. ``backgrounds``: role to a picture file or to a
    six-digit colour; ``dark``: light text on a dark ground."""

    title: str
    size: tuple[int, int]
    backgrounds: Mapping[ReportLayoutRole, Path | str]
    dark: bool
    ink: str
    paper: str
    accent1: str
    accent2: str
    font: str = "Inter"


def _background_xml(fill: str) -> str:
    return f"<p:bg {_NS}><p:bgPr>{fill}<a:effectLst/></p:bgPr></p:bg>"


def _set_background(layout: Any, source: Path | str) -> None:
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import qn

    if isinstance(source, Path):
        with source.open("rb") as f:
            _part, r_id = layout.part.get_or_add_image_part(f)
        fill = (
            f'<a:blipFill dpi="0" rotWithShape="1"><a:blip r:embed="{r_id}"/><a:srcRect/>'
            "<a:stretch><a:fillRect/></a:stretch></a:blipFill>"
        )
    else:
        fill = f'<a:solidFill><a:srgbClr val="{source}"/></a:solidFill>'
    c_sld = layout._element.cSld
    for old in c_sld.findall(qn("p:bg")):
        c_sld.remove(old)
    c_sld.insert(0, parse_xml(_background_xml(fill)))


def _text_style(kind: str) -> tuple[str, str]:
    """``(bodyPr, lstStyle)`` XML of a placeholder of ``kind``."""
    anchor = {"title": "b", "cover_title": "b", "second": "t", "body": "t"}.get(kind, "ctr")
    body_pr = (
        f'<a:bodyPr xmlns:a="{_A}" wrap="square" anchor="{anchor}"><a:normAutofit/></a:bodyPr>'
    )
    if kind in ("title", "cover_title"):
        size = 4000 if kind == "cover_title" else 2800
        levels = f'<a:lvl1pPr algn="l"><a:defRPr sz="{size}" b="1"/></a:lvl1pPr>'
    elif kind in ("second", "body"):
        size = 1800 if kind == "second" else 1600
        levels = (
            '<a:lvl1pPr marL="0" indent="0" algn="l"><a:spcBef><a:spcPts val="600"/></a:spcBef>'
            f'<a:buNone/><a:defRPr sz="{size}"/></a:lvl1pPr>'
            '<a:lvl2pPr marL="285750" indent="-228600" algn="l"><a:spcBef><a:spcPts val="300"/>'
            '</a:spcBef><a:buFont typeface="Arial"/><a:buChar char="&#8226;"/>'
            f'<a:defRPr sz="{size - 200}"/></a:lvl2pPr>'
        )
    else:
        align = {"date": "l", "footer": "ctr", "slide_number": "r"}[kind]
        levels = f'<a:lvl1pPr algn="{align}"><a:defRPr sz="1000"/></a:lvl1pPr>'
    return body_pr, f'<a:lstStyle xmlns:a="{_A}">{levels}</a:lstStyle>'


def _place(placeholder: Any, box: Box, size: tuple[int, int], kind: str) -> None:
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import qn
    from pptx.util import Emu

    width, height = size
    placeholder.left, placeholder.top = Emu(round(box[0] * width)), Emu(round(box[1] * height))
    placeholder.width, placeholder.height = Emu(round(box[2] * width)), Emu(round(box[3] * height))
    tx_body = placeholder._element.find(qn("p:txBody"))
    if tx_body is None:
        return
    for tag in ("a:bodyPr", "a:lstStyle"):
        for old in tx_body.findall(qn(tag)):
            tx_body.remove(old)
    body_pr, lst_style = _text_style(kind)
    tx_body.insert(0, parse_xml(body_pr))
    tx_body.insert(1, parse_xml(lst_style))


def _edit_theme(prs: Any, style: TemplateStyle) -> None:
    from lxml import etree
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.oxml.ns import qn

    master = prs.slide_master
    theme = master.part.part_related_by(RT.THEME)
    root = etree.fromstring(theme.blob)
    scheme = root.find(f".//{{{_A}}}clrScheme")
    dark, light = (style.ink, style.paper)
    colours = {"dk1": dark, "lt1": light, "accent1": style.accent1, "accent2": style.accent2}
    for tag, value in colours.items():
        el = scheme.find(f"{{{_A}}}{tag}")
        for child in list(el):
            el.remove(child)
        etree.SubElement(el, f"{{{_A}}}srgbClr").set("val", value)
    for tag in ("majorFont", "minorFont"):
        latin = root.find(f".//{{{_A}}}{tag}/{{{_A}}}latin")
        latin.set("typeface", style.font)
        # a sans-serif family: a computer without this font picks another sans-serif one
        latin.set("panose", "020B0604020202020204")
        latin.set("pitchFamily", "34")
        latin.set("charset", "0")
    theme._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    if style.dark:
        # text takes the light colour of the theme and the ground the dark one
        clr_map = master._element.find(qn("p:clrMap"))
        for key, value in (("bg1", "dk1"), ("tx1", "lt1"), ("bg2", "dk2"), ("tx2", "lt2")):
            clr_map.set(key, value)


def build_pptx_template(style: TemplateStyle) -> bytes:
    """A ``.pptx`` template with the four named layouts, each with its background and its
    placeholders at the standard positions (:data:`~.geometry.DEFAULT_BOXES`)."""
    from pptx import Presentation
    from pptx.util import Emu

    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(style.size[0]), Emu(style.size[1])
    by_source = {source: role for role, (source, _drop) in _SOURCE.items()}
    for layout in list(prs.slide_layouts):
        if layout.name not in by_source:
            prs.slide_layouts.remove(layout)
    for layout in prs.slide_layouts:
        role = by_source[layout.name]
        layout.name = LAYOUT_NAMES[role]
        drop = _SOURCE[role][1]
        boxes = DEFAULT_BOXES[role]
        for ph in list(layout.placeholders):
            idx = int(ph.placeholder_format.idx)
            if idx == drop:
                ph._element.getparent().remove(ph._element)
            elif idx == 0:
                _place(
                    ph, boxes["title"], style.size, "cover_title" if role == "cover" else "title"
                )
            elif idx in (10, 11, 12):
                kind = {10: "date", 11: "footer", 12: "slide_number"}[idx]
                _place(ph, FOOTER_BOXES[kind], style.size, kind)
            elif role == "content":
                _place(ph, boxes["body"], style.size, "body")
            else:
                _place(ph, boxes["second"], style.size, "second")
        _set_background(layout, style.backgrounds[role])
    _edit_theme(prs, style)
    for r_id, rel in list(prs.part.package._rels.items()):
        if str(rel.reltype).rsplit("/", 1)[-1] in ("thumbnail", "extended-properties"):
            prs.part.package._rels.pop(r_id)
    core = prs.core_properties
    core.title, core.author, core.last_modified_by = style.title, "", ""
    core.revision = 1
    core.created = core.modified = core.last_printed = FIXED_DATE
    return save_presentation(prs)


def build_pdf_backgrounds(
    pages: list[Any], size: tuple[float, float] = PDF_WIDE, title: str = ""
) -> bytes:
    """A PDF file of background pages. Each item of ``pages`` is a picture file (drawn over
    the whole page) or a function that draws on the canvas."""
    from reportlab import rl_config
    from reportlab.pdfgen import canvas

    rl_config.useA85 = 0  # pictures are stored as they are, not as text
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=size, invariant=1, pageCompression=1)
    pdf.setTitle(title)
    for page in pages:
        if isinstance(page, Path):
            pdf.drawImage(str(page), 0, 0, size[0], size[1])
        else:
            page(pdf, size[0], size[1])
        pdf.showPage()
    pdf.save()
    return buf.getvalue()


_PALETTES: Final[Mapping[str, tuple[str, str, str, str]]] = {
    # ink, paper, accent 1, accent 2 (report_templates/PROVENANCE.md)
    "light": ("1D1D1F", "F5F5F7", "0072B2", "D55E00"),
    "midnight": ("000000", "F5F5F7", "FF9A52", "56B4E9"),
}


@lru_cache(maxsize=4)
def builtin_pptx(name: str) -> bytes:
    """The ``.pptx`` file of the built-in template ``name`` (16:9)."""
    info = builtin_template(name)
    ink, paper, accent1, accent2 = _PALETTES[info.name]
    style = TemplateStyle(
        title=f"{info.title} report template",
        size=WIDE,
        backgrounds={
            role: assets.background(info.name, image) for role, image in _BACKGROUND_OF.items()
        },
        dark=info.text_tone == "light",
        ink=ink,
        paper=paper,
        accent1=accent1,
        accent2=accent2,
    )
    return build_pptx_template(style)


@lru_cache(maxsize=4)
def builtin_pdf(name: str) -> bytes:
    """The background pages of the built-in template ``name``: cover, content, closing."""
    info = builtin_template(name)
    pages = [assets.background(info.name, image) for image in ("cover", "content", "section")]
    return build_pdf_backgrounds(list(pages), title=f"{info.title} report template")


# ---------------------------------------------------------------------------------- samples

_SAMPLE_INK: Final = "1F2933"
_SAMPLE_PAPER: Final = "FFFFFF"
_SAMPLE_ACCENT: Final = "0072B2"
_SAMPLE_ACCENT2: Final = "D55E00"
_SAMPLE_TINT: Final = "EAF2F8"


def sample_pptx(*, wide: bool = True) -> bytes:
    """The sample template of the guide: the four named layouts on flat colours."""
    style = TemplateStyle(
        title="Sample report template" + ("" if wide else " (4:3)"),
        size=WIDE if wide else STANDARD,
        backgrounds={
            "cover": _SAMPLE_TINT,
            "section": _SAMPLE_TINT,
            "content": _SAMPLE_PAPER,
            "closing": _SAMPLE_TINT,
        },
        dark=False,
        ink=_SAMPLE_INK,
        paper=_SAMPLE_PAPER,
        accent1=_SAMPLE_ACCENT,
        accent2=_SAMPLE_ACCENT2,
        font="Arial",
    )
    return build_pptx_template(style)


def _rgb(colour: str) -> tuple[float, float, float]:
    return tuple(int(colour[i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _sample_page(kind: str) -> Any:
    def draw(pdf: Any, width: float, height: float) -> None:
        pdf.setFillColorRGB(*_rgb(_SAMPLE_PAPER if kind == "content" else _SAMPLE_TINT))
        pdf.rect(0, 0, width, height, stroke=0, fill=1)
        pdf.setFillColorRGB(*_rgb(_SAMPLE_ACCENT))
        if kind == "cover":
            pdf.rect(width * 0.70, 0, width * 0.30, height, stroke=0, fill=1)
            pdf.setFillColorRGB(*_rgb(_SAMPLE_ACCENT2))
            pdf.rect(width * 0.70, 0, width * 0.012, height, stroke=0, fill=1)
        elif kind == "content":
            pdf.rect(0, height * 0.975, width, height * 0.025, stroke=0, fill=1)
        else:
            pdf.rect(0, 0, width, height * 0.22, stroke=0, fill=1)
            pdf.setFillColorRGB(*_rgb(_SAMPLE_ACCENT2))
            pdf.rect(0, height * 0.22, width, height * 0.012, stroke=0, fill=1)

    return draw


def sample_backgrounds_pdf() -> bytes:
    """The sample PDF template of the guide: a cover, a content and a closing background."""
    pages = [_sample_page(kind) for kind in ("cover", "content", "closing")]
    return build_pdf_backgrounds(pages, title="Sample report backgrounds")


SAMPLE_FILES: Final[Mapping[str, Any]] = {
    "sample.pptx": lambda: sample_pptx(wide=True),
    "sample-4x3.pptx": lambda: sample_pptx(wide=False),
    "sample-backgrounds.pdf": sample_backgrounds_pdf,
}


def write_samples(folder: Path) -> list[Path]:
    """Write the sample files of the guide into ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, make in SAMPLE_FILES.items():
        path = folder / name
        path.write_bytes(make())
        written.append(path)
    return written


if __name__ == "__main__":  # pragma: no cover - a maintenance command
    for made in write_samples(Path(sys.argv[1])):
        print(made)
