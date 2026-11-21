"""What the assistant's model may read, and what it may propose (v0.24).

:func:`call_tool` runs one function call of the model for the signed-in person:

1. the name must be one of the functions declared in this turn (:func:`declared_tools`: the
   tools of the task that the project's data level, the Guided lock and the person's own
   permissions allow). Anything else — a name that does not exist, a tool of another task, a
   tool above the project's data level — is an **error result**, and nothing runs;
2. the arguments are validated with the tool's argument model. No argument model has a
   tenant, a project or a user, and every model refuses unknown arguments, so a call that
   names another project is refused here;
3. the person's permission is checked again (:func:`authorize`): the access rule of every
   existing operation the tool mirrors (:data:`mapi_spec.api.ROUTE_ACCESS`), with the
   request's own :class:`~mapi_server.auth.request.RequestAuth`;
4. a **read** tool runs in a new, short transaction: a tenant session of the request's tenant
   (row-level security) for project tools, a platform session for the catalog tools. It
   calls the function the existing route calls (:data:`REUSES` names it for each tool; the
   route's own handler where the query is written in the handler), so the tenant and project
   filter is the route's, not a copy of it. The answer is then cut down to an **allow-list**
   of fields for the project's data level (:data:`~mapi_spec.assistant.AssistantData`), its
   text is normalised, and the whole result is capped
   (:func:`~mapi_spec.tool_results.cap_tool_result`);
5. a **propose** tool never runs anything. The thing it names is read as in step 4 (so it
   exists in the person's project), the body is built with the operation's own request model
   (``ProposeFitArgs.request()`` and its siblings) and a
   :class:`~mapi_spec.assistant.Proposal` comes back whose summary the server wrote from the
   validated values: the action, the target by its stored name, and the settings as a short
   list. No word of the model is in it. The browser confirms a proposal by calling its
   operation with ``Idempotency-Key: asst-<proposal id>``
   (:func:`~mapi_spec.assistant.proposal_idempotency_key`).

Proposals and who gets them:

* ``propose_fit`` — a valid revision of a saved spec of the project, for a person who may
  create runs. In a **Guided-locked** project, a person the lock holds gets it only for a
  Guided analysis (a spec that keeps to its template, the rule the spec routes apply): the
  run route itself does not look at the lock, so the check is here;
* ``propose_exploration`` and ``propose_workflow_run`` — not offered at all to a person the
  Guided lock holds;
* ``propose_report_export`` — a model version of the project and, for an uploaded template,
  one that is ready and makes that format;
* ``propose_save_spec`` — the Guided draft the server built and validated in this turn
  (:attr:`ToolEnv.draft_yaml`; ``NO_DRAFT`` without one). ``fit_after`` follows the
  person's permissions when the call does not say: ``true`` for a person who may create
  runs, else ``false`` (the card then shows "Save the analysis" and says why it does not
  fit). An explicit ``fit_after: true`` from a person who may not create runs is refused.

Data levels (what may leave the workspace; never a row or a cell of a dataset):

* ``off`` — only the catalog tools exist (``recommend_models``, ``get_model_about``,
  ``list_guided_templates``, ``list_workflow_templates``, ``explain_term``). They read the
  **base** catalog and the app's own texts: no session of the tenant is opened, and uploads
  in a tenant's catalog view are left out;
* ``summaries`` — names, the data schema, metrics, the scorecard, stored problems and chart
  captions;
* ``details`` — also column profiles (counts and ranges, never the sample values), the labels
  of dimensions, the end of a run's log and spec text.

Every result goes back to the model only as ``functionResponse`` JSON. Text in it (a column
name, a caption, a log line) is data: the loop never puts it into the instructions.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, cast
from urllib.parse import urlencode

from mapi_spec._dto import new_id
from mapi_spec.about import ChooserAnswer, ChooserResult
from mapi_spec.api import RouteScope
from mapi_spec.assistant import (
    ASSISTANT_MAX_PROPOSALS,
    ASSISTANT_TOOL_RESULT_MAX_BYTES,
    AssistantData,
    AssistantTask,
    PageContext,
    Proposal,
    ProposalField,
    ProposalSummary,
    assistant_data_allows,
)
from mapi_spec.assistant_tools import (
    ASSISTANT_TOOL_NAMES,
    AssistantToolDecl,
    ProposalRequest,
    assistant_tool,
    assistant_tools_for,
    chooser_answers,
)
from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.tenancy import Action, ResourceKind
from mapi_spec.text_safety import normalize_untrusted_text
from mapi_spec.tool_results import cap_tool_result
from pydantic import BaseModel, JsonValue, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mapi_server.auth.request import _CONDITIONAL_ALSO, RequestAuth, access_for
from mapi_server.db import models as m
from mapi_server.services.guided import is_guided_locked

if TYPE_CHECKING:
    from mapi_server.context import ServerContext

__all__ = [
    "CATALOG_TOOLS",
    "ERROR_MESSAGE_CHARS",
    "LOG_TAIL_LINES",
    "REUSES",
    "SPEC_TEXT_CHARS",
    "ToolEnv",
    "ToolOutcome",
    "authorize",
    "call_tool",
    "context_readable",
    "declared_tools",
    "guided_locked_for",
    "lookup_term",
    "permitted",
    "recommendations",
    "required_operations",
]

log = logging.getLogger(__name__)

ERROR_MESSAGE_CHARS: Final = 300
LOG_TAIL_LINES: Final = 40
"""Most lines of the end of a run's log that ``get_run`` returns at ``details``."""
SPEC_TEXT_CHARS: Final = 12_000
"""Most characters of a spec's text that ``get_spec`` returns."""
_NAME: Final = 200
_TEXT: Final = 600
_LINE: Final = 300
_LIST: Final = 50

CATALOG_TOOLS: Final = frozenset(
    {
        "recommend_models",
        "get_model_about",
        "list_guided_templates",
        "list_workflow_templates",
        "explain_term",
    }
)
"""The tools that read nothing of a tenant (the only tools at the data level ``off``)."""

