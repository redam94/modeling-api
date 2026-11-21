"""A report job and the pictures of its charts to a file and its result document."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.reports import (
    MAX_REPORT_BYTES,
    BuiltinTemplateRef,
    PdfMargins,
    PdfOptions,
    ReportJob,
    ReportResult,
    builtin_template,
)

from mapi_runner.reports import builtin
from mapi_runner.reports.content import ChartResult, build_plan
from mapi_runner.reports.pdf_out import render_pdf
from mapi_runner.reports.pptx_out import render_pptx
from mapi_runner.template_inspect import inspect_template_bytes

__all__ = ["pdf_options", "render_report", "template_bytes"]


def pdf_options(job: ReportJob) -> PdfOptions:
    """How a PDF report of ``job`` is placed: the job's own options, else the values of its
    built-in template, else 10 percent margins and dark text."""
    if job.pdf is not None:
        return job.pdf
    if isinstance(job.template, BuiltinTemplateRef):
        info = builtin_template(job.template.name)
        m = info.margin_percent
        return PdfOptions(
            margins=PdfMargins(top=m, right=m, bottom=m, left=m), text_tone=info.text_tone
        )
    return PdfOptions()


def template_bytes(job: ReportJob, stored: bytes | None) -> bytes:
    """The template file of ``job``: a built-in one, or ``stored`` (the ``template`` input
    of a stored template). Either way the bytes pass stage 1 of the template check before a
    document library opens them, and a stored template must be the file the job names."""
    if isinstance(job.template, BuiltinTemplateRef):
        make = builtin.builtin_pptx if job.format == "pptx" else builtin.builtin_pdf
        data, expected = make(job.template.name), None
    elif stored is None:
        raise MapiError(
            "the report run has no 'template' input for its stored template",
            code=ErrorCode.SCHEMA_INVALID,
            pointer="/inputs/template",
        )
    else:
        data, expected = stored, job.template.sha256
    found = inspect_template_bytes(data, fmt=job.format, expected_sha256=expected)
    if not found.ok:
        problem = found.problems[0]
        raise MapiError(
            f"the report template was refused ({problem.code}): {problem.message}",
            code=ErrorCode.SCHEMA_INVALID,
            pointer="/template",
        )
    return data


def render_report(
    job: ReportJob, charts: Sequence[ChartResult], stored_template: bytes | None = None
) -> tuple[bytes, ReportResult]:
    """Write the report of ``job``. ``charts`` holds, for each chart of the job in order,
    its picture or the reason it has none; every one of them is in the file, as a picture or
    as a note, and in the result."""
    template = template_bytes(job, stored_template)
    plan = build_plan(job, charts)
    if job.format == "pptx":
        data, pages = render_pptx(template, plan)
    else:
        data, pages = render_pdf(template, plan, pdf_options(job))
    if len(data) > MAX_REPORT_BYTES:
        raise MapiError(
            f"The report is larger than {MAX_REPORT_BYTES // 1024**2} MB. Export it with "
            "fewer charts.",
            code=ErrorCode.PAYLOAD_TOO_LARGE,
        )
    result = ReportResult(
        format=job.format,
        pages=pages,
        size_bytes=len(data),
        sha256="sha256:" + hashlib.sha256(data).hexdigest(),
        charts=list(plan.charts),
    )
    return data, result
