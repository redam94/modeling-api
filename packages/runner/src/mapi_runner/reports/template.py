"""Stage 2 of the report template check: the document libraries read the file.

Only :mod:`mapi_runner.reports.check` calls this module, and only after stage 1
(:mod:`mapi_runner.template_inspect`) found no problem. What it does:

* PowerPoint: Pillow reads the header of every picture (never its pixels) and refuses one
  over the pixel limit, before python-pptx opens the file; python-pptx then reads the slide
  size and the layouts, and :func:`resolve_layouts` picks the layout of each role of a
  report. The checked copy has no slides, no comment authors, no thumbnail and no author
  details; its layouts, masters, themes and pictures are the file's own.
* PDF: pypdf counts the pages and compares their sizes, repeats the search for scripts,
  actions, attachments and forms on the objects it reads, and the checked copy is written
  from the page drawings alone (no annotations, no form, no catalog entries, no metadata),
  each page moved to the origin with its rotation applied.

A missing layout or placeholder is never a problem: it is a warning, and the report puts
that text at a standard position (:mod:`mapi_runner.reports.geometry`).
"""

from __future__ import annotations

import io
import warnings
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal

from mapi_spec.reports import (
    LAYOUT_NAMES,
    ReportLayoutRole,
    TemplateCheck,
    TemplateLayout,
    TemplateLimits,
    TemplateProblem,
    TemplateWarning,
    TemplateWarningCode,
    template_refusal,
)
from mapi_spec.text_safety import normalize_untrusted_text

__all__ = [
    "FIXED_DATE",
    "ROLES",
    "ResolvedLayout",
    "Stage2",
    "drop_slides",
    "inspect_pdf",
    "inspect_pptx",
    "repack",
    "resolve_layouts",
    "save_presentation",
]

ROLES: Final[tuple[ReportLayoutRole, ...]] = ("cover", "section", "content", "closing")
FIXED_DATE: Final = datetime(2000, 1, 1)
"""The date written where a file format wants one and the job gives none (a checked copy)."""
_ZIP_DATE: Final = (1980, 1, 1, 0, 0, 0)
_EMU_PER_PT: Final = 12_700
_SLOT_ORDER: Final = (
    "title", "subtitle", "body", "picture", "table", "footer", "date", "slide_number"
)  # fmt: skip
_CONTENT_SLOTS: Final = frozenset({"title", "subtitle", "body", "picture", "table"})
_RASTER_MAGIC: Final = (
    b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"BM", b"II*\x00", b"MM\x00*"
)  # fmt: skip
_RASTER_FORMATS: Final = ("PNG", "JPEG", "GIF", "BMP", "TIFF")
_PDF_MIN_PT: Final = 72.0
_PDF_MAX_PT: Final = 14_400.0
_PDF_USED_PAGES: Final = 3
_PDF_WALK_MAX: Final = 200_000
_PDF_ACTIVE: Final = frozenset(
    {"/JavaScript", "/JS", "/OpenAction", "/AA", "/Launch", "/GoToR", "/SubmitForm"}
)
_PDF_EMBEDDED: Final = frozenset({"/EmbeddedFiles", "/RichMedia"})
_PDF_PAGE_DROP: Final = (
    "/Annots", "/AA", "/Metadata", "/PieceInfo", "/Thumb", "/B", "/StructParents", "/Tabs",
    "/CropBox", "/BleedBox", "/TrimBox", "/ArtBox", "/Group",
)  # fmt: skip
_ROLE_WORDS: Final = {
    "cover": "cover page",
    "section": "headline page",
    "content": "content pages",
    "closing": "closing page",
}


