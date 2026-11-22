"""Report templates and report exports (v0.23, ``mapi_spec.reports``).

**The control plane never opens a template, a report or an attached chart picture.** It
moves bytes and reads facts about objects (size, generation, SHA-256); the sandboxed
``template_check`` and ``report`` runs do everything else:

* an editor asks for an upload ticket (a signed PUT into the quarantine bucket), uploads
  the file and completes the upload. The server checks the declared format, the declared
  size against the object's size and the limit, hashes the object and queues a
  ``template_check`` run. The run decides: the finalizer stores its inspection and, for a
  template without problems, copies the checked copy and the sample report into the data
  bucket (``t/{tenant}/p/{project}/report-templates/{id}/``). Only a ``ready`` template can
  be used for an export; a refused one keeps its problems so the member sees why;
* an export builds the whole :class:`~mapi_spec.reports.ReportJob` from the model version
  (the run never calls back), with its narrative (v0.24: the one the request carries, else
  the template's, :mod:`mapi_server.services.report_narrative`), writes the plot documents
  as the ``plots`` run input, pins the
  bundle data each plot reads (``chart.<i>.plotdata.<n>``) and stores each attached picture
  as untrusted bytes (``chart.<i>.png``). The finalizer copies the file out of the run's
  scratch into the data bucket (``t/{tenant}/p/{project}/reports/{id}/``). An identical
  request of the same tenant and project returns the stored export: reuse is by
  :func:`~mapi_spec.reports.report_request_hash` over the job and the identity of every
  input, and only an export whose run succeeded completely is reused.

Every read and write is scoped to the caller's tenant and project; another project's or
tenant's id answers ``404`` like a missing one. A check or an export whose run ended without
a result is marked ``failed`` when it is next read (the run's own state is the truth), so
no dispatcher hook is needed.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from mapi_spec.api import new_id
from mapi_spec.assistant import (
    ASSISTANT_FALLBACK_CODES,
    AssistantFallback,
    ReportNarrativePlan,
    ReportNarrativeRequest,
)
from mapi_spec.audit import AuditAction
from mapi_spec.capabilities import Diagnostic
from mapi_spec.errors import ErrorCode, MapiError, Problem
from mapi_spec.executor import RunKind
from mapi_spec.glossary import model_term
from mapi_spec.loader import spec_hash
from mapi_spec.plots import DataRef, PlotSpec
from mapi_spec.reports import (
    BUILTIN_TEMPLATES,
    MAX_REPORT_BYTES,
    MAX_REPORT_CHART_PNG_BYTES,
    MAX_REPORT_CHARTS,
    MAX_REPORT_METRICS,
    REPORT_CONTENT_TYPES,
    REPORT_PLOTS_INPUT,
    REPORT_TEMPLATE_UPLOAD_TTL_SECONDS,
    TEMPLATE_INPUT,
    BuiltinTemplateRef,
    PdfMargins,
    PdfOptions,
    ReportContent,
    ReportExport,
    ReportExportRequest,
    ReportJob,
    ReportNarrative,
    ReportTemplate,
    ReportTemplateUploadRequest,
    ReportTemplateUploadTicket,
    StoredTemplateRef,
    TemplateCheckJob,
    TemplateInspection,
    TemplateLimits,
    UploadedTemplateChoice,
    builtin_template,
    report_chart_data_input,
    report_chart_image_input,
    report_request_hash,
)
from mapi_spec.resources import ResourceClass
from mapi_spec.run import Actor, RunState, RunTrigger
from mapi_spec.scorecard import PERCENT_METRICS, SCORECARD_CHECKS, Scorecard
from mapi_spec.storage import NotFound, SignedPut, check_segment, quarantine_key
from mapi_spec.tenancy import ResourceKind
from pydantic import JsonValue, TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from mapi_server.auth.request import RequestAuth
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.errors import Conflict, NotFoundError
from mapi_server.services.audit import write_audit
from mapi_server.services.bundles import BundleIntegrityError, verified_bundle_object
from mapi_server.services.datasets import admit_upload
from mapi_server.services.quotas import charge_egress
from mapi_server.services.report_narrative import (
    NO_USAGE,
    ChartFacts,
    NarrativeModelPath,
    assistant_candidate,
    check_edited,
    grounding_payloads,
    template_narrative,
    validate_candidate,
)
from mapi_server.services.runs import apply_transition, create_run, now
from mapi_server.services.runspec import StoredRef
from mapi_server.services.sharing import render_input_key
from mapi_server.services.submit import admit, fit_dataset_ref

__all__ = [
    "EXPORT_WINDOW",
    "LABEL_REPORT",
    "LABEL_TEMPLATE",
    "NarrativeInputs",
    "build_report_job",
    "complete_template_upload",
    "create_template_upload",
    "delete_template",
    "download_report",
    "expire_reports",
    "export_dto",
    "get_export",
    "get_template",
    "list_templates",
    "narrative_inputs",
    "plan_from_inputs",
    "plan_narrative",
    "report_key",
    "submit_export",
    "template_copy_key",
    "template_dto",
    "template_sample",
    "template_sample_key",
]

log = logging.getLogger(__name__)

LABEL_TEMPLATE: Final = "mapi.report_template"
LABEL_REPORT: Final = "mapi.report"
"""Run labels: the template a ``template_check`` run checks, the export a ``report`` run
writes (the finalizer finds the row by them, with a primary-key read)."""
EXPORT_WINDOW: Final = timedelta(hours=24)
HASH_CHUNK: Final = 4 * 1024 * 1024
_OPEN_STATES: Final = ("uploading", "checking", "ready")
"""The template states that count against the limit of a project (a refused or failed one
stays to show why, and is deleted by its owner)."""
_DIAGNOSTICS: Final = TypeAdapter(list[Diagnostic])
_DATASET_REF: Final = re.compile(r"^dataset://[^/]+/(?P<name>[^@]+)@v?(?P<version>\d+)$")
_FILE_SAFE: Final = re.compile(r"[^A-Za-z0-9._-]+")


# ===================================================================================== keys


def _project_prefix(tenant_id: str, project_id: str) -> str:
    return f"t/{check_segment(tenant_id, 'tenant_id')}/p/{check_segment(project_id, 'project_id')}"


def template_copy_key(tenant_id: str, project_id: str, template_id: str, fmt: str) -> str:
    """The checked copy of a template in the data bucket (the only copy an export reads)."""
    prefix = _project_prefix(tenant_id, project_id)
    return f"{prefix}/report-templates/{check_segment(template_id)}/template.{fmt}"


def template_sample_key(tenant_id: str, project_id: str, template_id: str, fmt: str) -> str:
    """The sample report of a ready template in the data bucket."""
    prefix = _project_prefix(tenant_id, project_id)
    return f"{prefix}/report-templates/{check_segment(template_id)}/sample.{fmt}"


def report_key(tenant_id: str, project_id: str, report_id: str, fmt: str) -> str:
    """An exported report in the data bucket."""
    prefix = _project_prefix(tenant_id, project_id)
    return f"{prefix}/reports/{check_segment(report_id)}/report.{fmt}"


def _image_key(tenant_id: str, run_id: str, chart: int) -> str:
    """Where an attached chart picture of a report run is stored (the runs bucket, outside
    every attempt prefix, as the ``plots.json`` of a render run)."""
    return (
        f"t/{check_segment(tenant_id, 'tenant_id')}/runs/{check_segment(run_id, 'run_id')}"
        f"/inputs/chart.{chart}.png"
    )


def _user(auth: RequestAuth) -> str:
    """The person a request acts for: the owner of an API token, not the token (the limit of
    exports in a day is one person's, however many tokens they hold)."""
    if auth.token is not None:
        return auth.token.owner_id
    return auth.principal_id or "unknown"


async def _audit(
    ctx: ServerContext,
    auth: RequestAuth,
    session: AsyncSession,
    action: AuditAction,
    kind: ResourceKind,
    resource_id: str,
    details: dict[str, Any],
) -> None:
    event = auth.audit(ctx, action, kind, resource_id=resource_id, details=details)
    await write_audit(ctx.db, [event], session=session)


# ================================================================================ templates


def _builtin_dtos() -> list[ReportTemplate]:
    return [
        ReportTemplate(
            id=t.name,
            name=t.title,
            builtin=True,
            formats=["pptx", "pdf"],
            state="ready",
            description=t.description,
            pdf=PdfOptions(
                margins=PdfMargins(
                    top=t.margin_percent,
                    right=t.margin_percent,
                    bottom=t.margin_percent,
                    left=t.margin_percent,
                ),
                text_tone=t.text_tone,
            ),
        )
        for t in BUILTIN_TEMPLATES
    ]


def template_dto(row: m.ReportTemplate) -> ReportTemplate:
    inspection = None
    if row.inspection is not None:
        with contextlib.suppress(ValidationError):  # written by the finalizer, validated there
            inspection = TemplateInspection.model_validate(row.inspection)
    return ReportTemplate(
        id=row.id,
        name=row.name,
        builtin=False,
        formats=[row.format],
        state=row.state,
        pdf=PdfOptions.model_validate(row.pdf) if row.format == "pdf" else None,
        size_bytes=row.size_bytes,
        check_run_id=row.check_run_id,
        inspection=inspection,
        has_sample=row.sample_object is not None,
        created_by=row.created_by,
        created_at=row.created_at,
    )


async def _template_row(
    session: AsyncSession, ctx: ServerContext, template_id: str
) -> m.ReportTemplate:
    """The uploaded template ``template_id`` of the caller's tenant and project (``404``
    for anything else, another project's and another tenant's included)."""
    scope = ctx.scope
    row = (
        await session.execute(
            select(m.ReportTemplate).where(
                m.ReportTemplate.id == template_id,
                m.ReportTemplate.tenant_id == scope.tenant_id,
                m.ReportTemplate.project_id == scope.project_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("report template", template_id)
    return row


async def _settle_template(
    session: AsyncSession, ctx: ServerContext, row: m.ReportTemplate
) -> None:
    """A template whose check run ended without a result did not pass: mark it ``failed``
    (the finalizer writes ``ready``/``refused`` in the transaction of a successful run) and
    delete its upload, which nothing will read again."""
    if row.state != "checking" or row.check_run_id is None:
        return
    run = await session.get(m.Run, row.check_run_id)
    if run is None or (RunState(run.state).terminal and run.state != RunState.SUCCEEDED.value):
        row.state = "failed"
        row.updated_at = now()
        await session.flush()
        with contextlib.suppress(Exception):  # housekeeping deletes it otherwise
            await ctx.store.delete(row.bucket, row.object_name)


async def list_templates(session: AsyncSession, ctx: ServerContext) -> list[ReportTemplate]:
    """The built-in templates, then the project's uploaded templates, newest first."""
    scope = ctx.scope
    rows = (
        await session.execute(
            select(m.ReportTemplate)
            .where(
                m.ReportTemplate.tenant_id == scope.tenant_id,
                m.ReportTemplate.project_id == scope.project_id,
            )
            .order_by(m.ReportTemplate.created_at.desc(), m.ReportTemplate.id.desc())
            .limit(200)
        )
    ).scalars()
    out = _builtin_dtos()
    for row in rows:
        await _settle_template(session, ctx, row)
        out.append(template_dto(row))
    return out


async def get_template(
    session: AsyncSession, ctx: ServerContext, template_id: str
) -> ReportTemplate:
    for dto in _builtin_dtos():
        if dto.id == template_id:
            return dto
    row = await _template_row(session, ctx, template_id)
    await _settle_template(session, ctx, row)
    return template_dto(row)


async def create_template_upload(
    session: AsyncSession,
    ctx: ServerContext,
    auth: RequestAuth,
    body: ReportTemplateUploadRequest,
) -> ReportTemplateUploadTicket:
    """A signed PUT for one template file. Refused before anything is stored: a file over
    the size limit (``PAYLOAD_TOO_LARGE``) and a project that already has its limit of
    templates (``QUOTA_EXCEEDED``); the tenant's storage quota applies as to any upload."""
    scope = ctx.scope
    cap = ctx.settings.report_template_max_bytes
    if body.size_bytes > cap:
        raise MapiError(
            f"A report template can be at most {cap // 1024**2} MB. Make the pictures in the "
            "file smaller.",
            code=ErrorCode.PAYLOAD_TOO_LARGE,
            pointer="/body/size_bytes",
        )
    count = (
        await session.execute(
            select(func.count()).where(
                m.ReportTemplate.tenant_id == scope.tenant_id,
                m.ReportTemplate.project_id == scope.project_id,
                m.ReportTemplate.state.in_(_OPEN_STATES),
            )
        )
    ).scalar_one()
    limit = ctx.settings.report_templates_per_project
    if int(count) >= limit:
        raise MapiError(
            f"This project has {limit} report templates, which is the maximum. Delete a "
            "template that you do not use.",
            code=ErrorCode.QUOTA_EXCEEDED,
        )
    await admit_upload(ctx, session, scope.tenant_id, body.size_bytes)
    template_id = new_id("rtp")
    name = quarantine_key(scope.tenant_id, template_id)
    signed: SignedPut = await ctx.store.sign_put(
        ctx.buckets.quarantine,
        name,
        expires_in=timedelta(seconds=REPORT_TEMPLATE_UPLOAD_TTL_SECONDS),
        content_type=REPORT_CONTENT_TYPES[body.format],
        max_bytes=body.size_bytes,
        if_generation_match=0,
    )
    session.add(
        m.ReportTemplate(
            id=template_id,
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            name=body.name,
            format=body.format,
            state="uploading",
            size_bytes=body.size_bytes,
            pdf=body.pdf.model_dump(mode="json"),
            bucket=ctx.buckets.quarantine,
            object_name=name,
            upload=signed.model_dump(mode="json"),
            upload_expires_at=signed.expires_at,
            created_by=_user(auth),
            created_at=now(),
            updated_at=now(),
        )
    )
    await session.flush()
    return ReportTemplateUploadTicket(
        template_id=template_id, upload=signed, expires_at=signed.expires_at
    )


async def _sha256(ctx: ServerContext, bucket: str, key: str, generation: int, size: int) -> str:
    """SHA-256 of one object generation, read in ranges (bytes only, never parsed)."""
    digest = hashlib.sha256()
    start = 0
    while start < size:
        end = min(start + HASH_CHUNK, size) - 1
        chunk = await ctx.store.get(bucket, key, generation=generation, byte_range=(start, end))
        if not chunk:
            break
        digest.update(chunk)
        start += len(chunk)
    if start != size:
        raise MapiError(
            "The uploaded file changed while it was read. Upload it again.",
            code=ErrorCode.INTEGRITY_FAILURE,
        )
    return "sha256:" + digest.hexdigest()


async def complete_template_upload(
    session: AsyncSession, ctx: ServerContext, auth: RequestAuth, template_id: str
) -> ReportTemplate:
    """The file is in quarantine: check its size, hash it and queue the ``template_check``
    run (state ``checking``). A template that is already past ``uploading`` is returned as
    it is, so a repeated call starts no second check. ``CONFLICT`` when nothing was
    uploaded; ``PAYLOAD_TOO_LARGE`` when the object is not the declared size."""
    row = await _template_row(session, ctx, template_id)
    if row.state != "uploading":
        await _settle_template(session, ctx, row)
        return template_dto(row)
    try:
        meta = await ctx.store.stat(row.bucket, row.object_name)
    except NotFound:
        raise Conflict(
            "The file of this template is not uploaded yet. Upload the file, then try again."
        ) from None
    if meta.size != row.size_bytes or meta.size > ctx.settings.report_template_max_bytes:
        raise MapiError(
            "The uploaded file does not have the size that was declared. Ask for a new "
            "upload and send the file again.",
            code=ErrorCode.PAYLOAD_TOO_LARGE,
        )
    sha = await _sha256(ctx, row.bucket, row.object_name, meta.generation, meta.size)
    job = TemplateCheckJob(
        template_id=row.id,
        format=row.format,
        expected_sha256=sha,
        limits=TemplateLimits(max_bytes=ctx.settings.report_template_max_bytes),
        pdf=PdfOptions.model_validate(row.pdf),
    )
    payload = job.model_dump(mode="json")
    run = await create_run(
        session,
        ctx.scope,
        kind=RunKind.TEMPLATE_CHECK,
        resource_class=ResourceClass.S,
        timeout_s=ctx.settings.template_check_timeout_s,
        payload=payload,
        inputs={TEMPLATE_INPUT: StoredRef(row.bucket, row.object_name, meta.generation)},
        labels={LABEL_TEMPLATE: row.id},
        spec_hash=spec_hash(payload),
    )
    await admit(session, ctx, run)
    await apply_transition(session, run, RunTrigger.ACCEPT, Actor.API)
    row.sha256 = sha
    row.state = "checking"
    row.check_run_id = run.id
    row.updated_at = now()
    await session.flush()
    await _audit(
        ctx,
        auth,
        session,
        AuditAction.REPORT_TEMPLATE_UPLOAD,
        ResourceKind.LIBRARY,
        row.id,
        {"format": row.format, "size_bytes": row.size_bytes, "sha256": sha, "run_id": run.id},
    )
    return template_dto(row)


async def delete_template(
    session: AsyncSession, ctx: ServerContext, auth: RequestAuth, template_id: str
) -> None:
    """Delete an uploaded template: its row, then its files (the upload, the checked copy,
    the sample). Reports that were made with it stay. A built-in template is not deleted."""
    if any(t.name == template_id for t in BUILTIN_TEMPLATES):
        raise Conflict("A built-in report template cannot be deleted.")
    row = await _template_row(session, ctx, template_id)
    objects = [(row.bucket, row.object_name)]
    objects += [
        (ctx.buckets.data, name) for name in (row.template_object, row.sample_object) if name
    ]
    details = {"format": row.format, "state": row.state}
    await session.delete(row)
    await session.flush()
    await _audit(
        ctx, auth, session, AuditAction.REPORT_TEMPLATE_DELETE, ResourceKind.LIBRARY,
        template_id, details,
    )  # fmt: skip
    for bucket, name in objects:
        with contextlib.suppress(NotFound):
            await ctx.store.delete(bucket, name)


async def template_sample(
    session: AsyncSession, ctx: ServerContext, template_id: str
) -> tuple[bytes, str, str]:
    """``(bytes, file name, media type)`` of the sample report of a ready uploaded
    template. Only the object the row names is read, never a path from the request."""
    if any(t.name == template_id for t in BUILTIN_TEMPLATES):
        raise Conflict("A built-in report template has no sample file. Export a report with it.")
    row = await _template_row(session, ctx, template_id)
    await _settle_template(session, ctx, row)
    if row.state != "ready" or row.sample_object is None:
        raise Conflict("This template has no sample report: its check did not pass.")
    data = await ctx.store.get(
        ctx.buckets.data,
        row.sample_object,
        generation=row.sample_generation,
        max_bytes=MAX_REPORT_BYTES,
    )
    await charge_egress(ctx, row.tenant_id, len(data))
    filename = f"{_slug(row.name)}-sample.{row.format}"
    return data, filename, REPORT_CONTENT_TYPES[row.format]  # type: ignore[index]


def _slug(text: str) -> str:
    """``text`` as a part of a download file name (ASCII letters, digits, ``._-`` only)."""
    return _FILE_SAFE.sub("-", text).strip("-.")[:80] or "report"


# ================================================================================== exports


def _metrics(mv: m.ModelVersion) -> list[dict[str, Any]]:
    """Up to six numbers for the "Key numbers" page: the metrics the scorecard checks know
    first (with their plain titles), then the others by name. Each carries the glossary's
    meaning of the metric when the glossary knows it (v0.24: the tiles show it)."""
    stored = {k: v for k, v in (mv.metrics or {}).items() if isinstance(v, int | float)}
    known = {c.metric: c for c in SCORECARD_CHECKS.values()}
    order = [name for name in known if name in stored]
    order += sorted(name for name in stored if name not in known)
    out: list[dict[str, Any]] = []
    for name in order[:MAX_REPORT_METRICS]:
        check = known.get(name)
        value = float(stored[name])
        item: dict[str, Any] = {"name": name[:64], "value": value}
        if check is not None:
            item["label"] = check.title
            if check.value_format == "pct":
                # a stored percentage error is in percent; the check's format is for a fraction
                fraction = value / 100.0 if name in PERCENT_METRICS else value
                item["text"] = f"{fraction:.1%}"
            elif check.value_format == "int":
                item["text"] = f"{round(value):,}"
        # the tile's line of meaning, and a plain name where no check gives one: the
        # glossary's own words for the metric, never words made here
        term = model_term(name)
        if term is not None:
            item["description"] = term.text[:300]
            item.setdefault("label", term.label)
        out.append(item)
    return out


async def _data_description(session: AsyncSession, mv: m.ModelVersion) -> str | None:
    try:
        ref = await fit_dataset_ref(session, mv)
    except MapiError:
        return None
    found = _DATASET_REF.match(ref or "")
    if found is None:
        return None
    return f"Dataset {found.group('name')}, version {found.group('version')}"


def _persona_rank(plot: m.Plot) -> int:
    return 1 if plot.persona == "expert" else 0  # business readers first


def _check_images(body: ReportExportRequest, plots: list[m.Plot]) -> None:
    """Refuse an attached picture that the report cannot show: a picture is for an
    interactive (Plotly) chart of this model version that is in the report. ``plots`` are
    the charts of the version in report order.

    A picture for any other id was ignored before, with success: the caller made the picture
    to see it in the file, so a report without it and without a word is the wrong answer.
    That is also why a picture for a chart over the limit of the report is refused, not
    dropped: the request cannot be met as it is written."""
    position = {plot.plot_id: i for i, plot in enumerate(plots)}
    for n, image in enumerate(body.images):
        at = position.get(image.plot_id)
        if at is None:
            why = f'"{image.plot_id}" is not a chart of this model version.'
        elif plots[at].kind == "vega-lite":
            why = (
                f'The platform draws the chart "{image.plot_id}" itself. Attach pictures '
                "only for interactive charts."
            )
        elif at >= MAX_REPORT_CHARTS:
            why = (
                f"A report holds only the first {MAX_REPORT_CHARTS} charts of the model "
                f'version, and "{image.plot_id}" is not one of them.'
            )
        else:
            continue
        raise MapiError(
            f'The picture for "{image.plot_id}" cannot be used. {why}',
            code=ErrorCode.SCHEMA_INVALID,
            pointer=f"/body/images/{n}/plot_id",
        )


async def _report_plots(session: AsyncSession, mv: m.ModelVersion) -> list[m.Plot]:
    """Every chart of ``mv`` in report order: the charts for business readers first, then by
    plot id. A report holds the first :data:`~mapi_spec.reports.MAX_REPORT_CHARTS` of them.
    The export and the plan of its narrative both read this one list, so a narrative names
    exactly the charts that the export shows."""
    plots = list(
        (
            await session.execute(
                select(m.Plot).where(m.Plot.model_version_id == mv.id).order_by(m.Plot.plot_id)
            )
        ).scalars()
    )
    # by plot id in code-point order inside each group (never the database's collation:
    # the web app picks the same charts when it attaches pictures)
    plots.sort(key=lambda plot: (_persona_rank(plot), plot.plot_id))
    return plots


def _chart_facts(plots: Sequence[m.Plot]) -> list[ChartFacts]:
    """What a narrative may know about the charts of a report (the first 24 of ``plots``)."""
    return [
        ChartFacts(
            id=p.plot_id, title=p.title, caption=p.caption_plain, persona=p.persona, kind=p.kind
        )
        for p in plots[:MAX_REPORT_CHARTS]
    ]


async def _content(session: AsyncSession, model: m.Model, mv: m.ModelVersion) -> dict[str, Any]:
    """Everything a report of ``mv`` says that is not a chart and not its narrative, as the
    JSON of a :class:`~mapi_spec.reports.ReportContent`, from what is stored."""
    lineage = mv.lineage or {}
    scorecard = None
    if mv.scorecard is not None:
        with contextlib.suppress(ValidationError):
            scorecard = Scorecard.model_validate(mv.scorecard).model_dump(mode="json")
    diagnostics: list[Any] = []
    with contextlib.suppress(ValidationError):
        diagnostics = [
            d.model_dump(mode="json") for d in _DIAGNOSTICS.validate_python(mv.diagnostics or [])
        ][:500]
    day = mv.created_at.date().isoformat()
    return {
        "title": model.name,
        "model_ref": f"{model.name} v{mv.version}",
        "data_description": await _data_description(session, mv),
        # the day of the fit, not of the export: the same request gives the same file
        "date": day,
        "scorecard": scorecard,
        "metrics": _metrics(mv),
        "diagnostics": diagnostics,
        "method": {
            "family": lineage.get("plugin"),
            "inference": lineage.get("engine"),
            "fitted_at": day,
            "spec_hash": mv.spec_hash,
        },
    }


@dataclass(frozen=True, slots=True)
class NarrativeInputs:
    """Everything the plan of a narrative reads from the database, read once: the model
    version it is about, the template's narrative, the charts of the report and what a
    model's numbers are checked against."""

    model_id: str
    version: int
    template: ReportNarrative
    charts: tuple[ChartFacts, ...]
    grounding: tuple[JsonValue, ...]

    @property
    def chart_ids(self) -> list[str]:
        return [chart.id for chart in self.charts]


async def narrative_inputs(
    session: AsyncSession, model: m.Model, mv: m.ModelVersion, body: ReportNarrativeRequest
) -> NarrativeInputs:
    """Read what :func:`plan_from_inputs` needs. After this the session is not needed any
    more: the route closes it before a model is asked, so no transaction waits on a model."""
    content = ReportContent.model_validate(await _content(session, model, mv))
    charts = _chart_facts(await _report_plots(session, mv))
    return NarrativeInputs(
        model_id=model.id,
        version=mv.version,
        template=template_narrative(content, charts, audience=body.audience),
        charts=tuple(charts),
        grounding=tuple(grounding_payloads(mv.metrics, content.scorecard)),
    )


async def plan_from_inputs(
    ctx: ServerContext,
    auth: RequestAuth,
    inputs: NarrativeInputs,
    body: ReportNarrativeRequest,
    *,
    session: AsyncSession | None = None,
    model_path: NarrativeModelPath | None = None,
    **more: Any,
) -> ReportNarrativePlan:
    """The plan for ``inputs``: the template's narrative unless the model path gives a
    candidate that passes every rule of
    :func:`~mapi_server.services.report_narrative.validate_candidate`. **That check is the
    gate**: whatever the model path did before, no candidate becomes a plan without passing
    it here. ``more`` goes to the model path as it is (the web request and the app's model
    factory, from the route)."""
    if not body.use_assistant:
        return ReportNarrativePlan(narrative=inputs.template, usage=NO_USAGE)
    chart_ids = inputs.chart_ids
    grounding = list(inputs.grounding)
    ask = model_path if model_path is not None else assistant_candidate
    attempt = await ask(
        ctx,
        session,
        auth,
        body,
        chart_ids=chart_ids,
        grounding=grounding,
        model_id=inputs.model_id,
        version=inputs.version,
        charts=inputs.charts,
        **more,
    )
    kind = attempt.failure
    if attempt.candidate is not None:
        checked = validate_candidate(
            attempt.candidate, chart_ids=chart_ids, payloads=grounding, request=body
        )
        if isinstance(checked, ReportNarrative):
            return ReportNarrativePlan(narrative=checked, usage=attempt.usage)
        # counts and field names only: no text of the candidate reaches a log
        log.info("report narrative: candidate rejected (%s: %s)", checked.reason, checked.detail)
        kind = "invalid_output"
    assert kind is not None
    fallback = AssistantFallback(kind=kind, code=ASSISTANT_FALLBACK_CODES[kind])
    return ReportNarrativePlan(narrative=inputs.template, fallback=fallback, usage=attempt.usage)


async def plan_narrative(
    session: AsyncSession,
    ctx: ServerContext,
    auth: RequestAuth,
    model: m.Model,
    mv: m.ModelVersion,
    body: ReportNarrativeRequest,
    *,
    model_path: NarrativeModelPath | None = None,
    **more: Any,
) -> ReportNarrativePlan:
    """The narrative of the report of ``mv`` for a person to read and change before the
    export. It is the template's narrative unless the model path gives a candidate that
    passes every rule of :func:`~mapi_server.services.report_narrative.validate_candidate`;
    then it is that candidate (``source: "assistant"``). When the model path was asked for
    and gave nothing usable, the plan carries the ``fallback`` and its kind. Nothing is
    stored: the plan is a document for the person's browser. ``model_path``: the function
    that asks the model (default:
    :func:`~mapi_server.services.report_narrative.assistant_candidate`).

    This is :func:`narrative_inputs` then :func:`plan_from_inputs` inside one session. The
    route calls the two itself, so that its session is closed while a model is asked."""
    inputs = await narrative_inputs(session, model, mv, body)
    return await plan_from_inputs(
        ctx, auth, inputs, body, session=session, model_path=model_path, **more
    )


async def build_report_job(
    session: AsyncSession,
    ctx: ServerContext,
    model: m.Model,
    mv: m.ModelVersion,
    body: ReportExportRequest,
    template: BuiltinTemplateRef | StoredTemplateRef,
    pdf: PdfOptions | None,
) -> tuple[ReportJob, bytes | None, dict[str, dict[str, Any]], dict[int, bytes]]:
    """The job of a report of ``mv``, built from what is stored: no file is opened.

    The job carries a narrative (v0.24): ``body.narrative`` as the person read and changed
    it, else the narrative of the template. A given narrative is checked again for its
    shape, its chart ids and its characters only
    (:func:`~mapi_server.services.report_narrative.check_edited`); its numbers were checked
    when it was planned. The narrative is part of the job, so it is part of the hash an
    export is reused by.

    Returns the job, the body of its ``plots`` input (``None`` without a drawn chart), the
    pinned bundle objects by input name and the attached pictures by chart number (bytes
    that only the run decodes)."""
    plots = await _report_plots(session, mv)
    _check_images(body, plots)
    images = {image.plot_id: image.png_base64 for image in body.images}
    charts: list[dict[str, Any]] = []
    docs: list[dict[str, Any]] = []
    pinned: dict[str, dict[str, Any]] = {}
    attached: dict[int, bytes] = {}
    for i, plot in enumerate(plots[:MAX_REPORT_CHARTS]):
        chart: dict[str, Any] = {
            "id": plot.plot_id,
            "title": plot.title,
            "caption": plot.caption_plain,
            "persona": plot.persona,
            "kind": plot.kind,
        }
        if plot.kind == "vega-lite":
            drawn = await _pin_plot(ctx, mv, plot, i)
            if drawn is None:
                chart |= {"source": "none", "reason": "data_missing"}
            else:
                doc, refs = drawn
                docs.append(doc)
                pinned |= refs
                chart |= {"source": "spec", "data_inputs": len(refs)}
        elif plot.plot_id in images:
            try:
                raw = base64.b64decode(images[plot.plot_id], validate=True)
            except (binascii.Error, ValueError):
                raw = b""
            if not raw:
                chart |= {"source": "none", "reason": "image_invalid"}
            elif len(raw) > MAX_REPORT_CHART_PNG_BYTES:
                chart |= {"source": "none", "reason": "too_large"}
            else:
                attached[i] = raw
                chart |= {"source": "image"}
        else:
            chart |= {"source": "none", "reason": "no_image"}
        charts.append(chart)
    content = await _content(session, model, mv)
    facts = _chart_facts(plots)
    # every report has a narrative: the one the person read (and maybe changed), else the
    # template's. Both go through the same check, so a request that sends the template's
    # narrative unchanged is the same request as one that sends none, and reuses its export
    narrative = body.narrative
    if narrative is None:
        narrative = template_narrative(ReportContent.model_validate(content), facts)
    narrative = check_edited(narrative, [chart.id for chart in facts])
    content["narrative"] = narrative.model_dump(mode="json")
    job = ReportJob.model_validate(
        {
            "format": body.format,
            "template": template.model_dump(mode="json"),
            "pdf": None if pdf is None else pdf.model_dump(mode="json"),
            "content": content,
            "charts": charts,
            "charts_left_out": [p.title for p in plots[MAX_REPORT_CHARTS:]][:200],
        }
    )
    body_json = None
    if docs:
        body_json = json.dumps(docs, separators=(",", ":"), ensure_ascii=False).encode()
    return job, body_json, pinned, attached


async def _pin_plot(
    ctx: ServerContext, mv: m.ModelVersion, plot: m.Plot, chart: int
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]] | None:
    """The stored plot document with each bundle dataset renamed to ``plotdata.<n>``, and
    the verified bundle object of each as the run input ``chart.<chart>.plotdata.<n>`` (as
    ``submit_render`` pins them). ``None`` when a dataset is not in the bundle any more."""
    try:
        spec = PlotSpec.model_validate(plot.spec)
    except ValidationError:
        return None
    doc = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
    datasets: dict[str, Any] = dict(doc.get("datasets") or {})
    refs: dict[str, dict[str, Any]] = {}
    data_refs = [(name, ds) for name, ds in spec.datasets.items() if isinstance(ds, DataRef)]
    for n, (name, ds) in enumerate(data_refs):
        try:
            obj = await verified_bundle_object(ctx.store, ctx.signer, mv, ds.path)
        except (NotFoundError, BundleIntegrityError):
            return None
        refs[report_chart_data_input(chart, n)] = StoredRef(obj.bucket, obj.key, obj.generation)
        datasets[name] = {
            "kind": "data_ref",
            "path": f"plotdata.{n}",
            "format": ds.format,
            "size": obj.size,
            "crc32c": obj.crc32c,
        }
    doc["datasets"] = datasets
    return doc, refs


async def _resolve_template(
    session: AsyncSession, ctx: ServerContext, body: ReportExportRequest
) -> tuple[BuiltinTemplateRef | StoredTemplateRef, m.ReportTemplate | None, PdfOptions | None]:
    """The template of an export. An uploaded one must be the caller's project's, ``ready``
    and of the format asked for (``CONFLICT`` otherwise)."""
    choice = body.template
    if not isinstance(choice, UploadedTemplateChoice):
        builtin_template(choice.name)
        return choice, None, None
    row = await _template_row(session, ctx, choice.template_id)
    await _settle_template(session, ctx, row)
    if row.state != "ready" or row.template_object is None or row.template_sha256 is None:
        raise Conflict(
            "This report template is not ready. Only a template whose check passed can be used.",
            pointer="/body/template/template_id",
        )
    if row.format != body.format:
        words = {"pptx": "PowerPoint", "pdf": "PDF"}
        raise Conflict(
            f"This is a {words[row.format]} template. It makes {words[row.format]} reports "
            "only. Select that format, or select another template.",
            pointer="/body/format",
        )
    ref = StoredTemplateRef(
        template_id=row.id,
        format=row.format,
        sha256=row.template_sha256,
    )
    pdf = PdfOptions.model_validate(row.pdf) if row.format == "pdf" else None
    return ref, row, pdf


def _identity(ref: dict[str, Any]) -> str:
    return f"{ref['bucket']}/{ref['name']}#{ref['generation']}"


async def _reusable(
    session: AsyncSession, ctx: ServerContext, request_hash: str
) -> m.ReportExport | None:
    """The export of the same request in the caller's tenant and project that can stand in
    for a new one: a ``ready`` one that has not expired, else one that still runs. A failed
    or expired export is never reused."""
    scope = ctx.scope
    rows = (
        await session.execute(
            select(m.ReportExport)
            .where(
                m.ReportExport.tenant_id == scope.tenant_id,
                m.ReportExport.project_id == scope.project_id,
                m.ReportExport.request_hash == request_hash,
                m.ReportExport.state.in_(("ready", "running")),
                m.ReportExport.expires_at > now(),
            )
            .order_by(m.ReportExport.created_at.desc())
            .limit(5)
        )
    ).scalars()
    for row in rows:
        await _settle_export(session, row)
        if row.state in ("ready", "running"):
            return row
    return None


async def _check_daily_limit(session: AsyncSession, ctx: ServerContext, user: str) -> None:
    cap = ctx.settings.report_exports_per_user_per_day
    count = (
        await session.execute(
            select(func.count()).where(
                m.ReportExport.tenant_id == ctx.scope.tenant_id,
                m.ReportExport.created_by == user,
                m.ReportExport.created_at > now() - EXPORT_WINDOW,
            )
        )
    ).scalar_one()
    if int(count) >= cap:
        raise MapiError(
            f"You can export at most {cap} reports in 24 hours. Try again later, or download "
            "a report that you exported before.",
            code=ErrorCode.QUOTA_EXCEEDED,
        )


async def submit_export(
    session: AsyncSession,
    ctx: ServerContext,
    auth: RequestAuth,
    model: m.Model,
    mv: m.ModelVersion,
    body: ReportExportRequest,
) -> tuple[m.ReportExport, bool]:
    """Export the report of ``mv``: ``(export, reused)``. An identical request of this
    project returns the stored export and starts nothing; else the daily limit of the
    member is checked and a ``report`` run is queued."""
    scope = ctx.scope
    ref, template_row, pdf = await _resolve_template(session, ctx, body)
    job, plots_body, pinned, attached = await build_report_job(
        session, ctx, model, mv, body, ref, pdf
    )
    identities = {name: _identity(stored) for name, stored in pinned.items()}
    if plots_body is not None:
        identities[REPORT_PLOTS_INPUT] = "sha256:" + hashlib.sha256(plots_body).hexdigest()
    for chart, raw in attached.items():
        identities[report_chart_image_input(chart)] = "sha256:" + hashlib.sha256(raw).hexdigest()
    request_hash = report_request_hash(job, identities)
    template_name = ref.name if isinstance(ref, BuiltinTemplateRef) else ref.template_id
    details: dict[str, Any] = {
        "format": body.format,
        "template": template_name,
        "model_version_id": mv.id,
        "images": len(attached),
    }
    existing = await _reusable(session, ctx, request_hash)
    if existing is not None:
        await _audit(
            ctx, auth, session, AuditAction.REPORT_EXPORT, ResourceKind.MODEL, existing.id,
            {**details, "reused": True},
        )  # fmt: skip
        return existing, True
    user = _user(auth)
    await _check_daily_limit(session, ctx, user)
    inputs: dict[str, Any] = dict(pinned)
    if template_row is not None:
        assert template_row.template_object is not None
        assert template_row.template_generation is not None
        inputs[TEMPLATE_INPUT] = StoredRef(
            ctx.buckets.data, template_row.template_object, template_row.template_generation
        )
    report_id = new_id("rpt")
    payload = job.model_dump(mode="json")
    run = await create_run(
        session,
        scope,
        kind=RunKind.REPORT,
        resource_class=ResourceClass.S,
        timeout_s=ctx.settings.report_timeout_s,
        payload=payload,
        inputs=inputs,
        labels={LABEL_REPORT: report_id, "mapi.model_version": mv.id[:63]},
        spec_hash=request_hash,
    )
    # the documents and the pictures are inputs written by the API, outside every attempt
    # prefix of the run (no attempt's create-only upload policy can touch them)
    if plots_body is not None:
        meta = await ctx.store.put(
            ctx.buckets.runs,
            render_input_key(scope.tenant_id, run.id),
            plots_body,
            content_type="application/json",
            if_generation_match=0,
        )
        inputs[REPORT_PLOTS_INPUT] = StoredRef(meta.bucket, meta.name, meta.generation)
    for chart, raw in attached.items():
        meta = await ctx.store.put(
            ctx.buckets.runs,
            _image_key(scope.tenant_id, run.id, chart),
            raw,
            content_type="application/octet-stream",  # untrusted bytes: only the run decodes
            if_generation_match=0,
        )
        inputs[report_chart_image_input(chart)] = StoredRef(meta.bucket, meta.name, meta.generation)
    run.inputs = inputs
    await session.flush()
    await admit(session, ctx, run)
    await apply_transition(session, run, RunTrigger.ACCEPT, Actor.API)
    at = now()
    row = m.ReportExport(
        id=report_id,
        tenant_id=scope.tenant_id,
        project_id=scope.project_id,
        model_id=model.id,
        model_name=model.name,
        model_version_id=mv.id,
        version=mv.version,
        format=body.format,
        template_kind="builtin" if isinstance(ref, BuiltinTemplateRef) else "uploaded",
        template_ref=template_name,
        request_hash=request_hash,
        state="running",
        run_id=run.id,
        filename=f"{_slug(model.name)}-v{mv.version}-report.{body.format}",
        charts=[],
        charts_left_out=len(job.charts_left_out),
        created_by=user,
        created_at=at,
        expires_at=at + timedelta(days=ctx.settings.report_export_ttl_days),
    )
    session.add(row)
    await session.flush()
    await _audit(
        ctx, auth, session, AuditAction.REPORT_EXPORT, ResourceKind.MODEL, row.id,
        {**details, "reused": False, "run_id": run.id},
    )  # fmt: skip
    return row, False


async def _settle_export(session: AsyncSession, row: m.ReportExport) -> None:
    """An export whose run ended without a file failed (the finalizer writes ``ready`` in
    the transaction of a successful run)."""
    if row.state != "running":
        return
    run = await session.get(m.Run, row.run_id)
    if run is None or (RunState(run.state).terminal and run.state != RunState.SUCCEEDED.value):
        row.state = "failed"
        row.problem = _plain_failure(run)
        await session.flush()


def _plain_failure(run: m.Run | None) -> dict[str, Any]:
    """What a member reads when an export failed: one plain sentence and what to do. The
    code of the run's own problem is kept (the run page has the technical text)."""
    code = ErrorCode.INTERNAL_ERROR
    raw = getattr(run, "problem", None) if run is not None else None
    if isinstance(raw, dict):
        with contextlib.suppress(ValueError):
            code = ErrorCode(str(raw.get("code")))
    words = {
        ErrorCode.CANCELLED: "The export was stopped before the report was written.",
        ErrorCode.QUOTA_EXCEEDED: "The export could not start because a limit of your "
        "workspace was reached.",
        ErrorCode.PAYLOAD_TOO_LARGE: "The report is too large to write. Export it with fewer "
        "charts.",
    }
    text = words.get(code, "The platform could not write the report.")
    return Problem.from_code(code, f"{text} Export the report again.").model_dump(mode="json")


def _state(row: m.ReportExport) -> str:
    """The state a reader sees: a ready export past its date has expired, whether or not the
    housekeeping loop already deleted its file."""
    return "expired" if row.state == "ready" and row.expires_at <= now() else row.state


async def _export_row(session: AsyncSession, ctx: ServerContext, report_id: str) -> m.ReportExport:
    scope = ctx.scope
    row = (
        await session.execute(
            select(m.ReportExport).where(
                m.ReportExport.id == report_id,
                m.ReportExport.tenant_id == scope.tenant_id,
                m.ReportExport.project_id == scope.project_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("report", report_id)
    return row


def export_dto(row: m.ReportExport, *, reused: bool = False) -> ReportExport:
    template: dict[str, Any] = (
        {"kind": "builtin", "name": row.template_ref}
        if row.template_kind == "builtin"
        else {"kind": "uploaded", "template_id": row.template_ref}
    )
    return ReportExport.model_validate(
        {
            "id": row.id,
            "state": _state(row),
            "format": row.format,
            "template": template,
            "model_id": row.model_id,
            "model_name": row.model_name,
            "version": row.version,
            "run_id": row.run_id,
            "reused": reused,
            "filename": row.filename,
            "pages": row.pages,
            "size_bytes": row.size_bytes,
            "charts": row.charts or [],
            "charts_left_out": row.charts_left_out,
            "problem": row.problem,
            "created_by": row.created_by,
            "created_at": row.created_at,
            "expires_at": row.expires_at,
        }
    )


async def get_export(session: AsyncSession, ctx: ServerContext, report_id: str) -> m.ReportExport:
    row = await _export_row(session, ctx, report_id)
    await _settle_export(session, row)
    return row


async def download_report(
    session: AsyncSession, ctx: ServerContext, auth: RequestAuth, report_id: str
) -> tuple[bytes, str, str]:
    """``(bytes, file name, media type)`` of a ready export of the caller's project. Only
    the object the row names is read. The download is charged to the tenant's egress and
    audited. ``CONFLICT`` while the export is not ready, or after it expired."""
    row = await get_export(session, ctx, report_id)
    state = _state(row)
    if state != "ready" or row.object_name is None:
        words = {
            "running": "This report is not ready yet. Wait until the export is done.",
            "failed": "This export failed. Export the report again.",
            "expired": "This report expired. Export the report again.",
        }
        raise Conflict(words.get(state, "This report cannot be downloaded."))
    try:
        data = await ctx.store.get(
            ctx.buckets.data,
            row.object_name,
            generation=row.object_generation,
            max_bytes=MAX_REPORT_BYTES,
        )
    except NotFound:
        raise Conflict("The file of this report is gone. Export the report again.") from None
    await charge_egress(ctx, row.tenant_id, len(data))
    await _audit(
        ctx, auth, session, AuditAction.REPORT_DOWNLOAD, ResourceKind.MODEL, row.id,
        {"format": row.format, "bytes": len(data)},
    )  # fmt: skip
    return data, row.filename, REPORT_CONTENT_TYPES[row.format]  # type: ignore[index]


# ============================================================================= housekeeping

EXPIRE_BATCH: Final = 200
KEEP_EXPIRED: Final = timedelta(days=30)
"""How long the row of an expired or failed export stays (its file is deleted at once)."""
UPLOAD_GRACE: Final = timedelta(hours=1)


async def expire_reports(ctx: ServerContext, at: datetime) -> int:
    """One housekeeping pass (all tenants; the platform role): delete the file of every
    export past ``expires_at`` and mark it ``expired``; delete the rows of exports that
    expired or failed long ago; delete upload tickets that were never completed, with any
    file they left in quarantine. Returns how many rows it changed."""
    gone: list[tuple[str, str]] = []
    changed = 0
    async with ctx.db.session() as s:
        due = list(
            (
                await s.execute(
                    select(m.ReportExport)
                    .where(m.ReportExport.state == "ready", m.ReportExport.expires_at < at)
                    .order_by(m.ReportExport.expires_at)
                    .limit(EXPIRE_BATCH)
                    .with_for_update(skip_locked=True)
                )
            ).scalars()
        )
        for row in due:
            if row.object_name is not None:
                gone.append((ctx.buckets.data, row.object_name))
            row.state = "expired"
            row.object_name = None
            row.object_generation = None
        old = list(
            (
                await s.execute(
                    select(m.ReportExport)
                    .where(
                        m.ReportExport.state.in_(("expired", "failed")),
                        m.ReportExport.expires_at < at - KEEP_EXPIRED,
                    )
                    .limit(EXPIRE_BATCH)
                    .with_for_update(skip_locked=True)
                )
            ).scalars()
        )
        for row in old:
            await s.delete(row)
        stale = list(
            (
                await s.execute(
                    select(m.ReportTemplate)
                    .where(
                        m.ReportTemplate.state == "uploading",
                        m.ReportTemplate.upload_expires_at < at - UPLOAD_GRACE,
                    )
                    .limit(EXPIRE_BATCH)
                    .with_for_update(skip_locked=True)
                )
            ).scalars()
        )
        for template in stale:
            gone.append((template.bucket, template.object_name))
            await s.delete(template)
        # the upload of a template whose check is over (the finalizer deletes it at once;
        # this catches a delete that failed): the empty ticket marks it as done
        finished = list(
            (
                await s.execute(
                    select(m.ReportTemplate)
                    .where(
                        m.ReportTemplate.state.in_(("ready", "refused", "failed")),
                        m.ReportTemplate.upload != {},
                        m.ReportTemplate.updated_at < at - UPLOAD_GRACE,
                    )
                    .limit(EXPIRE_BATCH)
                    .with_for_update(skip_locked=True)
                )
            ).scalars()
        )
        for template in finished:
            gone.append((template.bucket, template.object_name))
            template.upload = {}
        changed = len(due) + len(old) + len(stale)
    for bucket, name in gone:
        with contextlib.suppress(NotFound):
            await ctx.store.delete(bucket, name)
    if changed:
        log.info("report housekeeping: %d export(s) expired, %d old row(s) and %d abandoned "
                 "upload(s) deleted", len(due), len(old), len(stale))  # fmt: skip
    return changed
