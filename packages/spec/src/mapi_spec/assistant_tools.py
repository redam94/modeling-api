"""The tools of the assistant (v0.24): what a language model may ask for, and what it may
propose.

:data:`ASSISTANT_TOOLS` declares two kinds of tool, in the shape of
:class:`mapi_spec.dashboard_tools.ToolDecl`:

* **read** tools return a capped summary of something the person can read themselves;
* **propose** tools never do anything. The server validates their arguments, builds the body
  of an existing operation with that operation's own request DTO
  (:meth:`ProposeFitArgs.request` and its siblings) and returns a
  :class:`~mapi_spec.assistant.Proposal`. The person confirms it in the web app, which then
  calls the operation with the person's own session.

Rules of every declaration:

* arguments are flat (text, numbers, yes/no and lists of text) and never name a tenant, a
  project or a user: those come from the request;
* ``access`` names the existing operation(s) whose access rule
  (:data:`mapi_spec.api.ROUTE_ACCESS`) the call must pass, as the signed-in person;
* ``data`` is the least project data level (:data:`~mapi_spec.assistant.AssistantData`) at
  which the tool is offered. A tool may return more at a higher level, never raw rows;
* ``guided`` says whether a person in a Guided-locked project gets the tool;
* ``tasks`` are the tasks that get the tool, so one model call declares a short list.

:func:`function_parameters` writes an argument schema with a small, fixed set of JSON Schema
keywords (:data:`FUNCTION_SCHEMA_KEYWORDS`: the ones the model provider's guide to structured
output lists) and fails on anything else. The server still validates every call with the
argument model, which is where patterns and lengths are enforced.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Final, Literal, NamedTuple, cast

from pydantic import BaseModel, Field, JsonValue, create_model, model_validator

from mapi_spec._dto import Id, RequestModel
from mapi_spec._types import Slug
from mapi_spec.about import CHOOSER_QUESTIONS, ChooserAnswer
from mapi_spec.api import RunCreate, SpecCreate
from mapi_spec.assistant import (
    ASSISTANT_MAX_REPLY_CHARS,
    AssistantData,
    AssistantNextStep,
    AssistantTask,
    Proposal,
    assistant_data_allows,
)
from mapi_spec.dashboard_tools import NoArgs
from mapi_spec.explore import DataExploreRequest, ModelExploreRequest
from mapi_spec.guided import GuidedQuestion, GuidedTemplate
from mapi_spec.reports import (
    BUILTIN_TEMPLATE_NAMES,
    MAX_REPORT_CHARTS,
    MAX_REPORT_NARRATIVE_POINTS,
    REPORT_TEMPLATE_ID_RE,
    ReportExportRequest,
    ReportFormat,
)
from mapi_spec.workflow import WorkflowRunCreate

__all__ = [
    "ASSISTANT_TOOLS",
    "ASSISTANT_TOOL_NAMES",
    "FUNCTION_SCHEMA_KEYWORDS",
    "SETUP_FIXED_ARGS",
    "SUBMIT_RESULT",
    "SUBMIT_RESULT_ARGS",
    "SUBMIT_RESULT_SUMMARY",
    "AssistantToolDecl",
    "DatasetArgs",
    "DetectRolesArgs",
    "ListArgs",
    "ListRunsArgs",
    "ModelAboutArgs",
    "ModelVersionArgs",
    "ProposalRequest",
    "ProposeExplorationArgs",
    "ProposeFitArgs",
    "ProposeReportExportArgs",
    "ProposeSaveSpecArgs",
    "ProposeWorkflowRunArgs",
    "RecommendModelsArgs",
    "RunArgs",
    "SpecArgs",
    "SubmitChooserArgs",
    "SubmitExplanationArgs",
    "SubmitReportPlanArgs",
    "TermArgs",
    "assistant_function_declarations",
    "assistant_tool",
    "assistant_tools_for",
    "assistant_turn_declarations",
    "chooser_answers",
    "function_parameters",
    "setup_answers",
    "setup_questions",
    "setup_submit_args",
    "submit_result_declaration",
]

_MAX_LIST: Final = 50
_CATALOG_ID_RE: Final = r"^[a-z0-9][a-z0-9_.\-]{0,127}$"


# ================================================================================== read args


def _chooser_fields() -> dict[str, Any]:
    """One optional argument for each question of "Help me choose", with its choices as an
    enum: the model can give only answers that exist."""
    fields: dict[str, Any] = {}
    for q in CHOOSER_QUESTIONS:
        choice: Any = Literal[tuple(c.value for c in q.choices)]
        if q.multiple:
            fields[q.id] = (
                list[choice] | None,
                Field(None, description=q.prompt_plain, max_length=len(q.choices)),
            )
        else:
            fields[q.id] = (choice | None, Field(None, description=q.prompt_plain))
    return fields


def _chooser_args() -> type[RequestModel]:
    model = create_model(
        "RecommendModelsArgs",
        __base__=RequestModel,
        __module__=__name__,
        __doc__='Answers to the questions of "Help me choose". Leave out what you do not know.',
        **_chooser_fields(),
    )
    return cast(type[RequestModel], model)


RecommendModelsArgs: Final[type[RequestModel]] = _chooser_args()


def chooser_answers(args: BaseModel) -> list[ChooserAnswer]:
    """The :class:`~mapi_spec.about.ChooserAnswer` list of a :data:`RecommendModelsArgs`
    (what ``recommend()`` takes), in question order."""
    given = args.model_dump(exclude_none=True)
    return [
        ChooserAnswer(question_id=q.id, values=v if isinstance(v, list) else [v])
        for q in CHOOSER_QUESTIONS
        if (v := given.get(q.id)) not in (None, [])
    ]


class ModelAboutArgs(RequestModel):
    """One model, template or step of the catalog, by the id a recommendation gave."""

    item_id: str = Field(..., pattern=_CATALOG_ID_RE, description="The id of the catalog item")


class ListArgs(RequestModel):
    """A list, newest first."""

    limit: int = Field(20, ge=1, le=_MAX_LIST, description="How many to return")


class DatasetArgs(RequestModel):
    """One dataset version (the latest without ``version``)."""

    dataset_id: Id
    version: int | None = Field(None, ge=1)


class DetectRolesArgs(RequestModel):
    """Which column of a dataset answers which question of a Guided template."""

    dataset_id: Id
    version: int | None = Field(None, ge=1)
    template_id: Slug


class SpecArgs(RequestModel):
    """One spec revision (the latest without ``revision``)."""

    spec_id: Id
    revision: int | None = Field(None, ge=1)


class ListRunsArgs(RequestModel):
    """Runs, newest first."""

    limit: int = Field(20, ge=1, le=_MAX_LIST, description="How many to return")
    failed_only: bool = Field(False, description="Only runs that failed")


class RunArgs(RequestModel):
    run_id: Id


class ModelVersionArgs(RequestModel):
    """One model version (the latest without ``version``)."""

    model_id: Id
    version: int | None = Field(None, ge=1)


class TermArgs(RequestModel):
    term: Slug = Field(..., description="A word of the app, for example r_hat or holdout")


# ============================================================================== propose args


class ProposalRequest(NamedTuple):
    """The call a proposal stands for: an existing operation, the ids of its path and a body
    that passed the operation's own request DTO."""

    operation_id: str
    path_params: dict[str, str]
    body: dict[str, JsonValue]


