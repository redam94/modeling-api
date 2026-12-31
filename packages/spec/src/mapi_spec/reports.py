"""v0.23 report export: the contracts shared by the control plane and the runner.

A **report** is a results document of one model version, written as a PowerPoint file
(``pptx``) or a PDF file (``pdf``) by a sandboxed ``report`` run. A **report template** gives
the report its look: one of the built-in templates (:data:`BUILTIN_TEMPLATES`) or a file a
user uploaded, which a ``template_check`` run checks before anything else opens it.

The control plane never opens an upload and never imports the libraries that read or write
these files, so everything it needs is here, in pure Pydantic:

* the two job documents, :class:`TemplateCheckJob` and :class:`ReportJob`. A report job
  carries the whole text of the report (the control plane fills it from the model version)
  and names its run inputs (the plot documents, their pinned data, attached pictures, a
  stored template), so the run never calls back;
* the limits of an upload (:class:`TemplateLimits`) and of an export;
* the result documents: :class:`TemplateInspection` (``template/inspection.json``) and
  :class:`ReportResult` (``report/report.json``);
* one vocabulary of refusal codes (:data:`TemplateCheck`) with a plain sentence for each
  (:func:`template_refusal`), and one of the reasons a chart is not in a file
  (:data:`ChartOmitReason`, :func:`chart_omit_message`);
* the run input and output names;
* :func:`report_request_hash`, the key an export is reused by.

Template contract (PowerPoint): the layouts named in :data:`LAYOUT_NAMES`, else layouts
chosen by their placeholders, else text placed at default positions. A missing layout or
placeholder is a warning, never a refusal. Template contract (PDF): background pages only
(1 page: every page; 2: cover and content; 3: cover, content and closing), with the content
placed inside margins given in percent (:class:`PdfMargins`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal

from pydantic import AwareDatetime, Field, field_validator, model_validator

from mapi_spec._dto import EXAMPLE_TS, Id, RequestModel, ResponseModel, Sha256, dto_examples
from mapi_spec._types import StrictModel
from mapi_spec.capabilities import Diagnostic
from mapi_spec.errors import Problem
from mapi_spec.loader import spec_hash
from mapi_spec.scorecard import Scorecard
from mapi_spec.storage import SEGMENT_RE, SignedPut
from mapi_spec.text_safety import normalize_untrusted_text

__all__ = [
    "BUILTIN_TEMPLATES",
    "BUILTIN_TEMPLATE_NAMES",
    "CHART_LEFT_OUT_MESSAGE",
    "CHART_OMIT_MESSAGES",
    "LAYOUT_NAMES",
    "MAX_REPORT_ATTACHED_BYTES",
    "MAX_REPORT_BYTES",
    "MAX_REPORT_CHARTS",
    "MAX_REPORT_CHART_PIXELS",
    "MAX_REPORT_CHART_PNG_BYTES",
    "MAX_REPORT_INPUTS",
    "MAX_REPORT_JOB_BYTES",
    "MAX_REPORT_METRICS",
    "MAX_REPORT_NARRATIVE_POINTS",
    "MAX_TEMPLATES_PER_PROJECT",
    "NARRATIVE_AI_NOTICE",
    "REPORT_CHART_INPUT_PREFIX",
    "REPORT_CONTENT_TYPES",
    "REPORT_EXPORTS_PER_USER_PER_DAY",
    "REPORT_EXPORT_BODY_MAX_BYTES",
    "REPORT_EXPORT_TTL_DAYS",
    "REPORT_ID_RE",
    "REPORT_PLOTS_INPUT",
    "REPORT_RENDERER_VERSION",
    "REPORT_RESULT_OUTPUT",
    "REPORT_TEMPLATE_ID_RE",
    "REPORT_TEMPLATE_UPLOAD_TTL_SECONDS",
    "SUMMARY_LAYOUT_NAME",
    "TEMPLATE_INPUT",
    "TEMPLATE_INSPECTION_OUTPUT",
    "TEMPLATE_REFUSALS",
    "BuiltinTemplate",
    "BuiltinTemplateName",
    "BuiltinTemplateRef",
    "ChartOmitReason",
    "ChartOutcomeReason",
    "PdfMargins",
    "PdfOptions",
    "ReportAudience",
    "ReportChart",
    "ReportChartImage",
    "ReportChartNote",
    "ReportChartOutcome",
    "ReportContent",
    "ReportExport",
    "ReportExportRequest",
    "ReportExportState",
    "ReportFormat",
    "ReportJob",
    "ReportLayoutRole",
    "ReportLength",
    "ReportMethod",
    "ReportMetric",
    "ReportNarrative",
    "ReportNarrativeSource",
    "ReportResult",
    "ReportTemplate",
    "ReportTemplateChoice",
    "ReportTemplateCreate",
    "ReportTemplateRef",
    "ReportTemplateState",
    "ReportTemplateUploadRequest",
    "ReportTemplateUploadTicket",
    "StoredTemplateRef",
    "TemplateCheck",
    "TemplateCheckJob",
    "TemplateInspection",
    "TemplateLayout",
    "TemplateLimits",
    "TemplateProblem",
    "TemplateWarning",
    "TemplateWarningCode",
    "TextTone",
    "UploadedTemplateChoice",
    "builtin_template",
    "chart_omit_message",
    "report_chart_data_input",
    "report_chart_image_input",
    "report_output",
    "report_request_hash",
    "template_normalized_output",
    "template_refusal",
    "template_sample_output",
]

_MIB: Final = 1024 * 1024

REPORT_RENDERER_VERSION: Final = "0.24.1"
"""The version of the report layout, hashed with each request (:func:`report_request_hash`):
an export from before a change of the layout is not reused. Change it when the runner
changes what a report looks like. ``0.24.0``: a report carries a narrative
(:class:`ReportNarrative`). ``0.24.1``: cards, metric tiles and the appendix."""

ReportFormat = Literal["pptx", "pdf"]
TextTone = Literal["dark", "light"]
"""The colour of the text a PDF report draws: ``dark`` text for a light background,
``light`` text for a dark background."""
ReportLayoutRole = Literal["cover", "section", "content", "closing"]

LAYOUT_NAMES: Final[Mapping[ReportLayoutRole, str]] = {
    "cover": "MAPI Cover",
    "section": "MAPI Section",
    "content": "MAPI Content",
    "closing": "MAPI Closing",
}
"""The slide layout names a PowerPoint template is looked up by first."""
SUMMARY_LAYOUT_NAME: Final = "MAPI Summary"
"""v0.24: an optional fifth layout. The summary page of a report (the narrative's summary)
uses the layout of this name when a template has one, and the content layout when it has
none. A template never needs it, and its absence is not a warning."""

# ----------------------------------------------------------------------------------- limits

MAX_REPORT_CHARTS: Final = 24
"""Charts in one report, one per page. The control plane names the charts it leaves out in
``ReportJob.charts_left_out``; the runner never cuts the list."""
MAX_REPORT_METRICS: Final = 6
MAX_REPORT_NARRATIVE_POINTS: Final = 5
"""Most summary points, and most recommendations, of a report's narrative."""
"""Metrics on the "Key numbers" page (the first ones of ``ReportContent.metrics``)."""
MAX_REPORT_INPUTS: Final = 200
"""Run inputs of one report (pinned plot data, attached pictures, the template): a run takes
at most 256 inputs."""
MAX_REPORT_CHART_PNG_BYTES: Final = 8 * _MIB
"""The size of one attached chart picture (a PNG the web app made of a Plotly chart)."""
MAX_REPORT_CHART_PIXELS: Final = 16_000_000
"""The pixel count of one attached chart picture, checked from its header before it is
decoded."""
MAX_REPORT_BYTES: Final = 50 * _MIB
"""The size of an exported file."""
MAX_TEMPLATES_PER_PROJECT: Final = 20
REPORT_EXPORTS_PER_USER_PER_DAY: Final = 30
REPORT_EXPORT_TTL_DAYS: Final = 30


class TemplateLimits(StrictModel):
    """Limits the ``template_check`` run applies to an uploaded template (the job carries
    the effective values; the defaults are the platform defaults)."""

    max_bytes: int = Field(20 * _MIB, ge=1, description="The uploaded file")
    max_uncompressed: int = Field(100 * _MIB, ge=1, description="Every part, unpacked")
    max_member: int = Field(30 * _MIB, ge=1, description="One part, unpacked")
    max_members: int = Field(1000, ge=1)
    max_ratio: int = Field(100, ge=1, description="Unpacked size over packed size")
    max_xml_part: int = Field(8 * _MIB, ge=1, description="One XML part")
    max_xml_elements: int = Field(
        2_000_000, ge=1, description="The elements of all XML parts together"
    )
    max_slide_masters: int = Field(20, ge=1)
    max_slide_layouts: int = Field(200, ge=1)
    max_layout_placeholders: int = Field(
        100, ge=1, description="The placeholders of one slide layout or slide master"
    )
    max_layout_shapes: int = Field(
        500, ge=1, description="The shapes of one slide layout or slide master"
    )
    max_image_pixels: int = Field(40_000_000, ge=1, description="One picture")
    max_pdf_pages: int = Field(10, ge=1, le=100)
    max_pdf_stream: int = Field(
        64 * _MIB, ge=1, description="One picture or drawing of a PDF file, unpacked"
    )
    max_pdf_unpacked: int = Field(
        256 * _MIB, ge=1, description="All pictures and drawings of a PDF file, unpacked"
    )
    max_depth: int = Field(16, ge=1)
    max_path: int = Field(255, ge=1)


# ------------------------------------------------------------------------------ object names

TEMPLATE_INPUT: Final = "template"
"""The run input of both kinds: the uploaded file (``template_check``) or the checked copy of
a stored template (``report``)."""
TEMPLATE_INSPECTION_OUTPUT: Final = "template/inspection.json"
"""``template_check`` output: a :class:`TemplateInspection`."""
REPORT_RESULT_OUTPUT: Final = "report/report.json"
"""``report`` output: a :class:`ReportResult`."""
REPORT_CHART_INPUT_PREFIX: Final = "chart."
REPORT_PLOTS_INPUT: Final = "plots"
"""``report`` input: a JSON list of the sanitized PlotSpecs of the charts the run draws (the
same document and the same input name as the ``plots.json`` of a ``render`` run)."""
MAX_REPORT_JOB_BYTES: Final = 2 * _MIB
"""The size of a report job document as JSON. It is stored with the run and sent to the
runner in its bootstrap document, so the plot documents are a run input, not a part of it."""


def template_normalized_output(fmt: ReportFormat) -> str:
    """``template/template.<format>``: the checked copy a ``template_check`` run writes when
    the template has no problem (the only copy an export ever reads)."""
    return f"template/template.{fmt}"


def template_sample_output(fmt: ReportFormat) -> str:
    """``template/sample.<format>``: a sample report made with the checked template."""
    return f"template/sample.{fmt}"


def report_output(fmt: ReportFormat) -> str:
    """``report/report.<format>``: the exported file."""
    return f"report/report.{fmt}"


def _chart_index(chart: int) -> int:
    if not 0 <= chart < MAX_REPORT_CHARTS:
        raise ValueError(f"a report holds at most {MAX_REPORT_CHARTS} charts")
    return chart


def report_chart_data_input(chart: int, index: int) -> str:
    """The run input of the ``index``-th pinned dataset of chart number ``chart``:
    ``chart.<chart>.plotdata.<index>``. The plot document itself keeps ``plotdata.<index>``
    as the dataset path, as in a ``render`` run; the prefix keeps the charts apart."""
    if not 0 <= index < 64:
        raise ValueError("a plot has at most 64 datasets")
    return f"{REPORT_CHART_INPUT_PREFIX}{_chart_index(chart)}.plotdata.{index}"


def report_chart_image_input(chart: int) -> str:
    """The run input of the attached picture of chart number ``chart``: ``chart.<chart>.png``."""
    return f"{REPORT_CHART_INPUT_PREFIX}{_chart_index(chart)}.png"


# ------------------------------------------------------------------------ built-in templates

BuiltinTemplateName = Literal["light", "midnight"]


class BuiltinTemplate(StrictModel):
    """A template that ships with the platform (its files are in the runner package)."""

    name: BuiltinTemplateName
    title: str = Field(..., max_length=64)
    description: str = Field(..., max_length=300)
    text_tone: TextTone
    margin_percent: float = Field(5.0, ge=0, le=40)


BUILTIN_TEMPLATES: Final[tuple[BuiltinTemplate, ...]] = (
    BuiltinTemplate(
        name="light",
        title="Light",
        description="Dark text on a light grey ground, with fine blue and orange line art.",
        text_tone="dark",
    ),
    BuiltinTemplate(
        name="midnight",
        title="Midnight",
        description="Light text on a black ground, with fine orange and blue line art.",
        text_tone="light",
    ),
)
BUILTIN_TEMPLATE_NAMES: Final[tuple[str, ...]] = tuple(t.name for t in BUILTIN_TEMPLATES)


def builtin_template(name: str) -> BuiltinTemplate:
    """The built-in template called ``name`` (``KeyError`` when there is none)."""
    for template in BUILTIN_TEMPLATES:
        if template.name == name:
            return template
    raise KeyError(name)


# ----------------------------------------------------------------------- template inspection

TemplateCheck = Literal[
    # the upload itself
    "sha_mismatch",
    "wrong_format",
    "file_too_large",
    # the archive of a PowerPoint file
    "not_a_zip",
    "too_many_files",
    "expands_too_much",
    "part_too_large",
    "compression_ratio",
    "compression_method",
    "encrypted",
    "zip64",
    "duplicate_name",
    "case_collision",
    "path_unsafe",
    "special_member",
    "nested_archive",
    "zip_structure",
    # what a PowerPoint file holds
    "not_a_presentation",
    "macro_enabled",
    "macro_project",
    "embedded_object",
    "activex_control",
    "custom_ui",
    "audio_video",
    "external_link",
    "missing_part",
    "program_action",
    "svg_active_content",
    # the XML parts
    "xml_too_large",
    "xml_encoding",
    "xml_doctype",
    "xml_malformed",
    "too_many_elements",
    "too_many_masters",
    "too_many_layouts",
    "too_many_placeholders",
    "too_many_shapes",
    # found when the file is opened (stage 2)
    "image_too_large",
    "template_unreadable",
    "template_unusable",
    # a PDF file
    "not_a_pdf",
    "pdf_structure",
    "pdf_encrypted",
    "pdf_active_content",
    "pdf_embedded_file",
    "pdf_external_content",
    "pdf_part_too_large",
    "pdf_form",
    "pdf_page_count",
    "pdf_page_size",
]
"""Why a template is refused. One vocabulary for both stages of the check."""

_SAVE_AGAIN: Final = "Save the file again from PowerPoint, Keynote or Google Slides."
_UPLOAD_AGAIN: Final = "Then upload the file again."

TEMPLATE_REFUSALS: Final[Mapping[TemplateCheck, str]] = {
    "sha_mismatch": "The file changed after the upload. Upload it again.",
    "wrong_format": "The file is not the type of file that its name shows. Upload a "
    "PowerPoint file (.pptx) or a PDF file (.pdf).",
    "file_too_large": "The file is larger than {max_mb} MB. Make the pictures in it smaller. "
    f"{_UPLOAD_AGAIN}",
    "not_a_zip": "The file is not a PowerPoint file, or it is damaged. Save it again as a "
    "PowerPoint presentation (.pptx).",
    "too_many_files": "The file contains more than {max_members} parts. Remove the slides, "
    "layouts and pictures that the template does not need.",
    "expands_too_much": "The file becomes larger than {max_uncompressed_mb} MB when a program "
    "opens it. Make the pictures in it smaller.",
    "part_too_large": "One part of the file is larger than {max_member_mb} MB. Make the "
    "largest picture smaller.",
    "compression_ratio": "A part of the file is more than {max_ratio} times larger than its "
    f"compressed size. Dangerous files hide their size this way. {_SAVE_AGAIN}",
    "compression_method": "The file uses a type of compression that presentation programs do "
    f"not use. {_SAVE_AGAIN}",
    "encrypted": f"The file has a password. Remove the password. {_UPLOAD_AGAIN}",
    "zip64": "The file uses a format for very large files. A template does not need this "
    f"format. {_SAVE_AGAIN}",
    "duplicate_name": f"The file contains two parts with the same name. {_SAVE_AGAIN}",
    "case_collision": "The file contains two parts with names that are different only in "
    f"their capital letters. {_SAVE_AGAIN}",
    "path_unsafe": "A part of the file has a name that points to a location outside the "
    f"file. {_SAVE_AGAIN}",
    "special_member": f"The file contains a link or a device, not a usual part. {_SAVE_AGAIN}",
    "nested_archive": "The file contains a second compressed file. Remove the embedded "
    f"file. {_UPLOAD_AGAIN}",
    "zip_structure": f"The file is damaged, or a person changed it by hand. {_SAVE_AGAIN}",
    "not_a_presentation": "The file is not a PowerPoint presentation. Save it as a PowerPoint "
    "presentation (.pptx). Do not save it as a template (.potx) or a show (.ppsx).",
    "macro_enabled": "The file is a presentation with macros (.pptm, .potm or .ppsm). Save it "
    "as a PowerPoint presentation (.pptx) without macros.",
    "macro_project": "The file contains macros. Remove the macros. Then save the file as a "
    "PowerPoint presentation (.pptx).",
    "embedded_object": "The file contains an embedded document or object, for example a "
    f"spreadsheet. Replace it with a picture. {_UPLOAD_AGAIN}",
    "activex_control": f"The file contains an ActiveX control. Remove the control. {_UPLOAD_AGAIN}",
    "custom_ui": "The file changes the PowerPoint ribbon. Remove the add-in parts. "
    f"{_UPLOAD_AGAIN}",
    "audio_video": "The file contains sound or video. Remove the sound and the video. A "
    "report template contains only pictures and text.",
    "external_link": "The file gets a picture or other content from a location outside the "
    f"file. Embed the picture in the file. Do not link to it. {_UPLOAD_AGAIN}",
    "missing_part": "The file refers to a part that it does not contain, for example a "
    f"picture. {_SAVE_AGAIN}",
    "program_action": "A shape in the file starts a program or a macro when a person clicks "
    f"it. Remove the action from the shape. {_UPLOAD_AGAIN}",
    "svg_active_content": "An SVG picture in the file contains a script, or it gets content "
    f"from a location outside the file. Replace it with a PNG picture. {_UPLOAD_AGAIN}",
    "xml_too_large": "A text part of the file is larger than {max_xml_mb} MB. Remove the "
    "slides and layouts that the template does not need.",
    "xml_encoding": f"A part of the file is not UTF-8 text. {_SAVE_AGAIN}",
    "xml_doctype": "A part of the file contains a document type or an entity declaration. "
    f"Presentation programs do not write these. {_SAVE_AGAIN}",
    "xml_malformed": f"A part of the file is not correct XML. {_SAVE_AGAIN}",
    "too_many_elements": "The text parts of the file have more than {max_xml_elements} "
    "elements together. Remove the slides and layouts that the template does not need.",
    "too_many_masters": "The file has more than {max_slide_masters} slide masters. Delete the "
    f"slide masters that the template does not need. {_UPLOAD_AGAIN}",
    "too_many_layouts": "The file has more than {max_slide_layouts} slide layouts. Delete the "
    f"slide layouts that the template does not need. {_UPLOAD_AGAIN}",
    "too_many_placeholders": "A slide layout or a slide master has more than "
    "{max_layout_placeholders} placeholders. Delete the placeholders that it does not need. "
    f"{_UPLOAD_AGAIN}",
    "too_many_shapes": "A slide layout or a slide master has more than {max_layout_shapes} "
    "shapes. Delete shapes from it, or replace a group of shapes with one picture. "
    f"{_UPLOAD_AGAIN}",
    "image_too_large": "A picture in the file has more than {max_megapixels} million pixels. "
    "Make the picture smaller. A slide background needs only 1920 by 1080 pixels.",
    "template_unreadable": "The platform cannot open the file. Open the file in the program "
    f"that made it. Save it again. {_UPLOAD_AGAIN}",
    "template_unusable": "The platform cannot make a sample report with this file. Start "
    "from one of the sample templates in the guide.",
    "not_a_pdf": "The file is not a PDF file. Export your background pages as a PDF file. "
    f"{_UPLOAD_AGAIN}",
    "pdf_structure": "The PDF file is not complete, or it is damaged. Export it again from "
    "the program that made it.",
    "pdf_encrypted": "The PDF file has a password or restrictions. Export it again without "
    "protection.",
    "pdf_active_content": "The PDF file contains a script or an action that starts when the "
    "file opens. Export it again as a PDF file without scripts or actions.",
    "pdf_embedded_file": "The PDF file contains attached files or media. Export it again as "
    "a PDF file without attachments.",
    "pdf_external_content": "The PDF file gets content from a location outside the file. "
    "Export it again with all pictures and pages inside the file.",
    "pdf_part_too_large": "A picture or a drawing in the PDF file is larger than "
    "{max_pdf_stream_mb} MB when a program opens it, or the platform cannot measure it. All "
    "pictures and drawings together can have a maximum of {max_pdf_unpacked_mb} MB. Make the "
    "pictures smaller. Then export the file again.",
    "pdf_form": "The PDF file contains a form. Export it again as a PDF file without form fields.",
    "pdf_page_count": "The PDF file must have between 1 and {max_pdf_pages} pages. Use 1 page "
    "as the background of all pages. Use 2 pages for a cover and a content page. Use 3 pages "
    "to add a closing page.",
    "pdf_page_size": "The pages of the PDF file do not all have the same size, or the size "
    "of a page is not permitted. A page must be between 1 inch and 200 inches on each side. "
    "Make all pages the same size. Then export the file again.",
}
"""The plain sentence of each refusal (``{...}`` fields are filled from the limits by
:func:`template_refusal`). The guide and the upload dialog show these words."""


def template_refusal(code: TemplateCheck, limits: TemplateLimits | None = None) -> str:
    """The plain sentence of ``code``, with the numbers of ``limits`` (default limits when
    ``None``)."""
    lim = limits if limits is not None else TemplateLimits()
    return TEMPLATE_REFUSALS[code].format(
        max_mb=f"{lim.max_bytes // _MIB:,}",
        max_members=f"{lim.max_members:,}",
        max_uncompressed_mb=f"{lim.max_uncompressed // _MIB:,}",
        max_member_mb=f"{lim.max_member // _MIB:,}",
        max_ratio=f"{lim.max_ratio:,}",
        max_xml_mb=f"{lim.max_xml_part // _MIB:,}",
        max_xml_elements=f"{lim.max_xml_elements:,}",
        max_slide_masters=f"{lim.max_slide_masters:,}",
        max_slide_layouts=f"{lim.max_slide_layouts:,}",
        max_layout_placeholders=f"{lim.max_layout_placeholders:,}",
        max_layout_shapes=f"{lim.max_layout_shapes:,}",
        max_megapixels=f"{lim.max_image_pixels // 1_000_000:,}",
        max_pdf_pages=f"{lim.max_pdf_pages:,}",
        max_pdf_stream_mb=f"{lim.max_pdf_stream // _MIB:,}",
        max_pdf_unpacked_mb=f"{lim.max_pdf_unpacked // _MIB:,}",
    )


def _clean(max_len: int) -> Any:
    """A ``mode="before"`` validator body that normalizes untrusted text to ``max_len``
    characters (anything that is not a string is left for the type check to refuse)."""

    def check(v: Any) -> Any:
        return normalize_untrusted_text(v, max_len=max_len) if isinstance(v, str) else v

    return check


class TemplateProblem(StrictModel):
    """One reason a template is refused. ``message`` is platform-authored (the sentence of
    :func:`template_refusal`); ``path`` is the part of the file concerned (untrusted,
    normalized) and ``detail`` a short platform-authored fact (a count, a size)."""

    code: TemplateCheck
    message: str = Field(..., max_length=500)
    path: str | None = Field(None, max_length=255)
    detail: str | None = Field(None, max_length=200)

    _path = field_validator("path", mode="before")(_clean(255))
    _detail = field_validator("detail", mode="before")(_clean(200))


TemplateWarningCode = Literal[
    "layout_by_placeholders",
    "layout_fallback",
    "placeholder_missing",
    "slides_removed",
    "extra_pages",
    "picture_not_checked",
]


class TemplateWarning(StrictModel):
    """Something the user should know about a template that is accepted (``message`` is
    platform-authored plain text; names from the file inside it are normalized)."""

    code: TemplateWarningCode
    message: str = Field(..., max_length=500)

    _message = field_validator("message", mode="before")(_clean(500))


class TemplateLayout(StrictModel):
    """How one role of a report is drawn with a PowerPoint template."""

    role: ReportLayoutRole
    layout: str | None = Field(None, max_length=128, description="The layout used")
    found_by: Literal["name", "placeholders", "fallback"]
    placeholders: list[str] = Field(
        default_factory=list,
        max_length=16,
        description="The placeholders the report fills: title, subtitle, body, picture, "
        "table, footer, date, slide_number",
    )

    _layout = field_validator("layout", mode="before")(_clean(128))


class TemplateInspection(StrictModel):
    """``template/inspection.json``: what the ``template_check`` run found (``ok`` = no
    problem). A refused template is still a successful run."""

    ok: bool
    format: ReportFormat
    sha256: Sha256 = Field(..., description="Of the uploaded file")
    size_bytes: int = Field(..., ge=0)
    members: int = Field(0, ge=0, description="Parts of a PowerPoint file")
    uncompressed_bytes: int = Field(0, ge=0)
    pages: int = Field(0, ge=0, description="Pages of a PDF file; slides of a PowerPoint file")
    width_pt: float | None = Field(None, gt=0, description="Slide or page width in points")
    height_pt: float | None = Field(None, gt=0)
    layouts: list[TemplateLayout] = Field(default_factory=list, max_length=4)
    warnings: list[TemplateWarning] = Field(default_factory=list, max_length=100)
    problems: list[TemplateProblem] = Field(default_factory=list, max_length=200)
    normalized: str | None = Field(None, max_length=64, description="The checked copy's output")
    normalized_sha256: Sha256 | None = None
    sample: str | None = Field(None, max_length=64, description="The sample report's output")

    @model_validator(mode="after")
    def _ok(self) -> TemplateInspection:
        if self.ok and self.problems:
            raise ValueError("an inspection with problems is not ok")
        if not self.ok and not self.problems:
            raise ValueError("a refused template names at least one problem")
        if not self.ok and (self.normalized is not None or self.sample is not None):
            raise ValueError("a refused template has no checked copy and no sample")
        return self


# -------------------------------------------------------------------------------- job: check


class PdfMargins(StrictModel):
    """The space kept free around the content of a PDF report, in percent of the page."""

    top: float = Field(10.0, ge=0, le=40)
    right: float = Field(10.0, ge=0, le=40)
    bottom: float = Field(10.0, ge=0, le=40)
    left: float = Field(10.0, ge=0, le=40)


class PdfOptions(StrictModel):
    """How a PDF report is placed on the background pages of its template."""

    margins: PdfMargins = Field(default_factory=PdfMargins)
    text_tone: TextTone = "dark"


class TemplateCheckJob(StrictModel):
    """A ``template_check`` run: check the uploaded file (input ``template``) in two stages.
    Stage 1 reads the bytes with the standard library only; stage 2 opens the file with the
    document libraries, and runs only when stage 1 found no problem. Outputs:
    ``template/inspection.json`` and, when there is no problem, the checked copy and a sample
    report (``pdf``: how a PDF template is placed in the sample)."""

    kind: Literal["template_check"] = "template_check"
    template_id: str = Field(..., pattern=SEGMENT_RE)
    format: ReportFormat
    expected_sha256: Sha256 = Field(..., description="The sha256 the control plane stored")
    limits: TemplateLimits = Field(default_factory=TemplateLimits)
    pdf: PdfOptions = Field(default_factory=PdfOptions)
    sample: bool = Field(True, description="Also write a sample report")


# ------------------------------------------------------------------------------- job: report

ChartOmitReason = Literal[
    "no_image",
    "unsafe",
    "too_large",
    "renderer_missing",
    "render_failed",
    "image_invalid",
    "data_missing",
]
"""Why a chart is a note in the file and not a picture."""

CHART_OMIT_MESSAGES: Final[Mapping[ChartOmitReason, str]] = {
    "no_image": "This chart is interactive, and the export did not include a picture of it. "
    "Open the model in the app to see the chart.",
    "unsafe": "This chart is not in the file because it gets content from a location "
    "outside the platform.",
    "too_large": "This chart is too large to put in a file. Open the model in the app to see "
    "the chart.",
    "renderer_missing": "The platform cannot draw this type of chart into a file. Open the "
    "model in the app to see the chart.",
    "render_failed": "The platform could not draw this chart. Open the model in the app to "
    "see the chart.",
    "image_invalid": "The platform could not read the picture of this chart. Export the "
    "report again.",
    "data_missing": "The platform no longer has the data of this chart.",
}


def chart_omit_message(reason: ChartOmitReason) -> str:
    """The plain sentence a report shows in place of a chart it could not draw."""
    return CHART_OMIT_MESSAGES[reason]


ChartOutcomeReason = Literal[
    "no_image",
    "unsafe",
    "too_large",
    "renderer_missing",
    "render_failed",
    "image_invalid",
    "data_missing",
    "left_out",
]
"""Why a chart of the job is not a picture in the file: every :data:`ChartOmitReason` (the
chart is a note page), and ``left_out`` (v0.24): the narrative of the report left the chart
out by choice, so it has no page and the Caveats page names it. ``left_out`` is a result
only: a job never gives it as the reason of a chart."""

CHART_LEFT_OUT_MESSAGE: Final = (
    "This chart was left out of the report by choice. Open the model in the app to see the chart."
)
"""What the result of a report says about a chart that its narrative left out."""

NARRATIVE_AI_NOTICE: Final = (
    "Written with an AI model. Check the numbers against the pages that follow."
)
"""The line on the summary page of a report whose narrative a language model wrote
(``ReportNarrative.source == "assistant"``). A narrative of the template has no such line."""


class ReportChart(StrictModel):
    """One chart of a report, in report order.

    ``source`` says where its picture comes from:

    * ``spec``: the runner draws the plot whose ``id`` is this chart's ``id`` in the run
      input :data:`REPORT_PLOTS_INPUT` (a JSON list of sanitized Vega-Lite PlotSpecs that
      the control plane writes, as for a ``render`` run). The plot documents are an input
      and not a part of this job, because a job document must stay small. Each ``data_ref``
      dataset of the plot has the path ``plotdata.<n>`` with ``n`` below ``data_inputs``,
      and is the run input :func:`report_chart_data_input` of this chart;
    * ``image``: a PNG picture is attached as the run input
      :func:`report_chart_image_input` (the web app drew a Plotly chart, decision D1);
    * ``none``: there is no picture, for ``reason``.

    A chart the runner cannot draw becomes a visible note with its reason. It is never left
    out of the file."""

    id: str = Field(..., pattern=r"^[A-Za-z0-9_.\-]{1,128}$")
    title: str = Field(..., max_length=300)
    caption: str | None = Field(None, max_length=4000)
    persona: Literal["guided", "expert", "both"] = "both"
    kind: Literal["vega-lite", "plotly"]
    source: Literal["spec", "image", "none"]
    data_inputs: int = Field(
        0, ge=0, le=64, description="Pinned datasets of the plot: plotdata.0 to plotdata.<n-1>"
    )
    reason: ChartOmitReason | None = None

    _title = field_validator("title", mode="before")(_clean(300))
    _caption = field_validator("caption", mode="before")(_clean(4000))

    @model_validator(mode="after")
    def _source(self) -> ReportChart:
        if (self.source == "none") != (self.reason is not None):
            raise ValueError("a chart has a reason exactly when its source is 'none'")
        if self.source != "spec" and self.data_inputs:
            raise ValueError("only a chart that is drawn from a plot has pinned datasets")
        return self


class ReportMetric(StrictModel):
    """One number of the "Key numbers" page. ``text`` is the value as the reader should see
    it (``"12.4%"``); without it the runner formats ``value``."""

    name: str = Field(..., max_length=64)
    label: str | None = Field(None, max_length=120, description="The plain name")
    value: float | None = None
    text: str | None = Field(None, max_length=64)
    description: str | None = Field(None, max_length=300, description="What it means")

    _name = field_validator("name", mode="before")(_clean(64))
    _label = field_validator("label", mode="before")(_clean(120))
    _text = field_validator("text", mode="before")(_clean(64))
    _description = field_validator("description", mode="before")(_clean(300))


class ReportMethod(StrictModel):
    """The "Method notes" page."""

    family: str | None = Field(None, max_length=200, description="The model family")
    inference: str | None = Field(None, max_length=200, description="How it was fitted")
    fitted_at: str | None = Field(None, max_length=64, description="The fit date, as shown")
    spec_hash: str | None = Field(None, max_length=80)
    notes: list[str] = Field(default_factory=list, max_length=20)

    _family = field_validator("family", mode="before")(_clean(200))
    _inference = field_validator("inference", mode="before")(_clean(200))
    _fitted_at = field_validator("fitted_at", mode="before")(_clean(64))
    _spec_hash = field_validator("spec_hash", mode="before")(_clean(80))

    @field_validator("notes", mode="before")
    @classmethod
    def _notes(cls, v: Any) -> Any:
        if isinstance(v, list):
            return [
                normalize_untrusted_text(x, max_len=1000) if isinstance(x, str) else x for x in v
            ]
        return v


_CHART_ID_RE: Final = r"^[A-Za-z0-9_.\-]{1,128}$"
_POINT_CHARS: Final = 400
_FINDING_CHARS: Final = 200

ReportAudience = Literal["business", "analyst"]
"""Who a report's narrative is written for: ``business`` (plain words, what it means and what
to do) or ``analyst`` (the same, with the method and the numbers named)."""
ReportLength = Literal["executive", "full"]
"""``executive``: the summary and the few charts that matter. ``full``: every chart."""
ReportNarrativeSource = Literal["template", "assistant"]
"""Who wrote a narrative: the deterministic writer, or a language model (the report then says
that it was written with an AI model)."""


def _clean_each(max_len: int) -> Any:
    """As :func:`_clean`, for each text of a list."""

    def check(v: Any) -> Any:
        if isinstance(v, list):
            return [
                normalize_untrusted_text(x, max_len=max_len) if isinstance(x, str) else x for x in v
            ]
        return v

    return check


class ReportChartNote(StrictModel):
    """What one chart shows, for a business reader: ``finding`` is the chart's title in the
    report (a sentence that states the finding) and ``so_what`` is what it means for the
    reader."""

    chart_id: str = Field(..., pattern=_CHART_ID_RE)
    finding: str = Field(..., min_length=1, max_length=_FINDING_CHARS)
    so_what: str | None = Field(None, min_length=1, max_length=_POINT_CHARS)

    _finding = field_validator("finding", mode="before")(_clean(_FINDING_CHARS))
    _so_what = field_validator("so_what", mode="before")(_clean(_POINT_CHARS))


class ReportNarrative(StrictModel):
    """The words of a report that tell its story: a summary, a finding and a "so what" for
    each chart, the order of the charts, the charts to leave out and recommendations.

    The deterministic writer and a language model fill the same fields, and one renderer
    draws both (``source`` says who wrote it). A chart id is the ``id`` of a chart of the
    report. ``order`` lists charts in reading order (a chart it does not name keeps its place
    after them); ``leave_out`` lists charts the file does not show. Each list names a chart
    at most once, and no chart is in both ``order`` and ``leave_out``. Every text is cut to
    its limit and cleaned of control characters; the run draws it as plain text."""

    audience: ReportAudience = "business"
    length: ReportLength = "full"
    summary: list[Annotated[str, Field(min_length=1, max_length=_POINT_CHARS)]] = Field(
        default_factory=list, max_length=MAX_REPORT_NARRATIVE_POINTS
    )
    chart_notes: list[ReportChartNote] = Field(default_factory=list, max_length=MAX_REPORT_CHARTS)
    order: list[Annotated[str, Field(pattern=_CHART_ID_RE)]] = Field(
        default_factory=list, max_length=MAX_REPORT_CHARTS
    )
    leave_out: list[Annotated[str, Field(pattern=_CHART_ID_RE)]] = Field(
        default_factory=list, max_length=MAX_REPORT_CHARTS
    )
    recommendations: list[Annotated[str, Field(min_length=1, max_length=_POINT_CHARS)]] = Field(
        default_factory=list, max_length=MAX_REPORT_NARRATIVE_POINTS
    )
    source: ReportNarrativeSource

    model_config = dto_examples(
        {
            "audience": "business",
            "length": "executive",
            "summary": [
                "Sales grew 4% in the last quarter, and TV explains most of the growth.",
                "The model's checks passed, so you can plan with these numbers.",
            ],
            "chart_notes": [
                {
                    "chart_id": "contribution_by_channel",
                    "finding": "TV adds the most sales",
                    "so_what": "Moving budget away from TV costs more sales than any other cut.",
                }
            ],
            "order": ["contribution_by_channel", "response_curves"],
            "leave_out": ["trace"],
            "recommendations": ["Keep the TV budget and test a higher search budget."],
            "source": "template",
        }
    )

    _summary = field_validator("summary", mode="before")(_clean_each(_POINT_CHARS))
    _recommendations = field_validator("recommendations", mode="before")(_clean_each(_POINT_CHARS))

    @model_validator(mode="after")
    def _once(self) -> ReportNarrative:
        for name, ids in (
            ("chart_notes", [note.chart_id for note in self.chart_notes]),
            ("order", self.order),
            ("leave_out", self.leave_out),
        ):
            if len(set(ids)) != len(ids):
                raise ValueError(f"{name} names each chart at most once")
        if set(self.order) & set(self.leave_out):
            raise ValueError("a chart is in 'order' or in 'leave_out', not in both")
        return self

    def chart_ids(self) -> set[str]:
        """Every chart this narrative names."""
        return {note.chart_id for note in self.chart_notes} | set(self.order) | set(self.leave_out)


class ReportContent(StrictModel):
    """Everything a report says that is not a chart. The control plane fills it from the
    model version (``scorecard``, ``diagnostics`` and ``metrics`` as stored), so the run
    reads nothing else."""

    title: str = Field(..., min_length=1, max_length=200)
    subtitle: str | None = Field(None, max_length=300)
    model_ref: str = Field(..., max_length=200, examples=["sales-mmm v3"])
    data_description: str | None = Field(None, max_length=500)
    date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="The date on the cover. The run never reads the clock, so one request "
        "always gives the same file",
    )
    headline: str | None = Field(
        None, max_length=500, description="Default: a plain sentence about the scorecard"
    )
    scorecard: Scorecard | None = None
    metrics: list[ReportMetric] = Field(
        default_factory=list,
        max_length=MAX_REPORT_METRICS,
        description="The numbers of the 'Key numbers' page, in order. Every one is shown: "
        "the control plane picks them",
    )
    diagnostics: list[Diagnostic] = Field(
        default_factory=list,
        max_length=500,
        description="What the fit reported. Shown only when the model has no scorecard: a "
        "scorecard is the same findings, rolled up",
    )
    method: ReportMethod = Field(default_factory=ReportMethod)
    closing_note: str | None = Field(None, max_length=500)
    narrative: ReportNarrative | None = Field(
        None,
        description="v0.24: the story of the report. A content without one says what it "
        "said before, and its JSON is unchanged (the field is left out of a dump)",
        exclude_if=lambda v: v is None,
    )

    _title = field_validator("title", mode="before")(_clean(200))
    _subtitle = field_validator("subtitle", mode="before")(_clean(300))
    _model_ref = field_validator("model_ref", mode="before")(_clean(200))
    _data = field_validator("data_description", mode="before")(_clean(500))
    _headline = field_validator("headline", mode="before")(_clean(500))
    _closing = field_validator("closing_note", mode="before")(_clean(500))