REUSES: Final[dict[str, str]] = {
    "recommend_models": "mapi_server.api.meta.recommend_catalog_items (the route handler)",
    "get_model_about": "mapi_server.api.meta.catalog_abouts on the base catalog",
    "list_guided_templates": "mapi_server.api.guided.list_guided_templates (the route handler)",
    "list_workflow_templates": "mapi_server.services.workflows.node_catalog.templates_for "
    "on the base catalog",
    "explain_term": "mapi_spec.glossary (the words of the model and run pages), "
    "mapi_spec.dashboards.GLOSSARY and mapi_spec.scorecard.SCORECARD_CHECKS",
    "list_datasets": "mapi_server.api.datasets.list_datasets (the route handler)",
    "get_dataset_summary": "mapi_server.api.datasets.get_dataset and get_dataset_version "
    "(the route handlers); at details mapi_server.api.guided.dataset_profiles",
    "detect_roles": "mapi_server.api.guided.detect_roles (the route handler)",
    "list_runs": "mapi_server.api.runs.list_runs (the route handler)",
    "get_run": "mapi_server.api.runs.get_run (the route handler); at details the end of "
    "run_logs' table after the same mapi_server.services.runs.load_run check",
    "get_model_version": "mapi_server.api.models.get_model and get_model_version (the route "
    "handlers)",
    "list_plots": "mapi_server.api.models.list_plots (the route handler)",
    "list_explorations": "mapi_server.api.explore.list_model_explorations (the route handler)",
    "list_workflows": "mapi_server.api.workflows.list_workflows (the route handler)",
    "list_report_templates": "mapi_server.services.reports.list_templates",
    "get_spec": "mapi_server.api.specs.get_spec and get_spec_revision (the route handlers)",
    "propose_fit": "mapi_server.api.specs.get_spec_revision, then ProposeFitArgs.request "
    "(RunCreate)",
    "propose_exploration": "mapi_server.api.datasets.get_dataset_version or "
    "mapi_server.api.models.get_model_version, then ProposeExplorationArgs.request",
    "propose_report_export": "mapi_server.api.models.get_model_version and "
    "mapi_server.services.reports.get_template, then ProposeReportExportArgs.request",
    "propose_workflow_run": "mapi_server.api.workflows.get_workflow, then "
    "ProposeWorkflowRunArgs.request",
    "propose_save_spec": "ProposeSaveSpecArgs.request (SpecCreate) on the draft of the turn",
}
"""The existing function each tool calls (no tool has a query of its own, but the log tail)."""

_EXTRA_ACCESS: Final[dict[str, tuple[str, ...]]] = {
    # other existing operations a tool reads through, beyond AssistantToolDecl.access
    "get_dataset_summary": ("get_dataset_version",),
    "detect_roles": ("get_dataset",),
    "get_model_version": ("get_model",),
    "list_plots": ("get_model",),
    "list_explorations": ("get_model",),
    "get_spec": ("get_spec_revision",),
}
_DETAILS_ACCESS: Final[dict[str, tuple[str, ...]]] = {
    # ... and what the data level ``details`` adds
    "get_run": ("run_logs",),
    "get_dataset_summary": ("detect_roles",),
}


# ===================================================================================== types


@dataclass(frozen=True, slots=True)
class ToolEnv:
    """One turn's view of the request: who asks, in which project, at which data level.

    ``ctx`` is the request's own context (``ctx.scope`` is the project of the request and
    ``ctx.request`` the caller). ``declared`` holds the names declared to the model in this
    turn. ``guided_locked``: the caller is held to Guided mode in this project.

    ``draft_yaml`` is the spec text of a Guided draft the server built **and validated** in
    this turn (``None`` until a task builds one); ``draft_target`` and ``draft_settings``
    are what the card of its proposal shows (the name of the analysis; the template, the
    dataset and the answers, all read or checked by the server).

    ``report_of`` and ``report_charts`` (the report plan only): the model version the plan
    is for and the charts of its report, in report order, so ``list_plots`` answers with
    exactly the charts a narrative may name."""

    ctx: ServerContext
    auth: RequestAuth
    task: AssistantTask
    level: AssistantData
    declared: frozenset[str]
    draft_yaml: str | None = None
    guided_locked: bool = False
    draft_target: str | None = None
    draft_settings: tuple[tuple[str, str], ...] = ()
    report_of: tuple[str, int] | None = None
    report_charts: tuple[Mapping[str, Any], ...] = field(default=())

    def allows(self, needed: AssistantData) -> bool:
        return assistant_data_allows(self.level, needed)


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """The ``functionResponse`` body of one call (``{"result": …}`` or ``{"error": {"code",
    "message"}}``) and, for an accepted propose call, its proposal."""

    response: dict[str, Any]
    ok: bool
    proposal: Proposal | None = None
    truncated: bool = False


class _ToolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(code: str, message: str) -> ToolOutcome:
    return ToolOutcome({"error": {"code": code, "message": message[:ERROR_MESSAGE_CHARS]}}, False)


# ============================================================================= authorisation


def required_operations(
    decl: AssistantToolDecl, args: BaseModel | None, level: AssistantData
) -> tuple[str, ...]:
    """The existing operations whose access rule a call of ``decl`` must pass. With ``args``
    the operations of this very call; without, the least a person needs to be offered the
    tool at all."""
    if decl.name == "propose_exploration":
        if args is None:
            return ()  # either target: see permitted()
        target = getattr(args, "target", None)
        return ("explore_dataset_version" if target == "dataset" else "explore_model_version",)
    if decl.name == "propose_save_spec":
        fit = bool(getattr(args, "fit_after", False)) if args is not None else False
        return ("create_spec", "create_run") if fit else ("create_spec",)
    ops = decl.access + _EXTRA_ACCESS.get(decl.name, ())
    if assistant_data_allows(level, "details"):
        ops += _DETAILS_ACCESS.get(decl.name, ())
    return ops


