"""Builders of report template files for the tests: a small valid PowerPoint package, a
small valid PDF file, and the harmful or broken variants of each (the corpus of the upload
check). Everything is made in memory with the standard library; nothing here is a fixture
file. The module holds no tests."""

from __future__ import annotations

import io
import struct
import warnings
import zipfile
import zlib
from collections.abc import Mapping

PRESENTATION = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
MACRO_PRESENTATION = "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml"
TEMPLATE_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml"
_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def content_types(main: str = PRESENTATION, extra: str = "") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        f'<Override PartName="/ppt/presentation.xml" ContentType="{main}"/>'
        f"{extra}</Types>"
    ).encode()


def rels(*items: tuple[str, str, str | None]) -> bytes:
    """A relationships part: ``(type tail, target, target mode)`` per item."""
    body = "".join(
        f'<Relationship Id="rId{i + 1}" Type="{_OFFICE}/{kind}" Target="{target}"'
        + (f' TargetMode="{mode}"' if mode else "")
        + "/>"
        for i, (kind, target, mode) in enumerate(items)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{_RELS}">{body}</Relationships>'
    ).encode()


PRESENTATION_XML = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
)


def base_parts() -> dict[str, bytes]:
    """The parts of the smallest package the first check accepts."""
    return {
        "[Content_Types].xml": content_types(),
        "_rels/.rels": rels(("officeDocument", "ppt/presentation.xml", None)),
        "ppt/presentation.xml": PRESENTATION_XML,
        "ppt/_rels/presentation.xml.rels": rels(),
    }