class BuiltinTemplateRef(StrictModel):
    """One of :data:`BUILTIN_TEMPLATES` (its files are in the runner image; no input)."""

    kind: Literal["builtin"] = "builtin"
    name: BuiltinTemplateName


class StoredTemplateRef(StrictModel):
    """An uploaded template: the run input ``template`` is its checked copy."""

    kind: Literal["stored"] = "stored"
    template_id: str = Field(..., pattern=SEGMENT_RE)
    format: ReportFormat
    sha256: Sha256 = Field(..., description="Of the checked copy (the run compares it)")


ReportTemplateRef = Annotated[BuiltinTemplateRef | StoredTemplateRef, Field(discriminator="kind")]


class ReportJob(StrictModel):
    """A ``report`` run: write the report of one model version as a PowerPoint or PDF file.

    Outputs: ``report/report.<format>`` and ``report/report.json`` (:class:`ReportResult`).
    Inputs: :meth:`input_names`. The job is at most :data:`MAX_REPORT_JOB_BYTES` of JSON.
    An uploaded PowerPoint template makes PowerPoint files and an uploaded PDF template
    makes PDF files; a built-in template makes both. ``pdf`` places
    a PDF report on its background pages (default: the built-in template's own values, or
    10 percent margins and dark text)."""

    kind: Literal["report"] = "report"
    format: ReportFormat
    template: ReportTemplateRef
    content: ReportContent
    charts: list[ReportChart] = Field(default_factory=list, max_length=MAX_REPORT_CHARTS)
    charts_left_out: list[str] = Field(
        default_factory=list,
        max_length=200,
        description="Titles of the charts over the limit of a report. The Caveats page names them",
    )
    pdf: PdfOptions | None = None

    @field_validator("charts_left_out", mode="before")
    @classmethod
    def _titles(cls, v: Any) -> Any:
        if isinstance(v, list):
            return [
                normalize_untrusted_text(x, max_len=300) if isinstance(x, str) else x for x in v
            ]
        return v

    @model_validator(mode="after")
    def _consistent(self) -> ReportJob:
        if isinstance(self.template, StoredTemplateRef) and self.template.format != self.format:
            raise ValueError(
                f"a {self.template.format} template makes {self.template.format} reports, "
                f"not {self.format} reports"
            )
        ids = [c.id for c in self.charts]
        if len(set(ids)) != len(ids):
            raise ValueError("chart ids must be unique")
        narrative = self.content.narrative
        if narrative is not None and (unknown := sorted(narrative.chart_ids() - set(ids))):
            raise ValueError(
                f"the narrative names charts that are not in the report: {unknown[:5]}"
            )
        if len(self.input_names()) > MAX_REPORT_INPUTS:
            raise ValueError(f"a report run takes at most {MAX_REPORT_INPUTS} inputs")
        if len(self.model_dump_json().encode("utf-8")) > MAX_REPORT_JOB_BYTES:
            raise ValueError(f"a report job is at most {MAX_REPORT_JOB_BYTES} bytes of JSON")
        return self

    def input_names(self) -> list[str]:
        """Every run input this job reads: the plot documents first (when a chart is drawn
        from one), then the inputs of each chart in order, then the template."""
        names: list[str] = []
        if any(chart.source == "spec" for chart in self.charts):
            names.append(REPORT_PLOTS_INPUT)
        for i, chart in enumerate(self.charts):
            if chart.source == "image":
                names.append(report_chart_image_input(i))
            names.extend(report_chart_data_input(i, n) for n in range(chart.data_inputs))
        if isinstance(self.template, StoredTemplateRef):
            names.append(TEMPLATE_INPUT)
        return names


