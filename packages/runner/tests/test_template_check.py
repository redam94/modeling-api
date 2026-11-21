"""The whole check of an uploaded report template: stage 1, then stage 2 (python-pptx, pypdf,
Pillow), then the checked copy and the sample report. A file that stage 1 refuses is never
opened by a document library; a missing layout or placeholder is a warning, not a refusal.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from typing import Any

import pytest
from mapi_runner.reports import check as check_mod
from mapi_runner.reports import template as template_mod
from mapi_runner.reports.builtin import sample_backgrounds_pdf, sample_pptx
from mapi_runner.reports.check import check_template, check_template_file
from mapi_runner.reports.template import inspect_pdf, inspect_pptx, resolve_layouts
from mapi_runner.template_inspect import inspect_template_bytes
from mapi_spec.reports import (
    LAYOUT_NAMES,
    TemplateInspection,
    TemplateLimits,
    template_refusal,
)
from pptx import Presentation
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, RectangleObject
from test_report_corpus import add_parts, pdf, png_header, stage1_corpus

pytestmark = pytest.mark.unit

LIMITS = TemplateLimits()
CORPUS = stage1_corpus()


def _saved(prs: Any) -> bytes:
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _default_deck(*, keep: tuple[str, ...] | None = None, slides: int = 0) -> Any:
    """python-pptx's own blank file (11 layouts with PowerPoint's default names)."""
    prs = Presentation()
    if keep is not None:
        for layout in list(prs.slide_layouts):
            if layout.name not in keep:
                prs.slide_layouts.remove(layout)
    for i in range(slides):
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        if slide.shapes.title is not None:
            slide.shapes.title.text = f"Private slide {i}"
    return prs


# ----------------------------------------------------------------------------- stage order


@pytest.mark.parametrize(("label", "fmt", "data", "code"), CORPUS, ids=[c[0] for c in CORPUS])
def test_the_corpus_is_refused_by_stage_1_and_no_library_opens_the_file(
    label: str, fmt: str, data: bytes, code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError(f"stage 2 opened a file that stage 1 refuses: {label}")

    monkeypatch.setattr(template_mod, "inspect_pptx", never)
    monkeypatch.setattr(template_mod, "inspect_pdf", never)
    monkeypatch.setattr("pptx.Presentation", never)
    monkeypatch.setattr("pypdf.PdfReader", never)
    monkeypatch.setattr("PIL.Image.open", never)
    checked = check_template(data, fmt=fmt)  # type: ignore[arg-type]
    doc = checked.inspection
    assert not doc.ok and checked.normalized is None and checked.sample is None
    assert doc.normalized is None and doc.sample is None
    assert code in {p.code for p in doc.problems}
    for problem in doc.problems:
        assert problem.message == template_refusal(problem.code)
    assert TemplateInspection.model_validate_json(doc.model_dump_json()) == doc


def test_a_100_megapixel_picture_is_refused_before_the_presentation_is_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    huge = add_parts(sample_pptx(), {"ppt/media/huge.png": png_header(10_000, 10_000)})
    assert inspect_template_bytes(huge, fmt="pptx").ok  # the archive itself is fine

    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("python-pptx opened a file with a picture over the limit")

    monkeypatch.setattr("pptx.Presentation", never)
    doc = check_template(huge, fmt="pptx").inspection
    assert [p.code for p in doc.problems] == ["image_too_large"]
    assert doc.problems[0].path == "ppt/media/huge.png"
    assert doc.problems[0].detail == "10,000 x 10,000 pixels"


def test_a_picture_under_the_limit_passes() -> None:
    fine = add_parts(sample_pptx(), {"ppt/media/ok.png": png_header(4000, 3000)})
    assert check_template(fine, fmt="pptx", sample=False).inspection.ok
    small = TemplateLimits(max_image_pixels=1_000_000)
    doc = check_template(fine, fmt="pptx", limits=small, sample=False).inspection
    assert [p.code for p in doc.problems] == ["image_too_large"]
    assert "1 million pixels" in doc.problems[0].message


def test_a_file_python_pptx_cannot_read_is_refused_not_crashed() -> None:
    # every part is well-formed XML, but the package is not a presentation inside
    from test_report_corpus import pptx as minimal

    doc = check_template(minimal(), fmt="pptx").inspection
    assert [p.code for p in doc.problems] == ["template_unreadable"]


def test_the_stored_sha256_is_compared_first() -> None:
    doc = check_template(sample_pptx(), fmt="pptx", expected_sha256="sha256:" + "0" * 64)
    assert [p.code for p in doc.inspection.problems] == ["sha_mismatch"]


def test_a_file_over_the_size_limit_is_refused_from_its_path(tmp_path: Any) -> None:
    path = tmp_path / "big.pptx"
    path.write_bytes(sample_pptx())
    doc = check_template_file(path, fmt="pptx", limits=TemplateLimits(max_bytes=1000)).inspection
    assert [p.code for p in doc.problems] == ["file_too_large"]
    assert check_template_file(path, fmt="pptx", sample=False).inspection.ok


def test_a_template_the_exporter_cannot_use_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_a: Any, **_k: Any) -> bytes:
        raise RuntimeError("no")

    monkeypatch.setattr(check_mod, "_sample", broken)
    checked = check_template(sample_pptx(), fmt="pptx")
    assert [p.code for p in checked.inspection.problems] == ["template_unusable"]
    assert checked.normalized is None


# ------------------------------------------------------------------------ layout resolution


def test_layouts_are_found_by_name_first() -> None:
    checked = check_template(sample_pptx(), fmt="pptx", sample=False)
    doc = checked.inspection
    assert doc.ok and doc.warnings == [] and doc.problems == []
    assert [(x.role, x.layout, x.found_by) for x in doc.layouts] == [
        ("cover", "MAPI Cover", "name"),
        ("section", "MAPI Section", "name"),
        ("content", "MAPI Content", "name"),
        ("closing", "MAPI Closing", "name"),
    ]
    assert doc.layouts[0].placeholders == ["title", "subtitle", "footer", "date", "slide_number"]
    assert doc.layouts[2].placeholders == ["title", "body", "footer", "date", "slide_number"]
    assert (doc.width_pt, doc.height_pt) == (960.0, 540.0)
    assert doc.normalized == "template/template.pptx" and doc.sample is None


def test_layout_names_are_matched_without_case_and_outer_spaces() -> None:
    prs = Presentation(io.BytesIO(sample_pptx()))
    for layout in prs.slide_layouts:
        layout.name = f"  {layout.name.upper()} "
    assert {r.found_by for r in resolve_layouts(prs).values()} == {"name"}


def test_layouts_are_found_by_their_placeholders_when_no_name_matches() -> None:
    doc = check_template(_saved(_default_deck()), fmt="pptx", sample=False).inspection
    assert doc.ok  # a warning, never a refusal
    found = {x.role: (x.layout, x.found_by) for x in doc.layouts}
    assert found == {
        "cover": ("Title Slide", "placeholders"),  # a title and a subtitle
        "content": ("Title and Content", "placeholders"),  # a title and a body
        "section": ("Title Only", "placeholders"),
        "closing": ("Title Only", "placeholders"),
    }
    assert [w.code for w in doc.warnings] == ["layout_by_placeholders"] * 4
    assert "No layout has the name 'MAPI Cover'" in doc.warnings[0].message
    assert "'Title Slide'" in doc.warnings[0].message
    assert (doc.width_pt, doc.height_pt) == (720.0, 540.0)  # 4:3 comes from the file


def test_a_picture_layout_serves_the_content_when_there_is_no_body_layout() -> None:
    prs = _default_deck(keep=("Title Slide", "Picture with Caption"))
    for ph in list(prs.slide_layouts[1].placeholders):
        if ph.placeholder_format.idx == 2:  # the caption body
            ph._element.getparent().remove(ph._element)
    resolved = resolve_layouts(prs)
    assert resolved["content"].layout.name == "Picture with Caption"
    assert set(resolved["content"].slots) >= {"title", "picture"}
    assert resolved["section"].layout.name == "Title Slide"  # no title-only layout: the cover's


def test_a_file_with_no_fitting_layout_falls_back_to_standard_positions() -> None:
    checked = check_template(_saved(_default_deck(keep=("Blank",))), fmt="pptx")
    doc = checked.inspection
    assert doc.ok and checked.sample is not None  # the export works all the same
    assert [(x.layout, x.found_by) for x in doc.layouts] == [("Blank", "fallback")] * 4
    assert [w.code for w in doc.warnings] == ["layout_fallback"] * 4
    assert "standard positions" in doc.warnings[0].message
    sample = Presentation(io.BytesIO(checked.sample))
    texts = [s.text_frame.text for s in sample.slides[0].shapes if s.has_text_frame]
    assert "Sample report" in texts


def test_a_named_layout_without_a_placeholder_is_a_warning() -> None:
    prs = _default_deck(keep=("Title Slide", "Title Only", "Blank"))
    prs.slide_layouts[1].name = LAYOUT_NAMES["content"]  # a title, no body
    prs.slide_layouts[2].name = LAYOUT_NAMES["closing"]  # nothing at all
    checked = check_template(_saved(prs), fmt="pptx")
    doc = checked.inspection
    assert doc.ok and checked.sample is not None
    missing = [w.message for w in doc.warnings if w.code == "placeholder_missing"]
    assert missing == [
        "The layout 'MAPI Content' has no text placeholder. The report will put the text of "
        "the content pages at a standard position.",
        "The layout 'MAPI Closing' has no title placeholder. The report will put the title "
        "of the closing page at a standard position.",
    ]


def test_names_from_the_file_are_cleaned_before_they_are_shown() -> None:
    prs = _default_deck(keep=("Title Slide", "Title and Content", "Title Only"))
    prs.slide_layouts[0].name = "Cover‮​ evil"
    doc = check_template(_saved(prs), fmt="pptx", sample=False).inspection
    assert doc.layouts[0].layout == "Cover evil"
    assert "‮" not in doc.model_dump_json()


# ----------------------------------------------------------------------- the checked copy


def test_the_checked_copy_has_no_slides_and_no_personal_details() -> None:
    prs = _default_deck(slides=2)
    prs.core_properties.author = "Private Person"
    prs.core_properties.title = "Private title"
    upload = _saved(prs)
    assert b"thumbnail" in upload
    checked = check_template(upload, fmt="pptx", sample=False)
    doc = checked.inspection
    assert doc.ok and doc.pages == 2
    assert [w.code for w in doc.warnings].count("slides_removed") == 1
    assert checked.normalized is not None
    assert doc.normalized_sha256 == "sha256:" + hashlib.sha256(checked.normalized).hexdigest()
    copy = Presentation(io.BytesIO(checked.normalized))
    assert len(copy.slides) == 0 and len(copy.slide_layouts) == 11
    assert copy.core_properties.author == "" and copy.core_properties.title == ""
    with zipfile.ZipFile(io.BytesIO(checked.normalized)) as zf:
        names = zf.namelist()
        assert {i.date_time for i in zf.infolist()} == {(1980, 1, 1, 0, 0, 0)}
        blob = b"".join(zf.read(n) for n in names)
    assert not any("thumbnail" in n or n.startswith("ppt/slides/") for n in names)
    assert "docProps/app.xml" not in names
    assert b"Private" not in blob
    # the checked copy is itself a file that both stages accept, with nothing more to remove
    again = check_template(checked.normalized, fmt="pptx", sample=False)
    assert again.inspection.ok and again.inspection.pages == 0
    assert again.normalized == checked.normalized


def test_the_checked_copy_is_the_same_bytes_every_time(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    upload = _saved(_default_deck(slides=1))
    first = check_template(upload, fmt="pptx")
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3 * 86_400)
    second = check_template(upload, fmt="pptx")
    assert first.normalized == second.normalized and first.sample == second.sample
    assert first.inspection == second.inspection


# ------------------------------------------------------------------------------------ PDF


def _real_pdf(pages: int, size: tuple[float, float] = (960, 540)) -> PdfWriter:
    writer = PdfWriter()
    source = PdfReader(io.BytesIO(sample_backgrounds_pdf()))
    for i in range(pages):
        page = writer.add_page(source.pages[i % 3])
        page.mediabox = RectangleObject((0, 0, *size))
    return writer


def _written(writer: PdfWriter) -> bytes:
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_a_pdf_template_is_measured_and_copied() -> None:
    checked = check_template(sample_backgrounds_pdf(), fmt="pdf")
    doc = checked.inspection
    assert doc.ok and doc.warnings == [] and doc.pages == 3
    assert (doc.width_pt, doc.height_pt) == (960.0, 540.0)
    assert doc.normalized == "template/template.pdf" and doc.sample == "template/sample.pdf"
    assert checked.normalized is not None and checked.sample is not None
    assert len(PdfReader(io.BytesIO(checked.normalized)).pages) == 3
    assert "Sample report" in PdfReader(io.BytesIO(checked.sample)).pages[0].extract_text()


def test_only_the_first_three_pages_of_a_pdf_are_used() -> None:
    checked = check_template(_written(_real_pdf(5)), fmt="pdf", sample=False)
    assert checked.inspection.ok and checked.inspection.pages == 5
    assert [w.code for w in checked.inspection.warnings] == ["extra_pages"]
    assert checked.normalized is not None
    assert len(PdfReader(io.BytesIO(checked.normalized)).pages) == 3


def test_the_checked_pdf_holds_the_page_drawings_only() -> None:
    writer = _real_pdf(2)
    link = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Link"),
            NameObject("/Rect"): RectangleObject((10, 10, 100, 40)),
            NameObject("/A"): DictionaryObject({NameObject("/S"): NameObject("/URI")}),
        }
    )
    writer.pages[0][NameObject("/Annots")] = ArrayObject([writer._add_object(link)])
    writer.add_metadata({"/Author": "Private Person", "/Title": "Private title"})
    upload = _written(writer)
    assert b"Private Person" in upload and b"/Annots" in upload
    checked = check_template(upload, fmt="pdf", sample=False)
    assert checked.inspection.ok and checked.normalized is not None
    assert b"Private" not in checked.normalized and b"/Annots" not in checked.normalized
    copy = PdfReader(io.BytesIO(checked.normalized))
    assert copy.metadata is not None and copy.metadata.author is None


def test_a_rotated_or_shifted_page_is_normalized() -> None:
    writer = _real_pdf(1)
    page = writer.pages[0]
    page.mediabox = RectangleObject((20, 30, 980, 570))  # 960 x 540, not at the origin
    page[NameObject("/Rotate")] = NumberObject(90)
    checked = check_template(_written(writer), fmt="pdf", sample=False)
    doc = checked.inspection
    assert doc.ok and (doc.width_pt, doc.height_pt) == (540.0, 960.0)  # as a reader shows it
    assert checked.normalized is not None
    copy = PdfReader(io.BytesIO(checked.normalized)).pages[0]
    assert [float(v) for v in copy.mediabox] == [0.0, 0.0, 540.0, 960.0]
    assert int(copy.rotation) == 0


def test_stage_2_repeats_the_pdf_checks_on_the_objects_it_reads() -> None:
    """Called directly, as if stage 1 had missed them."""
    by_label = {label: data for label, _fmt, data, _code in CORPUS}
    launch = pdf(
        page_extra="/Annots [<< /Type /Annot /Subtype /Link /Rect [0 0 9 9] "
        "/A << /S /Launch /F (calc.exe) >> >>]"
    )
    for label, data, code in (
        ("PDF with /JavaScript", None, "pdf_active_content"),
        ("PDF with /OpenAction", None, "pdf_active_content"),
        ("a /Launch action on a page", launch, "pdf_active_content"),
        ("PDF with an embedded file", None, "pdf_embedded_file"),
        ("PDF with encryption", None, "pdf_encrypted"),
    ):
        found = inspect_pdf(data if data is not None else by_label[label], LIMITS)
        assert [p.code for p in found.problems] == [code], label
        assert found.normalized is None
    # an object nothing points at is not read by pypdf, and is not in the checked copy
    orphan = inspect_pdf(by_label["PDF with /Launch"], LIMITS)
    assert orphan.problems == [] and orphan.normalized is not None
    assert b"Launch" not in orphan.normalized
    form = pdf(catalog_extra="/AcroForm << /XFA 50 0 R >>", extra_objects={50: "<< >>"})
    assert [p.code for p in inspect_pdf(form, LIMITS).problems] == ["pdf_form"]
    assert [p.code for p in inspect_pdf(pdf(11), LIMITS).problems] == ["pdf_page_count"]
    assert [p.code for p in inspect_pdf(b"%PDF-1.4\nnot a pdf", LIMITS).problems] == [
        "template_unreadable"
    ]


def test_inherited_page_sizes_are_compared_in_stage_2() -> None:
    # the page tree gives every page a letter size and one page gives itself another: no
    # page-by-page list of sizes exists for stage 1 to compare
    data = pdf(sizes=[None, None, (960, 540)], tree_extra="/MediaBox [0 0 612 792]")
    assert inspect_template_bytes(data, fmt="pdf").ok
    doc = check_template(data, fmt="pdf").inspection
    assert [p.code for p in doc.problems] == ["pdf_page_size"]


def test_stage_2_refuses_a_presentation_it_cannot_measure() -> None:
    found = inspect_pptx(b"not a zip at all", LIMITS)
    assert [p.code for p in found.problems] == ["template_unreadable"]
