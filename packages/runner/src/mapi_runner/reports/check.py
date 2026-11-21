"""The whole check of an uploaded report template, in order: stage 1 (the standard library,
on the bytes), then stage 2 (the document libraries), then a sample report on the checked
copy. A later step runs only when the one before found no problem, so a file that stage 1
refuses is never opened by python-pptx, pypdf or Pillow."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from mapi_spec.reports import (
    PdfOptions,
    ReportFormat,
    StoredTemplateRef,
    TemplateInspection,
    TemplateLimits,
    TemplateProblem,
    template_normalized_output,
    template_refusal,
    template_sample_output,
)

from mapi_runner.reports import template
from mapi_runner.template_inspect import Stage1, inspect_template, inspect_template_bytes

__all__ = ["CheckedTemplate", "check_template", "check_template_file"]


@dataclass(frozen=True, slots=True)
class CheckedTemplate:
    """The inspection of a template and, when it has no problem, its checked copy and the
    sample report made with it."""

    inspection: TemplateInspection
    normalized: bytes | None = None
    sample: bytes | None = None


def _refused(
    found: Stage1, problems: list[TemplateProblem], stage2: template.Stage2 | None = None
) -> CheckedTemplate:
    return CheckedTemplate(
        TemplateInspection(
            ok=False,
            format=found.format,
            sha256=found.sha256,
            size_bytes=found.size_bytes,
            members=found.members,
            uncompressed_bytes=found.uncompressed_bytes,
            pages=stage2.pages if stage2 is not None else found.pages,
            warnings=stage2.warnings if stage2 is not None else [],
            problems=problems,
        )
    )


def _sample(fmt: ReportFormat, normalized: bytes, pdf: PdfOptions | None) -> bytes:
    from mapi_runner.reports.render import render_report
    from mapi_runner.reports.sample import sample_charts, sample_job

    ref = StoredTemplateRef(
        template_id="sample", format=fmt, sha256="sha256:" + hashlib.sha256(normalized).hexdigest()
    )
    data, _result = render_report(sample_job(fmt, ref, pdf), sample_charts(), normalized)
    return data


def _after_stage1(
    data: bytes,
    found: Stage1,
    limits: TemplateLimits,
    pdf: PdfOptions | None,
    sample: bool,
) -> CheckedTemplate:
    if not found.ok:
        return _refused(found, list(found.problems))
    inspect = template.inspect_pptx if found.format == "pptx" else template.inspect_pdf
    stage2 = inspect(data, limits)
    if stage2.problems or stage2.normalized is None:
        return _refused(found, stage2.problems, stage2)
    normalized = stage2.normalized

    def unusable(detail: str) -> CheckedTemplate:
        problem = TemplateProblem(
            code="template_unusable",
            message=template_refusal("template_unusable", limits),
            detail=detail,
        )
        return _refused(found, [problem], stage2)

    # the checked copy is what every export reads: it must pass the first check itself
    again = inspect_template_bytes(normalized, fmt=found.format, limits=limits)
    if not again.ok:
        return unusable(f"the checked copy was refused: {again.problems[0].code}")
    made: bytes | None = None
    if sample:
        try:
            made = _sample(found.format, normalized, pdf)
        except Exception as exc:  # a template the exporter cannot use is not accepted
            return unusable(f"the sample report failed: {type(exc).__name__}")
    inspection = TemplateInspection(
        ok=True,
        format=found.format,
        sha256=found.sha256,
        size_bytes=found.size_bytes,
        members=found.members,
        uncompressed_bytes=found.uncompressed_bytes,
        pages=stage2.pages,
        width_pt=stage2.width_pt,
        height_pt=stage2.height_pt,
        layouts=stage2.layouts,
        warnings=stage2.warnings,
        normalized=template_normalized_output(found.format),
        normalized_sha256="sha256:" + hashlib.sha256(normalized).hexdigest(),
        sample=template_sample_output(found.format) if made is not None else None,
    )
    return CheckedTemplate(inspection, normalized, made)


def check_template(
    data: bytes,
    *,
    fmt: ReportFormat,
    limits: TemplateLimits | None = None,
    expected_sha256: str | None = None,
    pdf: PdfOptions | None = None,
    sample: bool = True,
) -> CheckedTemplate:
    """Check the template ``data`` (stage 1, stage 2, sample report)."""
    lim = limits if limits is not None else TemplateLimits()
    found = inspect_template_bytes(data, fmt=fmt, limits=lim, expected_sha256=expected_sha256)
    return _after_stage1(data, found, lim, pdf, sample)


def check_template_file(
    path: Path,
    *,
    fmt: ReportFormat,
    limits: TemplateLimits | None = None,
    expected_sha256: str | None = None,
    pdf: PdfOptions | None = None,
    sample: bool = True,
) -> CheckedTemplate:
    """As :func:`check_template`, for a file. A file over the size limit is refused without
    being read into memory."""
    lim = limits if limits is not None else TemplateLimits()
    if path.stat().st_size > lim.max_bytes:
        found = inspect_template(path, fmt=fmt, limits=lim)
        return _refused(found, list(found.problems))
    return check_template(
        path.read_bytes(),
        fmt=fmt,
        limits=lim,
        expected_sha256=expected_sha256,
        pdf=pdf,
        sample=sample,
    )