# ---------------------------------------------------------------------------------- results


class ReportChartOutcome(StrictModel):
    """What became of one chart of the job: a picture (``drawn``), a visible note, or (v0.24,
    ``reason == "left_out"``) a line on the Caveats page because the narrative left it out."""

    id: str = Field(..., max_length=128)
    title: str = Field(..., max_length=300)
    drawn: bool
    reason: ChartOutcomeReason | None = None
    message: str | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def _why(self) -> ReportChartOutcome:
        if self.drawn == (self.reason is not None):
            raise ValueError("a chart is drawn, or it has the reason it is not")
        return self


class ReportResult(StrictModel):
    """``report/report.json``: what the ``report`` run wrote. ``charts`` has one entry for
    every chart of the job, in order."""

    format: ReportFormat
    pages: int = Field(..., ge=1, description="Slides or pages")
    size_bytes: int = Field(..., ge=1)
    sha256: Sha256
    charts: list[ReportChartOutcome] = Field(default_factory=list, max_length=MAX_REPORT_CHARTS)
    warnings: list[str] = Field(default_factory=list, max_length=100)
    renderer_version: str = Field(REPORT_RENDERER_VERSION, max_length=32)

    @property
    def drawn(self) -> int:
        return sum(1 for c in self.charts if c.drawn)

    @property
    def omitted(self) -> int:
        """Charts that are a note page with a reason (not the charts left out by choice)."""
        return sum(1 for c in self.charts if not c.drawn and c.reason != "left_out")

    @property
    def left_out(self) -> int:
        """Charts the narrative left out by choice (v0.24)."""
        return sum(1 for c in self.charts if c.reason == "left_out")