def _body(model: BaseModel) -> dict[str, JsonValue]:
    return cast(dict[str, JsonValue], model.model_dump(mode="json", exclude_unset=True))


class ProposeSaveSpecArgs(RequestModel):
    """Save the Guided analysis that was prepared in this turn. The spec text is the draft
    the server built from the answers: the model does not write it."""

    fit_after: bool = Field(True, description="Also fit the model after it is saved")
    message: str | None = Field(None, max_length=200, description="A short note for the history")

    def request(self, *, spec_yaml: str) -> ProposalRequest:
        """``create_spec`` with ``spec_yaml`` (the draft's spec, from the server)."""
        body = SpecCreate(yaml=spec_yaml, **({"message": self.message} if self.message else {}))
        return ProposalRequest("create_spec", {}, _body(body))


class ProposeFitArgs(RequestModel):
    """Fit one revision of a saved spec."""

    spec_id: Id
    revision: int = Field(..., ge=1)

    def request(self) -> ProposalRequest:
        body = RunCreate.model_validate(
            {"kind": "fit", "spec_id": self.spec_id, "revision": self.revision}
        )
        return ProposalRequest("create_run", {}, _body(body))


class ProposeExplorationArgs(RequestModel):
    """Compute Explorer sections for a dataset version or a model version."""

    target: Literal["dataset", "model"]
    id: Id = Field(..., description="The dataset id or the model id")
    version: int = Field(..., ge=1)
    sections: list[Slug] = Field(
        default_factory=list, max_length=20, description="Section names; leave empty for all"
    )

    def request(self) -> ProposalRequest:
        given = {"sections": list(self.sections)} if self.sections else {}
        path = {f"{self.target}_id": self.id, "version": str(self.version)}
        if self.target == "dataset":
            return ProposalRequest(
                "explore_dataset_version", path, _body(DataExploreRequest.model_validate(given))
            )
        return ProposalRequest(
            "explore_model_version", path, _body(ModelExploreRequest.model_validate(given))
        )


