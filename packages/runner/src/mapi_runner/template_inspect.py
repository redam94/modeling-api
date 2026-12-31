"""Stage 1 of the report template check (v0.23): the bytes of an upload, read with the
standard library only.

The control plane never opens an uploaded template. The ``template_check`` run
(:mod:`mapi_runner.worker.template_check`) does, in the sandbox, in two stages. This module
is the first: it runs **before any document library sees the file**, and a file it refuses
is never handed to python-pptx, pypdf or Pillow. It imports the standard library and
:mod:`mapi_spec` only (an import-linter contract), follows no relationship of the file,
fetches nothing and runs nothing from it.

A PowerPoint file (``pptx``) is a ZIP archive of XML parts. Checked here, by
:data:`~mapi_spec.reports.TemplateCheck` code:

* the archive: ``file_too_large``, ``not_a_zip``, ``wrong_format``, ``too_many_files``,
  ``expands_too_much``, ``part_too_large``, ``compression_ratio`` (a part or the whole file
  unpacks to more than ``max_ratio`` times its packed size), ``compression_method`` (stored
  and deflate only), ``encrypted``, ``zip64``, ``duplicate_name``, ``case_collision``,
  ``path_unsafe``, ``special_member`` (links, devices), ``nested_archive`` and
  ``zip_structure`` (a local header that disagrees with the directory, entries that overlap,
  bytes before the first entry or after the end record, a part whose data does not match
  its checksum). No part is read when the directory already shows a problem of size or
  structure;
* what it holds: ``not_a_presentation`` and ``macro_enabled`` (the content type of the main
  part), ``macro_project``, ``embedded_object`` (by folder, by relationship, by content type
  and by the first bytes of every part), ``activex_control``, ``custom_ui``, ``audio_video``;
* its relationships: ``external_link`` for every target outside the file except a hyperlink
  to an ``http`` or ``https`` address (a link a reader may click; nothing follows it), and
  also for such a hyperlink that anything but a link element uses (a picture that is loaded
  through it) and for a style sheet instruction; ``path_unsafe`` for a target that leaves
  the package; ``missing_part`` for a target that is not in the file and for a picture that
  names no relationship; ``program_action`` for a link that starts a program or a macro;
* its XML parts (a part is XML by its name, by any entry of the content types, or when it
  starts with ``<``: a document library goes by the content type, not by the name):
  ``xml_too_large``, ``xml_encoding`` (UTF-8 only: a byte order mark of another encoding, a
  declared encoding that is not UTF-8, or bytes that are not UTF-8), ``xml_doctype`` (the
  bytes ``<!DOCTYPE`` or ``<!ENTITY`` anywhere) and ``xml_malformed``. Every XML part is
  read once by the expat parser, element by element with no tree in memory, which also
  refuses a document type and an encoding that the byte rules did not see;
* what that reading counts: ``too_many_elements`` (all parts together, so the reading
  itself stays quick), ``too_many_masters``, ``too_many_layouts``,
  ``too_many_placeholders`` and ``too_many_shapes`` (a part is a slide layout or a slide
  master by its root element, whatever its name and content type are). python-pptx copies
  the placeholders of a layout to each new slide and reads the whole slide again for each
  one, so a layout with thousands of placeholders costs minutes;
* its SVG pictures (a part whose root element is ``svg``): ``svg_active_content`` for a
  script, a foreign object, an event attribute, or a reference that is not to the picture
  itself or to an embedded PNG, JPEG or GIF picture.

A PDF file is checked as bytes: ``not_a_pdf``, ``pdf_structure`` (no end marker, a
cross-reference offset that points nowhere, an object stream this module cannot read),
``pdf_encrypted``, ``pdf_active_content`` (``/JavaScript``, ``/JS``, ``/OpenAction``, ``/AA``,
``/Launch``, ``/GoToR``, ``/SubmitForm``), ``pdf_embedded_file`` (``/EmbeddedFiles``,
``/EmbeddedFile``, ``/Filespec``, ``/RichMedia``), ``pdf_external_content`` (``/FFilter``,
``/FDecodeParms``), ``pdf_form`` (``/XFA``), ``pdf_page_count`` and ``pdf_page_size``. Names
are compared after their ``#xx`` escapes are decoded, in every part of the file that holds
objects: the bytes outside stream data, and the unpacked content of every object stream
(found by its ``/First`` key, which a reader needs to use it, not only by its ``/Type``).
The data of other streams (pictures, fonts, page drawings) is skipped: random picture bytes
often spell a short name. Stream data that holds the start of an object (``1 0 obj``) is
read all the same: a comment or a string that looks like the start of a stream cannot hide
objects. This scan is a first filter, not the authority: a reader finds objects by their
offsets, and keys such as ``/EF`` or ``/F`` mean a file only in some dictionaries. Stage 2
repeats the checks on the objects pypdf reads, counts the pages exactly, and writes a copy
that holds the page drawings only, which it then reads again object by object.
"""

from __future__ import annotations

import hashlib
import io
import itertools
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import unquote
from xml.etree import ElementTree
from xml.parsers import expat

from mapi_spec.reports import (
    ReportFormat,
    TemplateCheck,
    TemplateLimits,
    TemplateProblem,
    template_refusal,
)

__all__ = [
    "PRESENTATION_CONTENT_TYPE",
    "Stage1",
    "inspect_template",
    "inspect_template_bytes",
    "sniff_format",
]

PRESENTATION_CONTENT_TYPE: Final = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
)
"""The content type of the main part of a plain ``.pptx`` file (the only one accepted)."""