def report_request_hash(
    job: ReportJob,
    inputs: Mapping[str, str] | None = None,
    *,
    renderer_version: str = REPORT_RENDERER_VERSION,
) -> str:
    """The key an export is reused by: ``sha256:<hex>`` over the job, the identity of each
    pinned input (``inputs``: input name to a generation or digest) and the version of the
    report layout. The same request gives the same file, so an identical request can return
    the stored export."""
    return spec_hash(
        {
            "job": job.model_dump(mode="json"),
            "inputs": dict(sorted((inputs or {}).items())),
            "renderer_version": renderer_version,
        }
    )


# ==================================================================================== the API
# v0.23 REST DTOs (re-exported by mapi_spec.api; the endpoint table is V023_ENDPOINTS there).

REPORT_TEMPLATE_ID_RE: Final = r"^rtp_[0-9a-z]{26}$"
REPORT_ID_RE: Final = r"^rpt_[0-9a-z]{26}$"
MAX_REPORT_ATTACHED_BYTES: Final = 6 * _MIB
"""All chart pictures attached to one export request, decoded. A picture of a chart at
1600 pixels wide is about 0.1 to 0.5 MiB, so 24 pictures fit with room to spare."""
REPORT_EXPORT_BODY_MAX_BYTES: Final = 9 * _MIB
"""The JSON body of an export request (the attached pictures as base64, and the rest). The
API holds a body in memory before it knows who sends it, so this stays under the largest
body the API took before v0.23 (a score request, about 10 MiB)."""
REPORT_TEMPLATE_UPLOAD_TTL_SECONDS: Final = 3600
REPORT_CONTENT_TYPES: Final[Mapping[ReportFormat, str]] = {
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
}
"""The media type a template or a report of each format is uploaded and served with."""