class ProposeReportExportArgs(RequestModel):
    """Export the report of a model version as a file. Give ``template_id`` for an uploaded
    template, else one of the built-in templates."""

    model_id: Id
    version: int = Field(..., ge=1)
    format: ReportFormat
    builtin_template: Literal[BUILTIN_TEMPLATE_NAMES] = "light"  # type: ignore[valid-type]
    template_id: str | None = Field(None, pattern=REPORT_TEMPLATE_ID_RE)

    def request(self) -> ProposalRequest:
        template: dict[str, str] = (
            {"kind": "uploaded", "template_id": self.template_id}
            if self.template_id is not None
            else {"kind": "builtin", "name": self.builtin_template}
        )
        body = ReportExportRequest.model_validate({"format": self.format, "template": template})
        return ProposalRequest(
            "create_model_report",
            {"model_id": self.model_id, "version": str(self.version)},
            _body(body),
        )


class ProposeWorkflowRunArgs(RequestModel):
    """Run a saved workflow (its latest revision without ``revision``)."""

    workflow_id: Id
    revision: int | None = Field(None, ge=1)

    def request(self) -> ProposalRequest:
        given = {"revision": self.revision} if self.revision is not None else {}
        return ProposalRequest(
            "start_workflow_run",
            {"workflow_id": self.workflow_id},
            _body(WorkflowRunCreate.model_validate(given)),
        )


# ============================================================================== declarations


class AssistantToolDecl(NamedTuple):
    """One tool. The first five fields are those of
    :class:`mapi_spec.dashboard_tools.ToolDecl`; ``result`` is ``None`` for a read tool, whose
    result is a capped summary the server defines for the project's data level."""

    name: str
    summary_plain: str
    args: type[RequestModel]
    result: type[BaseModel] | None
    read_only: Literal[True]
    kind: Literal["read", "propose"]
    access: tuple[str, ...]
    data: AssistantData
    guided: bool
    tasks: tuple[AssistantTask, ...]


_ALL: Final[tuple[AssistantTask, ...]] = (
    "explain",
    "choose_model",
    "setup_analysis",
    "report_plan",
)


def _read(
    name: str,
    summary: str,
    args: type[RequestModel],
    access: str,
    data: AssistantData,
    tasks: tuple[AssistantTask, ...],
    *,
    guided: bool = True,
) -> AssistantToolDecl:
    return AssistantToolDecl(
        name, summary, args, None, True, "read", (access,), data, guided, tasks
    )


def _propose(
    name: str,
    summary: str,
    args: type[RequestModel],
    access: tuple[str, ...],
    tasks: tuple[AssistantTask, ...],
    *,
    guided: bool = True,
) -> AssistantToolDecl:
    return AssistantToolDecl(
        name, summary, args, Proposal, True, "propose", access, "summaries", guided, tasks
    )


_ASK: Final = " This does nothing by itself: the person sees the proposal and decides."

