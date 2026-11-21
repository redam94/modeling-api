"""Request builders for ``mapi_spec.api.V023_ENDPOINTS`` (v0.23): report templates (the upload
ticket, the check, the list, one template, delete, the sample report) and the export of a
model version's report as a PowerPoint or PDF file.

Like the other builder modules they validate arguments before any request, encode paths and
return a :class:`~mapi_client._http.Call`. The sample report and the exported report answer
bytes (the file itself), not JSON.
"""

from __future__ import annotations

import re
from typing import Final

from mapi_spec.api import (
    ReportExport,
    ReportExportRequest,
    ReportTemplate,
    ReportTemplateCreate,
    ReportTemplateUploadRequest,
    ReportTemplateUploadTicket,
)
from mapi_spec.reports import REPORT_ID_RE
from pydantic import TypeAdapter

from mapi_client._calls import (
    _ACCEPTED_OR_REPLAY,
    _CREATED,
    _NO_CONTENT,
    _mv,
    parse_none,
)
from mapi_client._calls_m3 import V1, prefer_wait_headers
from mapi_client._calls_v017 import parse_bytes
from mapi_client._http import Call, dump, idempotency_headers, parse_adapter, parse_model, segment

__all__ = [
    "create_model_report",
    "create_report_template",
    "create_report_template_upload",
    "delete_report_template",
    "download_report",
    "get_report",
    "get_report_template",
    "list_report_templates",
    "preview_report_template",
]

_TEMPLATES: Final = f"{V1}/report-templates"
_REPORT_ID: Final = re.compile(REPORT_ID_RE)
_TEMPLATE_LIST: Final = TypeAdapter(list[ReportTemplate])


def _template(template_id: str) -> str:
    # a built-in template has a name for an id ("light"), an uploaded one an rtp_... id
    return f"{_TEMPLATES}/{segment(template_id)}"


def _report(report_id: str) -> str:
    if not _REPORT_ID.fullmatch(report_id):
        raise ValueError("not a report id (rpt_...)")
    return f"{V1}/reports/{segment(report_id)}"


# ================================================================================ templates


def create_report_template_upload(
    body: ReportTemplateUploadRequest,
) -> Call[ReportTemplateUploadTicket]:
    # every call gives a new ticket and a new template id: not safe to resend
    return Call(
        "POST",
        f"{_TEMPLATES}/uploads",
        parse_model(ReportTemplateUploadTicket),
        _CREATED,
        json=dump(body),
    )


def create_report_template(
    body: ReportTemplateCreate, idempotency_key: str | None = None
) -> Call[ReportTemplate]:
    # 202 with the template in state "checking"; 200 is accepted for a keyed replay
    return Call(
        "POST",
        _TEMPLATES,
        parse_model(ReportTemplate),
        _ACCEPTED_OR_REPLAY,
        json=dump(body),
        headers=idempotency_headers(idempotency_key),
    )


def list_report_templates() -> Call[list[ReportTemplate]]:
    # one answer, not pages: the built-in templates and at most 20 of the project
    return Call("GET", _TEMPLATES, parse_adapter(_TEMPLATE_LIST, "list of ReportTemplate"))


def get_report_template(template_id: str) -> Call[ReportTemplate]:
    return Call("GET", _template(template_id), parse_model(ReportTemplate))


def delete_report_template(template_id: str) -> Call[None]:
    return Call("DELETE", _template(template_id), parse_none, _NO_CONTENT)


def preview_report_template(template_id: str) -> Call[bytes]:
    # the sample report made with a ready template (.pptx or .pdf bytes)
    return Call("GET", f"{_template(template_id)}/preview", parse_bytes)


# ================================================================================== reports


def create_model_report(
    model_id: str,
    version: int,
    body: ReportExportRequest,
    *,
    wait: int | None,
    idempotency_key: str | None = None,
) -> Call[ReportExport]:
    # 200: the export is ready (within ``wait`` seconds, or an identical request was
    # exported before); 202: it still runs - poll get_report
    return Call(
        "POST",
        f"{_mv(model_id, version)}/reports",
        parse_model(ReportExport),
        _ACCEPTED_OR_REPLAY,
        json=dump(body),
        headers=prefer_wait_headers(wait, idempotency_key),
        server_wait=float(wait) if wait else None,
    )


def get_report(report_id: str) -> Call[ReportExport]:
    return Call("GET", _report(report_id), parse_model(ReportExport))


def download_report(report_id: str) -> Call[bytes]:
    # the exported file (.pptx or .pdf bytes), until the export expires
    return Call("GET", f"{_report(report_id)}/download", parse_bytes)