ReportTemplateId = Annotated[
    str, Field(pattern=REPORT_TEMPLATE_ID_RE, examples=["rtp_01jbz3q2x8m9v7k5h4g3f2e1d1"])
]
ReportId = Annotated[str, Field(pattern=REPORT_ID_RE, examples=["rpt_01jbz3q2x8m9v7k5h4g3f2e1d1"])]

ReportTemplateState = Literal["uploading", "checking", "ready", "refused", "failed"]
"""``uploading``: a ticket was given and the file is not here yet. ``checking``: the
``template_check`` run works. ``ready``: the check found no problem; only now can an export
use the template. ``refused``: the check found problems (``inspection.problems`` says which).
``failed``: the check could not run; upload the file again."""
ReportExportState = Literal["running", "ready", "failed", "expired"]


class ReportTemplateUploadRequest(RequestModel):
    """``POST /v1/report-templates/uploads``: ask for a place to upload one template file.
    ``pdf`` says how a report is placed on a PDF template (ignored for PowerPoint)."""

    name: str = Field(..., min_length=1, max_length=120)
    format: ReportFormat
    size_bytes: int = Field(..., ge=1, description="The exact size of the file")
    pdf: PdfOptions = Field(default_factory=PdfOptions)

    _name = field_validator("name", mode="before")(_clean(120))

    model_config = dto_examples({"name": "Brand deck", "format": "pptx", "size_bytes": 482133})


