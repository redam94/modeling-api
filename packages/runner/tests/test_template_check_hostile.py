"""Hostile report templates that a first version of the check let through (found by an
independent verifier): a PDF that carries a file or outside content into every report, a
small PowerPoint file that makes the check run for minutes, a linked picture behind an
allowed hyperlink, a relationship to a part that is not in the file, an SVG picture with a
script, and three ways to hide a part from the first stage. Every file is built here.

For each accepted PDF the test reads every object of the checked copy and of a rendered
report (reachable or not) and searches the bytes: nothing that the template added besides
its page drawings is in either file.
"""

from __future__ import annotations

import base64
import io
import re
import time
import zipfile
import zlib
from functools import cache
from typing import Any

import pytest
from mapi_runner.reports import template as template_mod
from mapi_runner.reports.builtin import sample_pptx
from mapi_runner.reports.check import check_template
from mapi_runner.reports.template import inspect_pdf
from mapi_runner.template_inspect import inspect_template_bytes
from mapi_spec.reports import TemplateLimits, template_refusal
from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, StreamObject
from test_report_corpus import (
    PDF_DRAWING,
    flate_of_zeros,
    make_zip,
    pdf_objects,
    pdf_page,
    pdf_stream,
    pdf_two_pages,
    png_header,
)

pytestmark = pytest.mark.unit

MIB = 1024 * 1024
LIMITS = TemplateLimits()


def _never(*_a: Any, **_k: Any) -> Any:
    raise AssertionError("a document library opened a file that stage 1 refuses")


def _no_library(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(template_mod, "inspect_pptx", _never)
    monkeypatch.setattr(template_mod, "inspect_pdf", _never)
    monkeypatch.setattr("pptx.Presentation", _never)
    monkeypatch.setattr("pypdf.PdfReader", _never)
    monkeypatch.setattr("PIL.Image.open", _never)


def _stage1(data: bytes, fmt: str = "pptx", **limits: int) -> set[str]:
    lim = TemplateLimits(**limits)
    found = inspect_template_bytes(data, fmt=fmt, limits=lim)  # type: ignore[arg-type]
    for problem in found.problems:
        assert problem.message == template_refusal(problem.code, lim)
    return {p.code for p in found.problems}


def _stage2_pdf(data: bytes, **limits: int) -> set[str]:
    lim = TemplateLimits(**limits)
    found = inspect_pdf(data, lim)
    for problem in found.problems:
        assert problem.message == template_refusal(problem.code, lim)
    assert (found.normalized is None) == bool(found.problems)
    return {p.code for p in found.problems}


def _whole(data: bytes, fmt: str, **limits: int) -> set[str]:
    lim = TemplateLimits(**limits)
    checked = check_template(data, fmt=fmt, limits=lim)  # type: ignore[arg-type]
    doc = checked.inspection
    assert doc.ok == (not doc.problems)
    if not doc.ok:
        assert checked.normalized is None and checked.sample is None
    for problem in doc.problems:
        assert problem.message == template_refusal(problem.code, lim)
    return {p.code for p in doc.problems}


# ======================================================================================
# B1: a PDF template must not carry a file or outside content into a report
# ======================================================================================

FILESPEC = b"<< /Type /Filespec /F (payload.exe) /EF << /F 7 0 R >> >>"
PAYLOAD = pdf_stream(b"/Type /EmbeddedFile", b"MZ-CANARY-PAYLOAD-1234567890")
FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 10 10] /Resources << >>"


def _note(action: bytes, subtype: bytes = b"/Link", extra: bytes = b"") -> dict[int, bytes]:
    """The two pages with one annotation on the first page."""
    objects = pdf_two_pages()
    objects[3] = pdf_page(extra=b"/Annots [6 0 R]")
    objects[6] = (
        b"<< /Type /Annot /Subtype " + subtype + b" /Rect [0 0 960 540] /A " + action + extra
        + b" >>"
    )  # fmt: skip
    return objects


def _with_xobject(body: bytes, name: bytes = b"Fm0") -> dict[int, bytes]:
    """The two pages, both drawing the XObject ``body`` (object 8)."""
    objects = pdf_two_pages()
    objects[3] = objects[5] = pdf_page(resources=b"/XObject << /" + name + b" 8 0 R >>")
    objects[4] = pdf_stream(b"", PDF_DRAWING + b" /" + name + b" Do")
    objects[8] = body
    return objects


