"""Report templates and report export (v0.23): ``/v1/report-templates``,
``POST /v1/models/{model_id}/versions/{version}/reports`` and ``/v1/reports``.

A template is uploaded with a signed PUT and checked by a sandboxed ``template_check`` run;
a report is written by a sandboxed ``report`` run. The API process moves bytes and reads
rows: it never opens a template, a report or an attached chart picture
(:mod:`mapi_server.services.reports`). The two file routes answer with the file itself and a
``Content-Disposition`` header, never with a link to storage.

Access (:data:`mapi_spec.api.ROUTE_ACCESS`, decision D4): a project viewer lists templates,
exports, reads and downloads; an editor uploads and deletes templates. No route is open to a
client user, a share link or a dashboard read token.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Path, Request, Response, status
from fastapi.responses import JSONResponse
from mapi_spec.api import (
    PREFER_HEADER,
    PREFERENCE_APPLIED_HEADER,
    ReportExport,
    ReportExportRequest,
    ReportNarrativePlan,
    ReportNarrativeRequest,
    ReportTemplate,
    ReportTemplateCreate,
    ReportTemplateUploadRequest,
    ReportTemplateUploadTicket,
    parse_prefer_wait,
)
from mapi_spec.reports import (
    REPORT_EXPORT_BODY_MAX_BYTES,
    REPORT_ID_RE,
    REPORT_TEMPLATE_ID_RE,
)

from mapi_server.api.common import Auth, Ctx, Idempotency, IdempotencyKeyHeader, Session
from mapi_server.api.models import ModelId, VersionNo, _mv
from mapi_server.api.problems import responses_for
from mapi_server.api.runs import wait_terminal
from mapi_server.services import reports as svc

__all__ = [
    "REPORT_BODY_PATHS",
    "TEMPLATE_BODY_MAX_BYTES",
    "TEMPLATE_BODY_PATHS",
    "models_router",
    "reports_router",
    "router",
]

router = APIRouter(prefix="/v1/report-templates", tags=["reports"])
models_router = APIRouter(prefix="/v1/models", tags=["reports"])
reports_router = APIRouter(prefix="/v1/reports", tags=["reports"])

TEMPLATE_BODY_PATHS: tuple[str, ...] = (r"/v1/report-templates", r"/v1/report-templates/uploads")
TEMPLATE_BODY_MAX_BYTES = 4 * 1024
"""A name, a format, a size and four margins: small control bodies (the file itself goes to
storage with the signed PUT, never through the API)."""
REPORT_BODY_PATHS: tuple[str, ...] = (r"/v1/models/[^/]+/versions/[^/]+/reports",)
"""The export request carries the attached chart pictures as base64
(:data:`~mapi_spec.reports.REPORT_EXPORT_BODY_MAX_BYTES`)."""
assert REPORT_EXPORT_BODY_MAX_BYTES > 0

# a built-in template is named by its short name; an uploaded one by its id
TemplateId = Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9_]{0,63}$")]
UploadedTemplateId = Annotated[str, Path(pattern=REPORT_TEMPLATE_ID_RE)]
ReportId = Annotated[str, Path(pattern=REPORT_ID_RE)]


def _op(operation_id: str, **extra: Any) -> dict[str, Any]:
    return {"operation_id": operation_id, "responses": responses_for(operation_id), **extra}


def _file(data: bytes, filename: str, media_type: str) -> Response:
    """The file as a download. The name is made by the server from letters, digits and
    ``._-`` only, so it needs no quoting rules."""
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ================================================================================ templates


@router.post(
    "/uploads",
    response_model=ReportTemplateUploadTicket,
    status_code=status.HTTP_201_CREATED,
    **_op("create_report_template_upload"),
)
async def create_report_template_upload(
    ctx: Ctx, auth: Auth, session: Session, body: ReportTemplateUploadRequest
) -> ReportTemplateUploadTicket:
    """Get a signed PUT for one template file (``.pptx`` or ``.pdf``). Send the file to
    ``upload.url`` with ``upload.headers``, then complete it with
    ``POST /v1/report-templates``."""
    return await svc.create_template_upload(session, ctx, auth, body)


@router.post(
    "",
    response_model=ReportTemplate,
    status_code=status.HTTP_202_ACCEPTED,
    **_op("create_report_template"),
)
async def create_report_template(
    ctx: Ctx,
    auth: Auth,
    session: Session,
    request: Request,
    body: ReportTemplateCreate,
    idempotency_key: IdempotencyKeyHeader = None,
) -> ReportTemplate:
    """The file is uploaded: check its size, hash it and start its check in the sandbox.
    The template is ``checking`` until the run ends; then it is ``ready`` or ``refused``
    (``inspection.problems`` says why, in plain words)."""
    idem = Idempotency(session, ctx.scope, idempotency_key)
    replay = await idem.begin(f"POST {request.url.path}", body.model_dump(mode="json"))
    if replay is not None:
        return await svc.get_template(session, ctx, replay.resource_id)
    template = await svc.complete_template_upload(session, ctx, auth, body.template_id)
    await idem.complete("report_template", template.id, 202)
    return template


@router.get("", response_model=list[ReportTemplate], **_op("list_report_templates"))
async def list_report_templates(ctx: Ctx, session: Session) -> list[ReportTemplate]:
    """The built-in templates, then the templates of the project, newest first."""
    return await svc.list_templates(session, ctx)


@router.get("/{template_id}", response_model=ReportTemplate, **_op("get_report_template"))
async def get_report_template(
    ctx: Ctx, session: Session, template_id: TemplateId
) -> ReportTemplate:
    return await svc.get_template(session, ctx, template_id)


@router.delete(
    "/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    **_op("delete_report_template"),
)
async def delete_report_template(
    ctx: Ctx, auth: Auth, session: Session, template_id: TemplateId
) -> Response:
    """Delete an uploaded template and its files. Reports made with it stay."""
    await svc.delete_template(session, ctx, auth, template_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{template_id}/preview",
    response_class=Response,
    **_op("preview_report_template"),
)
async def preview_report_template(ctx: Ctx, session: Session, template_id: TemplateId) -> Response:
    """The sample report that the check made with a ready template, as a file."""
    return _file(*await svc.template_sample(session, ctx, template_id))


# ================================================================================== exports


@models_router.post(
    "/{model_id}/versions/{version}/reports",
    response_model=ReportExport,
    **_op(
        "create_model_report",
        responses={
            **responses_for("create_model_report"),
            202: {"model": ReportExport, "description": "Still running (poll the report)"},
        },
    ),
)
async def create_model_report(
    ctx: Ctx,
    auth: Auth,
    request: Request,
    model_id: ModelId,
    version: VersionNo,
    body: ReportExportRequest,
    prefer: Annotated[str | None, Header(alias=PREFER_HEADER)] = None,
    idempotency_key: IdempotencyKeyHeader = None,
) -> JSONResponse:
    """Export the report of a model version as a PowerPoint or PDF file. An identical
    request of this project returns the stored export (``reused``) and starts nothing.
    ``Prefer: wait=N`` (at most 60) waits up to N s: ``200`` when the export is ready or
    failed, else ``202`` (poll ``GET /v1/reports/{report_id}``).

    Every report has a narrative (v0.24): a summary, a finding for each chart and
    recommendations. Send the ``narrative`` that the report-narrative route planned, as the
    person read and changed it. Without one, the platform writes the narrative of the
    template (so a request without a narrative and a request that sends the template's
    narrative unchanged are the same request). To get a report without the narrative
    pages, send a narrative that has no summary, no chart notes and no recommendations.

    What is checked here, and what is not: the shape of the narrative, its chart ids (each
    must be one of the charts of the report, else ``422``), the lengths of its texts and
    their characters (links, markup and control characters are removed). **Its numbers are
    not checked here.** They are checked when the narrative is planned; after a person
    changes the text, the text is theirs. ``source`` is what the request says: a narrative
    with ``source: "assistant"`` gets the line that says an AI model wrote it."""
    raw = await request.json()
    reused = False
    async with ctx.data_session() as session:
        model, mv = await _mv(ctx, session, model_id, version)
        idem = Idempotency(session, ctx.scope, idempotency_key)
        replay = await idem.begin(f"POST {request.url.path}", raw)
        if replay is not None:
            report_id = replay.resource_id
        else:
            row, reused = await svc.submit_export(session, ctx, auth, model, mv, body)
            report_id = row.id
            await idem.complete("report", row.id, 202)
        run_id = (await svc.get_export(session, ctx, report_id)).run_id
    wait = parse_prefer_wait(prefer)
    headers: dict[str, str] = {}
    if wait:
        await wait_terminal(ctx, run_id, float(wait), disconnected=request.is_disconnected)
        headers[PREFERENCE_APPLIED_HEADER] = f"wait={wait}"
    async with ctx.data_session() as session:
        view = svc.export_dto(await svc.get_export(session, ctx, report_id), reused=reused)
    return JSONResponse(
        view.model_dump(mode="json"),
        status_code=202 if view.state == "running" else 200,
        headers=headers,
    )


@models_router.post(
    "/{model_id}/versions/{version}/report-narrative",
    response_model=ReportNarrativePlan,
    **_op("create_report_narrative"),
)
async def create_report_narrative(
    ctx: Ctx,
    auth: Auth,
    request: Request,
    model_id: ModelId,
    version: VersionNo,
    body: ReportNarrativeRequest,
) -> ReportNarrativePlan:
    """Plan the narrative of the report of a model version: a summary, a finding and a
    "so what" for each chart, the order of the charts and recommendations. Read it, change
    it, then send it with the export.

    The narrative names only the charts of the report (the first 24 of the model version,
    as the export picks them). ``use_assistant=false`` asks for the narrative of the
    template. With ``use_assistant=true`` the assistant writes it when it is available to
    the caller; when it is not, or when its answer does not pass the checks, the answer is
    the template's narrative with a ``fallback`` that says why. A narrative of the
    assistant is returned only whole: one chart id that is not in the report, one text
    that is empty or too long after links and markup are removed, or one number that is
    not in the stored metrics and scorecard of the model version rejects it.

    With the assistant, the plan is one task of the signed-in person: their own model API
    key, their daily allowance and their turns per minute (``429 RATE_LIMITED`` with
    ``Retry-After`` when they asked too often; the turns of ``POST /v1/assistant/turns``
    count together with these). The model gets one repair round with the reasons of a
    plan that failed the checks, then the answer is the template's.

    Web session only: an API token answers ``403``. Nothing is stored."""
    async with ctx.data_session() as session:
        model, mv = await _mv(ctx, session, model_id, version)
        inputs = await svc.narrative_inputs(session, model, mv, body)
    # the session is closed: no transaction waits while a model is asked
    return await svc.plan_from_inputs(
        ctx,
        auth,
        inputs,
        body,
        http=request,
        models=getattr(request.app.state, "assistant_models", None),
    )


@reports_router.get("/{report_id}", response_model=ReportExport, **_op("get_report"))
async def get_report(ctx: Ctx, session: Session, report_id: ReportId) -> ReportExport:
    """An export and, once it is ready, what is in the file."""
    return svc.export_dto(await svc.get_export(session, ctx, report_id))


@reports_router.get("/{report_id}/download", response_class=Response, **_op("download_report"))
async def download_report(ctx: Ctx, auth: Auth, session: Session, report_id: ReportId) -> Response:
    """The exported file. Only the stored file of this export is served."""
    return _file(*await svc.download_report(session, ctx, auth, report_id))