def authorize(auth: RequestAuth, operations: Sequence[str]) -> None:
    """Raise ``FORBIDDEN`` unless the caller of ``auth`` passes the access rule of every
    operation, exactly as the request gate applies it to that operation's own route
    (:func:`mapi_server.auth.request._resolve`). An unknown operation is refused."""
    for op in operations:
        rule = access_for(op)
        if auth.context is None:
            raise MapiError("sign in first", code=ErrorCode.FORBIDDEN)
        if rule.scope is RouteScope.PROJECT and auth.scope is None:
            raise MapiError("this needs a project", code=ErrorCode.FORBIDDEN)
        if rule.resource is not None and rule.action is not None:
            auth.require(rule.action, rule.resource)
            if op not in _CONDITIONAL_ALSO:
                for resource, action in rule.also:
                    auth.require(action, resource)


def _allowed(auth: RequestAuth, operations: Sequence[str]) -> bool:
    try:
        authorize(auth, operations)
    except MapiError:
        return False
    return True


def permitted(decl: AssistantToolDecl, auth: RequestAuth, level: AssistantData) -> bool:
    """May the caller be offered ``decl`` at all?"""
    if decl.name == "propose_exploration":
        return any(_allowed(auth, (op,)) for op in decl.access)
    return _allowed(auth, required_operations(decl, None, level))


async def guided_locked_for(ctx: ServerContext, auth: RequestAuth) -> bool:
    """Is the caller held to Guided mode in the request's project? The rule of
    :func:`mapi_server.services.guided.enforce_guided_lock`: the project is locked and the
    caller may not update the project."""
    if auth.scope is None or auth.allows(Action.UPDATE, ResourceKind.PROJECT):
        return False
    async with ctx.db.tenant_session(auth.scope.tenant_id) as s:
        return await is_guided_locked(s, auth.scope)


def declared_tools(
    task: AssistantTask, *, level: AssistantData, guided_locked: bool, auth: RequestAuth
) -> tuple[AssistantToolDecl, ...]:
    """The tools of one turn: those of the task that the project's data level and the Guided
    lock allow (:func:`~mapi_spec.assistant_tools.assistant_tools_for`), without the tools
    the caller has no permission for."""
    return tuple(
        t
        for t in assistant_tools_for(task, data=level, guided_locked=guided_locked)
        if permitted(t, auth, level)
    )


# ================================================================================== helpers


def _t(value: object, max_len: int = _TEXT) -> str | None:
    """Text of a workspace or of a run, normalised and cut (``None`` stays ``None``)."""
    if value is None:
        return None
    return normalize_untrusted_text(str(value), max_len=max_len)


def _ts(value: object) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _enum(value: object) -> object:
    return getattr(value, "value", value)


def _num(value: object) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if value == value and abs(value) != float("inf") else None


def _issues(issues: Sequence[Any], limit: int = 10) -> list[dict[str, Any]]:
    return [
        {
            "code": str(_enum(i.code)),
            "severity": str(_enum(i.severity)),
            "pointer": _t(i.pointer, _NAME),
            "message": _t(i.message),
            "suggested_action": _t(i.suggested_action),
        }
        for i in list(issues)[:limit]
    ]


# ============================================================================= catalog tools
# These take a platform session (as their routes do) and read nothing of a tenant.


RECOMMENDATION_LIMIT: Final = 5
"""How many ranked items ``recommend_models`` and the result of ``choose_model`` hold."""


async def recommendations(
    ctx: ServerContext, s: AsyncSession, answers: Sequence[ChooserAnswer]
) -> ChooserResult:
    """The app's own ranking of the base catalog for ``answers``: the handler of ``GET
    /v1/catalog/recommendations`` (so :func:`mapi_spec.about.recommend` on the same
    candidates as "Help me choose"). ``s`` is a platform session, as that route's."""
    from starlette.requests import Request

    from mapi_server.api.meta import recommend_catalog_items

    # the route reads its answers from the query: hand it the same answers as a query
    query = [(a.question_id, v) for a in answers for v in a.values]
    request = Request(
        {"type": "http", "method": "GET", "headers": [], "query_string": urlencode(query).encode()}
    )
    return await recommend_catalog_items(request, ctx, s, kind=None, limit=RECOMMENDATION_LIMIT)