def _pdf_refused() -> list[tuple[str, bytes, str]]:
    cases: list[tuple[str, dict[int, bytes], str]] = []

    # a file that hangs off a page (no /EmbeddedFiles name tree anywhere)
    objects = pdf_two_pages()
    objects[3] = pdf_page(extra=b"/AF [6 0 R]")
    objects[6], objects[7] = FILESPEC, PAYLOAD
    cases.append(("a file associated with a page", objects, "pdf_embedded_file"))

    # the same file behind the resources of the page: a property list and a form XObject
    objects = _with_xobject(pdf_stream(FORM + b" /AF [6 0 R]", b"0 0 1 1 re f"))
    objects[3] = objects[5] = pdf_page(
        resources=b"/Properties << /MC0 6 0 R >> /XObject << /Fm0 8 0 R >>"
    )
    objects[6], objects[7] = FILESPEC, PAYLOAD
    cases.append(("a file in the resources of a page", objects, "pdf_embedded_file"))

    # no /Type on the file specification or on its stream: only the keys tell
    objects = _with_xobject(pdf_stream(FORM + b" /AF [6 0 R]", b"0 0 1 1 re f"))
    objects[6] = b"<< /F (payload.exe) /EF << /F 7 0 R >> >>"
    objects[7] = pdf_stream(b"", b"MZ-CANARY-PAYLOAD-1234567890")
    cases.append(("a file without type names", objects, "pdf_embedded_file"))

    objects = pdf_two_pages()
    objects[3] = pdf_page(extra=b"/Annots [6 0 R]")
    objects[6] = (
        b"<< /Type /Annot /Subtype /FileAttachment /Rect [0 0 20 20] /FS " + FILESPEC + b" >>"
    )
    objects[7] = PAYLOAD
    cases.append(("a file attachment note", objects, "pdf_embedded_file"))

    # the file specification put where the names of the fonts or the property lists go
    for label, resources in (
        ("a file in the place of the fonts", b"/Font 6 0 R"),
        ("a file in the place of a property list", b"/Properties << /EF << /F 7 0 R >> >>"),
    ):
        objects = pdf_two_pages()
        objects[3] = objects[5] = pdf_page(resources=resources)
        objects[6] = b"<< /F (payload.exe) /EF << /F 7 0 R >> >>"
        objects[7] = pdf_stream(b"", b"MZ-CANARY-PAYLOAD-1234567890")
        cases.append((label, objects, "pdf_embedded_file"))

    # a font, a picture or a property list with the name of a file key is refused too: the
    # check does not guess which dictionaries hold names
    objects = pdf_two_pages()
    objects[3] = objects[5] = pdf_page(resources=b"/Font << /FS 6 0 R >>")
    objects[6] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    cases.append(("a font with the name of a file key", objects, "pdf_embedded_file"))

    ref = b" /Ref << /F (http://evil.example/ref.pdf) /Page 0 >>"
    objects = _with_xobject(pdf_stream(FORM + ref, b"0 0 1 1 re f"))
    cases.append(("a reference XObject", objects, "pdf_external_content"))

    image = b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray"
    image += b" /BitsPerComponent 8"
    objects = _with_xobject(pdf_stream(image + b" /F (http://evil.example/img.raw)", b""), b"Im0")
    cases.append(("a picture read from outside the file", objects, "pdf_external_content"))

    outside = image + b" /F (img.raw) /FFilter /FlateDecode /FDecodeParms << /Columns 1 >>"
    objects = _with_xobject(pdf_stream(outside, b""), b"Im0")
    cases.append(("a stream with outside filters", objects, "pdf_external_content"))

    opi = b" /OPI << /2.0 << /Type /OPI /Version 2.0 /F (big.tif) >> >>"
    objects = _with_xobject(pdf_stream(FORM + opi, b"0 0 1 1 re f"))
    cases.append(("a stand-in for a prepress picture", objects, "pdf_external_content"))

    postscript = pdf_stream(b"/Type /XObject /Subtype /PS", b"%!PS\n(evil.example) run")
    cases.append(("a PostScript XObject", _with_xobject(postscript, b"Ps0"), "pdf_active_content"))

    cases.append((
        "an action that opens an embedded file",
        _note(b"<< /S /GoToE /F (a.pdf) /D [0 /Fit] >>"),
        "pdf_external_content",
    ))  # fmt: skip
    cases.append((
        "an action that imports data",
        _note(b"<< /S /ImportData /F (x.fdf) >>"),
        "pdf_external_content",
    ))  # fmt: skip
    cases.append((
        "a movie note",
        _note(b"<< /S /Movie /Operation /Play >>", b"/Movie",
              b" /Movie << /F (http://evil.example/m.mov) >>"),
        "pdf_external_content",
    ))  # fmt: skip
    return [(label, pdf_objects(objects), code) for label, objects, code in cases]


PDF_REFUSED = _pdf_refused()


@pytest.mark.parametrize(("label", "data", "code"), PDF_REFUSED, ids=[c[0] for c in PDF_REFUSED])
def test_a_pdf_that_reaches_a_file_or_outside_content_is_refused(
    label: str, data: bytes, code: str
) -> None:
    assert code in _whole(data, "pdf"), label
    # the object walk of stage 2 finds it without the help of the byte scan of stage 1
    assert code in _stage2_pdf(data), label


def test_the_byte_scan_refuses_the_named_ones_before_pypdf_opens_the_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_library(monkeypatch)
    by_label = {label: data for label, data, _code in PDF_REFUSED}
    assert "pdf_embedded_file" in _whole(by_label["a file associated with a page"], "pdf")
    assert "pdf_embedded_file" in _whole(by_label["a file attachment note"], "pdf")
    assert "pdf_external_content" in _whole(by_label["a stream with outside filters"], "pdf")