class ReportTemplateUploadTicket(ResponseModel):
    """Where to PUT the file (send ``upload.headers`` as given), and the id to complete the
    upload with (``POST /v1/report-templates``)."""

    template_id: ReportTemplateId
    upload: SignedPut
    expires_at: AwareDatetime

    model_config = dto_examples(
        {
            "template_id": "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1",
            "upload": {
                "url": "https://storage.googleapis.com/mapi-quarantine/t/acme/report-templates/"
                "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1?X-Goog-Signature=abc",
                "name": "t/acme/report-templates/rtp_01jbz3q2x8m9v7k5h4g3f2e1d1",
                "expires_at": EXAMPLE_TS,
                "headers": {"x-goog-if-generation-match": "0"},
                "max_bytes": 482133,
            },
            "expires_at": EXAMPLE_TS,
        }
    )


class ReportTemplateCreate(RequestModel):
    """``POST /v1/report-templates``: the file is uploaded; start its check."""

    template_id: ReportTemplateId

    model_config = dto_examples({"template_id": "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1"})


class ReportTemplate(ResponseModel):
    """A report template: a built-in one (``builtin``, both formats, always ``ready``) or a
    file a project member uploaded (one format). ``inspection`` is what the check found: the
    layouts, the warnings and, for a refused file, the problems in plain words."""

    id: str = Field(..., max_length=64)
    name: str = Field(..., max_length=120)
    builtin: bool = False
    formats: list[ReportFormat] = Field(..., min_length=1, max_length=2)
    state: ReportTemplateState
    description: str | None = Field(None, max_length=300)
    pdf: PdfOptions | None = None
    size_bytes: int | None = Field(None, ge=0)
    check_run_id: Id | None = None
    inspection: TemplateInspection | None = None
    has_sample: bool = False
    created_by: str | None = Field(None, max_length=128)
    created_at: AwareDatetime | None = None

    model_config = dto_examples(
        {"id": "light", "name": "Light", "builtin": True, "formats": ["pptx", "pdf"],
         "state": "ready"},
        {"id": "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1", "name": "Brand deck", "formats": ["pptx"],
         "state": "checking", "size_bytes": 482133, "created_at": EXAMPLE_TS},
    )  # fmt: skip