_CHUNK: Final = 1 << 16
_PROBLEMS_MAX: Final = 200
_RATIO_MEMBER_FLOOR: Final = 1 << 20
"""A single part is held to the ratio limit only from this size up (small XML packs well;
the file as a whole is always held to it)."""
_ZIP64_FIELD: Final = 0xFFFFFFFF
_LOCAL_HEADER: Final = struct.Struct("<4sHHHHHIIIHH")
_LOCAL_SIGNATURE: Final = b"PK\x03\x04"
_END_SIGNATURE: Final = b"PK\x05\x06"
_ZIP64_SIGNATURES: Final = (b"PK\x06\x06", b"PK\x06\x07")
_FLAG_ENCRYPTED: Final = 0x0001
_FLAG_DESCRIPTOR: Final = 0x0008
_FLAG_STRONG_ENCRYPTION: Final = 0x0040
_FLAG_UTF8: Final = 0x0800
_OLE_MAGIC: Final = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ARCHIVE_MAGIC: Final = (b"PK\x03\x04", b"PK\x05\x06", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")
_ARCHIVE_SUFFIXES: Final = frozenset(
    {".zip", ".jar", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".cab",
     ".docx", ".docm", ".xlsx", ".xlsm", ".xlsb", ".pptx", ".pptm", ".odt", ".ods", ".odp"}
)  # fmt: skip
_MEDIA_SUFFIXES: Final = frozenset(
    {".mp3", ".wav", ".m4a", ".wma", ".aac", ".ogg", ".oga", ".flac", ".aif", ".aiff", ".au",
     ".mid", ".midi", ".mp4", ".m4v", ".mov", ".avi", ".wmv", ".mpg", ".mpeg", ".webm", ".mkv",
     ".flv", ".asf", ".3gp", ".swf"}
)  # fmt: skip
_XML_SUFFIXES: Final = (".xml", ".rels", ".vml", ".svg")
_CONTENT_TYPES: Final = "[Content_Types].xml"
_ROOT_RELS: Final = "_rels/.rels"
_BAD_BOMS: Final = (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff", b"\x2b\x2f\x76")
_XML_DECLARED: Final = re.compile(
    rb"""^\s*<\?xml[^>]*?\bencoding\s*=\s*["']([^"']*)["']""", re.IGNORECASE
)
_URI_SCHEME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")

# The archive problems that stop any part from being read (the sizes and offsets the
# directory declares cannot be trusted, or reading would cost too much).
_STOP_READING: Final[frozenset[TemplateCheck]] = frozenset(
    {
        "too_many_files",
        "expands_too_much",
        "part_too_large",
        "compression_ratio",
        "compression_method",
        "encrypted",
        "zip64",
        "duplicate_name",
        "special_member",
        "path_unsafe",
        "zip_structure",
    }
)


@dataclass(frozen=True, slots=True)
class Stage1:
    """What stage 1 found. ``problems`` is empty exactly when the file may go on to
    stage 2."""

    format: ReportFormat
    sha256: str
    size_bytes: int
    members: int = 0
    uncompressed_bytes: int = 0
    pages: int = 0
    """Page objects counted in a PDF file (stage 2 counts the pages exactly)."""
    problems: tuple[TemplateProblem, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.problems


class _Problems:
    """The problems found so far: one per (code, part), at most 200, and every code that was
    found is listed at least once (many cheap problems cannot push a serious one out)."""

    def __init__(self, limits: TemplateLimits) -> None:
        self._limits = limits
        self.items: list[TemplateProblem] = []
        self._seen: set[tuple[str, str | None]] = set()
        self.codes: set[str] = set()

    def add(self, code: TemplateCheck, path: str | None = None, detail: str | None = None) -> None:
        key = (code, path)
        if key in self._seen:
            return
        self._seen.add(key)
        new_code = code not in self.codes
        self.codes.add(code)
        if len(self.items) >= _PROBLEMS_MAX or (
            len(self.items) >= _PROBLEMS_MAX - 50 and not new_code
        ):
            return
        self.items.append(
            TemplateProblem(
                code=code,
                message=template_refusal(code, self._limits),
                path=path,
                detail=detail,
            )
        )

    def has(self, codes: frozenset[TemplateCheck]) -> bool:
        return not self.codes.isdisjoint(codes)


def sniff_format(path: Path) -> ReportFormat | None:
    """``"pptx"`` for a ZIP archive, ``"pdf"`` for a PDF file, else ``None`` (first bytes
    only)."""
    with path.open("rb") as f:
        head = f.read(8)
    if head.startswith(_LOCAL_SIGNATURE):
        return "pptx"
    if head.startswith(b"%PDF-"):
        return "pdf"
    return None


def inspect_template(
    path: Path,
    *,
    fmt: ReportFormat,
    limits: TemplateLimits | None = None,
    expected_sha256: str | None = None,
) -> Stage1:
    """Check the file at ``path``. A file over ``limits.max_bytes`` is hashed in pieces and
    refused without being held in memory."""
    lim = limits if limits is not None else TemplateLimits()
    size = path.stat().st_size
    if size > lim.max_bytes:
        digest = hashlib.sha256()
        with path.open("rb") as f:
            while chunk := f.read(_CHUNK):
                digest.update(chunk)
        problems = _Problems(lim)
        problems.add("file_too_large", detail=f"{size:,} bytes")
        return Stage1(fmt, "sha256:" + digest.hexdigest(), size, problems=tuple(problems.items))
    return inspect_template_bytes(
        path.read_bytes(), fmt=fmt, limits=lim, expected_sha256=expected_sha256
    )


def inspect_template_bytes(
    data: bytes,
    *,
    fmt: ReportFormat,
    limits: TemplateLimits | None = None,
    expected_sha256: str | None = None,
) -> Stage1:
    """Check ``data`` as a template of format ``fmt``."""
    lim = limits if limits is not None else TemplateLimits()
    problems = _Problems(lim)
    sha = "sha256:" + hashlib.sha256(data).hexdigest()
    members = total = pages = 0
    if expected_sha256 is not None and expected_sha256 != sha:
        problems.add("sha_mismatch")
    elif len(data) > lim.max_bytes:
        problems.add("file_too_large", detail=f"{len(data):,} bytes")
    elif fmt == "pptx":
        members, total = _inspect_pptx(data, lim, problems)
    else:
        pages = _inspect_pdf(data, lim, problems)
    return Stage1(fmt, sha, len(data), members, total, pages, tuple(problems.items))


# ================================================================================= archive


def _has_zip64_extra(extra: bytes) -> bool:
    pos = 0
    while pos + 4 <= len(extra):
        tag, size = struct.unpack_from("<HH", extra, pos)
        if tag == 0x0001:
            return True
        pos += 4 + size
    return False


def _raw_name(info: zipfile.ZipInfo) -> bytes:
    encoding = "utf-8" if info.flag_bits & _FLAG_UTF8 else "cp437"
    try:
        return info.orig_filename.encode(encoding)
    except UnicodeEncodeError:
        return info.orig_filename.encode("utf-8")


def _unsafe_path(name: str, limits: TemplateLimits) -> bool:
    if "\x00" in name or "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return True
    bare = name[:-1] if name.endswith("/") else name
    parts = bare.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return True
    return len(name.encode("utf-8", "surrogateescape")) > limits.max_path or (
        len(parts) > limits.max_depth
    )


def _is_special(info: zipfile.ZipInfo) -> bool:
    """A link, device, pipe or socket by its Unix mode bits (a part is a file)."""
    fmt = stat.S_IFMT(info.external_attr >> 16)
    return fmt not in (0, stat.S_IFREG, stat.S_IFDIR)


def _check_layout(
    data: bytes, cd_start: int, infos: list[zipfile.ZipInfo], problems: _Problems
) -> None:
    """Local headers against the directory; entries inside the file, not overlapping."""
    spans: list[tuple[int, int, str]] = []
    for info in infos:
        name = info.orig_filename
        off = info.header_offset
        if off < 0 or off + _LOCAL_HEADER.size > cd_start:
            problems.add("zip_structure", name, "an entry points outside the file data")
            continue
        sig, _ver, flags, method, _t, _d, crc, csize, usize, nlen, xlen = _LOCAL_HEADER.unpack_from(
            data, off
        )
        if sig != _LOCAL_SIGNATURE:
            problems.add("zip_structure", name, "an entry has no local header")
            continue
        name_end = off + _LOCAL_HEADER.size + nlen
        local_name = data[off + _LOCAL_HEADER.size : name_end]
        if _ZIP64_FIELD in (csize, usize) or _has_zip64_extra(data[name_end : name_end + xlen]):
            problems.add("zip64", name)
            continue
        mismatch = local_name != _raw_name(info) or method != info.compress_type
        if not (flags & _FLAG_DESCRIPTOR) and not mismatch:
            mismatch = (crc, csize, usize) != (info.CRC, info.compress_size, info.file_size)
        if mismatch:
            problems.add("zip_structure", name, "a local header disagrees with the directory")
        end = name_end + xlen + info.compress_size
        if end > cd_start:
            problems.add("zip_structure", name, "the data of an entry runs past the file data")
        spans.append((off, end, name))
    spans.sort()
    if spans and spans[0][0] != 0:
        problems.add("zip_structure", None, "there are bytes before the first entry")
    for (_a, a_end, _n), (b_off, _b, b_name) in itertools.pairwise(spans):
        if b_off < a_end:
            problems.add("zip_structure", b_name, "two entries overlap")


def _scan_directory(
    data: bytes, zf: zipfile.ZipFile, limits: TemplateLimits, problems: _Problems
) -> tuple[list[zipfile.ZipInfo], int]:
    """Every check of the central directory (no part is read). Returns the file entries and
    the unpacked size of the whole archive."""
    infos = zf.infolist()
    if len(infos) > limits.max_members:
        problems.add("too_many_files", detail=f"{len(infos):,} parts")
    cd_start = int(getattr(zf, "start_dir", len(data)))
    if any(data.find(sig, cd_start) >= 0 for sig in _ZIP64_SIGNATURES):
        problems.add("zip64")
    end = data.rfind(_END_SIGNATURE)
    comment = struct.unpack_from("<H", data, end + 20)[0] if 0 <= end <= len(data) - 22 else 0
    if end < 0 or end + 22 + comment != len(data):
        problems.add("zip_structure", None, "there are bytes after the end of the archive")
    files: list[zipfile.ZipInfo] = []
    seen: set[str] = set()
    folded: dict[str, str] = {}
    total = 0
    for info in infos:
        name = info.orig_filename
        total += info.file_size
        if info.file_size > limits.max_member:
            problems.add("part_too_large", name, f"{info.file_size:,} bytes")
        if info.file_size >= _RATIO_MEMBER_FLOOR and info.file_size > limits.max_ratio * max(
            info.compress_size, 1
        ):
            problems.add("compression_ratio", name)
        if info.flag_bits & (_FLAG_ENCRYPTED | _FLAG_STRONG_ENCRYPTION):
            problems.add("encrypted", name)
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            problems.add("compression_method", name, f"method {info.compress_type}")
        if max(
            info.file_size, info.compress_size, info.header_offset
        ) >= _ZIP64_FIELD or _has_zip64_extra(info.extra):
            problems.add("zip64", name)
        unsafe = _unsafe_path(name, limits)
        if unsafe:
            problems.add("path_unsafe", name)
        if _is_special(info):
            problems.add("special_member", name)
        if name in seen:
            problems.add("duplicate_name", name)
            continue
        seen.add(name)
        # every path and every folder it implies, compared without case (the file systems of
        # macOS and Windows, and the part names of a package, do not tell them apart)
        parts = name.rstrip("/").split("/") if not unsafe else []
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            fold = unicodedata.normalize("NFC", prefix).casefold()
            if folded.setdefault(fold, prefix) != prefix:
                problems.add("case_collision", prefix)
        if not name.endswith("/"):
            files.append(info)
    if total > limits.max_uncompressed:
        problems.add("expands_too_much", detail=f"{total:,} bytes")
    if data and total > limits.max_ratio * len(data):
        problems.add("compression_ratio")
    _check_layout(data, cd_start, infos, problems)
    return files, total


def _suffix(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    return "." + base.rsplit(".", 1)[-1].lower() if "." in base else ""


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, keep: bool) -> tuple[bytes, bool]:
    """Read one part to its end, so its checksum is verified. Returns ``(bytes, ok)``: all
    of it when ``keep``, else its first 16 bytes."""
    head = bytearray()
    try:
        with zf.open(info) as f:
            while chunk := f.read(_CHUNK):
                if keep or len(head) < 16:
                    head += chunk if keep else chunk[: 16 - len(head)]
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError):
        return bytes(head), False
    return bytes(head), True


# ===================================================================================== XML


def _check_xml(raw: bytes) -> TemplateCheck | None:
    """Why ``raw`` is not a plain UTF-8 XML part without a document type, else ``None``."""
    if raw.startswith(_BAD_BOMS) or b"\x00" in raw[:1024]:
        return "xml_encoding"
    body = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
    # the whole declaration, however long it is (its end is the first "?>")
    declared = _XML_DECLARED.match(body[: body.find(b"?>") + 2])
    if declared is not None and declared.group(1).lower() not in (b"utf-8", b"utf8"):
        return "xml_encoding"
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        return "xml_encoding"
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        return "xml_doctype"
    return None


def _parse(raw: bytes) -> ElementTree.Element | None:
    """The root element of an XML part that :func:`_check_xml` accepted (no document type,
    so no entity can be defined), or ``None`` when it is not well formed."""
    try:
        return ElementTree.fromstring(raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw)
    except (ElementTree.ParseError, ValueError, RecursionError):
        return None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


_RELATIONSHIP_ATTRIBUTE: Final = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships ",
    "http://purl.oclc.org/ooxml/officeDocument/relationships ",
)
_SHAPES: Final = frozenset({"sp", "pic", "graphicFrame", "grpSp", "cxnSp", "contentPart"})
_LAYOUT_ROOTS: Final = frozenset({"sldLayout", "sldMaster"})
_LINK_ELEMENTS: Final = frozenset({"hlinkClick", "hlinkHover", "hlinkMouseOver"})
_PICTURE_ATTRIBUTES: Final = frozenset({"embed", "link"})
_PROGRAM_ACTIONS: Final = ("ppaction://program", "ppaction://macro")
_SVG_ELEMENTS: Final = frozenset({"script", "foreignObject", "handler", "listener"})
_SVG_EMBEDDED: Final = (
    "data:image/png;base64,", "data:image/jpeg;base64,", "data:image/gif;base64,"
)  # fmt: skip
_SVG_STYLE_MAX: Final = 1 << 20
# in text with its white space removed: a url() that is not a reference to the picture
# itself, an imported style sheet, a script address, and a CSS escape (which can spell them)
_SVG_OUTSIDE: Final = re.compile(r"""url\((?!["']?#)|@import|javascript:|expression\(|\\""")


class _Stop(Exception):
    """Raised inside the parser to end the reading of a part."""


@dataclass(slots=True)
class _PartScan:
    """What one reading of an XML part found."""

    root: str = ""
    elements: int = 0
    shapes: int = 0
    placeholders: int = 0
    problem: TemplateCheck | None = None
    detail: str | None = None


def _svg_problem(local: str, attrs: list[str]) -> str | None:
    """Why an element of an SVG picture can run code or get content from outside."""
    if local in _SVG_ELEMENTS:
        return f"a {local} element"
    for i in range(0, len(attrs), 2):
        key = attrs[i].rpartition(" ")[2].lower()
        value = "".join(attrs[i + 1].split()).lower()
        if key.startswith("on") or key == "base":
            return f"the attribute {key[:40]}"
        if key in ("href", "src") and not value.startswith(("#", *_SVG_EMBEDDED)):
            return "a reference to content outside the picture"
        if _SVG_OUTSIDE.search(value):
            return f"the attribute {key[:40]}"
    return None


def _scan_xml(raw: bytes, budget: int, rels: dict[str, bool] | None) -> _PartScan:
    """Read the XML part ``raw`` once, element by element (no tree is built).

    ``budget`` is the number of elements the part may have. ``rels`` are the relationships
    of the part: id to "is a link to an address outside the file" (``None``: the part is
    itself a relationships part or the list of content types, which name no relationship).
    The first problem ends the reading."""
    found = _PartScan()
    known = rels if rels is not None else {}
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.ordered_attributes = True
    parser.buffer_text = True
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    svg = False
    style: list[str] | None = None  # the text of the style element being read
    style_size = 0

    def stop(code: TemplateCheck, detail: str | None = None) -> None:
        found.problem, found.detail = code, detail
        raise _Stop

    def text(data: str) -> None:
        nonlocal style_size
        if style is not None:
            style.append(data)
            style_size += len(data)
            if style_size > _SVG_STYLE_MAX:  # never judged in part
                stop("svg_active_content", "a style that is too long to read")

    def end(name: str) -> None:
        nonlocal style
        if style is not None and name.rpartition(" ")[2] == "style":
            if _SVG_OUTSIDE.search("".join("".join(style).split()).lower()):
                stop("svg_active_content", "a style that gets content from outside the picture")
            style = None

    def start(name: str, attrs: list[str]) -> None:
        nonlocal svg, style
        found.elements += 1
        if found.elements > budget:
            stop("too_many_elements")
        local = name.rpartition(" ")[2]
        if found.elements == 1:
            found.root = local
            if local == "svg":
                svg = True
                parser.CharacterDataHandler = text
                parser.EndElementHandler = end
        if local in _SHAPES:
            found.shapes += 1
        elif local == "ph":
            found.placeholders += 1
        if svg:
            if local == "style":
                style = []
            why = _svg_problem(local, attrs)
            if why is not None:
                stop("svg_active_content", why)
        for i in range(0, len(attrs), 2):
            key = attrs[i]
            if key.startswith(_RELATIONSHIP_ATTRIBUTE):
                value, attribute = attrs[i + 1], key.rpartition(" ")[2]
                if rels is None or not value:
                    continue
                outside = known.get(value)
                if outside is None:
                    if attribute in _PICTURE_ATTRIBUTES:
                        stop("missing_part", f"{local} names the relationship {value[:60]}")
                elif outside and not (local in _LINK_ELEMENTS and attribute == "id"):
                    stop("external_link", f"{local} loads the link {value[:60]}")
            elif key == "action" and local in _LINK_ELEMENTS:
                if attrs[i + 1].strip().lower().startswith(_PROGRAM_ACTIONS):
                    stop("program_action", attrs[i + 1][:60])

    def declaration(_version: str, encoding: str | None, _standalone: int) -> None:
        if encoding is not None and encoding.lower() not in ("utf-8", "utf8"):
            stop("xml_encoding")

    def doctype(*_args: object) -> None:
        stop("xml_doctype")

    def instruction(target: str, _data: str) -> None:
        if target.lower() == "xml-stylesheet":
            stop("external_link", "a style sheet instruction")

    parser.StartElementHandler = start
    parser.XmlDeclHandler = declaration
    parser.StartDoctypeDeclHandler = doctype
    parser.ProcessingInstructionHandler = instruction
    try:
        parser.Parse(raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw, True)
    except _Stop:
        pass
    except (expat.ExpatError, ValueError, LookupError, RecursionError):
        found.problem = "xml_malformed"
    return found


# ================================================================================ contents

_REL_KINDS: Final[dict[str, TemplateCheck]] = {
    "oleobject": "embedded_object",
    "package": "embedded_object",
    "control": "activex_control",
    "vbaproject": "macro_project",
    "audio": "audio_video",
    "video": "audio_video",
    "media": "audio_video",
    "extensibility": "custom_ui",
}


def _content_type_problem(content_type: str) -> TemplateCheck | None:
    ct = content_type.lower()
    if ct.startswith(("audio/", "video/")):
        return "audio_video"
    if "vbaproject" in ct:
        return "macro_project"
    if "oleobject" in ct:
        return "embedded_object"
    if "activex" in ct:
        return "activex_control"
    if "macroenabled" in ct:
        return "macro_enabled"
    return None


def _name_problem(lower: str) -> TemplateCheck | None:
    base = lower.rsplit("/", 1)[-1]
    suffix = _suffix(lower)
    if base.startswith("vbaproject") or base == "vbadata.xml":
        return "macro_project"
    if "/embeddings/" in f"/{lower}":
        return "embedded_object"
    if "/activex/" in f"/{lower}":
        return "activex_control"
    if lower.startswith("customui/") or "/customui/" in lower:
        return "custom_ui"
    if suffix in _MEDIA_SUFFIXES:
        return "audio_video"
    if suffix in _ARCHIVE_SUFFIXES:
        return "nested_archive"
    return None


def _resolve(base: list[str], target: str) -> list[str] | None:
    """The parts of the package path ``target`` names from the folder ``base``, or ``None``
    when it leaves the package."""
    parts = [] if target.startswith("/") else list(base)
    for piece in target.split("?", 1)[0].split("#", 1)[0].split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(piece)
    return parts


def _check_rels(
    name: str, root: ElementTree.Element, present: frozenset[str], problems: _Problems
) -> tuple[str | None, dict[str, bool]]:
    """Every relationship of one ``.rels`` part. Returns the target of the package's main
    document when ``name`` is the root relationships part, and each relationship id with
    "is a link to an address outside the file". ``present``: the names of the parts, in
    small letters."""
    folder = name.split("/")[:-2]  # <folder>/_rels/<part>.rels
    main: str | None = None
    ids: dict[str, bool] = {}
    for el in root.iter():
        if _local(el.tag) != "Relationship":
            continue
        kind = el.get("Type", "").rstrip("/").rsplit("/", 1)[-1].lower()
        target = el.get("Target", "")
        shown = f"{kind}: {target[:120]}"
        external = el.get("TargetMode", "").strip().lower() == "external"
        ids[el.get("Id", "")] = external
        if external:
            if not (kind == "hyperlink" and target.lower().startswith(("http://", "https://"))):
                problems.add("external_link", name, shown)
            continue
        if kind in _REL_KINDS:
            problems.add(_REL_KINDS[kind], name, shown)
        if _URI_SCHEME.match(target) or target.startswith("\\"):
            problems.add("external_link", name, shown)
            continue
        resolved = _resolve(folder, target)
        if resolved is None:
            problems.add("path_unsafe", name, shown)
            continue
        path = "/".join(resolved)
        # a part name has no case, and a target may write a character as %xx
        if path.lower() not in present and unquote(path).lower() not in present:
            problems.add("missing_part", name, shown)
        elif name == _ROOT_RELS and kind == "officedocument":
            main = path
    return main, ids


class _Types:
    """The content type of each part, as ``[Content_Types].xml`` gives it (part names and
    extensions without case, the last entry for a name wins: as the document libraries read
    it). A document library reads only the entries of the content types namespace, and
    this class reads the entries of every namespace: :meth:`every` gives all the types any
    entry states for a part, so no reading of the list can hide what a part is."""

    def __init__(self, root: ElementTree.Element | None) -> None:
        self.defaults: dict[str, str] = {}
        self.overrides: dict[str, str] = {}
        self._all: dict[str, set[str]] = {}
        for el in root if root is not None else ():
            tag = _local(el.tag)
            kind = el.get("ContentType", "")
            if tag == "Default":
                key = "." + el.get("Extension", "").lower()
                self.defaults[key] = kind
            elif tag == "Override":
                key = el.get("PartName", "").lower()
                self.overrides[key] = kind
            else:
                continue
            self._all.setdefault(key, set()).add(kind)

    def of(self, name: str) -> str:
        return self.overrides.get("/" + name.lower()) or self.defaults.get(_suffix(name), "")

    def every(self, name: str) -> set[str]:
        """Each content type that an entry states for ``name``."""
        return self._all.get("/" + name.lower(), set()) | self._all.get(_suffix(name), set())


def _check_types(types: _Types, names: list[str], main: str | None, problems: _Problems) -> None:
    """The content type of the main document, then of every part."""
    present = {n.lower(): n for n in names}
    if main is None or main.lower() not in present:
        problems.add("not_a_presentation", detail="the file names no main document")
    else:
        main_type = types.of(main)
        if any("macroenabled" in kind.lower() for kind in types.every(main)):
            problems.add("macro_enabled", present[main.lower()])
        elif main_type != PRESENTATION_CONTENT_TYPE:
            problems.add("not_a_presentation", present[main.lower()], main_type[:120])
    for name in names:
        for kind in sorted(types.every(name)):
            problem = _content_type_problem(kind)
            if problem is not None:
                problems.add(problem, name)


def _read_xml(
    zf: zipfile.ZipFile, info: zipfile.ZipInfo, limits: TemplateLimits, problems: _Problems
) -> bytes | None:
    """The bytes of an XML part that is small enough, intact, UTF-8 and has no document
    type; else ``None`` with the problem added."""
    name = info.orig_filename
    if info.file_size > limits.max_xml_part:
        problems.add("xml_too_large", name, f"{info.file_size:,} bytes")
        return None
    raw, ok = _read_member(zf, info, keep=True)
    if not ok:
        problems.add("zip_structure", name, "a part does not match its checksum")
        return None
    bad = _check_xml(raw)
    if bad is not None:
        problems.add(bad, name)
        return None
    return raw


def _is_xml_type(content_type: str) -> bool:
    kind = content_type.split(";", 1)[0].strip().lower()
    return kind.endswith("+xml") or kind in ("application/xml", "text/xml")


def _starts_as_xml(head: bytes) -> bool:
    # any markup, with or without an XML declaration (no picture or font format starts so)
    return head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<")


def _inspect_pptx(data: bytes, limits: TemplateLimits, problems: _Problems) -> tuple[int, int]:
    if data.startswith(b"%PDF-"):
        problems.add("wrong_format")
        return 0, 0
    if not data.startswith(_LOCAL_SIGNATURE):
        # zipfile would search the whole file for an archive; a package starts with one
        try:
            hidden = zipfile.is_zipfile(io.BytesIO(data))
        except (OSError, ValueError):  # pragma: no cover - is_zipfile catches these itself
            hidden = False
        problems.add(
            "zip_structure" if hidden else "not_a_zip",
            detail="there are bytes before the first entry" if hidden else None,
        )
        return 0, 0
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError, struct.error):
        problems.add("not_a_zip")
        return 0, 0
    with zf:
        files, total = _scan_directory(data, zf, limits, problems)
        members = len(zf.infolist())
        if problems.has(_STOP_READING):
            return members, total
        names = [info.orig_filename for info in files]
        present = frozenset(name.lower() for name in names)
        scan = _Scan(zf, limits, problems)
        # the list of content types first: it says which parts a document library parses as
        # XML, whatever their names are
        listed = next((i for i in files if i.orig_filename == _CONTENT_TYPES), None)
        types: _Types | None = None
        if listed is None:
            problems.add("not_a_presentation", detail="the file has no list of content types")
        else:
            root = scan.tree(listed)
            types = _Types(root) if root is not None else None
        known = types if types is not None else _Types(None)
        # then the relationships: the reading of a part needs to know what each id names
        main: str | None = None
        rels: dict[str, dict[str, bool]] = {}
        for info in files:
            name = info.orig_filename
            if not name.lower().endswith(".rels"):
                continue
            root = scan.tree(info)
            if root is None:
                continue
            found, ids = _check_rels(name, root, present, problems)
            main = found if found is not None else main
            folder, _, base = name.rpartition("/")
            rels["/".join([*folder.split("/")[:-1], base[: -len(".rels")]])] = ids
        for info in files:
            name = info.orig_filename
            lower = name.lower()
            if name != _CONTENT_TYPES:
                by_name = _name_problem(lower)
                if by_name is not None:
                    problems.add(by_name, name)
            if name == _CONTENT_TYPES or lower.endswith(".rels"):
                continue
            is_xml = lower.endswith(_XML_SUFFIXES) or any(map(_is_xml_type, known.every(name)))
            if not is_xml:
                head, ok = _read_member(zf, info, keep=False)
                if not ok:
                    problems.add("zip_structure", name, "a part does not match its checksum")
                elif head.startswith(_OLE_MAGIC):
                    problems.add("embedded_object", name)
                elif head.startswith(_ARCHIVE_MAGIC):
                    problems.add("nested_archive", name)
                if not ok or not _starts_as_xml(head):
                    continue
            scan.part(info, rels.get(name, {}))
        if scan.layouts > limits.max_slide_layouts:
            problems.add("too_many_layouts", detail=f"{scan.layouts:,} slide layouts")
        if scan.masters > limits.max_slide_masters:
            problems.add("too_many_masters", detail=f"{scan.masters:,} slide masters")
        if types is not None:
            _check_types(types, names, main, problems)
        return members, total