PAGE_KEYS = {"/Type", "/Parent", "/MediaBox", "/Resources", "/Contents", "/Rotate"}
FILE_KEYS = {"/EF", "/AF", "/RF", "/FS", "/Ref", "/OPI", "/Movie", "/Annots", "/A", "/AA", "/URI"}
STREAM_KEYS = {"/F", "/FFilter", "/FDecodeParms"}
BAD_VALUES = {"/Filespec", "/EmbeddedFile", "/Annot", "/FileAttachment", "/PS", "/Rendition"}
RAW_WORDS = (
    b"CANARY", b"evil.example", b"payload.exe", b"/URI", b"/Annot", b"/Filespec",
    b"/EmbeddedFile", b"/UserUnit", b"/Trans", b"/PresSteps", b"/FFilter", b"/FDecodeParms",
    b"/MediaClip",
)  # fmt: skip
# short names: searched outside stream data (packed bytes can spell three letters)
RAW_KEYS = (b"/EF", b"/AF", b"/RF", b"/FS", b"/Ref", b"/OPI", b"/JS", b"/AA")


def _carried(data: bytes) -> list[str]:
    """What a written PDF holds besides page drawings: read from every object of the file,
    reachable from the pages or not, and from its bytes."""
    reader = PdfReader(io.BytesIO(data))
    found: list[str] = []

    def look(node: Any, where: str) -> None:
        if isinstance(node, DictionaryObject):
            if node.get("/Type") == "/Page":
                found.extend(f"{where}: page key {k}" for k in node if k not in PAGE_KEYS)
            for key, value in node.items():
                if key in FILE_KEYS:
                    found.append(f"{where}: key {key}")
                if isinstance(node, StreamObject) and key in STREAM_KEYS:
                    found.append(f"{where}: stream key {key}")
                if str(value) in BAD_VALUES:
                    found.append(f"{where}: {key} {value}")
                if not isinstance(value, IndirectObject):
                    look(value, where)
        elif isinstance(node, ArrayObject):
            for value in node:
                if not isinstance(value, IndirectObject):
                    look(value, where)

    for number in range(1, int(reader.trailer["/Size"])):
        try:
            obj = reader.get_object(number)
        except Exception:  # a free entry
            continue
        if obj is not None:
            look(obj, f"object {number}")
    objects_only = re.sub(rb"stream\r?\n.*?endstream", b"", data, flags=re.S)
    for word in (*RAW_WORDS, *RAW_KEYS):  # a name is the whole name (/Trans, /Transparency)
        where = objects_only if word in RAW_KEYS else data
        if re.search(re.escape(word) + (rb"(?![A-Za-z0-9])" if word[:1] == b"/" else b""), where):
            found.append(f"bytes: {word.decode()}")
    return found


def _pdf_accepted() -> list[tuple[str, bytes]]:
    cases: list[tuple[str, dict[int, bytes]]] = [("the plain file", pdf_two_pages())]
    cases.append(("a link note", _note(b"<< /S /URI /URI (http://evil.example/x) >>")))
    cases.append((
        "a media note",
        _note(b"<< /S /Rendition /OP 0 /R << /Type /Rendition /S /MR /C << /Type /MediaClip "
              b"/S /MCD /D (http://evil.example/a.mp4) >> >> >>", b"/Screen"),
    ))  # fmt: skip
    cases.append(("a sound note", _note(b"<< /S /Sound /Sound 4 0 R >>")))
    cases.append(("a 3D note", _note(b"<< /S /Named /N /NextPage >>", b"/3D", b" /3DD 4 0 R")))
    objects = pdf_two_pages()
    objects[3] = pdf_page(
        extra=b"/Trans << /S /Fly >> /Dur 1 /PresSteps << >> /UserUnit 50 /Tabs /S "
        b"/PieceInfo << /App << /Private (CANARY) >> >>"
    )
    cases.append(("page keys a report does not need", objects))
    # a form XObject that names itself in its resources: the walk ends
    loop = (
        b"/Type /XObject /Subtype /Form /BBox [0 0 10 10] /Resources << /XObject << /Me 8 0 R >> >>"
    )
    cases.append(("a form that holds itself", _with_xobject(pdf_stream(loop, b"0 0 1 1 re f"))))
    return [(label, pdf_objects(objects)) for label, objects in cases]


PDF_ACCEPTED = _pdf_accepted()


@pytest.mark.parametrize(("label", "data"), PDF_ACCEPTED, ids=[c[0] for c in PDF_ACCEPTED])
def test_an_accepted_pdf_carries_only_page_drawings_into_the_copy_and_the_report(
    label: str, data: bytes
) -> None:
    checked = check_template(data, fmt="pdf")
    assert checked.inspection.ok, [p.code for p in checked.inspection.problems]
    assert checked.normalized is not None and checked.sample is not None
    assert _carried(checked.normalized) == [], label
    assert _carried(checked.sample) == [], label  # a report made by the real renderer
    # the same bytes every time
    again = check_template(data, fmt="pdf")
    assert again.normalized == checked.normalized and again.sample == checked.sample