@dataclass(frozen=True, slots=True)
class ResolvedLayout:
    """The slide layout a role of the report uses, and the placeholders it fills.

    ``slots`` maps a slot (``title``, ``subtitle``, ``body``, ``picture``, ``table``,
    ``footer``, ``date``, ``slide_number``) to the ``idx`` of the layout placeholder. With
    ``found_by == "fallback"`` no content slot is used: the text goes at standard positions.
    """

    role: ReportLayoutRole
    layout: Any
    found_by: Literal["name", "placeholders", "fallback"]
    slots: dict[str, int]

    def describe(self) -> TemplateLayout:
        name = getattr(self.layout, "name", None)
        return TemplateLayout(
            role=self.role,
            layout=name if isinstance(name, str) else None,
            found_by=self.found_by,
            placeholders=[s for s in _SLOT_ORDER if s in self.slots],
        )


@dataclass(slots=True)
class Stage2:
    """What stage 2 found. ``normalized`` is the checked copy (``None`` with problems)."""

    pages: int = 0
    width_pt: float | None = None
    height_pt: float | None = None
    layouts: list[TemplateLayout] = field(default_factory=list)
    warnings: list[TemplateWarning] = field(default_factory=list)
    problems: list[TemplateProblem] = field(default_factory=list)
    normalized: bytes | None = None

    def warn(self, code: TemplateWarningCode, message: str) -> None:
        if len(self.warnings) < 100:
            self.warnings.append(TemplateWarning(code=code, message=message))

    def refuse(
        self,
        code: TemplateCheck,
        limits: TemplateLimits,
        path: str | None = None,
        detail: str | None = None,
    ) -> None:
        if len(self.problems) < 200:
            self.problems.append(
                TemplateProblem(
                    code=code, message=template_refusal(code, limits), path=path, detail=detail
                )
            )


def _name(text: Any) -> str:
    """A name from the file, as it may be shown in a platform message."""
    return normalize_untrusted_text(str(text), max_len=80) or "(no name)"


# ============================================================================== PowerPoint