class _Scan:
    """The reading of the XML parts of one package: the elements of all parts are counted
    together, and the reading stops when the limit is passed."""

    def __init__(self, zf: zipfile.ZipFile, limits: TemplateLimits, problems: _Problems) -> None:
        self._zf, self._limits, self._problems = zf, limits, problems
        self._left = limits.max_xml_elements
        self.layouts = 0
        self.masters = 0

    def _read(self, info: zipfile.ZipInfo, rels: dict[str, bool] | None) -> bytes | None:
        """The bytes of the part when its reading found no problem."""
        name = info.orig_filename
        raw = _read_xml(self._zf, info, self._limits, self._problems)
        if raw is None or self._left < 0:
            return None  # refused, or the limit of elements is passed already
        found = _scan_xml(raw, self._left, rels)
        self._left -= found.elements
        if found.problem == "too_many_elements":
            self._left = -1
            self._problems.add(
                "too_many_elements", detail=f"more than {self._limits.max_xml_elements:,}"
            )
            return None
        if found.problem is not None:
            self._problems.add(found.problem, name, found.detail)
            return None
        if found.root in _LAYOUT_ROOTS:
            self._count(name, found)
        return raw

    def _count(self, name: str, found: _PartScan) -> None:
        if found.root == "sldLayout":
            self.layouts += 1
        else:
            self.masters += 1
        if found.placeholders > self._limits.max_layout_placeholders:
            self._problems.add(
                "too_many_placeholders", name, f"{found.placeholders:,} placeholders"
            )
        if found.shapes > self._limits.max_layout_shapes:
            self._problems.add("too_many_shapes", name, f"{found.shapes:,} shapes")

    def part(self, info: zipfile.ZipInfo, rels: dict[str, bool]) -> None:
        """Read a part that a document library parses as XML."""
        self._read(info, rels)

    def tree(self, info: zipfile.ZipInfo) -> ElementTree.Element | None:
        """The root element of the list of content types or of a relationships part (small
        parts that this module needs as a tree), read first like every part."""
        raw = self._read(info, None)
        if raw is None:
            return None
        root = _parse(raw)
        if root is None:
            self._problems.add("xml_malformed", info.orig_filename)
        return root