def test_the_copy_keeps_what_a_page_inherits_and_leaves_private_data_behind() -> None:
    """The size, the rotation and the resources of the page tree are the page's own in the
    copy. The document details and the private data of a drawing are not copied; what the
    drawing needs to look the same (its transparency group) is."""
    objects = pdf_two_pages()
    objects[2] = (
        b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 /MediaBox [10 20 970 560] /Rotate 90 "
        b"/Resources << /XObject << /Fm0 8 0 R >> >> >>"
    )
    objects[3] = objects[5] = b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>"
    objects[4] = pdf_stream(b"", PDF_DRAWING + b" /Fm0 Do")
    objects[8] = pdf_stream(
        FORM + b" /Group << /S /Transparency /I true >> /Metadata 9 0 R /LastModified (D:2020)"
        b" /PieceInfo << /App << /Private (CANARY) >> >>",
        b"0 0 1 1 re f",
    )
    objects[9] = pdf_stream(b"/Type /Metadata /Subtype /XML", b"<x>CANARY</x>")
    checked = check_template(pdf_objects(objects), fmt="pdf")
    doc = checked.inspection
    assert doc.ok and (doc.width_pt, doc.height_pt) == (540.0, 960.0)  # turned by 90 degrees
    assert checked.normalized is not None and checked.sample is not None
    page = PdfReader(io.BytesIO(checked.normalized)).pages[0]
    assert set(page.keys()) == PAGE_KEYS
    form = page["/Resources"]["/XObject"]["/Fm0"]
    assert set(form.keys()) == {"/Type", "/Subtype", "/BBox", "/Resources", "/Group"}
    assert _carried(checked.normalized) == [] and _carried(checked.sample) == []


def test_the_scanner_of_this_file_sees_what_the_refused_files_hold() -> None:
    """The proof above is worth something only if the scanner finds the bad content."""
    for label, data, _code in PDF_REFUSED:
        assert _carried(data), label