def repack(data: bytes) -> bytes:
    """The ZIP archive ``data`` with the same parts in the same order and nothing that
    changes from one run to the next: every date is 1980-01-01 and no extra field is kept.
    python-pptx stamps each part with the time of the save; a report is one file per
    request."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as dst,
    ):
        for info in src.infolist():
            fixed = zipfile.ZipInfo(info.filename, date_time=_ZIP_DATE)
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = 0o600 << 16
            dst.writestr(fixed, src.read(info))
    return out.getvalue()


def save_presentation(prs: Any) -> bytes:
    """``prs`` as the bytes of a ``.pptx`` file that are the same for the same content."""
    buf = io.BytesIO()
    prs.save(buf)
    return repack(buf.getvalue())


def drop_slides(prs: Any) -> int:
    """Remove every slide of ``prs`` and what points at slides (sections, custom shows).
    Returns how many slides there were."""
    from pptx.oxml.ns import qn

    presentation = prs.part._element
    id_list = presentation.find(qn("p:sldIdLst"))
    count = 0
    if id_list is not None:
        for slide_id in list(id_list):
            prs.part.drop_rel(slide_id.get(qn("r:id")))
            id_list.remove(slide_id)
            count += 1
    for shows in presentation.findall(qn("p:custShowLst")):
        presentation.remove(shows)
    ext_list = presentation.find(qn("p:extLst"))
    if ext_list is not None:
        for ext in list(ext_list):
            if any(str(child.tag).endswith("}sectionLst") for child in ext):
                ext_list.remove(ext)
        if len(ext_list) == 0:
            presentation.remove(ext_list)
    return count


def _strip_details(prs: Any) -> None:
    """Remove what says who made the file: the thumbnail, the application properties, the
    custom properties, the comment authors; and blank the core properties."""
    package = prs.part.package
    for rels in (package._rels, prs.part.rels):
        for r_id, rel in list(rels.items()):
            kind = str(rel.reltype).rsplit("/", 1)[-1]
            if kind in ("thumbnail", "extended-properties", "custom-properties", "commentAuthors"):
                rels.pop(r_id)
    core = prs.core_properties
    for attr in ("author", "category", "comments", "content_status", "identifier", "keywords",
                 "language", "last_modified_by", "subject", "title", "version"):  # fmt: skip
        setattr(core, attr, "")
    core.revision = 1
    core.created = core.modified = FIXED_DATE
    core.last_printed = FIXED_DATE


def _slot_of(placeholder: Any) -> str | None:
    from pptx.enum.shapes import PP_PLACEHOLDER as P

    kinds = {
        P.TITLE: "title", P.CENTER_TITLE: "title", P.VERTICAL_TITLE: "title",
        P.SUBTITLE: "subtitle",
        P.BODY: "body", P.OBJECT: "body", P.VERTICAL_BODY: "body", P.VERTICAL_OBJECT: "body",
        P.PICTURE: "picture", P.BITMAP: "picture",
        P.TABLE: "table",
        P.FOOTER: "footer", P.DATE: "date", P.SLIDE_NUMBER: "slide_number",
    }  # fmt: skip
    try:
        return kinds.get(placeholder.placeholder_format.type)
    except (ValueError, KeyError, AttributeError):  # a placeholder type python-pptx does not know
        return None


def _layout_slots(layout: Any) -> dict[str, int]:
    """Slot to placeholder ``idx`` for one layout: the first placeholder of each kind, and
    for the body the largest one."""
    slots: dict[str, int] = {}
    body_area = -1
    for ph in layout.placeholders:
        slot = _slot_of(ph)
        if slot is None:
            continue
        idx = int(ph.placeholder_format.idx)
        if slot == "body":
            area = int(ph.width or 0) * int(ph.height or 0)
            if area > body_area:
                body_area, slots["body"] = area, idx
        else:
            slots.setdefault(slot, idx)
    return slots


def resolve_layouts(prs: Any) -> dict[ReportLayoutRole, ResolvedLayout]:
    """The layout of each role, looked up in this order: the layout named
    :data:`~mapi_spec.reports.LAYOUT_NAMES`; else a layout with the placeholders the role
    needs (a title and a subtitle for the cover; a title and a body or a picture for the
    content; a title alone, else the cover's layout, for the headline and closing pages);
    else the emptiest layout, with every text at its standard position."""
    layouts = list(prs.slide_layouts)
    slots = [_layout_slots(layout) for layout in layouts]
    content_of = [frozenset(s) & _CONTENT_SLOTS for s in slots]
    by_name: dict[str, int] = {}
    for i, layout in enumerate(layouts):
        by_name.setdefault(str(layout.name).strip().casefold(), i)

    def first(test: Any) -> int | None:
        return next((i for i, c in enumerate(content_of) if test(c)), None)

    blank = min(range(len(layouts)), key=lambda i: (len(content_of[i]), len(slots[i]), i))
    by_kind: dict[ReportLayoutRole, int | None] = {
        "cover": first(lambda c: {"title", "subtitle"} <= c),
        "content": first(lambda c: {"title", "body"} <= c and "subtitle" not in c),
        "section": first(lambda c: c == {"title"}),
    }
    if by_kind["content"] is None:
        by_kind["content"] = first(lambda c: "title" in c and c & {"body", "picture"})
    if by_kind["section"] is None:
        by_kind["section"] = by_kind["cover"]
    by_kind["closing"] = by_kind["section"]

    resolved: dict[ReportLayoutRole, ResolvedLayout] = {}
    for role in ROLES:
        named = by_name.get(LAYOUT_NAMES[role].casefold())
        if named is not None:
            resolved[role] = ResolvedLayout(role, layouts[named], "name", slots[named])
        elif (kind := by_kind[role]) is not None:
            resolved[role] = ResolvedLayout(role, layouts[kind], "placeholders", slots[kind])
        else:
            footers = {k: v for k, v in slots[blank].items() if k not in _CONTENT_SLOTS}
            resolved[role] = ResolvedLayout(role, layouts[blank], "fallback", footers)
    return resolved


_NEEDED: Final[dict[ReportLayoutRole, tuple[tuple[str, ...], ...]]] = {
    "cover": (("title",), ("subtitle", "body")),
    "section": (("title",),),
    "content": (("title",), ("body", "picture")),
    "closing": (("title",),),
}
_SLOT_WORDS: Final = {"title": "title", "subtitle": "subtitle", "body": "text"}


def _layout_warnings(found: Stage2, resolved: dict[ReportLayoutRole, ResolvedLayout]) -> None:
    for role in ROLES:
        got = resolved[role]
        wanted = LAYOUT_NAMES[role]
        used = _name(got.layout.name)
        words = _ROLE_WORDS[role]
        if got.found_by == "placeholders":
            found.warn(
                "layout_by_placeholders",
                f"No layout has the name '{wanted}'. The {words} will use the layout "
                f"'{used}', because it has the necessary placeholders.",
            )
        elif got.found_by == "fallback":
            found.warn(
                "layout_fallback",
                f"No layout has the name '{wanted}', and no other layout is applicable. The "
                f"report will put the text of the {words} at standard positions on the "
                f"layout '{used}'.",
            )
            continue
        for options in _NEEDED[role]:
            if not any(o in got.slots for o in options):
                found.warn(
                    "placeholder_missing",
                    f"The layout '{used}' has no {_SLOT_WORDS[options[0]]} placeholder. The "
                    f"report will put the {_SLOT_WORDS[options[0]]} of the {words} at a "
                    "standard position.",
                )


def _check_pictures(data: bytes, limits: TemplateLimits, found: Stage2) -> None:
    """The pixel count of every picture, from its header (Pillow never decodes it here)."""
    from PIL import Image

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            with zf.open(info) as f:
                head = f.read(16)
            if not head.startswith(_RASTER_MAGIC):
                continue
            raw = zf.read(info)
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", Image.DecompressionBombWarning)
                    with Image.open(io.BytesIO(raw), formats=_RASTER_FORMATS) as image:
                        width, height = image.size
            except Image.DecompressionBombError:
                found.refuse("image_too_large", limits, info.filename)
                continue
            except Exception:  # a picture Pillow cannot identify stays as it is
                found.warn(
                    "picture_not_checked",
                    f"The platform could not read the picture '{_name(info.filename)}'. The "
                    "picture stays in the template without changes.",
                )
                continue
            if width * height > limits.max_image_pixels:
                found.refuse(
                    "image_too_large", limits, info.filename, f"{width:,} x {height:,} pixels"
                )


def inspect_pptx(data: bytes, limits: TemplateLimits) -> Stage2:
    """Stage 2 for a PowerPoint file that passed stage 1."""
    found = Stage2()
    try:
        _check_pictures(data, limits, found)
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        found.refuse("template_unreadable", limits, detail=type(exc).__name__)
    if found.problems:
        return found
    try:
        from pptx import Presentation

        prs = Presentation(io.BytesIO(data))
        width, height = prs.slide_width, prs.slide_height
        layouts = list(prs.slide_layouts)
        if not width or not height or not layouts:
            raise ValueError("the presentation has no slide size or no layout")
        resolved = resolve_layouts(prs)
        slides = drop_slides(prs)
        _strip_details(prs)
        normalized = save_presentation(prs)
    except Exception as exc:  # whatever python-pptx or lxml raise on a file they cannot read
        found.refuse("template_unreadable", limits, detail=type(exc).__name__)
        return found
    found.pages = slides
    found.width_pt = int(width) / _EMU_PER_PT
    found.height_pt = int(height) / _EMU_PER_PT
    found.layouts = [resolved[role].describe() for role in ROLES]
    _layout_warnings(found, resolved)
    if slides:
        found.warn(
            "slides_removed",
            f"The file has {slides:,} slide(s). A template uses only the layouts. The copy "
            "that the platform keeps has no slides.",
        )
    found.normalized = normalized
    return found


# ===================================================================================== PDF


def _walk_pdf(root: Any) -> Iterator[tuple[str, Any]]:
    """Every ``(key, value)`` of every dictionary reachable from ``root`` (each object once,
    stream data never decoded)."""
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

    seen: set[tuple[int, int]] = set()
    stack: list[Any] = [root]
    visited = 0
    while stack:
        node = stack.pop()
        if isinstance(node, IndirectObject):
            key = (node.idnum, node.generation)
            if key in seen:
                continue
            seen.add(key)
            node = node.get_object()
        visited += 1
        if visited > _PDF_WALK_MAX:
            raise ValueError("the PDF file has too many objects")
        if isinstance(node, DictionaryObject):
            for k, v in node.items():
                yield str(k), v
                stack.append(v)
        elif isinstance(node, ArrayObject):
            stack.extend(node)


def _page_size(page: Any) -> tuple[float, float]:
    box = page.cropbox
    width, height = abs(float(box.width)), abs(float(box.height))
    return (height, width) if int(page.rotation or 0) % 180 else (width, height)


def _normalized_pdf(reader: Any, pages: int) -> bytes:
    from pypdf import PdfWriter, Transformation
    from pypdf.generic import NameObject, NumberObject, RectangleObject

    writer = PdfWriter()
    for source in list(reader.pages)[:pages]:
        page = writer.add_page(source)
        # the page a reader shows is the crop box: make it the only box
        box = page.cropbox
        visible = (float(box.left), float(box.bottom), float(box.right), float(box.top))
        for key in _PDF_PAGE_DROP:
            if key in page:
                del page[key]
        page[NameObject("/MediaBox")] = RectangleObject(visible)
        if int(page.rotation or 0) % 360:
            page.transfer_rotation_to_content()
        box = page.mediabox
        x0, y0 = float(box.left), float(box.bottom)
        width, height = abs(float(box.width)), abs(float(box.height))
        if abs(x0) > 0.01 or abs(y0) > 0.01:
            page.add_transformation(Transformation().translate(-x0, -y0))
        page[NameObject("/MediaBox")] = RectangleObject((0, 0, width, height))
        page[NameObject("/Rotate")] = NumberObject(0)
    writer.add_metadata({"/Producer": "modeling-api report template"})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def inspect_pdf(data: bytes, limits: TemplateLimits) -> Stage2:
    """Stage 2 for a PDF file that passed stage 1."""
    found = Stage2()
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            found.refuse("pdf_encrypted", limits)
            return found
        for key, value in _walk_pdf(reader.trailer):
            name = str(value) if key in ("/S", "/Subtype") else ""
            if key in _PDF_ACTIVE or name in _PDF_ACTIVE:
                found.refuse("pdf_active_content", limits, detail=name or key)
            elif key in _PDF_EMBEDDED or name in _PDF_EMBEDDED:
                found.refuse("pdf_embedded_file", limits, detail=name or key)
            elif key == "/XFA":
                found.refuse("pdf_form", limits)
            if found.problems:
                return found
        count = len(reader.pages)
        if not 1 <= count <= limits.max_pdf_pages:
            found.refuse("pdf_page_count", limits, detail=f"{count:,} pages")
            return found
        sizes = [_page_size(page) for page in reader.pages]
        width, height = sizes[0]
        if any(
            abs(w - width) > 1 or abs(h - height) > 1 or not _PDF_MIN_PT <= w <= _PDF_MAX_PT
            or not _PDF_MIN_PT <= h <= _PDF_MAX_PT
            for w, h in sizes
        ):  # fmt: skip
            found.refuse("pdf_page_size", limits)
            return found
        normalized = _normalized_pdf(reader, min(count, _PDF_USED_PAGES))
    except Exception as exc:  # whatever pypdf raises on a file it cannot read
        found.refuse("template_unreadable", limits, detail=type(exc).__name__)
        return found
    found.pages = count
    found.width_pt, found.height_pt = width, height
    if count > _PDF_USED_PAGES:
        found.warn(
            "extra_pages",
            f"The file has {count:,} pages. A report uses only the first three pages: the "
            "cover, the content page and the closing page.",
        )
    found.normalized = normalized
    return found