ASSISTANT_TOOLS: Final[tuple[AssistantToolDecl, ...]] = (
    # ---- the catalog and the app's own words: nothing of the workspace
    _read(
        "recommend_models",
        "Rank the models and templates of the catalog for the person's goal and data. Give "
        "the answers you know; the ranking is the app's own.",
        RecommendModelsArgs, "recommend_catalog_items", "off", ("choose_model", "setup_analysis"),
    ),
    _read(
        "get_model_about",
        "Get the plain description of one catalog item: what it is for, what data it needs "
        "and what to be careful about.",
        ModelAboutArgs, "list_catalog_abouts", "off", ("choose_model", "setup_analysis"),
    ),
    _read(
        "list_guided_templates",
        "List the Guided templates: the analyses a person can set up by answering questions.",
        NoArgs, "list_guided_templates", "off", ("choose_model", "setup_analysis"),
    ),
    _read(
        "list_workflow_templates",
        "List the workflow templates of the catalog.",
        NoArgs, "list_workflow_templates", "off", ("choose_model",), guided=False,
    ),
    _read(
        "explain_term",
        "Explain a word of the app in plain language.",
        TermArgs, "list_catalog_abouts", "off", _ALL,
    ),
    # ---- the project: names, schema, metrics, problems and captions (never raw rows)
    _read(
        "list_datasets",
        "List the datasets of the project, newest first.",
        ListArgs, "list_datasets", "summaries", ("choose_model", "setup_analysis"),
    ),
    _read(
        "get_dataset_summary",
        "Get one dataset version: its description, its columns with their types, its size "
        "and its date range. No rows.",
        DatasetArgs, "get_dataset", "summaries", ("explain", "choose_model", "setup_analysis"),
    ),
    _read(
        "detect_roles",
        "Suggest which column of a dataset answers which question of a Guided template.",
        DetectRolesArgs, "detect_roles", "summaries", ("setup_analysis",),
    ),
    _read(
        "list_runs",
        "List the runs of the project, newest first, with their state.",
        ListRunsArgs, "list_runs", "summaries", ("explain",),
    ),
    _read(
        "get_run",
        "Get one run: its kind, its state and, if it failed, the problem it stored.",
        RunArgs, "get_run", "summaries", ("explain", "report_plan"),
    ),
    _read(
        "get_model_version",
        "Get one model version: its scorecard, its metrics and what the fit reported.",
        ModelVersionArgs, "get_model_version", "summaries", ("explain", "report_plan"),
    ),
    _read(
        "list_plots",
        "List the charts of a model version: the id, the title, the kind and the caption of "
        "each chart.",
        ModelVersionArgs, "list_plots", "summaries", ("explain", "report_plan"),
    ),
    _read(
        "list_explorations",
        "List the Explorer results of a model version.",
        ModelVersionArgs, "list_model_explorations", "summaries", ("explain",), guided=False,
    ),
    _read(
        "list_workflows",
        "List the saved workflows of the project.",
        ListArgs, "list_workflows", "summaries", ("explain",), guided=False,
    ),
    _read(
        "list_report_templates",
        "List the report templates: the built-in templates and the templates of the project.",
        NoArgs, "list_report_templates", "summaries", ("report_plan",),
    ),
    # ---- more of the project: spec text
    _read(
        "get_spec",
        "Get one spec revision: its text, cut to a limit, and the problems of its validation.",
        SpecArgs, "get_spec", "details", ("explain",), guided=False,
    ),
    # ---- proposals: the person confirms each one
    _propose(
        "propose_save_spec",
        "Propose to save the Guided analysis prepared in this turn, and to fit it." + _ASK,
        ProposeSaveSpecArgs, ("create_spec", "create_run"), ("setup_analysis",),
    ),
    _propose(
        "propose_fit",
        "Propose to fit one revision of a saved spec." + _ASK,
        ProposeFitArgs, ("create_run",), ("explain", "setup_analysis"),
    ),
    _propose(
        "propose_exploration",
        "Propose to compute Explorer sections for a dataset version or a model version." + _ASK,
        ProposeExplorationArgs, ("explore_dataset_version", "explore_model_version"),
        ("explain",), guided=False,
    ),
    _propose(
        "propose_report_export",
        "Propose to export the report of a model version as a PowerPoint or PDF file." + _ASK,
        ProposeReportExportArgs, ("create_model_report",), ("explain",),
    ),
    _propose(
        "propose_workflow_run",
        "Propose to run a saved workflow." + _ASK,
        ProposeWorkflowRunArgs, ("start_workflow_run",), ("explain",), guided=False,
    ),
)  # fmt: skip
"""The tool surface. No tool writes anything (``read_only`` is always ``True``): a propose
tool returns a proposal."""

ASSISTANT_TOOL_NAMES: Final[tuple[str, ...]] = tuple(t.name for t in ASSISTANT_TOOLS)

_BY_NAME: Final[dict[str, AssistantToolDecl]] = {t.name: t for t in ASSISTANT_TOOLS}


def assistant_tool(name: str) -> AssistantToolDecl:
    """The declaration of a tool (``KeyError`` for unknown names)."""
    return _BY_NAME[name]


def assistant_tools_for(
    task: AssistantTask, *, data: AssistantData, guided_locked: bool
) -> tuple[AssistantToolDecl, ...]:
    """The tools of one model call: those of ``task`` that the project's data level allows,
    without the tools a person in a Guided-locked project does not get."""
    return tuple(
        t
        for t in ASSISTANT_TOOLS
        if task in t.tasks
        and assistant_data_allows(data, t.data)
        and (t.guided or not guided_locked)
    )


# ============================================================================ argument schemas