# ===================================================================================== PDF

_PDF_OBJECT_STREAM_MAX: Final = 16 * 1024 * 1024
_PDF_UNPACKED_MAX: Final = 64 * 1024 * 1024
_PDF_PAGE_MIN_PT: Final = 72.0
_PDF_PAGE_MAX_PT: Final = 14_400.0
# a PDF name ends at white space or at one of the delimiters ( ) < > [ ] { } / %
_NAME_END: Final = rb"(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])"
_PDF_ACTIVE: Final = re.compile(
    rb"/(?:JavaScript|JS|OpenAction|AA|Launch|GoToR|SubmitForm)" + _NAME_END
)
_PDF_EMBEDDED: Final = re.compile(
    rb"/(?:EmbeddedFiles|EmbeddedFile|Filespec|RichMedia)" + _NAME_END
)
_PDF_EXTERNAL: Final = re.compile(rb"/(?:FFilter|FDecodeParms)" + _NAME_END)
_PDF_FORM: Final = re.compile(rb"/XFA" + _NAME_END)
_PDF_ENCRYPT: Final = re.compile(rb"/Encrypt" + _NAME_END)
_PDF_PAGE: Final = re.compile(rb"/Type\s*/Page" + _NAME_END)
_PDF_MEDIA_BOX: Final = re.compile(
    rb"/MediaBox\s*\[\s*(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s*\]"
)
_PDF_STREAM: Final = re.compile(rb">>\s*stream\r?\n")
_PDF_OBJECT_STREAM: Final = re.compile(rb"/(?:ObjStm|First)" + _NAME_END)
_PDF_FLATE_ONLY: Final = re.compile(
    rb"/Filter\s*(?:/FlateDecode" + _NAME_END + rb"|\[\s*/FlateDecode\s*\])"
)
_PDF_FILTER: Final = re.compile(rb"/(?:Filter|DecodeParms|DP)" + _NAME_END)
_PDF_HEX: Final = re.compile(rb"#([0-9A-Fa-f]{2})")
_PDF_START: Final = re.compile(rb"startxref\s+(\d{1,12})\s+%%EOF")
_PDF_OBJECT_AT: Final = re.compile(rb"\s*(?:xref|\d+\s+\d+\s+obj)")
_PDF_OBJECT_HEAD: Final = re.compile(rb"\d+\s+\d+\s+obj\b")