def test_the_checked_pdf_is_checked_again_object_by_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the copy step ever kept something (a library change), the file is refused."""
    by_label = {label: data for label, data, _code in PDF_REFUSED}
    data = by_label["a file without type names"]
    monkeypatch.setattr(template_mod, "_pdf_source_problems", lambda *_a, **_k: [])
    found = inspect_pdf(data, LIMITS)
    assert found.normalized is None
    assert "pdf_embedded_file" in {p.code for p in found.problems}


def test_a_pdf_with_too_many_objects_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(template_mod, "_PDF_WALK_MAX", 3)
    assert _stage2_pdf(pdf_objects(pdf_two_pages())) == {"template_unreadable"}


# ----------------------------------------------------------------- the size of the streams

IMAGE = (
    b"/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray "
    b"/BitsPerComponent 8 /Filter /FlateDecode"
)


def _image(width: int, height: int, body: bytes, entries: bytes = IMAGE) -> bytes:
    objects = _with_xobject(pdf_stream(entries % (width, height), body), b"Im0")
    return pdf_objects(objects)


def test_a_picture_with_a_false_size_is_refused() -> None:
    # 60,000 by 60,000 pixels in the dictionary
    data = _image(60_000, 60_000, zlib.compress(b"\x00" * 4096))
    assert _whole(data, "pdf") == {"image_too_large"}


def test_a_small_picture_with_a_huge_body_is_refused() -> None:
    # the dictionary says 1 pixel: the stream unpacks to 100 MiB (the limit is 64 MiB)
    data = _image(1, 1, flate_of_zeros(100 * MIB))
    assert len(data) < MIB
    start = time.perf_counter()
    assert _whole(data, "pdf") == {"pdf_part_too_large"}
    assert time.perf_counter() - start < 10


def test_a_stream_packed_twice_is_measured_to_its_end() -> None:
    twice = zlib.compress(flate_of_zeros(8 * MIB))
    entries = IMAGE.replace(b"/Filter /FlateDecode", b"/Filter [/FlateDecode /FlateDecode]")
    data = _image(1, 1, twice, entries)
    assert _stage2_pdf(data, max_pdf_stream=4 * MIB) == {"pdf_part_too_large"}
    assert _stage2_pdf(data, max_pdf_stream=16 * MIB) == set()


def test_the_streams_of_a_pdf_are_limited_together() -> None:
    objects = pdf_two_pages()
    objects[3] = objects[5] = pdf_page(
        resources=b"/XObject << /Im0 8 0 R /Im1 9 0 R /Im2 10 0 R >>"
    )
    for number in (8, 9, 10):  # 3 MiB each, under the limit for one stream
        objects[number] = pdf_stream(IMAGE % (1024, 1024), flate_of_zeros(3 * MIB))
    data = pdf_objects(objects)
    assert _stage2_pdf(data, max_pdf_stream=4 * MIB, max_pdf_unpacked=8 * MIB) == {
        "pdf_part_too_large"
    }
    assert _stage2_pdf(data, max_pdf_stream=4 * MIB, max_pdf_unpacked=16 * MIB) == set()


@pytest.mark.parametrize(
    "filters",
    [b"/Filter /Crypt", b"/Filter /NoSuchDecode", b"/Filter /JBIG2Decode",
     b"/Filter [/DCTDecode /FlateDecode]"],
)  # fmt: skip
def test_a_stream_the_check_cannot_measure_is_refused(filters: bytes) -> None:
    # a drawing (not a picture) with a filter that has no size the check can know
    objects = _with_xobject(pdf_stream(FORM + b" " + filters, b"0 0 1 1 re f"))
    assert _stage2_pdf(pdf_objects(objects)) == {"pdf_part_too_large"}


def test_a_packed_picture_inside_the_limits_passes_and_stays_in_the_report() -> None:
    pixels = zlib.compress(b"\x7f" * (64 * 64))
    data = _image(64, 64, pixels)
    checked = check_template(data, fmt="pdf")
    assert checked.inspection.ok, [p.code for p in checked.inspection.problems]
    assert checked.sample is not None and pixels in checked.sample
    assert _carried(checked.sample) == []


# ---------------------------------------------------------- hiding from the first stage


def _hidden_action() -> bytes:
    """An action that opens with the file, between two comments that look like the start
    and the end of a stream (the byte scan of stage 1 does not read stream data)."""
    objects = pdf_two_pages()
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R /OpenAction 6 0 R >>"
    objects[6] = b"<< /S /JavaScript /JS (app.alert(1)) >>"
    return pdf_objects(
        objects, order=[2, 3, 4, 5, 1, 6], before={1: b"% >> stream\n"},
        after={6: b"% endstream\n"},
    )  # fmt: skip


def test_objects_inside_a_false_stream_are_read_by_stage_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_library(monkeypatch)
    assert "pdf_active_content" in _whole(_hidden_action(), "pdf")


def test_stage_2_refuses_the_hidden_action_by_itself() -> None:
    assert "pdf_active_content" in _stage2_pdf(_hidden_action())


# ======================================================================================
# B2: a small PowerPoint file must not make the check run for minutes
# ======================================================================================

L2 = "ppt/slideLayouts/slideLayout2.xml"
L2_RELS = "ppt/slideLayouts/_rels/slideLayout2.xml.rels"
MASTER = "ppt/slideMasters/slideMaster1.xml"
MASTER_RELS = "ppt/slideMasters/_rels/slideMaster1.xml.rels"
TYPES = "[Content_Types].xml"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
IMAGE_REL = OFFICE + "/image"
LINK_REL = OFFICE + "/hyperlink"
PLACEHOLDER = (
    '<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="B{i}"/><p:cNvSpPr><a:spLocks noGrp="1"/>'
    '</p:cNvSpPr><p:nvPr><p:ph type="body" idx="{i}"/></p:nvPr></p:nvSpPr><p:spPr/>'
    "<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp>"
)
BOX = (
    '<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="D{i}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
    "<p:spPr/></p:sp>"
)
PICTURE = (
    '<p:pic><p:nvPicPr><p:cNvPr id="90" name="P"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
    "<p:blipFill><a:blip {attr}/><a:stretch><a:fillRect/></a:stretch></p:blipFill><p:spPr>"
    '<a:xfrm><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></a:xfrm>'
    '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
)


@cache
def _sample_parts() -> tuple[tuple[str, bytes], ...]:
    with zipfile.ZipFile(io.BytesIO(sample_pptx())) as zf:
        return tuple((info.filename, zf.read(info)) for info in zf.infolist())


def _deck() -> dict[str, bytes]:
    """The parts of the sample presentation (a test changes one thing)."""
    return dict(_sample_parts())


def _shape(parts: dict[str, bytes], shape: str, part: str = L2) -> None:
    assert b"</p:spTree>" in parts[part]
    parts[part] = parts[part].replace(b"</p:spTree>", shape.encode() + b"</p:spTree>", 1)


def _rel(parts: dict[str, bytes], rel: str, part: str = L2_RELS) -> None:
    parts[part] = parts[part].replace(b"</Relationships>", rel.encode() + b"</Relationships>")


def _type(parts: dict[str, bytes], entry: str) -> None:
    parts[TYPES] = parts[TYPES].replace(b"</Types>", entry.encode() + b"</Types>")


def _many_placeholders(count: int) -> bytes:
    parts = _deck()
    _shape(parts, "".join(PLACEHOLDER.format(i=100 + i) for i in range(count)))
    return make_zip(parts)


@pytest.mark.parametrize("count", [3000, 20_000])
def test_a_layout_with_thousands_of_placeholders_is_refused_at_once(
    count: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3,000 placeholders took 40 seconds and 20,000 more than 5 minutes: python-pptx copies
    the placeholders of the layout to each new slide, and reads the whole slide again for
    each one."""
    data = _many_placeholders(count)
    assert len(data) < MIB  # a small upload
    _no_library(monkeypatch)
    start = time.perf_counter()
    checked = check_template(data, fmt="pptx")
    elapsed = time.perf_counter() - start
    problems = {p.code: p for p in checked.inspection.problems}
    # a placeholder is a shape: this layout is over both limits
    assert set(problems) == {"too_many_placeholders", "too_many_shapes"}
    assert problems["too_many_placeholders"].path == L2
    assert problems["too_many_placeholders"].message == template_refusal("too_many_placeholders")
    assert f"{count + 5:,} placeholders" == problems["too_many_placeholders"].detail
    assert checked.normalized is None and checked.sample is None
    assert elapsed < 1.0, f"{elapsed:.2f} s"


def _second_master() -> bytes:
    parts = _deck()
    parts["ppt/slideMasters/slideMaster2.xml"] = parts[MASTER]
    return make_zip(parts)


def _boxes(count: int, part: str = L2) -> bytes:
    parts = _deck()
    _shape(parts, "".join(BOX.format(i=500 + i) for i in range(count)), part)
    return make_zip(parts)


