"""Guided mode, data path (plan §11 tasks 1-2; M3): templates, role detection and drafts,
plus the compiler behind "Run exact" (task 6).

Everything here is JSON in, JSON out: the control plane never sees an upload's bytes.
Role detection reads column *profiles* - sent by the browser (which profiles the file
locally) or stored with a dataset version by its sandboxed ingest run (``columns.json``) -
and drafts are validated statically against the catalog with the schema their ingest
mapping promises (:func:`mapi_spec.guided.draft_schema`). Drafts are not stored: the client
uploads the data with the draft's mapping and saves the YAML with ``POST /v1/specs``.

v0.23: both operations also work on a dataset version that is already stored, as it is
(``stored`` on detection, ``stored_dataset`` on a draft). The version is looked up in the
request's tenant and project only (:func:`stored_dataset`), its stored schema answers the
questions, and the draft is validated against that schema; nothing is ingested.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path
from mapi_spec.api import Page
from mapi_spec.coords import DataSummary
from mapi_spec.errors import ErrorCode, Issue, MapiError, Severity, ValidationFailed
from mapi_spec.guided import (
    GUIDED_TEMPLATES,
    ColumnProfile,
    DetectRolesRequest,
    GuidedAnswers,
    GuidedDraft,
    GuidedTemplate,
    RoleSuggestions,
    build_draft,
    draft_schema,
    get_template,
    profiles_from_dataset,
    suggest_roles,
    suggest_stored_roles,
)
from mapi_spec.refs import DatasetRef
from mapi_spec.schema import DataSchema
from mapi_spec.spec import ModelSpec, ScoreRequest
from mapi_spec.validate import validate_spec
from mapi_spec.views import ProfileView
from mapi_spec.whatif import GuidedCompile, compile_guided_request
from pydantic import ValidationError

from mapi_server.api.common import DEFAULT_LIMIT, Ctx, Limit, Session, decode_cursor, encode_cursor
from mapi_server.api.problems import AUTH_PROBLEMS, problem_responses
from mapi_server.db import models as m
from mapi_server.errors import NotFoundError
from mapi_server.services.catalog import CatalogUnavailable
from mapi_server.services.specs import (
    check_score_request,
    resolve_dataset,
    resolve_model_version,
)
from mapi_server.services.submit import fit_dataset_ref

__all__ = ["dataset_profiles", "router", "stored_dataset", "validate_draft"]

router = APIRouter(prefix="/v1/guided", tags=["guided"])

TemplateId = Annotated[str, Path(pattern=r"^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$")]
_E = ErrorCode


def _template(template_id: str) -> GuidedTemplate:
    try:
        return get_template(template_id)
    except MapiError:
        raise NotFoundError("guided template", template_id) from None


@router.get(
    "/templates",
    response_model=Page[GuidedTemplate],
    operation_id="list_guided_templates",
    summary="Guided templates (geo marketing mix, weekly forecast, demand by store, choice)",
    responses=problem_responses(_E.SCHEMA_INVALID, *AUTH_PROBLEMS),
)
async def list_guided_templates(
    limit: Limit = DEFAULT_LIMIT, cursor: str | None = None
) -> Page[GuidedTemplate]:
    """The built-in templates in id order: questions, the spec template, scorecard checks
    and ``x-ui-level`` hints. Templates are data and the same for every tenant."""
    after = decode_cursor(cursor)
    ids = sorted(GUIDED_TEMPLATES)
    if after is not None:
        ids = [i for i in ids if i > str(after)]
    page = ids[:limit]
    more = len(ids) > limit
    return Page[GuidedTemplate](
        items=[GUIDED_TEMPLATES[i] for i in page],
        next_cursor=encode_cursor(page[-1]) if more and page else None,
    )


@router.get(
    "/templates/{template_id}",
    response_model=GuidedTemplate,
    operation_id="get_guided_template",
    summary="One template: questions, spec template, scorecard checks, UI levels",
    responses=problem_responses(_E.NOT_FOUND, *AUTH_PROBLEMS),
)
async def get_guided_template(template_id: TemplateId) -> GuidedTemplate:
    return _template(template_id)


# ============================================================================ detection


async def dataset_profiles(
    session: Session, ctx: Ctx, ref: Any
) -> tuple[m.DatasetVersion, list[ColumnProfile]]:
    """The column profiles of a stored (ready) dataset version of the request's project:
    its ``columns.json`` when the ingest wrote one, else profiles derived from its schema
    and summary (JSON only; the data itself is never read)."""
    dv, why = await resolve_dataset(session, ctx.scope, ref)
    if dv is None:
        raise MapiError(why or "dataset not found", code=_E.NOT_FOUND, pointer="/dataset")
    if dv.columns:
        try:
            return dv, [ColumnProfile.model_validate(c) for c in dv.columns]
        except ValidationError:  # pragma: no cover - validated when the version was finalized
            pass
    if dv.data_schema is None:
        raise MapiError(
            "the dataset version has no stored schema", code=_E.SCHEMA_INVALID, pointer="/dataset"
        )
    schema = DataSchema.model_validate(dv.data_schema)
    summary = DataSummary.model_validate(dv.summary) if dv.summary else None
    return dv, profiles_from_dataset(schema, summary)


async def stored_dataset(
    session: Session, ctx: Ctx, ref: DatasetRef, *, pointer: str
) -> tuple[m.DatasetVersion, DataSchema]:
    """A stored (ready) dataset version of the request's tenant and project, and the schema
    of its dims and variables, for a Guided analysis that uses the dataset as it is.

    Another project's (or tenant's) dataset is ``404`` like one that does not exist. A
    version without a table schema (a tree or an image collection) is refused in plain
    words: Guided questions are about dims and variables."""
    dv, why = await resolve_dataset(session, ctx.scope, ref)
    if dv is None:
        raise MapiError(why or "dataset not found", code=_E.NOT_FOUND, pointer=pointer)
    if dv.layout != "dataset" or dv.data_schema is None:
        raise MapiError(
            "Guided mode cannot use this dataset: it is not a table of dimensions and "
            "variables. Use another dataset, or upload a file",
            code=_E.SCHEMA_INVALID,
            pointer=pointer,
        )
    return dv, DataSchema.model_validate(dv.data_schema)


def _profile(dv: m.DatasetVersion) -> ProfileView | None:
    """The version's ``profile.json`` (ranges and gaps of its variables), when it has one."""
    if not dv.profile:
        return None
    try:
        return ProfileView.model_validate(dv.profile)
    except ValidationError:
        return None