def _plain_names(region: bytes) -> bytes:
    """``region`` with the ``#xx`` escapes of its names decoded (``/J#53`` is ``/JS``)."""
    if b"#" not in region:
        return region
    return _PDF_HEX.sub(lambda m: bytes([int(m.group(1), 16)]), region)


def _pdf_regions(data: bytes, problems: _Problems) -> list[bytes]:
    """The parts of the file that hold objects: everything outside stream data, and the
    unpacked content of each object stream."""
    regions: list[bytes] = []
    pos = 0
    unpacked = 0
    for m in _PDF_STREAM.finditer(data):
        if m.start() < pos:
            continue  # inside the data of the stream before
        regions.append(data[pos : m.end()])
        end = data.find(b"endstream", m.end())
        if end < 0:
            problems.add("pdf_structure", detail="a stream has no end")
            end = len(data)
        head_at = data.rfind(b"obj", pos, m.start())
        head = _plain_names(data[max(head_at, pos, m.start() - 8192) : m.start() + 2])
        if _PDF_OBJECT_STREAM.search(head):
            body = data[m.end() : end]
            if _PDF_FILTER.search(head):
                extra = _PDF_FILTER.findall(head)
                if len(extra) != 1 or not _PDF_FLATE_ONLY.search(head):
                    problems.add("pdf_structure", detail="an object stream cannot be read")
                    body = b""
                else:
                    try:
                        unpacker = zlib.decompressobj()
                        body = unpacker.decompress(body, _PDF_OBJECT_STREAM_MAX + 1)
                    except zlib.error:
                        problems.add("pdf_structure", detail="an object stream is damaged")
                        body = b""
            unpacked += len(body)
            if len(body) > _PDF_OBJECT_STREAM_MAX or unpacked > _PDF_UNPACKED_MAX:
                problems.add("pdf_structure", detail="an object stream is too large")
                body = b""
            regions.append(body)
        elif _PDF_OBJECT_HEAD.search(data, m.end(), end):
            # the start of an object inside "stream data": a reader that follows the
            # offsets reads objects there, so this scan reads them too
            regions.append(data[m.end() : end])
        pos = end
    regions.append(data[pos:])
    return regions