FUNCTION_SCHEMA_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "type",
        "title",
        "description",
        "properties",
        "required",
        "additionalProperties",
        "enum",
        "format",
        "minimum",
        "maximum",
        "items",
        "minItems",
        "maxItems",
    }
)
"""The JSON Schema keywords an argument schema may use.

They are the keywords that Google's guide to structured output lists for ``string``,
``number``, ``integer``, ``boolean``, ``array`` and ``object`` (read on 2026-11-21). No page
of the reference says which keywords a function declaration's ``parametersJsonSchema``
accepts, so that this list holds for function declarations is **not verified** by the
documentation: the owner's live check (``scripts/assistant_live_check.py``) decides it.
``$ref``, ``$defs``, ``anyOf`` and ``prefixItems`` are left out on purpose: the function
calling guide warns that they multiply what the provider has to compile when it validates
calls, and that a list of schemas that is too complex is refused with ``400``."""

_SERVER_SIDE: Final[frozenset[str]] = frozenset(
    {"default", "examples", "pattern", "minLength", "maxLength"}
)
"""Keywords the provider does not enforce or does not list. They are removed from what is
sent; the server enforces them when it validates the call with the argument model."""
_TYPES: Final[frozenset[str]] = frozenset(
    {"string", "number", "integer", "boolean", "array", "object"}
)


def _plain(node: dict[str, Any], defs: dict[str, Any], where: str) -> dict[str, Any]:
    node = dict(node)
    if "$ref" in node:
        target = defs[str(node.pop("$ref")).rsplit("/", 1)[-1]]
        node = {**_plain(target, defs, where), **node}
    if "anyOf" in node:
        # an optional argument: the model leaves it out, so ``null`` is not offered
        options = [o for o in node.pop("anyOf") if o != {"type": "null"}]
        if len(options) != 1:
            raise ValueError(f"{where}: an argument has one type")
        node = {**_plain(options[0], defs, where), **node}
    if "const" in node:
        node["enum"] = [node.pop("const")]
    for key in _SERVER_SIDE:
        node.pop(key, None)
    if unknown := sorted(set(node) - FUNCTION_SCHEMA_KEYWORDS):
        raise ValueError(f"{where}: {unknown} cannot be in an argument schema")
    if node.get("type") not in _TYPES:
        raise ValueError(f"{where}: unsupported type {node.get('type')!r}")
    if "properties" in node:
        node["properties"] = {
            name: _plain(sub, defs, f"{where}.{name}") for name, sub in node["properties"].items()
        }
    if "items" in node:
        node["items"] = _plain(node["items"], defs, f"{where}[]")
    if node["type"] == "object" and node.get("additionalProperties") not in (None, False):
        raise ValueError(f"{where}: an argument object has named properties only")
    return node


def function_parameters(args: type[BaseModel]) -> dict[str, JsonValue]:
    """The argument schema of a tool as a function declaration takes it: one flat object
    whose keywords are all in :data:`FUNCTION_SCHEMA_KEYWORDS`. Raises ``ValueError`` for an
    argument model that needs anything else."""
    schema = args.model_json_schema(mode="validation")
    defs = schema.pop("$defs", {})
    out = _plain(schema, defs, args.__name__)
    out.setdefault("properties", {})
    for name, sub in cast(dict[str, dict[str, Any]], out["properties"]).items():
        if sub["type"] == "object" or (
            sub["type"] == "array" and sub.get("items", {}).get("type") in ("object", "array")
        ):
            raise ValueError(f"{args.__name__}.{name}: arguments are flat")
    return cast(dict[str, JsonValue], out)


def assistant_function_declarations(
    task: AssistantTask, *, data: AssistantData, guided_locked: bool
) -> list[dict[str, JsonValue]]:
    """``[{name, description, parameters}]`` for one model call, in :data:`ASSISTANT_TOOLS`
    order (the shape of a Gemini function declaration with ``parametersJsonSchema``)."""
    return [
        {
            "name": t.name,
            "description": t.summary_plain,
            "parameters": function_parameters(t.args),
        }
        for t in assistant_tools_for(task, data=data, guided_locked=guided_locked)
    ]


# ============================================================================= the last call

SUBMIT_RESULT: Final = "submit_result"
"""The function a model calls once to finish a task: its arguments are the structured result
of the task. It is not in :data:`ASSISTANT_TOOLS` (it reads nothing, proposes nothing and
needs no permission): the server adds it to the tools of every model call of a turn, validates
its arguments with the task's result model, and asks the model to correct them once."""