@router.post(
    "/detect-roles",
    response_model=RoleSuggestions,
    operation_id="detect_roles",
    summary="Suggest a column for every question from column profiles",
    responses=problem_responses(_E.SCHEMA_INVALID, _E.NOT_FOUND, *AUTH_PROBLEMS),
)
async def detect_roles(ctx: Ctx, session: Session, body: DetectRolesRequest) -> RoleSuggestions:
    """Rank the columns for each question of a template and pre-fill the answers.

    Send ``columns`` (profiled in the browser) or name a stored ``dataset`` version; the
    profiles of a stored version come from its ingest run (``columns.json``: the uploaded
    columns, for MFF uploads the pivoted variables) or, for older versions, from its dims
    and variables.

    v0.23: ``stored: true`` (with ``dataset``) answers in the dataset's own dims and
    variables, for a draft on ``stored_dataset``: every column question lists its
    ``options``, ``columns`` describes them, and a required question the dataset cannot
    answer is an ``error`` issue that names the question (the dataset does not fit)."""
    template = _template(body.template_id)
    if body.columns is not None:
        return suggest_roles(template, body.columns)
    assert body.dataset is not None
    if body.stored:
        dv, schema = await stored_dataset(session, ctx, body.dataset, pointer="/dataset")
        summary = DataSummary.model_validate(dv.summary) if dv.summary else None
        return suggest_stored_roles(template, schema, summary, _profile(dv))
    _, columns = await dataset_profiles(session, ctx, body.dataset)
    return suggest_roles(template, columns)


# =============================================================================== drafts


async def validate_draft(
    session: Session,
    ctx: Ctx,
    draft: GuidedDraft,
    columns: list[ColumnProfile] | None,
    *,
    stored: DataSchema | None = None,
) -> GuidedDraft:
    """The draft with the static validator's findings added (against the catalog and the
    schema its mapping promises, or ``stored``: the schema of the stored dataset version a
    draft without a mapping uses). A missing catalog degrades to an info issue."""
    try:
        snapshot = await ctx.catalogs.require(session)
    except CatalogUnavailable:
        return _with(draft, Issue(
            code=_E.INFRA_ERROR, severity=Severity.INFO, pointer="",
            message="the model catalog is not available yet, so the draft was not validated; "
            "validate the spec with POST /v1/specs:validate once the data is uploaded",
        ))  # fmt: skip
    schema = stored
    if draft.mapping is not None:
        try:
            schema = draft_schema(draft.mapping, columns)
        except ValueError:
            return _with(draft, Issue(
                code=_E.SCHEMA_INVALID, severity=Severity.INFO, pointer="/mapping",
                message="the mapping lets the preset decide the dims, so the spec is "
                "validated once the data is ingested (POST /v1/specs:validate)",
            ))  # fmt: skip
    if schema is None:  # a draft on a stored dataset always comes with that dataset's schema
        raise ValueError("a draft without a mapping needs the schema of its stored dataset")
    spec = ModelSpec.model_validate(draft.spec)
    result = validate_spec(spec, snapshot.catalog, schema)
    return draft.model_copy(update={"issues": [*draft.issues, *result.issues]})