def _inspect_pdf(data: bytes, limits: TemplateLimits, problems: _Problems) -> int:
    if not data.startswith(b"%PDF-"):
        problems.add("wrong_format" if data.startswith(_LOCAL_SIGNATURE) else "not_a_pdf")
        return 0
    starts = _PDF_START.findall(data[-2048:])
    if not starts:
        problems.add("pdf_structure", detail="the file has no end marker")
    else:
        at = int(starts[-1])
        table = data[at : at + 64] if at < len(data) else b""
        if not _PDF_OBJECT_AT.match(table):
            problems.add("pdf_structure", detail="the cross-reference offset points nowhere")
        elif table.lstrip().startswith(b"xref") and data.find(b"trailer", at) < 0:
            problems.add("pdf_structure", detail="the cross-reference table has no trailer")
    pages = 0
    boxes: list[tuple[float, float]] = []
    for raw in _pdf_regions(data, problems):
        region = _plain_names(raw)
        if _PDF_ENCRYPT.search(region):
            problems.add("pdf_encrypted")
        found = _PDF_ACTIVE.search(region)
        if found:
            problems.add("pdf_active_content", detail=found.group(0).decode("latin-1"))
        found = _PDF_EMBEDDED.search(region)
        if found:
            problems.add("pdf_embedded_file", detail=found.group(0).decode("latin-1"))
        found = _PDF_EXTERNAL.search(region)
        if found:
            problems.add("pdf_external_content", detail=found.group(0).decode("latin-1"))
        if _PDF_FORM.search(region):
            problems.add("pdf_form")
        pages += len(_PDF_PAGE.findall(region))
        for box in _PDF_MEDIA_BOX.findall(region):
            try:
                x0, y0, x1, y1 = (float(v) for v in box)
            except ValueError:
                continue
            boxes.append((abs(x1 - x0), abs(y1 - y0)))
    if not 1 <= pages <= limits.max_pdf_pages:
        problems.add("pdf_page_count", detail=f"{pages:,} pages")
    if any(not _PDF_PAGE_MIN_PT <= side <= _PDF_PAGE_MAX_PT for box in boxes for side in box):
        problems.add("pdf_page_size")
    elif len(boxes) == pages and any(
        abs(w - boxes[0][0]) > 1 or abs(h - boxes[0][1]) > 1 for w, h in boxes
    ):
        # every page states its own size (none is inherited), so the sizes can be compared
        # here; inherited and rotated sizes are compared in stage 2
        problems.add("pdf_page_size")
    return pages