def make_zip(
    parts: Mapping[str, bytes],
    *,
    stored: frozenset[str] = frozenset(),
    method: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as zf:
        for name, data in parts.items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED if name in stored else method
            zf.writestr(info, data)
    return buf.getvalue()


def pptx(extra: Mapping[str, bytes] | None = None, **replace: bytes) -> bytes:
    """A valid small package with ``extra`` parts added (``replace``: by short name)."""
    parts = base_parts()
    short = {
        "types": "[Content_Types].xml",
        "root_rels": "_rels/.rels",
        "presentation": "ppt/presentation.xml",
        "presentation_rels": "ppt/_rels/presentation.xml.rels",
    }
    for key, data in replace.items():
        parts[short[key]] = data
    parts.update(extra or {})
    return make_zip(parts)


def png_header(width: int, height: int) -> bytes:
    """A PNG file that declares ``width`` x ``height`` pixels and holds almost no data."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 16))
        + chunk(b"IEND", b"")
    )


def zip_with_zip64_entry() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in base_parts().items():
            with zf.open(zipfile.ZipInfo(name), "w", force_zip64=True) as f:
                f.write(data)
    return buf.getvalue()


def zip_with_two_entries_named(name: str) -> bytes:
    buf = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        warnings.simplefilter("ignore", UserWarning)  # zipfile says "Duplicate name"
        for part, data in base_parts().items():
            zf.writestr(part, data)
        zf.writestr(zipfile.ZipInfo(name), b"<a/>")
        zf.writestr(zipfile.ZipInfo(name), b"<b/>")
    return buf.getvalue()


def encrypted_flag(data: bytes, name: str) -> bytes:
    """``data`` with the "encrypted" bit set on the entry called ``name`` (both headers)."""
    raw = bytearray(data)
    key = name.encode()
    for sig, flag_at, name_at in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
        pos = 0
        while (pos := raw.find(sig, pos)) >= 0:
            if raw[pos + name_at : pos + name_at + len(key)] == key:
                raw[pos + flag_at] |= 0x01
            pos += 4
    return bytes(raw)


# ----------------------------------------------------------------------------------- PDF


def pdf(
    pages: int = 1,
    *,
    size: tuple[float, float] = (960, 540),
    sizes: list[tuple[float, float] | None] | None = None,
    catalog_extra: str = "",
    tree_extra: str = "",
    extra_objects: Mapping[int, str] | None = None,
    trailer_extra: str = "",
    page_extra: str = "",
) -> bytes:
    """A small PDF file with a classic cross-reference table. Object 1 is the catalog,
    object 2 the page tree (``tree_extra`` is added to it); the pages follow. A size of
    ``None`` gives a page no size of its own (it takes the page tree's). ``extra_objects``
    are added as written (numbers from 50 up)."""
    boxes = sizes if sizes is not None else [size] * pages
    kids = " ".join(f"{3 + i} 0 R" for i in range(len(boxes)))
    objects: dict[int, str] = {
        1: f"<< /Type /Catalog /Pages 2 0 R {catalog_extra} >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {len(boxes)} {tree_extra} >>",
    }
    for i, box in enumerate(boxes):
        own = f"/MediaBox [0 0 {box[0]:g} {box[1]:g}] " if box is not None else ""
        objects[3 + i] = f"<< /Type /Page /Parent 2 0 R {own}/Resources << >> {page_extra} >>"
    objects.update(extra_objects or {})
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for num in sorted(objects):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n{objects[num]}\nendobj\n".encode("latin-1")
    start = len(out)
    top = max(objects) + 1
    out += f"xref\n0 {top}\n".encode()
    out += b"0000000000 65535 f \n"
    for num in range(1, top):
        if num in offsets:
            out += f"{offsets[num]:010d} 00000 n \n".encode()
        else:
            out += b"0000000000 65535 f \n"
    out += f"trailer\n<< /Size {top} /Root 1 0 R {trailer_extra} >>\n".encode()
    out += f"startxref\n{start}\n%%EOF\n".encode()
    return bytes(out)


def pdf_with_object_stream(hidden: str) -> bytes:
    """A PDF file whose object 50 is a compressed object stream holding ``hidden`` (a
    dictionary a plain scan of the file's bytes cannot see)."""
    inner = f"60 0 {hidden}".encode("latin-1")
    first = inner.index(b" ", 3) + 1
    packed = zlib.compress(inner)
    stream = (
        (
            f"<< /Type /ObjStm /N 1 /First {first} /Filter /FlateDecode /Length {len(packed)} >>\n"
            "stream\n"
        ).encode()
        + packed
        + b"\nendstream"
    )
    base = pdf()
    cut = base.index(b"xref\n")
    body = base[:cut] + b"50 0 obj\n" + stream + b"\nendobj\n"
    start = len(body)
    return body + base[cut:].replace(f"startxref\n{cut}".encode(), f"startxref\n{start}".encode())


PDF_DRAWING = b"0.9 0.9 0.95 rg 0 0 960 540 re f"


def pdf_stream(entries: bytes, data: bytes) -> bytes:
    """A stream object body: the dictionary ``entries`` (and the length), then ``data``."""
    return b"<< " + entries + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"


def pdf_two_pages() -> dict[int, bytes]:
    """The objects of a valid file of two pages that share one drawing: 1 the catalog, 2 the
    page tree, 3 and 5 the pages, 4 the drawing. A test changes or adds objects."""
    page = (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 960 540] /Contents 4 0 R /Resources << >> >>"
    )
    return {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
        3: page,
        4: pdf_stream(b"", PDF_DRAWING),
        5: page,
    }


def pdf_page(extra: bytes = b"", resources: bytes = b"") -> bytes:
    """A page object of :func:`pdf_two_pages` with ``resources`` and ``extra`` keys."""
    return (
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 960 540] /Contents 4 0 R "
        b"/Resources << " + resources + b" >> " + extra + b" >>"
    )


def pdf_objects(
    objects: Mapping[int, bytes],
    *,
    order: list[int] | None = None,
    before: Mapping[int, bytes] | None = None,
    after: Mapping[int, bytes] | None = None,
) -> bytes:
    """A PDF file made of ``objects`` (number: body) with a classic cross-reference table.
    ``before`` and ``after`` put raw bytes around an object; ``order`` sets the order of the
    objects in the file."""
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for num in order or sorted(objects):
        out += (before or {}).get(num, b"")
        offsets[num] = len(out)
        out += b"%d 0 obj\n" % num + objects[num] + b"\nendobj\n"
        out += (after or {}).get(num, b"")
    start = len(out)
    top = max(objects) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % top
    for num in range(1, top):
        out += b"%010d 00000 n \n" % offsets[num] if num in offsets else b"0000000000 65535 f \n"
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (top, start)
    return bytes(out)


def flate_of_zeros(size: int) -> bytes:
    """``size`` zero bytes, packed (a few kilobytes): made in pieces, so the test never
    holds the unpacked bytes."""
    packer = zlib.compressobj(9)
    piece = b"\x00" * (1 << 20)
    out = bytearray()
    left = size
    while left > 0:
        out += packer.compress(piece[: min(left, len(piece))])
        left -= len(piece)
    return bytes(out + packer.flush())


# ------------------------------------------------------------------------------ the corpus


def add_parts(data: bytes, parts: Mapping[str, bytes]) -> bytes:
    """The archive ``data`` with ``parts`` added (stored, not packed)."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            dst.writestr(info, src.read(info), zipfile.ZIP_DEFLATED)
        for name, body in parts.items():
            dst.writestr(zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)), body)
    return out.getvalue()


_SLIDE_RELS = "ppt/slides/_rels/slide1.xml.rels"
_LAYOUT = "ppt/slideLayouts/slideLayout1.xml"


def stage1_corpus() -> list[tuple[str, str, bytes, str]]:
    """``(label, format, file, refusal code)`` for every harmful or broken file that the
    first stage of the check must refuse (design part 9)."""
    whole = pdf(2)
    return [
        ("zip bomb", "pptx", pptx({"ppt/media/image1.png": b"\x00" * (5 * 1024 * 1024)}),
         "compression_ratio"),
        ("ZIP64", "pptx", zip_with_zip64_entry(), "zip64"),
        (".pptm", "pptx", pptx(types=content_types(MACRO_PRESENTATION)), "macro_enabled"),
        ("vbaProject.bin", "pptx", pptx({"ppt/vbaProject.bin": b"\x00" * 64}), "macro_project"),
        ("OLE embedding", "pptx",
         pptx({"ppt/embeddings/oleObject1.bin": OLE_MAGIC + b"\x00" * 64}), "embedded_object"),
        ("external image relationship", "pptx",
         pptx({_SLIDE_RELS: rels(("image", "https://attacker.example/p.png", "External"))}),
         "external_link"),
        ("DOCTYPE part", "pptx",
         pptx({_LAYOUT: b'<?xml version="1.0"?><!DOCTYPE a SYSTEM "http://x/a.dtd"><a/>'}),
         "xml_doctype"),
        ("entity part", "pptx",
         pptx({_LAYOUT: b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>'}),
         "xml_doctype"),
        ("UTF-16 part", "pptx",
         pptx({_LAYOUT: '<?xml version="1.0" encoding="UTF-16"?><a/>'.encode("utf-16")}),
         "xml_encoding"),
        ("path traversal", "pptx", pptx({"../../evil.xml": b"<a/>"}), "path_unsafe"),
        ("PDF with /JavaScript", "pdf",
         pdf(catalog_extra="/Names << /JavaScript 50 0 R >>",
             extra_objects={50: "<< /Names [(a) 51 0 R] >>",
                            51: "<< /S /JavaScript /JS (app.alert(1)) >>"}),
         "pdf_active_content"),
        ("PDF with /OpenAction", "pdf",
         pdf(catalog_extra="/OpenAction << /S /URI /URI (https://attacker.example) >>"),
         "pdf_active_content"),
        ("PDF with /Launch", "pdf",
         pdf(extra_objects={50: "<< /S /Launch /F (calc.exe) >>"}), "pdf_active_content"),
        ("PDF with an embedded file", "pdf",
         pdf(catalog_extra="/Names << /EmbeddedFiles << /Names [(x.exe) 50 0 R] >> >>",
             extra_objects={50: "<< /Type /Filespec /F (x.exe) >>"}),
         "pdf_embedded_file"),
        ("PDF with encryption", "pdf",
         pdf(trailer_extra="/Encrypt 50 0 R",
             extra_objects={50: "<< /Filter /Standard /V 1 /R 2 /O (x) /U (y) /P -44 >>"}),
         "pdf_encrypted"),
        ("PDF with a truncated xref", "pdf", whole[: whole.index(b"xref\n") + 20],
         "pdf_structure"),
    ]  # fmt: skip