class UploadedTemplateChoice(StrictModel):
    """An uploaded template of the project, by id (it must be ``ready``)."""

    kind: Literal["uploaded"] = "uploaded"
    template_id: ReportTemplateId


ReportTemplateChoice = Annotated[
    BuiltinTemplateRef | UploadedTemplateChoice, Field(discriminator="kind")
]

_PNG_B64_MAX: Final = 4 * ((min(MAX_REPORT_CHART_PNG_BYTES, MAX_REPORT_ATTACHED_BYTES) + 2) // 3)


class ReportChartImage(RequestModel):
    """A PNG picture of one chart of the model version, made by the caller (the web app
    draws an interactive chart and attaches it). ``plot_id`` must be an interactive (Plotly)
    chart of the model version that is in the report: a picture for another id is refused
    (``422``), not ignored. The platform never trusts the bytes: only the sandboxed run
    decodes them."""

    plot_id: str = Field(..., pattern=r"^[A-Za-z0-9_.\-]{1,128}$")
    png_base64: str = Field(
        ..., min_length=4, max_length=_PNG_B64_MAX, pattern=r"^[A-Za-z0-9+/]*={0,2}$"
    )


class ReportExportRequest(RequestModel):
    """``POST /v1/models/{model_id}/versions/{version}/reports``: export the report of a
    model version. ``images``: pictures of charts the platform cannot draw itself; a chart
    without one becomes a note in the file. A report holds the first 24 charts (charts for
    business readers first, then by id). A picture for a chart that is not one of them, for
    a chart the platform draws itself, or for an unknown id is refused with ``422``."""

    format: ReportFormat
    template: ReportTemplateChoice = Field(default_factory=lambda: BuiltinTemplateRef(name="light"))
    images: list[ReportChartImage] = Field(default_factory=list, max_length=MAX_REPORT_CHARTS)
    narrative: ReportNarrative | None = Field(
        None,
        description="v0.24: the narrative to draw, as the person read and changed it (from "
        "the report-narrative route). A chart id that is not a chart of the report is "
        "refused with 422. Without one, the platform writes the narrative of the template, "
        "so every report has a summary. The numbers of a narrative are checked when it is "
        "planned, not here: after a person changes the text, only its shape, its chart ids, "
        "its lengths and its characters are checked",
        exclude_if=lambda v: v is None,
    )

    model_config = dto_examples(
        {"format": "pptx", "template": {"kind": "builtin", "name": "midnight"}},
        {"format": "pdf",
         "template": {"kind": "uploaded", "template_id": "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1"}},
    )  # fmt: skip

    @model_validator(mode="after")
    def _images(self) -> ReportExportRequest:
        ids = [image.plot_id for image in self.images]
        if len(set(ids)) != len(ids):
            raise ValueError("attach at most one picture for each chart")
        if sum(len(image.png_base64) * 3 // 4 for image in self.images) > MAX_REPORT_ATTACHED_BYTES:
            raise ValueError(
                f"the attached pictures are larger than {MAX_REPORT_ATTACHED_BYTES} bytes"
            )
        return self


class ReportExport(ResponseModel):
    """An export of a report. ``ready``: download it from ``/v1/reports/{id}/download``
    until ``expires_at``. ``charts`` says, for each chart, whether it is a picture in the
    file or a note with its reason. ``reused``: an earlier export of the same request was
    returned and nothing ran."""

    id: ReportId
    state: ReportExportState
    format: ReportFormat
    template: ReportTemplateChoice
    model_id: Id
    model_name: str = Field(..., max_length=128)
    version: int = Field(..., ge=1)
    run_id: Id
    reused: bool = False
    filename: str = Field(..., max_length=160)
    pages: int | None = Field(None, ge=1)
    size_bytes: int | None = Field(None, ge=1)
    charts: list[ReportChartOutcome] = Field(default_factory=list, max_length=MAX_REPORT_CHARTS)
    charts_left_out: int = Field(0, ge=0, description="Charts over the limit of a report")
    problem: Problem | None = None
    created_by: str | None = Field(None, max_length=128)
    created_at: AwareDatetime
    expires_at: AwareDatetime

    model_config = dto_examples(
        {"id": "rpt_01jbz3q2x8m9v7k5h4g3f2e1d1", "state": "running", "format": "pptx",
         "template": {"kind": "builtin", "name": "light"},
         "model_id": "mdl_01jaf3q2x8m9v7k5h4g3f2e1d0", "model_name": "sales-mmm", "version": 3,
         "run_id": "run_01jaf3q2x8m9v7k5h4g3f2e1d0", "filename": "sales-mmm-v3-report.pptx",
         "created_at": EXAMPLE_TS, "expires_at": EXAMPLE_TS},
    )  # fmt: skip