@pytest.mark.parametrize(
    ("label", "data", "limit", "code"),
    [
        ("layouts", make_zip(_deck()), {"max_slide_layouts": 3}, "too_many_layouts"),
        ("masters", _second_master(), {"max_slide_masters": 1}, "too_many_masters"),
        ("placeholders of a layout", _many_placeholders(4),
         {"max_layout_placeholders": 6}, "too_many_placeholders"),
        ("placeholders of a master", make_zip(_deck()),
         {"max_layout_placeholders": 4}, "too_many_placeholders"),
        ("shapes of a layout", _boxes(8), {"max_layout_shapes": 10}, "too_many_shapes"),
        ("shapes of a master", _boxes(8, MASTER), {"max_layout_shapes": 10}, "too_many_shapes"),
        ("elements", make_zip(_deck()), {"max_xml_elements": 500}, "too_many_elements"),
    ],
    ids=lambda v: v if isinstance(v, str) else None,
)  # fmt: skip
def test_the_layout_limits_are_counted_in_stage_1(
    label: str, data: bytes, limit: dict[str, int], code: str
) -> None:
    assert _stage1(data) == set(), label  # inside the default limits
    assert _stage1(data, **limit) == {code}, label


def test_the_counts_do_not_depend_on_the_names_or_the_types_of_the_parts() -> None:
    """A layout is a part whose root element is a slide layout: its name, its content type
    and the prefix of its elements are the author's."""
    parts = _deck()
    body = parts.pop(L2).replace(b"<p:", b"<q:").replace(b"</p:", b"</q:")
    body = body.replace(b"xmlns:p=", b"xmlns:q=")
    filler = "".join(PLACEHOLDER.format(i=100 + i) for i in range(200)).replace("p:", "q:")
    body = body.replace(b"</q:spTree>", filler.encode() + b"</q:spTree>", 1)
    parts["ppt/slideLayouts/other.bin"] = body
    parts[MASTER_RELS] = parts[MASTER_RELS].replace(b"slideLayout2.xml", b"other.bin")
    parts[TYPES] = parts[TYPES].replace(
        b"/ppt/slideLayouts/slideLayout2.xml", b"/ppt/slideLayouts/other.bin"
    )
    parts[L2_RELS.replace("slideLayout2.xml", "other.bin")] = parts.pop(L2_RELS)
    assert _stage1(make_zip(parts)) == {"too_many_placeholders"}


def _full_deck() -> dict[str, bytes]:
    """The worst file the limits accept: the most layouts, and each layout and the master
    with the most placeholders (none states a size, so each takes the master's) and the
    most shapes."""
    parts = _deck()
    kind = "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
    ids = ""
    for i in range(LIMITS.max_slide_layouts - 4):
        name = f"ppt/slideLayouts/slideLayoutX{i}.xml"
        parts[name] = parts[L2].replace(b"MAPI Content", b"Other %d" % i)
        parts[f"ppt/slideLayouts/_rels/slideLayoutX{i}.xml.rels"] = parts[L2_RELS]
        _type(parts, f'<Override PartName="/{name}" ContentType="{kind}"/>')
        _rel(
            parts,
            f'<Relationship Id="rIdX{i}" Type="{OFFICE}/slideLayout" '
            f'Target="../slideLayouts/slideLayoutX{i}.xml"/>',
            MASTER_RELS,
        )
        ids += f'<p:sldLayoutId id="{2147484000 + i}" r:id="rIdX{i}"/>'
    parts[MASTER] = parts[MASTER].replace(
        b"</p:sldLayoutIdLst>", ids.encode() + b"</p:sldLayoutIdLst>"
    )
    for name in [n for n in parts if n.startswith(("ppt/slideLayouts/s", "ppt/slideMasters/s"))]:
        have = len(re.findall(rb"<p:ph[ />]", parts[name]))
        more = LIMITS.max_layout_placeholders - have
        boxes = LIMITS.max_layout_shapes - LIMITS.max_layout_placeholders
        _shape(
            parts,
            "".join(PLACEHOLDER.format(i=100 + i) for i in range(more))
            + "".join(BOX.format(i=5000 + i) for i in range(boxes)),
            name,
        )
    return parts


def test_the_worst_file_inside_the_limits_is_accepted_in_good_time() -> None:
    """200 layouts, each with 100 placeholders and 500 shapes, and a master with as many:
    about 3 seconds on a laptop, most of it the reading of 1.2 million elements three times
    (the upload, the checked copy, and the copy again when the sample report is made)."""
    parts = _full_deck()
    data = make_zip(parts)
    start = time.perf_counter()
    checked = check_template(data, fmt="pptx", limits=TemplateLimits(max_ratio=100_000))
    elapsed = time.perf_counter() - start
    assert checked.inspection.ok, [(p.code, p.detail) for p in checked.inspection.problems]
    assert checked.sample is not None
    assert elapsed < 30.0, f"{elapsed:.2f} s"
    # one more placeholder, one more shape or one more layout is over a limit
    more = dict(parts)
    _shape(more, PLACEHOLDER.format(i=9000))
    assert _stage1(make_zip(more), max_ratio=100_000) == {
        "too_many_placeholders", "too_many_shapes"
    }  # fmt: skip
    more = dict(parts)
    more["ppt/slideLayouts/slideLayoutY.xml"] = parts[L2]
    assert _stage1(make_zip(more), max_ratio=100_000) == {"too_many_layouts"}


def test_a_report_layout_at_the_placeholder_limit_is_accepted_in_good_time() -> None:
    """python-pptx copies the placeholders of a layout to each slide, and the cost grows
    with the square of their number: at the limit of 100 it is some milliseconds a slide."""
    parts = _deck()
    for name in [n for n in parts if n.startswith("ppt/slideLayouts/slideLayout")]:
        have = len(re.findall(rb"<p:ph[ />]", parts[name]))
        room = LIMITS.max_layout_placeholders - have
        _shape(parts, "".join(PLACEHOLDER.format(i=100 + i) for i in range(room)), name)
    start = time.perf_counter()
    checked = check_template(make_zip(parts), fmt="pptx")
    elapsed = time.perf_counter() - start
    assert checked.inspection.ok, [(p.code, p.detail) for p in checked.inspection.problems]
    assert checked.sample is not None
    assert elapsed < 20.0, f"{elapsed:.2f} s"  # about 0.4 s on a laptop