def _with(draft: GuidedDraft, issue: Issue) -> GuidedDraft:
    return draft.model_copy(update={"issues": [*draft.issues, issue]})


@router.post(
    "/drafts",
    response_model=GuidedDraft,
    operation_id="create_guided_draft",
    summary="Answers -> ingest mapping + ModelSpec draft (+ YAML); stores nothing",
    responses=problem_responses(
        _E.SCHEMA_INVALID, _E.NOT_FOUND, _E.GUIDED_ANSWERS_INVALID, *AUTH_PROBLEMS
    ),
)
async def create_guided_draft(ctx: Ctx, session: Session, body: GuidedAnswers) -> GuidedDraft:
    """Turn answers into the ingest mapping for the upload, the ``ModelSpec`` (and its YAML)
    for the request's project, and the static validator's findings. ``422
    GUIDED_ANSWERS_INVALID`` points at ``/answers/<question>`` for a missing or impossible
    answer; problems the validator finds come back as ``issues`` (200).

    v0.23: with ``stored_dataset`` the draft uses a dataset version of the request's project
    that is already stored: the answers name its dims and variables, ``mapping`` is ``null``
    and the spec is validated against the version's own schema. ``404`` when the project has
    no such ready version; ``422 GUIDED_ANSWERS_INVALID`` names the question a dataset cannot
    answer."""
    template = _template(body.template_id)
    if body.stored_dataset is None:
        draft = build_draft(template, body, project=ctx.scope.project_id)
        return await validate_draft(session, ctx, draft, body.columns)
    _, schema = await stored_dataset(session, ctx, body.stored_dataset, pointer="/stored_dataset")
    draft = build_draft(template, body, project=ctx.scope.project_id, stored=schema)
    return await validate_draft(session, ctx, draft, None, stored=schema)


@router.post(
    "/requests:compile",
    response_model=ScoreRequest,
    response_model_exclude_none=True,
    operation_id="compile_guided_request",
    summary="What-if scenario, forecast or preset -> the ScoreRequest it stands for ('Run exact')",
    responses=problem_responses(
        _E.SCHEMA_INVALID,
        _E.NOT_FOUND,
        _E.REF_UNRESOLVED,
        _E.SCENARIO_OUT_OF_RANGE,
        _E.MISSING_FUTURE_COVARIATE,
        *AUTH_PROBLEMS,
    ),
)
async def compile_guided(ctx: Ctx, session: Session, body: GuidedCompile) -> ScoreRequest:
    """Compile a slider scenario (``whatif``), a forecast over a horizon or an intervention
    preset (``counterfactual``: channel off, budget x k) into the exact ``ScoreRequest``
    ("Run exact" submits it with ``POST /v1/models/{id}/versions/{v}:score``). The request
    is checked statically against the model version's score metadata (for an
    ``endpoint://`` target, the version the endpoint serves now): an unknown model is
    ``404``, and a request the version cannot score (unknown coordinates, missing future
    covariates under ``future_covariates: supplied``) is ``422`` with JSON pointers.
    A what-if or preset over the fit window (no horizon) scores the data the version was
    fitted on, so the compiled request names that dataset version in ``data``.
    Nothing is stored and no run starts."""
    request = compile_guided_request(body.root)
    mv, _ = await resolve_model_version(session, ctx.scope, request.model)
    if mv is None:
        raise NotFoundError("model", request.model)
    if (
        request.mode == "counterfactual"
        and request.horizon is None
        and request.data is None
        and request.scenario is None
    ):
        request = ScoreRequest.model_validate(
            {
                **request.model_dump(mode="json", by_alias=True, exclude_none=True),
                "data": await fit_dataset_ref(session, mv),
            }
        )
    issues: list[Issue] = []
    await check_score_request(session, ctx.scope, request, mv, issues, catalogs=ctx.catalogs)
    if any(i.severity == Severity.ERROR for i in issues):
        raise ValidationFailed(issues)
    return request