class SubmitExplanationArgs(RequestModel):
    """The result of ``explain``: the explanation in plain words, glossary words the person
    may want explained, and what they can do next (the fields of
    :class:`~mapi_spec.assistant.Explanation`)."""

    text: str = Field(
        ...,
        min_length=1,
        max_length=ASSISTANT_MAX_REPLY_CHARS,
        description="The explanation for the person, in plain language and short sentences",
    )
    terms: list[Slug] = Field(
        default_factory=list, max_length=8, description="Words of the app used in the text"
    )
    next: list[AssistantNextStep] = Field(
        default_factory=list, max_length=3, description="Next steps, the most useful first"
    )


_REASON = Annotated[str, Field(min_length=1, max_length=400)]
_MAX_REASONS: Final = 5


class _SubmitChooserBase(RequestModel):
    """The result of choose_model: the answers to the questions of "Help me choose" that the
    person's words and their data give, and the reasons. Leave out a question you cannot
    answer. The app ranks the catalog for these answers itself. Each reason is about one
    item of that ranking: give its id at the same position of reason_items."""

    reason_items: list[Annotated[str, Field(pattern=_CATALOG_ID_RE)]] = Field(
        default_factory=list,
        max_length=_MAX_REASONS,
        description="For each reason, the id of the catalog item it is about",
    )
    reasons: list[_REASON] = Field(
        default_factory=list,
        max_length=_MAX_REASONS,
        description="Why an item fits the person, one short plain sentence each, in the "
        "order of reason_items",
    )

    @model_validator(mode="after")
    def _aligned(self) -> _SubmitChooserBase:
        if len(self.reasons) != len(self.reason_items):
            raise ValueError("give one item id in reason_items for each reason")
        return self


def _submit_chooser_args() -> type[_SubmitChooserBase]:
    fields = _chooser_fields()
    if clash := sorted(set(fields) & set(_SubmitChooserBase.model_fields)):  # pragma: no cover
        raise RuntimeError(f"chooser questions named like result fields: {clash}")
    model = create_model(
        "SubmitChooserArgs",
        __base__=_SubmitChooserBase,
        __module__=__name__,
        __doc__=_SubmitChooserBase.__doc__,
        **fields,
    )
    return cast(type[_SubmitChooserBase], model)


SubmitChooserArgs: Final[type[RequestModel]] = _submit_chooser_args()
"""The arguments of ``submit_result`` for ``choose_model``: every question of "Help me choose"
as an optional argument (:func:`chooser_answers` reads them), then ``reason_items`` and
``reasons``. A reason belongs to one item of the app's ranking: ``reason_items[i]`` is the id
of the item (as ``recommend_models`` returned it) that ``reasons[i]`` is about, and the server
drops a reason whose item is not in its own ranking. (The docstring of the model is what a
language model reads as the description of the result, so it is plain text.)"""


_CHART_ID = Annotated[str, Field(min_length=1, max_length=200)]
_NOTE_TEXT = Annotated[str, Field(max_length=4000)]
_POINT = Annotated[str, Field(min_length=1, max_length=4000)]


class SubmitReportPlanArgs(RequestModel):
    """The result of report_plan: the words of a report. The lists chart_ids, findings and
    so_whats go together by position: findings[i] and so_whats[i] are about chart_ids[i]."""

    # For maintainers (a comment, because the docstring is what a language model reads): a
    # function argument holds no list of objects, so the chart notes are three flat lists.
    # The lengths of the texts are not limited here on purpose: the server checks them, with
    # the chart ids and every number, after it cleaned the text (``validate_candidate`` of
    # the report narrative), and a plan that fails is never cut to fit.

    summary: list[_POINT] = Field(
        ...,
        min_length=1,
        max_length=MAX_REPORT_NARRATIVE_POINTS,
        description="The summary for the reader: short plain sentences, the most important first",
    )
    chart_ids: list[_CHART_ID] = Field(
        default_factory=list,
        max_length=MAX_REPORT_CHARTS,
        description="The ids of the charts that get a note, as the chart list gave them",
    )
    findings: list[_POINT] = Field(
        default_factory=list,
        max_length=MAX_REPORT_CHARTS,
        description="For each id of chart_ids, what the chart shows: one short sentence",
    )
    so_whats: list[_NOTE_TEXT] = Field(
        default_factory=list,
        max_length=MAX_REPORT_CHARTS,
        description="For each id of chart_ids, what it means for the reader (an empty text "
        "for none)",
    )
    order: list[_CHART_ID] = Field(
        default_factory=list,
        max_length=MAX_REPORT_CHARTS,
        description="The ids of the charts to show, in the order of the report",
    )
    leave_out: list[_CHART_ID] = Field(
        default_factory=list,
        max_length=MAX_REPORT_CHARTS,
        description="The ids of the charts to leave out of the report",
    )
    recommendations: list[_POINT] = Field(
        default_factory=list,
        max_length=MAX_REPORT_NARRATIVE_POINTS,
        description="What the reader can do next, one short plain sentence each",
    )

    @model_validator(mode="after")
    def _aligned(self) -> SubmitReportPlanArgs:
        if len(self.findings) != len(self.chart_ids):
            raise ValueError("give one finding for each id of chart_ids")
        if self.so_whats and len(self.so_whats) != len(self.chart_ids):
            raise ValueError("give one so_what for each id of chart_ids, or none at all")
        return self

    def candidate(self) -> dict[str, JsonValue]:
        """The candidate narrative these arguments stand for, in the shape the server's
        check takes (a JSON object with ``chart_notes`` as a list of objects)."""
        notes: list[JsonValue] = []
        for i, chart_id in enumerate(self.chart_ids):
            note: dict[str, JsonValue] = {"chart_id": chart_id, "finding": self.findings[i]}
            so_what = self.so_whats[i] if self.so_whats else ""
            if so_what.strip():
                note["so_what"] = so_what
            notes.append(note)
        return {
            "summary": list(self.summary),
            "chart_notes": notes,
            "order": list(self.order),
            "leave_out": list(self.leave_out),
            "recommendations": list(self.recommendations),
        }


