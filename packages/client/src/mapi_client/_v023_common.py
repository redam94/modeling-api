"""Pure helpers of the v0.23 report calls shared by the sync and async clients: the request
bodies (an upload ticket, an export) and when a template check or an export has ended. No
I/O here."""

from __future__ import annotations

import base64
import re
from collections.abc import Mapping
from typing import Any, Final

from mapi_spec.api import ReportExport, ReportExportRequest, ReportTemplate
from mapi_spec.api import ReportTemplateUploadRequest as UploadRequest
from mapi_spec.reports import (
    BUILTIN_TEMPLATE_NAMES,
    REPORT_TEMPLATE_ID_RE,
    BuiltinTemplateRef,
    PdfOptions,
    ReportChartImage,
    ReportFormat,
    UploadedTemplateChoice,
)

__all__ = [
    "TemplateChoice",
    "export_body",
    "report_done",
    "template_checked",
    "template_choice",
    "upload_body",
]

TemplateChoice = str | BuiltinTemplateRef | UploadedTemplateChoice
"""A template of an export: the name of a built-in one (``"light"``, ``"midnight"``), the
id of an uploaded one (``rtp_...``), or the DTO of either."""

_CHECKING: Final = frozenset({"uploading", "checking"})
_TEMPLATE_ID: Final = re.compile(REPORT_TEMPLATE_ID_RE)


def template_choice(template: TemplateChoice) -> BuiltinTemplateRef | UploadedTemplateChoice:
    if not isinstance(template, str):
        return template
    if template in BUILTIN_TEMPLATE_NAMES:
        return BuiltinTemplateRef.model_validate({"name": template})
    if not _TEMPLATE_ID.fullmatch(template):
        names = ", ".join(BUILTIN_TEMPLATE_NAMES)
        raise ValueError(f"not a built-in template ({names}) or a template id (rtp_...)")
    return UploadedTemplateChoice(template_id=template)


def export_body(
    format: ReportFormat, template: TemplateChoice, images: Mapping[str, bytes] | None
) -> ReportExportRequest:
    """The body of an export. ``images`` maps the id of a chart to a PNG picture of it (for
    a chart the platform cannot draw itself). A picture must be for an interactive (Plotly)
    chart that is in the report; the API refuses any other id with 422."""
    pictures = [
        ReportChartImage(plot_id=plot_id, png_base64=base64.b64encode(png).decode("ascii"))
        for plot_id, png in (images or {}).items()
    ]
    return ReportExportRequest(format=format, template=template_choice(template), images=pictures)


def upload_body(
    name: str, format: ReportFormat, size_bytes: int, pdf: PdfOptions | Mapping[str, Any] | None
) -> UploadRequest:
    options = PdfOptions() if pdf is None else PdfOptions.model_validate(pdf)
    return UploadRequest(name=name, format=format, size_bytes=size_bytes, pdf=options)


def template_checked(template: ReportTemplate) -> bool:
    """The check of the template ended: it is ``ready``, ``refused`` or ``failed``."""
    return template.state not in _CHECKING


def report_done(report: ReportExport) -> bool:
    """The export ended: it is ``ready``, ``failed`` or ``expired``."""
    return report.state != "running"