async def _recommend_models(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    result = await recommendations(env.ctx, s, chooser_answers(args))
    return {
        "items": [
            {
                "kind": r.kind.value,
                "id": r.id,
                "title": r.title,
                "summary_plain": r.summary_plain,
                "reasons_plain": list(r.reasons_plain)[:6],
                "cautions_plain": list(r.cautions_plain)[:6],
                "difficulty": r.difficulty.value,
                "typical_runtime": r.typical_runtime.value,
            }
            for r in result.items
        ],
        "answered": list(result.answered),
        "unanswered": list(result.unanswered),
    }


async def _get_model_about(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_server.api.meta import catalog_abouts

    item_id = str(getattr(args, "item_id", ""))
    snapshot = await env.ctx.catalogs.require(s)  # the base catalog: no tenant uploads
    found = [a for a in catalog_abouts(snapshot.catalog) if a.id == item_id]
    if not found:
        raise _ToolError("NOT_FOUND", "no catalog item has this id")
    return {
        "items": [
            {
                "kind": a.kind.value,
                "id": a.id,
                "title": a.about.title,
                "summary_plain": a.about.summary_plain,
                "use_when": list(a.about.use_when),
                "avoid_when": list(a.about.avoid_when),
                "data_needs": list(a.about.data_needs),
                "assumptions": list(a.about.assumptions),
                "outputs": list(a.about.outputs),
                "difficulty": a.about.difficulty.value,
                "typical_runtime": a.about.typical_runtime.value,
                "example": a.about.example,
            }
            for a in found[:3]
        ]
    }


async def _list_guided_templates(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_server.api.guided import list_guided_templates

    page = await list_guided_templates(limit=_LIST, cursor=None)
    return {
        "items": [
            {
                "id": t.id,
                "title": t.title,
                "description_plain": t.description_plain,
                "family": t.family,
                "available": t.plugin_available,
                "questions": [
                    {
                        "id": q.id,
                        "prompt_plain": q.prompt_plain,
                        "kind": q.kind,
                        "required": q.required,
                    }
                    for q in t.questions
                    if q.ui_level == "basic"
                ][:20],
            }
            for t in page.items
        ]
    }


async def _list_workflow_templates(
    env: ToolEnv, s: AsyncSession, args: BaseModel
) -> dict[str, Any]:
    from mapi_server.services.workflows.node_catalog import templates_for

    # the base catalog (as ``recommend_models``): the built-in and plugin templates, without
    # the uploads of the caller's tenant view that the route adds
    gallery = templates_for(await env.ctx.catalogs.require(s))
    return {
        "items": [
            {
                "id": t.id,
                "title": t.about.title,
                "summary_plain": t.about.summary_plain,
                "tags": list(t.tags)[:10],
            }
            for _, t in sorted(gallery.items())[:_LIST]
        ]
    }


def lookup_term(term: str) -> dict[str, Any] | None:
    """What the app says about one of its words, or ``None`` when it has no stored
    explanation. In this order:

    1. a name of the model and run pages (:mod:`mapi_spec.glossary`: metrics, the checks of
       a fit, the rows of the Capabilities card; other spellings and ``coverage_<level>``
       names count). The assistant works on those pages, so this meaning comes first. When
       the same word also is a word of a dashboard with **another** meaning (``accuracy``,
       ``bias``), that meaning is given too, labelled (``on_a_dashboard``);
    2. a word of a dashboard (:data:`mapi_spec.dashboards.GLOSSARY`);
    3. a check of the scorecard, by its id, code or metric
       (:data:`mapi_spec.scorecard.SCORECARD_CHECKS`).

    An explanation's ``terms`` are kept only when this function knows them."""
    from mapi_spec.dashboards import GLOSSARY
    from mapi_spec.glossary import model_term, model_term_key
    from mapi_spec.scorecard import SCORECARD_CHECKS

    term = term.strip().lower()
    glossary: dict[str, str] = {str(k): v for k, v in GLOSSARY.items()}
    found = model_term(term)
    if found is not None:
        out: dict[str, Any] = {
            "term": term,
            "source": "model_pages",
            "key": model_term_key(term),
            "label": found.label,
            "text": found.text,
        }
        if term in glossary and glossary[term] != found.text:
            out["on_a_dashboard"] = glossary[term]
        return out
    if term in glossary:
        return {"term": term, "source": "glossary", "text": glossary[term]}
    for check in SCORECARD_CHECKS.values():
        names = {check.id.lower(), check.code.lower(), check.metric.lower()}
        if term in names or check.metric.lower().startswith(term + "_"):
            return {
                "term": term,
                "source": "scorecard",
                "check": check.title,
                "category": check.category,
                "what_to_do_when_it_fails": check.suggested_action,
            }
    return None


async def _explain_term(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    found = lookup_term(str(getattr(args, "term", "")))
    if found is None:
        raise _ToolError(
            "NOT_FOUND",
            "the app has no stored explanation of this word; explain it in plain language "
            "yourself, and say that it is your own explanation",
        )
    return found


# ============================================================================= project tools
# These take a tenant session of the request's tenant and call the route's own function with
# the request's context, so the project filter is the route's.


async def _list_datasets(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_server.api.datasets import list_datasets

    page = await list_datasets(env.ctx, s, limit=int(getattr(args, "limit", 20)), cursor=None)
    return {
        "items": [
            {
                "id": d.id,
                "name": _t(d.name, _NAME),
                "description": _t(d.description),
                "latest_version": d.latest_version,
                "updated_at": _ts(d.updated_at),
            }
            for d in page.items
        ],
        "more": page.next_cursor is not None,
    }


def _schema(version: Any, *, labels: bool) -> dict[str, Any]:
    """Dims and variables of a dataset version: names, kinds, sizes and ranges. ``labels``
    (``details``) adds the first labels of each dimension."""
    out: dict[str, Any] = {}
    schema = version.data_schema
    summary = version.summary
    coords = summary.coords if summary is not None else {}
    if schema is not None:
        dims: list[Any] = []
        for name, dim in list(schema.dims.items())[:_LIST]:
            row: dict[str, Any] = {"name": _t(name, _NAME), "kind": dim.kind}
            c = coords.get(name)
            if c is not None:
                row["size"] = c.size
                row["freq"] = c.freq
                if c.kind == "time":  # a date range is not a cell; labels come at details
                    row["start"] = _t(c.start, 40)
                    row["end"] = _t(c.end, 40)
                if labels and c.values is not None:
                    row["labels"] = [_t(v, 80) for v in list(c.values)[:20]]
            dims.append(row)
        out["dims"] = dims
        out["variables"] = [
            {
                "name": _t(name, _NAME),
                "dtype": var.dtype,
                "role": str(_enum(var.role)),
                "dims": [_t(d, _NAME) for d in var.dims],
                "units": _t(var.units, 40),
                "description": _t(var.description),
            }
            for name, var in list(schema.vars.items())[:200]
        ]
    return out


async def _get_dataset_summary(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_spec.refs import DatasetRef

    from mapi_server.api.datasets import get_dataset, get_dataset_version
    from mapi_server.api.guided import dataset_profiles

    dataset_id = str(getattr(args, "dataset_id", ""))
    ds = await get_dataset(env.ctx, s, dataset_id)
    out: dict[str, Any] = {
        "id": ds.id,
        "name": _t(ds.name, _NAME),
        "description": _t(ds.description),
        "latest_version": ds.latest_version,
    }
    if ds.about is not None:
        out["about"] = {
            "description_user": _t(ds.about.description_user),
            "summary_generated": _t(ds.about.summary_generated),
            "highlights": [_t(h, _LINE) for h in ds.about.highlights[:10]],
            "warnings_plain": [_t(w, _LINE) for w in ds.about.warnings_plain[:10]],
        }
    number = getattr(args, "version", None) or ds.latest_version
    if number is None:
        return out
    version = await get_dataset_version(env.ctx, s, dataset_id, int(number))
    out["version"] = version.version
    out["status"] = str(_enum(version.status))
    out["size_bytes"] = version.size_bytes
    out["layout"] = version.layout
    out["issues"] = _issues(version.issues)
    details = env.allows("details")
    out.update(_schema(version, labels=details))
    if details and version.status.value == "ready":
        ref = DatasetRef(env.ctx.scope.project_id, ds.name, f"v{version.version}")
        try:
            _, profiles = await dataset_profiles(s, env.ctx, ref)
        except MapiError:
            profiles = []
        # counts and ranges only: ``sample`` holds cell values and is never sent
        out["columns"] = [
            {
                "name": _t(p.name, _NAME),
                "dtype": p.dtype,
                "n_rows": p.n_rows,
                "n_missing": p.n_missing,
                "n_distinct": p.n_distinct,
                "min": _num(p.min),
                "max": _num(p.max),
                "min_date": _t(p.min_date, 40),
                "max_date": _t(p.max_date, 40),
                "detected_freq": _t(p.detected_freq, 16),
            }
            for p in profiles[:200]
        ]
    return out


async def _detect_roles(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_spec.guided import DetectRolesRequest

    from mapi_server.api.datasets import get_dataset
    from mapi_server.api.guided import detect_roles

    ds = await get_dataset(env.ctx, s, str(getattr(args, "dataset_id", "")))
    number = getattr(args, "version", None)
    ref = f"dataset://{env.ctx.scope.project_id}/{ds.name}" + (f"@v{number}" if number else "")
    body = DetectRolesRequest.model_validate(
        {"template_id": getattr(args, "template_id", ""), "dataset": ref, "stored": True}
    )
    found = await detect_roles(env.ctx, s, body)
    asked = _questions_of(found.template_id)
    return {
        "template_id": found.template_id,
        "dataset_id": ds.id,
        "questions": [
            {
                "question_id": q.question_id,
                **asked.get(q.question_id, {}),
                "answer": q.answer if isinstance(q.answer, str | int | float | bool) else None,
                "answers": [_t(v, _NAME) for v in q.answer[:20]]
                if isinstance(q.answer, list)
                else None,
                "options": [_t(o, _NAME) for o in (q.options or [])[:30]],
                "candidates": [
                    {"column": _t(c.column, _NAME), "confidence": c.confidence}
                    for c in q.candidates[:3]
                ],
            }
            for q in found.questions[:40]
        ],
        "unassigned": [_t(c, _NAME) for c in found.unassigned[:30]],
        "issues": _issues(found.issues),
    }


def _questions_of(template_id: str) -> dict[str, dict[str, Any]]:
    """What each question of a Guided template asks, by question id: its words, its kind,
    whether it needs an answer, and its choices or number limits. Text of the app's own
    catalog; it goes to the model in the function result, like every other text."""
    from mapi_spec.guided import GUIDED_TEMPLATES

    template = GUIDED_TEMPLATES.get(template_id)
    if template is None:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for q in template.questions:
        row: dict[str, Any] = {
            "prompt_plain": _t(q.prompt_plain, _LINE),
            "kind": q.kind,
            "required": q.required and q.default is None,
        }
        if q.choices:
            row["choices"] = [
                {"value": _t(c.value, 64), "label": _t(c.label, _NAME)} for c in q.choices[:32]
            ]
        if q.kind == "number":
            row["minimum"], row["maximum"] = _num(q.minimum), _num(q.maximum)
        out[q.id] = row
    return out


def _run_row(run: Any) -> dict[str, Any]:
    return {
        "id": run.id,
        "kind": str(_enum(run.kind)),
        "state": str(_enum(run.state)),
        "name": _t(run.name, _NAME),
        "failure_class": str(_enum(run.failure_class)) if run.failure_class else None,
        "spec_id": run.spec_id,
        "spec_revision": run.spec_revision,
        "created_at": _ts(run.created_at),
        "finished_at": _ts(run.finished_at),
    }


async def _list_runs(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_spec.run import RunState

    from mapi_server.api.runs import list_runs

    page = await list_runs(
        env.ctx,
        s,
        limit=int(getattr(args, "limit", 20)),
        cursor=None,
        kind=None,
        state=RunState.FAILED if getattr(args, "failed_only", False) else None,
        spec_id=None,
        parent_run_id=None,
        experiment_id=None,
        name=None,
        tag=None,
        filters=None,
        order_by=None,
        column=None,
    )
    return {"items": [_run_row(r) for r in page.items], "more": page.next_cursor is not None}


async def _log_tail(s: AsyncSession, run_id: str) -> list[Any]:
    """The last lines of a run's captured log, oldest first. The run was already loaded for
    the caller's project by the route's own handler; ``GET /v1/runs/{id}/logs`` reads the
    same table oldest first, and structured ``user`` lines are left out as it leaves them."""
    stmt = (
        select(m.RunLog)
        .where(m.RunLog.run_id == run_id, m.RunLog.stream != "user")
        .order_by(m.RunLog.attempt.desc(), m.RunLog.seq.desc())
        .limit(LOG_TAIL_LINES)
    )
    rows = list((await s.execute(stmt)).scalars())
    return [{"stream": r.stream, "line": _t(r.line, _LINE)} for r in reversed(rows)]


async def _get_run(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_server.api.runs import get_run

    run = await get_run(env.ctx, s, str(getattr(args, "run_id", "")))
    out = _run_row(run)
    out["attempt"] = run.attempt
    out["dataset_id"] = run.dataset_id
    out["output_model_version_id"] = run.output_model_version_id
    out["started_at"] = _ts(run.started_at)
    if run.problem is not None:
        p = run.problem
        out["problem"] = {
            "code": str(_enum(p.code)),
            "title": _t(p.title, _NAME),
            "detail": _t(p.detail),
            "text": _t(p.untrusted_text),
            "errors": _issues(p.errors),
        }
    if env.allows("details"):
        out["log_tail"] = await _log_tail(s, run.id)
    return out


async def _model_version(env: ToolEnv, s: AsyncSession, args: BaseModel) -> Any:
    """The model version a call names (the latest without ``version``), for the caller's
    project: the routes' own handlers."""
    from mapi_server.api.models import get_model, get_model_version

    model_id = str(getattr(args, "model_id", ""))
    number = getattr(args, "version", None)
    if number is None:
        model = await get_model(env.ctx, s, model_id)
        number = model.latest_version
        if number is None:
            raise _ToolError("NOT_FOUND", "this model has no version yet")
    return await get_model_version(env.ctx, s, model_id, int(number))


async def _get_model_version(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    mv = await _model_version(env, s, args)
    out: dict[str, Any] = {
        "model_id": mv.model_id,
        "version": mv.version,
        "status": mv.status,
        "run_id": mv.run_id,
        "plugin": _t(mv.lineage.plugin, _NAME),
        "engine": _t(mv.lineage.engine, _NAME),
        "metrics": {
            str(k)[:80]: _num(v) for k, v in list(mv.metrics.items())[:60] if _num(v) is not None
        },
        "diagnostics": [
            {
                "code": _t(d.code, 80),
                "severity": d.severity,
                "metric": _t(d.metric, 80),
                "value": _num(d.value),
                "threshold": _num(d.threshold),
                "message_plain": _t(d.message_plain),
                "suggested_action": _t(d.suggested_action),
            }
            for d in mv.diagnostics[:30]
        ],
    }
    if mv.scorecard is not None:
        out["scorecard"] = {
            "overall": mv.scorecard.overall,
            "items": [
                {
                    "code": _t(i.code, 80),
                    "status": i.status,
                    "title": _t(i.title, _NAME),
                    "message_plain": _t(i.message_plain),
                    "metric": _t(i.metric, 80),
                    "value": _num(i.value),
                    "threshold": _num(i.threshold),
                    "suggested_action": _t(i.suggested_action),
                    "category": i.category,
                }
                for i in mv.scorecard.items[:40]
            ],
            "skipped": {
                str(k)[:80]: _t(v, _LINE) for k, v in list(mv.scorecard.skipped.items())[:20]
            },
        }
    return out


async def _list_plots(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_server.api.models import list_plots

    mv = await _model_version(env, s, args)
    if env.report_of == (mv.model_id, mv.version):
        # the plan of a report: exactly the charts of that report, in report order (the
        # first 24 as the export picks them), so the plan can name every chart it is given
        return {
            "model_id": mv.model_id,
            "version": mv.version,
            "report_charts": True,
            "items": [
                {
                    "id": _t(c.get("id"), _NAME),
                    "title": _t(c.get("title"), _NAME),
                    "kind": _t(c.get("kind"), 40),
                    "caption_plain": _t(c.get("caption")),
                }
                for c in env.report_charts
            ],
            "more": False,
        }
    page = await list_plots(env.ctx, s, mv.model_id, mv.version, limit=_LIST, cursor=None)
    return {
        "model_id": mv.model_id,
        "version": mv.version,
        "items": [
            {
                "id": _t(p.id, _NAME),
                "title": _t(p.title, _NAME),
                "kind": p.kind,
                "caption_plain": _t(p.caption_plain),
            }
            for p in page.items
        ],
        "more": page.next_cursor is not None,
    }


async def _list_explorations(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_server.api.explore import list_model_explorations
    from mapi_server.services.explore import SAVED_MAX

    mv = await _model_version(env, s, args)
    page = await list_model_explorations(env.ctx, s, mv.model_id, mv.version, limit=SAVED_MAX)
    return {
        "model_id": mv.model_id,
        "version": mv.version,
        "items": [
            {
                "run_id": e.run.id,
                "state": str(_enum(e.run.state)),
                "created_at": _ts(e.run.created_at),
                "sections": [
                    {
                        "section": _t(x.section, 80),
                        "status": x.status,
                        "message_plain": _t(x.message_plain),
                    }
                    for x in (e.index.sections if e.index is not None else [])[:30]
                ],
            }
            for e in page.items
        ],
    }


async def _list_workflows(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_server.api.workflows import list_workflows

    page = await list_workflows(
        env.ctx, s, limit=int(getattr(args, "limit", 20)), cursor=None, archived=False
    )
    return {
        "items": [
            {
                "id": w.id,
                "name": _t(w.name, _NAME),
                "description": _t(w.description),
                "latest_revision": w.latest_revision,
                "template": _t(w.template, _NAME),
            }
            for w in page.items
        ],
        "more": page.next_cursor is not None,
    }


async def _list_report_templates(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    from mapi_server.services.reports import list_templates

    return {
        "items": [
            {
                "id": t.id,
                "name": _t(t.name, _NAME),
                "builtin": t.builtin,
                "formats": list(t.formats),
                "state": t.state,
                "description": _t(t.description),
            }
            for t in (await list_templates(s, env.ctx))[:_LIST]
        ]
    }


async def _spec_revision(env: ToolEnv, s: AsyncSession, spec_id: str, revision: int | None) -> Any:
    """``(name, revision)`` of a spec of the caller's project (the latest without
    ``revision``): the routes' own handlers."""
    from mapi_server.api.specs import get_spec, get_spec_revision

    doc = await get_spec(env.ctx, s, spec_id)
    if revision is not None:
        return doc.name, await get_spec_revision(env.ctx, s, spec_id, int(revision))
    if doc.latest is None:
        raise _ToolError("NOT_FOUND", "this spec has no revision")
    return doc.name, doc.latest


async def _get_spec(env: ToolEnv, s: AsyncSession, args: BaseModel) -> dict[str, Any]:
    name, rev = await _spec_revision(
        env, s, str(getattr(args, "spec_id", "")), getattr(args, "revision", None)
    )
    text = rev.yaml or ""
    return {
        "spec_id": rev.spec_id,
        "name": _t(name, _NAME),
        "kind": rev.kind,
        "revision": rev.revision,
        "valid": rev.valid,
        "text": _t(text, SPEC_TEXT_CHARS),
        "text_cut": len(text) > SPEC_TEXT_CHARS,
        "issues": _issues(rev.issues, 20),
    }


_Handler = Callable[[ToolEnv, AsyncSession, BaseModel], Awaitable[dict[str, Any]]]

_READ: Final[dict[str, _Handler]] = {
    "recommend_models": _recommend_models,
    "get_model_about": _get_model_about,
    "list_guided_templates": _list_guided_templates,
    "list_workflow_templates": _list_workflow_templates,
    "explain_term": _explain_term,
    "list_datasets": _list_datasets,
    "get_dataset_summary": _get_dataset_summary,
    "detect_roles": _detect_roles,
    "list_runs": _list_runs,
    "get_run": _get_run,
    "get_model_version": _get_model_version,
    "list_plots": _list_plots,
    "list_explorations": _list_explorations,
    "list_workflows": _list_workflows,
    "list_report_templates": _list_report_templates,
    "get_spec": _get_spec,
}


# ================================================================================ proposals


def _proposal(
    request: ProposalRequest,
    *,
    action: str,
    target: str,
    settings: Sequence[tuple[str, object]] = (),
    fit_after: bool = False,
) -> Proposal:
    return Proposal.model_validate(
        {
            "id": new_id("prp"),
            "operation_id": request.operation_id,
            "path_params": request.path_params,
            "body": request.body,
            "summary": ProposalSummary(
                action=action,
                target=target,
                settings=[ProposalField(label=k, value=str(v)) for k, v in settings][:12],
            ),
            "fit_after": fit_after,
        }
    )


async def _propose_fit(env: ToolEnv, s: AsyncSession, args: Any) -> Proposal:
    from mapi_spec.guided import guided_lock_issues

    name, rev = await _spec_revision(env, s, args.spec_id, args.revision)
    if not rev.valid:
        raise _ToolError("INVALID", "this spec revision has validation problems and cannot be fit")
    if env.guided_locked and guided_lock_issues(rev.document):
        # the run route does not apply the lock; a locked person gets no proposal for a
        # spec they could not have written themselves
        raise _ToolError(
            "NOT_AVAILABLE",
            "this project is locked to Guided mode, and this spec is not a Guided analysis",
        )
    return _proposal(
        args.request(),
        action="Fit the model",
        target=f"{name}, revision {rev.revision}",
        settings=[("Kind", "fit")],
    )


async def _propose_exploration(env: ToolEnv, s: AsyncSession, args: Any) -> Proposal:
    from mapi_server.api.datasets import get_dataset, get_dataset_version
    from mapi_server.api.models import get_model, get_model_version

    if args.target == "dataset":
        ds = await get_dataset(env.ctx, s, args.id)
        dv = await get_dataset_version(env.ctx, s, args.id, args.version)
        target = f"{ds.name}, version {dv.version}"
    else:
        model = await get_model(env.ctx, s, args.id)
        mv = await get_model_version(env.ctx, s, args.id, args.version)
        target = f"{model.name}, version {mv.version}"
    return _proposal(
        args.request(),
        action="Compute Explorer sections",
        target=target,
        settings=[("Sections", ", ".join(args.sections) if args.sections else "all")],
    )


async def _propose_report_export(env: ToolEnv, s: AsyncSession, args: Any) -> Proposal:
    from mapi_server.api.models import get_model, get_model_version
    from mapi_server.services.reports import get_template

    model = await get_model(env.ctx, s, args.model_id)
    mv = await get_model_version(env.ctx, s, args.model_id, args.version)
    template = args.builtin_template
    if args.template_id is not None:
        authorize(env.auth, ("get_report_template",))
        stored = await get_template(s, env.ctx, args.template_id)
        if stored.state != "ready" or args.format not in stored.formats:
            raise _ToolError("INVALID", "this report template cannot make a file of this format")
        template = stored.name
    return _proposal(
        args.request(),
        action="Export the report",
        target=f"{model.name}, version {mv.version}",
        settings=[("Format", args.format), ("Template", template)],
    )


async def _propose_workflow_run(env: ToolEnv, s: AsyncSession, args: Any) -> Proposal:
    from mapi_server.api.workflows import get_workflow

    authorize(env.auth, ("get_workflow",))
    wf = await get_workflow(env.ctx, s, args.workflow_id)
    revision = args.revision if args.revision is not None else wf.latest_revision
    if not 1 <= revision <= wf.latest_revision:
        raise _ToolError("NOT_FOUND", "this workflow has no such revision")
    return _proposal(
        args.request(),
        action="Run the workflow",
        target=f"{wf.name}, revision {revision}",
        settings=[("Revision", revision)],
    )


async def _propose_save_spec(env: ToolEnv, s: AsyncSession, args: Any) -> Proposal:
    if env.draft_yaml is None:
        raise _ToolError(
            "NO_DRAFT", "no analysis was prepared in this turn, so there is nothing to save"
        )
    if args.fit_after:
        fit = "yes, after it is saved"
    elif _allowed(env.auth, ("create_run",)):
        fit = "no"
    else:
        fit = "no: your role in this project cannot start a fit"
    return _proposal(
        args.request(spec_yaml=env.draft_yaml),
        action="Save the analysis" + (" and fit the model" if args.fit_after else ""),
        target=env.draft_target or "A new Guided analysis",
        settings=[*env.draft_settings[:11], ("Fit the model", fit)],
        fit_after=bool(args.fit_after),
    )


_PROPOSE: Final[dict[str, Callable[[ToolEnv, AsyncSession, Any], Awaitable[Proposal]]]] = {
    "propose_fit": _propose_fit,
    "propose_exploration": _propose_exploration,
    "propose_report_export": _propose_report_export,
    "propose_workflow_run": _propose_workflow_run,
    "propose_save_spec": _propose_save_spec,
}

if set(_READ) | set(_PROPOSE) != set(ASSISTANT_TOOL_NAMES):  # pragma: no cover - import check
    raise RuntimeError("the assistant's tool handlers and its declarations disagree")


# ================================================================================= the call


def _mapi_error(exc: MapiError) -> ToolOutcome:
    return _error(exc.code.value, _t(exc.detail, ERROR_MESSAGE_CHARS) or "")


async def call_tool(
    env: ToolEnv, name: str, raw_args: Mapping[str, Any], *, proposals_so_far: int = 0
) -> ToolOutcome:
    """Run one function call of the model for the caller of ``env`` (see the module text).
    Never raises for anything the model sent: the answer is a result or an error result."""
    if name not in ASSISTANT_TOOL_NAMES:
        return _error("UNKNOWN_FUNCTION", "there is no function with this name")
    if name not in env.declared:
        return _error("NOT_AVAILABLE", "this function is not available for this task here")
    decl = assistant_tool(name)
    # the declaration holds for this very call too (the declared list was built once)
    if not env.allows(decl.data) or env.task not in decl.tasks:
        return _error("NOT_AVAILABLE", "this function is not available for this task here")
    try:
        args = decl.args.model_validate(dict(raw_args))
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})[:8]
        return _error(
            "INVALID_ARGUMENTS",
            "the arguments are not valid: " + ", ".join(f or "(the arguments)" for f in fields),
        )
    if name == "propose_save_spec" and "fit_after" not in args.model_fields_set:
        # the default follows the person: fit after saving only when they may create runs
        args = args.model_copy(update={"fit_after": _allowed(env.auth, ("create_run",))})
    try:
        authorize(env.auth, required_operations(decl, args, env.level))
    except MapiError:
        return _error("FORBIDDEN", "the person has no permission for this")
    if decl.kind == "propose" and proposals_so_far >= ASSISTANT_MAX_PROPOSALS:
        return _error("TOO_MANY_PROPOSALS", "no more proposals in this answer")
    ctx = env.ctx
    catalog = name in CATALOG_TOOLS
    try:
        if catalog:
            async with ctx.db.session() as s:  # platform session, as the catalog routes
                payload = await _READ[name](env, s, args)
        else:
            if env.auth.scope is None:
                return _error("FORBIDDEN", "this needs a project")
            async with ctx.db.tenant_session(env.auth.scope.tenant_id) as s:
                if decl.kind == "propose":
                    proposal = await _PROPOSE[name](env, s, args)
                    return ToolOutcome(
                        {"result": {"proposed": True, "proposal_id": proposal.id}},
                        True,
                        proposal=proposal,
                    )
                payload = await _READ[name](env, s, args)
    except _ToolError as exc:
        return _error(exc.code, exc.message)
    except MapiError as exc:
        return _mapi_error(exc)
    except ValidationError:
        return _error("INVALID", "the request is not valid for this action")
    except Exception as exc:  # a tool never ends the turn: the model gets an error result
        log.warning("assistant tool failed: tool=%s error=%s", name, type(exc).__name__)
        return _error("INTERNAL", "this could not be read now")
    capped = cap_tool_result(name, cast(JsonValue, payload), ASSISTANT_TOOL_RESULT_MAX_BYTES)
    return ToolOutcome({"result": capped.payload}, True, truncated=capped.truncated)


# ============================================================================ page context

_CONTEXT_ACCESS: Final[dict[str, str]] = {
    "dataset": "get_dataset",
    "spec": "get_spec",
    "run": "get_run",
    "model": "get_model",
    "exploration": "get_exploration",
    "workflow": "get_workflow",
    "report": "get_report",
}


async def context_readable(env: ToolEnv, context: PageContext) -> bool:
    """May the caller read the thing their page names, in the request's project? The same
    loaders as the routes; a thing of another project or tenant reads as absent. Only then
    does the loop name it to the model (as typed ids)."""
    from mapi_server.api.datasets import get_dataset, get_dataset_version
    from mapi_server.api.models import get_model, get_model_version
    from mapi_server.api.specs import get_spec, get_spec_revision
    from mapi_server.services.reports import get_export
    from mapi_server.services.runs import load_run
    from mapi_server.services.workflows.store import load_workflow

    if env.auth.scope is None or not _allowed(env.auth, (_CONTEXT_ACCESS[context.kind],)):
        return False
    ctx, scope = env.ctx, env.auth.scope
    try:
        async with ctx.db.tenant_session(scope.tenant_id) as s:
            if context.kind == "dataset":
                await get_dataset(ctx, s, context.id)
                if context.version is not None:
                    await get_dataset_version(ctx, s, context.id, context.version)
            elif context.kind == "spec":
                await get_spec(ctx, s, context.id)
                if context.version is not None:
                    await get_spec_revision(ctx, s, context.id, context.version)
            elif context.kind == "model":
                await get_model(ctx, s, context.id)
                if context.version is not None:
                    await get_model_version(ctx, s, context.id, context.version)
            elif context.kind in ("run", "exploration"):
                await load_run(s, scope, context.id)
            elif context.kind == "workflow":
                await load_workflow(s, scope, context.id)
            else:
                await get_export(s, ctx, context.id)
    except MapiError:
        return False
    return True