SUBMIT_RESULT_ARGS: Final[dict[AssistantTask, type[RequestModel]]] = {
    "explain": SubmitExplanationArgs,
    "choose_model": SubmitChooserArgs,
    "report_plan": SubmitReportPlanArgs,
}
"""The argument model of ``submit_result`` for each task that has one model for every turn.
``setup_analysis`` is not here: its arguments are the questions of the Guided template the
model chose, so there is one model per template (:func:`setup_submit_args`)."""


# ---------------------------------------------------------------- set up an analysis

SETUP_FIXED_ARGS: Final[tuple[str, ...]] = (
    "template_id",
    "dataset_id",
    "dataset_version",
    "analysis_name",
    "reasons",
)
"""The arguments of the result of ``setup_analysis`` that are not answers to a question. A
template whose question has one of these ids gets no argument model (``ValueError``)."""

_SETUP_KIND_WORDS: Final[dict[str, str]] = {
    "column": "the name of one column of the dataset",
    "columns": "the names of the columns of the dataset, as a list",
    "choice": "one of the choices of the question",
    "number": "a number",
    "text": "a short text",
}
_SAFE_CHOICE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def setup_questions(template: GuidedTemplate) -> list[GuidedQuestion]:
    """The questions of ``template`` that the result of ``setup_analysis`` can answer: the
    questions the Guided wizard asks first (``ui_level`` ``basic``) and every required
    question. The others keep the template's own values, as in the wizard."""
    return [q for q in template.questions if q.ui_level == "basic" or q.required]


def _setup_field(q: GuidedQuestion) -> tuple[Any, Any]:
    """The type and the field of one question. The description is fixed words for the kind
    of the question and the kinds of column it accepts: **never the question's own text**,
    which the model reads in a function result (``detect_roles``,
    ``list_guided_templates``) like every other text of a catalog or a project."""
    words = _SETUP_KIND_WORDS[q.kind]
    if q.kind in ("column", "columns") and q.accepts:
        words += f" (a column that holds: {', '.join(q.accepts)})"
    description = f"The answer to the question with this id: {words}"
    required = q.required and q.default is None
    default: Any = ... if required else None
    kind: Any
    extra: dict[str, Any] = {}
    if q.kind == "column":
        kind = Annotated[str, Field(min_length=1, max_length=200)]
    elif q.kind == "columns":
        kind = list[Annotated[str, Field(min_length=1, max_length=200)]]
        extra["max_length"] = 64
    elif q.kind == "choice":
        values = tuple(c.value for c in q.choices)
        # an enum of the template's own values; a value that is not a plain word is not
        # put into a declaration (the server still checks the answer against the choices)
        kind = (
            Literal[values]
            if all(_SAFE_CHOICE.match(v) for v in values)
            else Annotated[str, Field(max_length=64)]
        )
    elif q.kind == "number":
        kind = float
        if q.minimum is not None:
            extra["ge"] = q.minimum
        if q.maximum is not None:
            extra["le"] = q.maximum
    else:
        kind = Annotated[str, Field(max_length=1000)]
    if not required:
        kind = kind | None
    return kind, Field(default, description=description, **extra)


