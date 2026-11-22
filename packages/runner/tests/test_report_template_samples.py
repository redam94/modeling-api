"""Every template file the platform ships passes the upload check: the sample files of the
template guide (``docs/assets/report-templates``) and the built-in templates. They go
through stage 1 and stage 2 exactly as an upload does, with no problem and no warning."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest
from mapi_runner.reports import assets, builtin
from mapi_runner.reports.check import check_template
from mapi_runner.template_inspect import inspect_template
from mapi_spec.reports import BUILTIN_TEMPLATE_NAMES, LAYOUT_NAMES
from pptx import Presentation
from pypdf import PdfReader

pytestmark = pytest.mark.unit

DOCS = Path(__file__).resolve().parents[3] / "docs" / "assets" / "report-templates"
SAMPLES = sorted(builtin.SAMPLE_FILES)
PX = 12_192_000 / 1920  # EMU per pixel of a 1920 x 1080 slide


def _format(name: str) -> str:
    return "pdf" if name.endswith(".pdf") else "pptx"


def test_the_guide_has_the_sample_files() -> None:
    assert SAMPLES == ["sample-4x3.pptx", "sample-backgrounds.pdf", "sample.pptx"]
    assert set(SAMPLES) <= {p.name for p in DOCS.iterdir()}


@pytest.mark.parametrize("name", SAMPLES)
def test_a_docs_sample_passes_both_stages_with_no_problem(name: str) -> None:
    path = DOCS / name
    fmt = _format(name)
    assert inspect_template(path, fmt=fmt).problems == ()  # type: ignore[arg-type]
    checked = check_template(path.read_bytes(), fmt=fmt)  # type: ignore[arg-type]
    doc = checked.inspection
    assert doc.ok and doc.problems == [] and doc.warnings == []
    assert checked.normalized is not None and checked.sample is not None
    if fmt == "pptx":
        assert [(x.layout, x.found_by) for x in doc.layouts] == [
            (LAYOUT_NAMES[role], "name") for role in ("cover", "section", "content", "closing")
        ]
        wide = name == "sample.pptx"
        assert (doc.width_pt, doc.height_pt) == ((960.0, 540.0) if wide else (720.0, 540.0))
        assert len(Presentation(io.BytesIO(checked.sample)).slides) == 11
    else:
        assert doc.pages == 3 and (doc.width_pt, doc.height_pt) == (960.0, 540.0)
        assert len(PdfReader(io.BytesIO(checked.sample)).pages) == 11


def _content(data: bytes, fmt: str) -> object:
    """What a file holds, without how it is packed (the packed bytes depend on the zlib of
    the machine)."""
    if fmt == "pptx":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return {n: zf.read(n) for n in zf.namelist()}
    pages = PdfReader(io.BytesIO(data)).pages
    return [(tuple(float(v) for v in p.mediabox), p.get_contents().get_data()) for p in pages]


@pytest.mark.parametrize("name", SAMPLES)
def test_a_docs_sample_is_what_the_code_makes(name: str) -> None:
    """The files are made by ``python -m mapi_runner.reports.builtin <folder>``."""
    fmt = _format(name)
    made = builtin.SAMPLE_FILES[name]()
    assert _content((DOCS / name).read_bytes(), fmt) == _content(made, fmt)


@pytest.mark.parametrize("name", BUILTIN_TEMPLATE_NAMES)
@pytest.mark.parametrize("fmt", ["pptx", "pdf"])
def test_a_builtin_template_passes_both_stages_with_no_problem(name: str, fmt: str) -> None:
    data = builtin.builtin_pptx(name) if fmt == "pptx" else builtin.builtin_pdf(name)
    checked = check_template(data, fmt=fmt)  # type: ignore[arg-type]
    doc = checked.inspection
    assert doc.ok and doc.problems == [] and doc.warnings == []
    assert (doc.width_pt, doc.height_pt) == (960.0, 540.0)  # 16:9
    assert checked.sample is not None
    if fmt == "pptx":
        assert [x.found_by for x in doc.layouts] == ["name"] * 4
    else:
        assert doc.pages == 3


@pytest.mark.parametrize("name", BUILTIN_TEMPLATE_NAMES)
def test_a_builtin_template_holds_its_background_pictures_unchanged(name: str) -> None:
    shipped = {
        hashlib.sha256(assets.background(name, image).read_bytes()).hexdigest()  # type: ignore[arg-type]
        for image in ("cover", "section", "content")
    }
    with zipfile.ZipFile(io.BytesIO(builtin.builtin_pptx(name))) as zf:
        media = {
            hashlib.sha256(zf.read(n)).hexdigest()
            for n in zf.namelist()
            if n.startswith("ppt/media/")
        }
    assert media == shipped
    pdf = builtin.builtin_pdf(name)
    for image in ("cover", "section", "content"):
        raw = assets.background(name, image).read_bytes()  # type: ignore[arg-type]
        assert raw in pdf  # stored as the JPEG it is, not drawn again


@pytest.mark.parametrize("name", BUILTIN_TEMPLATE_NAMES)
def test_the_text_of_a_builtin_template_stays_in_the_safe_areas(name: str) -> None:
    """``report_templates/PROVENANCE.md``: cover text at x < 1150, section text at y < 700;
    content: title band 54-190, body 96-1824 x 220-970, footer band 1000-1050."""
    prs = Presentation(io.BytesIO(builtin.builtin_pptx(name)))
    boxes = {
        layout.name: {
            int(ph.placeholder_format.idx): (
                ph.left / PX, ph.top / PX, (ph.left + ph.width) / PX, (ph.top + ph.height) / PX
            )
            for ph in layout.placeholders
        }
        for layout in prs.slide_layouts
    }  # fmt: skip
    for idx in (0, 1):
        assert boxes["MAPI Cover"][idx][2] < 1150
    for layout in ("MAPI Section", "MAPI Closing"):
        for idx, box in boxes[layout].items():
            if idx < 10:
                assert box[3] < 700, (layout, idx)
    title, body = boxes["MAPI Content"][0], boxes["MAPI Content"][1]
    assert title[1] >= 53.9 and title[3] <= 190.1
    assert body[0] >= 95.9 and body[2] <= 1824.1 and body[1] >= 219.9 and body[3] <= 970.1
    for layout_boxes in boxes.values():
        for idx in (10, 11, 12):
            assert layout_boxes[idx][1] >= 999.9 and layout_boxes[idx][3] <= 1050.1


def test_builtin_files_are_the_same_bytes_every_time(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    first = (builtin.builtin_pptx("light"), builtin.builtin_pdf("midnight"))
    builtin.builtin_pptx.cache_clear()
    builtin.builtin_pdf.cache_clear()
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 5 * 86_400)
    assert (builtin.builtin_pptx("light"), builtin.builtin_pdf("midnight")) == first


def test_the_fonts_of_the_pdf_reports_are_the_recorded_files() -> None:
    note = (assets.ROOT / "fonts" / "FONTS.md").read_text("utf-8")
    for path in [*assets.font_files().values(), assets.ROOT / "fonts" / "LICENSE.txt"]:
        assert hashlib.sha256(path.read_bytes()).hexdigest() in note, path.name
    assert "SIL Open Font License" in (assets.ROOT / "fonts" / "LICENSE.txt").read_text("utf-8")