def test_dense_xml_inside_the_size_limits_is_refused_in_good_time() -> None:
    """The first stage reads every element: parts of very small elements must not make it
    slow (three parts of 7 MiB hold 3.6 million elements)."""
    parts = _deck()
    dense = b"<a:x/>" * (7 * MIB // 6)
    for name in [n for n in parts if n.startswith("ppt/slideLayouts/slideLayout")][:3]:
        parts[name] = parts[name].replace(
            b"</p:cSld>", b"<p:extLst>" + dense + b"</p:extLst></p:cSld>", 1
        )
    data = make_zip(parts)
    start = time.perf_counter()
    codes = _stage1(data, max_ratio=100_000)
    assert time.perf_counter() - start < 5.0
    assert codes == {"too_many_elements"}


# ======================================================================================
# Links, missing parts, SVG pictures and parts hidden from the first stage
# ======================================================================================

SVG_HEAD = (
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'width="10" height="10">'
)


def _link(address: str) -> str:
    """A hyperlink relationship (id ``rId9``) to an address outside the file."""
    return f'<Relationship Id="rId9" Type="{LINK_REL}" Target="{address}" TargetMode="External"/>'


def _with_svg(body: str, *, stored: bool = False) -> bytes:
    parts = _deck()
    parts["ppt/media/image1.svg"] = (SVG_HEAD + body + "</svg>").encode()
    _type(parts, '<Default Extension="svg" ContentType="image/svg+xml"/>')
    _rel(parts, f'<Relationship Id="rId9" Type="{IMAGE_REL}" Target="../media/image1.svg"/>')
    _shape(parts, PICTURE.format(attr='r:embed="rId9"'))
    return make_zip(parts, stored=frozenset({"ppt/media/image1.svg"} if stored else ()))


def _layout_with(prefix: bytes, declaration: bytes | None = None) -> dict[str, bytes]:
    """The sample with ``prefix`` between the XML declaration and the root of a layout."""
    parts = _deck()
    end = parts[L2].index(b"?>") + 2
    parts[L2] = (declaration or parts[L2][:end]) + prefix + parts[L2][end:]
    return parts


def _stage1_refused() -> list[tuple[str, bytes, str]]:
    cases: list[tuple[str, bytes, str]] = []

    # an http hyperlink is allowed; a picture that is loaded through it is not
    link = _link("http://evil.example/track.png")
    for attr in ("r:link", "r:embed"):
        parts = _deck()
        _rel(parts, link)
        _shape(parts, PICTURE.format(attr=f'{attr}="rId9"'))
        cases.append((f"a hyperlink used as a picture ({attr})", make_zip(parts), "external_link"))
    parts = _deck()
    _rel(parts, link)
    _shape(parts, PICTURE.format(attr='r:link="rId&#57;"'))  # "rId9", written as a reference
    cases.append(("a hyperlink used as a picture (escaped id)", make_zip(parts), "external_link"))

    for label, target in (
        ("a part that is not in the file", "../media/nothere.png"),
        ("a host written as a path", "//evil.example/share/a.png"),
        ("an address behind a space", " http://evil.example/a.png"),
    ):
        parts = _deck()
        _rel(parts, f'<Relationship Id="rId9" Type="{IMAGE_REL}" Target="{target}"/>')
        _shape(parts, PICTURE.format(attr='r:embed="rId9"'))
        cases.append((f"a relationship to {label}", make_zip(parts), "missing_part"))
    parts = _deck()
    _shape(parts, PICTURE.format(attr='r:embed="rId77"'))
    cases.append(("a picture that names no relationship", make_zip(parts), "missing_part"))

    for label, body in (
        ("a script", "<script>alert(1)</script>"),
        ("an event attribute", '<rect width="1" height="1" onload="alert(1)"/>'),
        ("an outside picture", '<image xlink:href="http://evil.example/t.png" width="1"/>'),
        ("an outside element", '<use href="http://evil.example/a.svg#a"/>'),
        ("a script address", '<a xlink:href="javascript:alert(1)"><rect width="1"/></a>'),
        ("an outside style", '<rect width="1" height="1" style="fill:url(http://evil.example/p.svg#p)"/>'),
        ("an imported style sheet", "<style>@import url(http://evil.example/a.css);</style>"),
        ("a foreign object", "<foreignObject><p xmlns='http://www.w3.org/1999/xhtml'>x</p></foreignObject>"),
    ):  # fmt: skip
        cases.append((f"an SVG picture with {label}", _with_svg(body), "svg_active_content"))

    parts = _deck()
    _rel(
        parts,
        _link("http://evil.example/x"),
    )
    _shape(
        parts,
        '<p:sp><p:nvSpPr><p:cNvPr id="91" name="A"><a:hlinkClick r:id="rId9" '
        'action="ppaction://program"/></p:cNvPr><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/></p:sp>',
    )
    cases.append(("a shape that starts a program", make_zip(parts), "program_action"))

    sheet = b'<?xml-stylesheet type="text/xsl" href="http://evil.example/x.xsl"?>'
    cases.append(("a style sheet instruction", make_zip(_layout_with(sheet)), "external_link"))

    # --- parts hidden from the first stage
    doctype = b'<!DOCTYPE p:sldLayout [<!ENTITY xxe SYSTEM "file:///etc/hostname">]>\n'
    # no XML declaration, and the part does not start with "<?xml"
    parts = _deck()
    parts["ppt/slideLayouts/slideLayout2.bin"] = doctype + parts.pop(L2).split(b"?>", 1)[1].lstrip()
    parts["ppt/slideLayouts/_rels/slideLayout2.bin.rels"] = parts.pop(L2_RELS)
    parts[MASTER_RELS] = parts[MASTER_RELS].replace(b"slideLayout2.xml", b"slideLayout2.bin")
    parts[TYPES] = parts[TYPES].replace(
        b"/ppt/slideLayouts/slideLayout2.xml", b"/ppt/slideLayouts/slideLayout2.bin"
    )
    _type(
        parts,
        '<x:Override xmlns:x="urn:other" PartName="/ppt/slideLayouts/slideLayout2.bin" '
        'ContentType="image/png"/>',
    )
    cases.append(
        ("a layout typed as a picture in another namespace", make_zip(parts), "xml_doctype")
    )

    long_declaration = b"<?xml version='1.0'" + b" " * 600 + b"encoding='UTF-7'?>"
    hidden = b"+ADwAIQ-DOCTYPE p:sldLayout +AFs-+ADwAIQ-ENTITY xxe SYSTEM +ACI-file:///etc/hostname+ACIAPgBd-+AD4-"
    cases.append((
        "an encoding named after 600 spaces",
        make_zip(_layout_with(hidden, long_declaration)),
        "xml_encoding",
    ))  # fmt: skip

    parts = _deck()
    parts[L2] = parts[L2].replace(b"Click to edit Master title style", b"T &nothere;", 1)
    assert b"&nothere;" in parts[L2]
    cases.append(("an entity that nothing declares", make_zip(parts), "xml_malformed"))
    return cases


STAGE1_REFUSED = _stage1_refused()


@pytest.mark.parametrize(
    ("label", "data", "code"), STAGE1_REFUSED, ids=[c[0] for c in STAGE1_REFUSED]
)
def test_stage_1_refuses_it_and_no_library_opens_the_file(
    label: str, data: bytes, code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_library(monkeypatch)
    assert _whole(data, "pptx") == {code}, label


def test_a_hyperlink_on_text_or_on_a_shape_is_still_allowed() -> None:
    parts = _deck()
    _rel(
        parts,
        _link("https://example.com/"),
    )
    _shape(
        parts,
        '<p:sp><p:nvSpPr><p:cNvPr id="91" name="A"><a:hlinkClick r:id="rId9"/></p:cNvPr>'
        "<p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r>"
        '<a:rPr lang="en-US"><a:hlinkClick r:id="rId9"/><a:hlinkMouseOver r:id=""/></a:rPr>'
        "<a:t>our site</a:t></a:r></a:p></p:txBody></p:sp>",
    )
    assert _whole(make_zip(parts), "pptx") == set()


def test_an_svg_style_that_is_too_long_to_read_is_refused() -> None:
    """A style is judged as a whole: an import behind 2 MiB of rules is not let through."""
    rules = ".a{fill:red}" * 180_000
    body = f"<style>{rules}@import url(http://evil.example/a.css);</style>"
    assert _stage1(_with_svg(body, stored=True)) == {"svg_active_content"}


def test_a_plain_svg_picture_is_still_accepted() -> None:
    dot = png_header(1, 1)
    body = (
        '<defs><linearGradient id="g"><stop offset="0" stop-color="#fff"/></linearGradient>'
        '<rect id="a" width="1" height="1"/></defs><style>.k{fill:url(#g)}</style>'
        '<rect width="10" height="10" fill="url(#g)" style="stroke:url(#g)"/>'
        '<use href="#a"/><use xlink:href="#a"/>'
        f'<image width="1" height="1" href="data:image/png;base64,{base64.b64encode(dot).decode()}"'
        "/>"
    )
    assert _stage1(_with_svg(body)) == set()
    assert _whole(_with_svg('<rect width="10" height="10" fill="#123456"/>'), "pptx") == set()


@pytest.mark.parametrize("part", [L2, L2_RELS, TYPES])
def test_deep_nesting_is_refused_by_a_later_stage_in_good_time(part: str) -> None:
    """Stage 1 does not count the depth of the elements (it would need a second call for
    each element): the document library refuses a part that is 300,000 elements deep. This
    test pins that, and that it is quick."""
    parts = _deck()
    end = {L2: b"</p:sldLayout>", L2_RELS: b"</Relationships>", TYPES: b"</Types>"}[part]
    deep = b"<x%d>" * 300_000 % tuple(range(300_000))
    deep += b"".join(b"</x%d>" % i for i in reversed(range(300_000)))
    parts[part] = parts[part].replace(end, deep + end)
    start = time.perf_counter()
    codes = _whole(make_zip(parts), "pptx", max_ratio=100_000)
    assert time.perf_counter() - start < 15.0
    assert codes and codes <= {"xml_malformed", "template_unreadable"}