class _SubmitSetupBase(RequestModel):
    """The result of setup_analysis: the Guided template, the dataset of the project, a name
    for the analysis, and one argument for each question of the template (the argument has
    the id of the question). A column answer is a name from the options that detect_roles
    listed for that question. The app builds the analysis from these answers and checks
    it."""

    dataset_id: Id = Field(..., description="The id of the dataset to use")
    dataset_version: int | None = Field(
        None, ge=1, description="The version of the dataset (leave out for the latest)"
    )
    analysis_name: Slug = Field(
        ...,
        description="A short name for the analysis: lower-case letters, digits and hyphens",
    )
    reasons: list[_REASON] = Field(
        default_factory=list,
        max_length=_MAX_REASONS,
        description="Why this template and these answers fit, one short plain sentence each",
    )


def setup_submit_args(template: GuidedTemplate) -> type[RequestModel]:
    """The argument model of ``submit_result`` for ``setup_analysis`` once ``template`` is
    chosen: :data:`SETUP_FIXED_ARGS` and one argument for each question of
    :func:`setup_questions`, built from the template alone (kinds, accepted column kinds,
    choices, number limits). Nothing of a dataset or a project is in it: a column answer is
    plain text, and the server checks it against the dataset.

    ``GuidedAnswers.answers`` is an open map, which a function declaration cannot hold;
    this model is its closed form for one template. :func:`setup_answers` turns validated
    arguments back into that map. Raises ``ValueError`` when a question id is one of
    :data:`SETUP_FIXED_ARGS`."""
    questions = setup_questions(template)
    if clash := sorted({q.id for q in questions} & set(SETUP_FIXED_ARGS)):
        raise ValueError(f"{template.id}: question ids {clash} are names of result arguments")
    fields: dict[str, Any] = {
        "template_id": (
            Literal[template.id],
            Field(..., description="The id of the Guided template of these answers"),
        )
    }
    for q in questions:
        fields[q.id] = _setup_field(q)
    model = create_model(
        "SubmitSetupArgs",
        __base__=_SubmitSetupBase,
        __module__=__name__,
        __doc__=_SubmitSetupBase.__doc__,
        **fields,
    )
    return cast(type[RequestModel], model)


def setup_answers(template: GuidedTemplate, args: BaseModel) -> dict[str, JsonValue]:
    """The ``answers`` map of :class:`~mapi_spec.guided.GuidedAnswers` that validated
    arguments of :func:`setup_submit_args` stand for: one entry for each question that was
    answered. A number without a fraction becomes a whole number (a count of periods is
    written into the spec as it is given)."""
    given = args.model_dump(mode="json", exclude_none=True)
    out: dict[str, JsonValue] = {}
    for q in setup_questions(template):
        value = given.get(q.id)
        if value is None or value == [] or value == "":
            continue
        if q.kind == "number" and isinstance(value, float) and value.is_integer():
            value = int(value)
        out[q.id] = value
    return out


SUBMIT_RESULT_SUMMARY: Final = (
    "Finish the task: give the result. Call this once, when you have read what you need. "
    "The person sees only what you give here."
)
"""The description of :data:`SUBMIT_RESULT` in every declaration of it."""


def submit_result_declaration(
    task: AssistantTask, *, template: GuidedTemplate | None = None
) -> dict[str, JsonValue]:
    """The function declaration of :data:`SUBMIT_RESULT` for ``task``. ``setup_analysis``
    needs the Guided ``template`` the answers are for (``KeyError`` without one: the result
    function of that task exists only once a template is chosen)."""
    if task == "setup_analysis" and template is not None:
        args = setup_submit_args(template)
    else:
        args = SUBMIT_RESULT_ARGS[task]
    return {
        "name": SUBMIT_RESULT,
        "description": SUBMIT_RESULT_SUMMARY,
        "parameters": function_parameters(args),
    }


def assistant_turn_declarations(
    task: AssistantTask,
    *,
    data: AssistantData,
    guided_locked: bool,
    template: GuidedTemplate | None = None,
) -> list[dict[str, JsonValue]]:
    """Every function declaration of one model call of a turn: the tools of
    :func:`assistant_function_declarations`, then :data:`SUBMIT_RESULT`. (The server leaves
    out the tools the signed-in person has no permission for.)

    For ``setup_analysis`` the result function is declared for one ``template``: before the
    model chose one (it does so with ``detect_roles``) a call has the tools only."""
    tools = assistant_function_declarations(task, data=data, guided_locked=guided_locked)
    if task == "setup_analysis" and template is None:
        return tools
    return [*tools, submit_result_declaration(task, template=template)]
