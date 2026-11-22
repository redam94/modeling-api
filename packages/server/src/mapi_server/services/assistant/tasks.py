"""The four tasks of the assistant (v0.24) and the server's check of each result.

A language model fills a result; the server decides whether a person sees it. For every task
the model ends its turn with one ``submit_result`` call, and :meth:`~.loop.TaskRun.finish` of
the task checks what the result claims against what the **server** knows. A result that fails
gets one repair round (the reasons go back in the function response) and then the fallback:
the page shows the task's own path without a model.

==================  ==========================================  ===========================
Task                What the server checks                      Fallback (the web shows)
==================  ==========================================  ===========================
``explain``         every number of the text is in a function   the plain words of the
                    result of this turn; ``terms`` the app      problem, the glossary, the
                    knows; ``next`` steps the page can act on   scorecard's own advice
``choose_model``    the ranking is the app's own                "Help me choose" with
                    (:func:`mapi_spec.about.recommend` on the   nothing filled in
                    answers); a reason is kept only for an
                    item of that ranking
``setup_analysis``  the draft is built by the Guided wizard's   the Guided wizard
                    own route for a dataset of the project
                    and has no validation error; the name is
                    free; the Guided lock holds
``report_plan``     :func:`~mapi_server.services.report_narr    the narrative of the
                    ative.validate_candidate`: shape, chart     template, with the fallback
                    ids, text, every number                     marker
==================  ==========================================  ===========================

**Explain.** A number is grounded when a function result of this turn holds it
(:class:`Grounding`): a number value of the result, or a number that a stored sentence of the
result states. Ids, names, timestamps and other strings without a space give no numbers, so an
id cannot ground a number by accident. A metric stored in percent
(:data:`~mapi_spec.scorecard.PERCENT_METRICS`) is divided by 100 first, as the report
narrative does: a stored ``mape`` of 2.785 grounds "2.8%" and "2.79" and does not ground
"278.5%". The person's own message and earlier answers ground nothing: only what the functions
returned in this turn does.

**Set up an analysis.** ``GuidedAnswers.answers`` is an open map, which a function declaration
cannot hold. The model chooses a template by calling ``detect_roles`` for a dataset and a
template; after a call that found no misfit, ``submit_result`` is declared with one argument
for each question of **that** template (:func:`mapi_spec.assistant_tools.setup_submit_args`,
built from the template alone). The answers go through ``POST /v1/guided/drafts``' own handler
with the dataset's stored schema. The server then proposes to save the draft itself
(``propose_save_spec`` through :func:`~.tools.call_tool`, so the proposal passes the same
checks as any other): nothing is saved or fitted until the person confirms.

Nothing here saves, starts or exports anything.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, Any, Final, cast, get_args

from mapi_spec.assistant import (
    ASSISTANT_MAX_PROPOSALS,
    ASSISTANT_MAX_REPLY_CHARS,
    AssistantNextStep,
    ChooserPlan,
    Explanation,
    PageContext,
    PageKind,
    Proposal,
    ReportNarrativeRequest,
    SetupPlan,
)
from mapi_spec.assistant_tools import (
    SubmitChooserArgs,
    SubmitExplanationArgs,
    SubmitReportPlanArgs,
    chooser_answers,
    setup_answers,
    setup_submit_args,
)
from mapi_spec.errors import ErrorCode, MapiError, Severity
from mapi_spec.guided import GUIDED_TEMPLATES, GuidedAnswers, GuidedTemplate
from mapi_spec.scorecard import PERCENT_METRICS
from pydantic import JsonValue
from sqlalchemy import select

from mapi_server.db import models as m
from mapi_server.services import report_narrative as rn
from mapi_server.services.assistant import loop, tools
from mapi_server.services.assistant.loop import ResultInvalid, TaskFallback, TaskRun, TaskSpec
from mapi_server.services.assistant.prompt import (
    REPAIR_NO_RESULT,
    REPAIR_SETUP_NOT_READY,
    TASK_INSTRUCTIONS,
)
from mapi_server.services.chat.model import FunctionDecl, ModelTurn, user_text_turn
from mapi_server.services.chat.postfilter import clean_reply, ungrounded_numbers

if TYPE_CHECKING:
    from fastapi import Request
    from sqlalchemy.ext.asyncio import AsyncSession

    from mapi_server.auth.request import RequestAuth
    from mapi_server.context import ServerContext
    from mapi_server.services.assistant.model import AssistantModels

__all__ = [
    "NEXT_STEPS_OF_PAGE",
    "SAVE_MESSAGE",
    "ChooserRun",
    "ExplainRun",
    "Grounding",
    "ReportPlanRun",
    "SetupRun",
    "chooser_text",
    "report_plan_candidate",
    "setup_text",
]

log = logging.getLogger(__name__)

_REASON_CHARS: Final = 400
_MAX_REASONS: Final = 5


def _reasons(texts: Sequence[str]) -> list[str]:
    """Reasons as a person may read them: cleaned (no markup, link or URL), not empty."""
    cleaned = (rn.clean_text(text)[:_REASON_CHARS].strip() for text in texts)
    return [text for text in cleaned if text][:_MAX_REASONS]


# ================================================================================ grounding

_PERCENT_SUFFIX: Final = re.compile(r"(?:%|percent|pp)$")
_ISO_DAY: Final = re.compile(r"\b\d{4}-\d{2}-\d{2}")
_MAX_VALUES: Final = 20_000


class Grounding:
    """The numbers that the function results of one turn hold (see the module text).

    ``values`` are what a text may state: number values and the numbers of stored sentences,
    with percent metrics as fractions. ``raw`` are the percent metrics as stored, for a
    number written without a percent sign. ``dates`` are the days the results name."""

    def __init__(self) -> None:
        self.values: list[float] = []
        self.raw: list[float] = []
        self.dates: list[str] = []

    def add(self, payload: Any) -> None:
        """Take in the result of one function call."""
        self._walk(payload, percent=False)

    def _number(self, value: float, *, percent: bool) -> None:
        if value != value or abs(value) == float("inf") or len(self.values) >= _MAX_VALUES:
            return
        if percent:
            self.raw.append(float(value))
            self.values.append(float(value) / 100.0)
        else:
            self.values.append(float(value))

    def _walk(self, value: Any, *, percent: bool) -> None:
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, int | float):
            self._number(float(value), percent=percent)
        elif isinstance(value, str):
            if any(ch.isspace() for ch in value.strip()):
                # a stored sentence: the numbers it states (a percentage as its fraction)
                rn.text_numbers(value, self.values, self.dates)
            else:
                # an id, a name, a timestamp or a code word: no numbers; a day stays a day
                self.dates.extend(_ISO_DAY.findall(value))
        elif isinstance(value, Mapping):
            for key, item in value.items():
                if key == "metrics" and isinstance(item, Mapping):
                    for name, number in item.items():
                        self._walk(number, percent=str(name) in PERCENT_METRICS)
                else:
                    self._walk(item, percent=False)
        elif isinstance(value, list | tuple):
            for item in value:
                self._walk(item, percent=percent)

    def loose(self, text: str) -> list[str]:
        """The numbers of ``text`` (as written) that no function result of the turn holds."""
        days: list[JsonValue] = list(dict.fromkeys(self.dates))
        values: list[JsonValue] = list(self.values)
        loose = ungrounded_numbers(text, [{"values": values}, {"days": days}])
        if not loose or not self.raw:
            return loose
        raw: list[JsonValue] = list(self.raw)
        # a percent metric written as it is stored, without a percent sign ("a MAPE of 2.79")
        return [
            shown
            for shown in loose
            if _PERCENT_SUFFIX.search(shown) or ungrounded_numbers(shown, [{"stored": raw}])
        ]


# ================================================================================== explain

_EVERYWHERE: Final[tuple[AssistantNextStep, ...]] = ("ask_admin", "read_guide")

NEXT_STEPS_OF_PAGE: Final[Mapping[PageKind, tuple[AssistantNextStep, ...]]] = {
    "model": ("open_scorecard", "open_explorer", "export_report", "fit_again", "check_data",
              *_EVERYWHERE),
    "run": ("fit_again", "check_data", "fix_spec", "add_data", "open_guided", "open_scorecard",
            *_EVERYWHERE),
    "dataset": ("check_data", "add_data", "open_guided", "help_me_choose", *_EVERYWHERE),
    "spec": ("fix_spec", "check_data", "fit_again", "open_guided", "help_me_choose",
             *_EVERYWHERE),
    "exploration": ("open_explorer", "open_scorecard", "check_data", *_EVERYWHERE),
    "workflow": ("check_data", "fix_spec", *_EVERYWHERE),
    "report": ("export_report", "open_scorecard", "open_explorer", *_EVERYWHERE),
}  # fmt: skip
"""The next steps a page can act on, by what the page shows. A step that is not here is
left out of the result of ``explain`` for that page (an export makes no sense on a dataset).
Without a page every step of the contract may be named."""
if set(NEXT_STEPS_OF_PAGE) != set(get_args(PageKind)):  # pragma: no cover - import check
    raise RuntimeError("every page kind needs its next steps")

_UNGROUNDED: Final = (
    "The text states {n} number(s) that no function result of this turn holds. Write a "
    "number only when a function returned it in this turn (a metric stored in percent with "
    "a percent sign), or write the sentence without the number. Do not take a number from "
    "the person's message, from an earlier answer or from memory."
)


class ExplainRun(TaskRun):
    """One turn of ``explain``: the numbers of the text must come from the function results
    of this turn, the terms must be words the app can explain, and the next steps must be
    steps the page can act on."""

    def __init__(self, spec: TaskSpec, env: tools.ToolEnv, context: PageContext | None) -> None:
        super().__init__(spec, env, context)
        self.grounding = Grounding()

    def observe(self, name: str, args: Mapping[str, Any], outcome: tools.ToolOutcome) -> None:
        if outcome.ok and "result" in outcome.response:
            self.grounding.add(outcome.response["result"])

    async def finish(self, args: Mapping[str, Any], env: tools.ToolEnv) -> Explanation:
        given = SubmitExplanationArgs.model_validate(dict(args))
        text = clean_reply(given.text)[:ASSISTANT_MAX_REPLY_CHARS].strip()
        if not text:
            raise ValueError("the explanation has no text")
        loose = self.grounding.loose(text)
        if loose:
            raise ResultInvalid(_UNGROUNDED.format(n=len(loose)))
        # a word the app cannot explain is dropped, not shown as a dead help button
        terms = [t for t in dict.fromkeys(given.terms) if tools.lookup_term(t) is not None]
        steps = list(dict.fromkeys(given.next))
        if self.context is not None:
            allowed = NEXT_STEPS_OF_PAGE[self.context.kind]
            steps = [step for step in steps if step in allowed]
        return Explanation(text=text, terms=terms, next=steps)


def _explanation_text(result: Any) -> str:
    assert isinstance(result, Explanation)
    return result.text


# ============================================================================= choose a model

_NO_ANSWER: Final = (
    'Give at least one answer to the questions of "Help me choose", from the person\'s words '
    "(at least the goal). Without an answer the app cannot rank its catalog."
)


class ChooserRun(TaskRun):
    """One turn of ``choose_model``: the model gives answers and reasons; the ranking is the
    app's own, made here from those answers."""

    async def finish(self, args: Mapping[str, Any], env: tools.ToolEnv) -> ChooserPlan:
        given = SubmitChooserArgs.model_validate(dict(args))
        answers = chooser_answers(given)
        if not answers:
            raise ResultInvalid(_NO_ANSWER)
        try:
            tools.authorize(env.auth, ("recommend_catalog_items",))
            async with env.ctx.db.session() as s:  # a platform session, as the catalog route
                ranking = await tools.recommendations(env.ctx, s, answers)
        except MapiError as exc:  # no catalog now: the page shows "Help me choose" itself
            log.warning("assistant choose_model: no ranking (%s)", exc.code.value)
            raise TaskFallback("model_error") from None
        titles = {item.id: item.title for item in ranking.items}
        reasons: list[str] = []
        items = list(getattr(given, "reason_items", []))
        for item_id, reason in zip(items, list(getattr(given, "reasons", [])), strict=False):
            title = titles.get(item_id)
            text = rn.clean_text(reason)
            if title is None or not text:
                continue  # a reason for something the app did not rank is never shown
            reasons.append(f"{title}: {text}"[:_REASON_CHARS].strip())
        return ChooserPlan(answers=answers, reasons=reasons[:_MAX_REASONS], recommendations=ranking)


def chooser_text(result: Any) -> str:
    """The reply of ``choose_model`` (what the conversation keeps): the server's words about
    the app's own ranking, then the reasons that were kept."""
    assert isinstance(result, ChooserPlan)
    items = result.recommendations.items if result.recommendations is not None else []
    if not items:
        return (
            "I filled in the questions of Help me choose from what you told me, but nothing "
            "in the catalog fits those answers. Open Help me choose and change an answer."
        )
    names = ", ".join(item.title for item in items[:3])
    head = f"From what you told me, these fit best: {names}."
    return " ".join([head, *result.reasons])


# ========================================================================= set up an analysis

SAVE_MESSAGE: Final = "Guided: set up with the assistant"
"""The note of the revision that a confirmed save creates (the wizard's notes start with
"Guided:" too)."""
_NAME_TRIES: Final = 9
_SLUG_MAX: Final = 127


def _detected_template(outcome: tools.ToolOutcome) -> GuidedTemplate | None:
    """The template of a ``detect_roles`` call that worked and found no misfit: a template
    the app has, whose plugin is there, for a dataset that can answer its required
    questions."""
    if not outcome.ok:
        return None
    result = outcome.response.get("result")
    if not isinstance(result, Mapping):
        return None
    template = GUIDED_TEMPLATES.get(str(result.get("template_id", "")))
    if template is None or not template.plugin_available:
        return None
    issues = result.get("issues")
    if isinstance(issues, list) and any(
        isinstance(i, Mapping) and i.get("severity") == Severity.ERROR.value for i in issues
    ):
        return None
    return template


async def _free_name(session: AsyncSession, tenant_id: str, project_id: str, name: str) -> str:
    """``name`` when the project has no spec of that name, else ``name-2`` … ``name-9``: a
    second analysis of the same data does not fail at the moment the person confirms (a
    duplicate name is ``409`` on the save route). Raises :class:`ResultInvalid` when every
    candidate is taken."""
    candidates = [name, *(f"{name[: _SLUG_MAX - 3]}-{n}" for n in range(2, _NAME_TRIES + 1))]
    taken = set(
        (
            await session.execute(
                select(m.Spec.name).where(
                    m.Spec.tenant_id == tenant_id,
                    m.Spec.project_id == project_id,
                    m.Spec.name.in_(candidates),
                )
            )
        ).scalars()
    )
    for candidate in candidates:
        if candidate not in taken:
            return candidate
    raise ResultInvalid(
        "analysis_name: the project already has analyses with this name. Give another name."
    )


def _problem(exc: MapiError) -> str:
    where = f"{exc.pointer}: " if exc.pointer else ""
    return f"{where}{tools._t(exc.detail, tools.ERROR_MESSAGE_CHARS) or exc.code.value}"


# A question of kind "text" takes free text. The wizard takes it from the person; here it
# comes from a model, and the confirmation card says that the server read or checked each
# setting. So a text answer of the model has two forms only: a date, or values that the
# dataset holds. Any other text is refused: the person answers that question in Guided.
_ISO_DATE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")


def _dates_only(template: GuidedTemplate, answers: Mapping[str, JsonValue]) -> None:
    """Refuse a text answer that is not a list and not a date of the calendar."""
    for q in template.questions:
        if q.kind != "text" or q.as_list or q.id not in answers:
            continue
        text = str(answers[q.id]).strip()
        try:
            ok = bool(_ISO_DATE.fullmatch(text)) and bool(date.fromisoformat(text))
        except ValueError:
            ok = False
        if not ok:
            raise ResultInvalid(f"{q.id}: give one date as YYYY-MM-DD and nothing else.")


def _dataset_values(summary: Any, columns: set[str]) -> dict[str, str]:
    """Each level of a categorical coordinate of the dataset that is one of ``columns``, by
    its text without case."""
    known: dict[str, str] = {}
    for name, coord in (summary.coords if summary is not None else {}).items():
        if name in columns and coord.kind == "categorical" and coord.values:
            for value in coord.values:
                known.setdefault(str(value).strip().casefold(), str(value))
    return known


def _values_of_the_dataset(
    template: GuidedTemplate, answers: Mapping[str, JsonValue], summary: Any
) -> dict[str, JsonValue]:
    """``answers`` with each list answer of a text question written as the dataset writes
    its values. The values must be levels of a column that an answer of this result names
    (the markets of the market column, not a value of any column: a channel name under a
    question about markets would mislead). An item that is not such a value refuses the
    result. When the summary lists no values for those columns, the app cannot check the
    answer: the template path."""
    out = dict(answers)
    named: set[str] = set()
    for q in template.questions:
        if q.kind in ("column", "columns") and q.id in out:
            given = out[q.id]
            named.update(str(v) for v in (given if isinstance(given, list) else [given]))
    known: dict[str, str] | None = None
    for q in template.questions:
        if q.kind != "text" or not q.as_list or q.id not in out:
            continue
        value = out[q.id]
        raw = value if isinstance(value, list) else str(value).split(",")
        items = [str(i).strip() for i in raw if str(i).strip()]
        if known is None:
            known = _dataset_values(summary, named)
        if not known:
            raise TaskFallback("invalid_output")
        missing = sum(1 for i in items if i.casefold() not in known)
        if not items or missing:
            raise ResultInvalid(
                f"{q.id}: give only values that the dataset holds in a column that your "
                f"answers name, with a comma between them, and no other words. {missing} of "
                f"the {len(items)} values that you gave are not such values."
            )
        canon = list(dict.fromkeys(known[i.casefold()] for i in items))
        out[q.id] = cast(JsonValue, canon) if isinstance(value, list) else ", ".join(canon)
    return out


class SetupRun(TaskRun):
    """One turn of ``setup_analysis`` (see the module text)."""

    hidden = frozenset({"propose_save_spec"})

    def __init__(self, spec: TaskSpec, env: tools.ToolEnv, context: PageContext | None) -> None:
        super().__init__(spec, env, context)
        self.template: GuidedTemplate | None = None
        self._decl: FunctionDecl | None = None
        self.draft_yaml: str | None = None
        self.draft_target: str | None = None
        self.draft_settings: tuple[tuple[str, str], ...] = ()

    def submit(self) -> FunctionDecl | None:
        return self._decl

    def reminder(self) -> str:
        return REPAIR_NO_RESULT if self.template is not None else REPAIR_SETUP_NOT_READY

    def observe(self, name: str, args: Mapping[str, Any], outcome: tools.ToolOutcome) -> None:
        if name != "detect_roles":
            return
        template = _detected_template(outcome)
        if template is None:
            return
        try:
            decl = loop.submit_decl(setup_submit_args(template))
        except ValueError:  # a template whose questions cannot be declared: not offered
            return
        self.template, self._decl = template, decl

    async def finish(self, args: Mapping[str, Any], env: tools.ToolEnv) -> SetupPlan:
        from mapi_server.api.datasets import get_dataset, get_dataset_version
        from mapi_server.api.guided import create_guided_draft
        from mapi_server.services.guided import enforce_guided_lock

        template = self.template
        assert template is not None  # the result function is declared only with a template
        given: Any = setup_submit_args(template).model_validate(dict(args))
        answers = setup_answers(template, given)
        _dates_only(template, answers)
        ctx, scope = env.ctx, env.auth.scope
        if scope is None:
            raise TaskFallback("model_error")
        tools.authorize(env.auth, ("get_dataset", "get_dataset_version", "create_guided_draft"))
        async with ctx.db.tenant_session(scope.tenant_id) as s:
            try:
                ds = await get_dataset(ctx, s, given.dataset_id)
                number = given.dataset_version or ds.latest_version
                if number is None:
                    raise ResultInvalid("dataset_id: this dataset has no version yet.")
                dv = await get_dataset_version(ctx, s, ds.id, int(number))
            except MapiError:
                raise ResultInvalid(
                    "dataset_id: the project has no such dataset version. Use the id of a "
                    "dataset that the page or list_datasets gave."
                ) from None
            # before anything is built from them: a text answer is free text of the model
            answers = _values_of_the_dataset(template, answers, dv.summary)
            name = await _free_name(s, scope.tenant_id, scope.project_id, given.analysis_name)
            body = GuidedAnswers.model_validate(
                {
                    "template_id": template.id,
                    "name": name,
                    "stored_dataset": f"dataset://{scope.project_id}/{ds.name}@v{dv.version}",
                    "answers": answers,
                }
            )
            try:
                # without a catalog the route returns a draft that it did not validate
                await ctx.catalogs.require(s)
            except MapiError:
                raise TaskFallback("model_error") from None
            try:
                draft = await create_guided_draft(ctx, s, body)
            except MapiError as exc:
                # the place and the reason, as the wizard shows them; names in it are names
                # of the dataset or the model's own answers
                raise ResultInvalid(
                    "The app could not build the analysis from these answers. " + _problem(exc)
                ) from None
            errors = [i for i in draft.issues if i.severity is Severity.ERROR]
            if errors:
                listed = "; ".join(
                    f"{i.pointer or 'spec'}: {tools._t(i.message, 200)}" for i in errors[:6]
                )
                raise ResultInvalid(
                    f"The app built the analysis and its check found {len(errors)} "
                    f"problem(s): {listed}. Correct the answers that cause them."
                )
            if any(i.code is ErrorCode.INFRA_ERROR for i in draft.issues):
                raise TaskFallback("model_error")  # the draft was not validated
            try:
                # what the save route applies: in a Guided-locked project only a Guided spec
                await enforce_guided_lock(s, scope, env.auth, draft.spec)
            except MapiError as exc:
                raise ResultInvalid(
                    "This project is locked to Guided mode. " + _problem(exc)
                ) from None
        version = f"version {dv.version}"
        settings: list[tuple[str, str]] = [
            ("Template", template.title),
            ("Dataset", f"{ds.name}, {version}"),
        ]
        for q in template.questions:
            if q.id in answers:
                value = answers[q.id]
                shown = ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)
                settings.append((q.prompt_plain[:80], shown))
        self.draft_yaml = draft.yaml
        self.draft_target = name
        self.draft_settings = tuple(settings[:11])
        return SetupPlan(answers=body, reasons=_reasons(given.reasons))

    async def proposals(self, result: Any, env: tools.ToolEnv, so_far: int) -> list[Proposal]:
        """The proposal to save the checked draft (and to fit it when the person may create
        runs). No proposal for a person who may not save a spec: they get the plan only."""
        if self.draft_yaml is None or "propose_save_spec" not in env.declared:
            return []
        if so_far >= ASSISTANT_MAX_PROPOSALS:
            return []
        outcome = await tools.call_tool(
            replace(
                env,
                draft_yaml=self.draft_yaml,
                draft_target=self.draft_target,
                draft_settings=self.draft_settings,
            ),
            "propose_save_spec",
            {"message": SAVE_MESSAGE},
            proposals_so_far=so_far,
        )
        return [outcome.proposal] if outcome.proposal is not None else []


def setup_text(result: Any) -> str:
    """The reply of ``setup_analysis``: the server's words about the draft it built, then the
    model's reasons."""
    assert isinstance(result, SetupPlan)
    template = GUIDED_TEMPLATES.get(result.answers.template_id)
    title = template.title if template is not None else result.answers.template_id
    head = (
        f'I prepared the analysis "{result.answers.name}" with the template "{title}". '
        "Nothing is saved yet: read the answers, change what is not right, and save it when "
        "you are ready."
    )
    return " ".join([head, *result.reasons])


# ================================================================================ report plan

_REJECTED: Final[Mapping[rn.RejectionReason, str]] = {
    "shape": "The plan does not have the fields of a report plan.",
    "text": "A text of the plan is empty after links and markup were removed.",
    "length": "A text or a list of the plan is longer than a report allows (a finding has "
    f"at most {rn.FINDING_CHARS} characters, every other text {rn.POINT_CHARS}).",
    "chart_ids": "The plan names a chart that is not in the chart list of this report, or "
    "names a chart twice. Use only the ids that list_plots returned, each once.",
    "numbers": "The plan states a number that is not in the metrics or the scorecard of "
    "get_model_version. Write a metric stored in percent with a percent sign, or write the "
    "sentence without the number.",
}


class ReportPlanRun(TaskRun):
    """One turn of ``report_plan``: the candidate must pass every rule of
    :func:`~mapi_server.services.report_narrative.validate_candidate` for this report's
    charts and this model version's stored numbers. The caller applies that check once
    more before a person sees the plan."""

    def __init__(
        self,
        spec: TaskSpec,
        env: tools.ToolEnv,
        context: PageContext | None,
        *,
        chart_ids: Sequence[str] = (),
        grounding: Sequence[JsonValue] = (),
        request: ReportNarrativeRequest | None = None,
    ) -> None:
        super().__init__(spec, env, context)
        self.chart_ids = list(chart_ids)
        self.grounding = list(grounding)
        self.request = request

    async def finish(self, args: Mapping[str, Any], env: tools.ToolEnv) -> dict[str, JsonValue]:
        candidate = SubmitReportPlanArgs.model_validate(dict(args)).candidate()
        checked = rn.validate_candidate(
            candidate, chart_ids=self.chart_ids, payloads=self.grounding, request=self.request
        )
        if isinstance(checked, rn.Rejection):
            # the detail holds field names, ids' counts and numbers of items only
            raise ResultInvalid(f"{_REJECTED[checked.reason]} ({checked.detail})")
        return candidate


def _plan_question(request: ReportNarrativeRequest) -> str:
    """The person's request as words: built from the two choices of the request model."""
    reader = "a business reader" if request.audience == "business" else "an analyst"
    return (
        f"Write the words of the report of this model version for {reader}. "
        f"The length of the report is: {request.length}."
    )


async def report_plan_candidate(
    ctx: ServerContext,
    session: AsyncSession | None,
    auth: RequestAuth,
    request: ReportNarrativeRequest,
    *,
    chart_ids: Sequence[str],
    grounding: Sequence[JsonValue],
    http: Request | None = None,
    models: AssistantModels | None = None,
    model_id: str | None = None,
    version: int | None = None,
    charts: Sequence[rn.ChartFacts] = (),
    **_: Any,
) -> rn.ModelAttempt:
    """The model path of a report's narrative
    (:data:`~mapi_server.services.report_narrative.NarrativeModelPath`): one task of the loop
    for the signed-in person of ``auth``, with their own key and allowance.

    The model is told which model version the report is about as typed ids (the page note);
    it reads the scorecard and the metrics with ``get_model_version`` and the charts of the
    report with ``list_plots``, which answers with exactly ``charts`` here. The candidate it
    submits passed :class:`ReportPlanRun`'s check; the caller checks it again. Every failure
    is a :class:`~mapi_server.services.report_narrative.ModelAttempt` with its kind.

    Raises ``429 RATE_LIMITED`` for too many turns of this person in a minute (the limit of
    the turn route, counted together) and ``403`` when the caller is not a signed-in person
    or their access ends during the turn. ``session`` is not used: no transaction is held
    while a model is asked."""
    del session
    if http is None or model_id is None or version is None:
        return rn.ModelAttempt(failure="off")  # not called from the route of a report
    context = PageContext(kind="model", id=model_id, version=version)
    question = _plan_question(request)

    def turns(note: str | None) -> list[ModelTurn]:
        if note is None:
            return [user_text_turn(question)]
        return [ModelTurn(role="user", parts=({"text": note}, {"text": question}))]

    outcome = await loop.run_task(
        ctx,
        http,
        auth,
        models,
        task="report_plan",
        context=context,
        turns=turns,
        run=lambda spec, env, named: ReportPlanRun(
            spec, env, named, chart_ids=chart_ids, grounding=grounding, request=request
        ),
        env_extra={
            "report_of": (model_id, int(version)),
            "report_charts": tuple(
                {"id": c.id, "title": c.title, "kind": c.kind, "caption": c.caption} for c in charts
            ),
        },
    )
    if outcome.fallback is not None:
        return rn.ModelAttempt(failure=outcome.fallback, usage=outcome.usage)
    await outcome.settle(ok=True)
    return rn.ModelAttempt(candidate=outcome.result, usage=outcome.usage)


def _no_text(result: Any) -> str:
    return "The words of the report are ready to read."


def _unused(args: Mapping[str, Any]) -> Any:
    raise ValueError("this task checks its result in its own run")


# ============================================================================== registration

loop.register_task(
    TaskSpec(
        task="explain",
        instructions=TASK_INSTRUCTIONS["explain"],
        submit=loop.submit_decl(SubmitExplanationArgs),
        parse=_unused,
        reply_text=_explanation_text,
        run=ExplainRun,
    )
)
loop.register_task(
    TaskSpec(
        task="choose_model",
        instructions=TASK_INSTRUCTIONS["choose_model"],
        submit=loop.submit_decl(SubmitChooserArgs),
        parse=_unused,
        reply_text=chooser_text,
        run=ChooserRun,
    )
)
loop.register_task(
    TaskSpec(
        task="setup_analysis",
        instructions=TASK_INSTRUCTIONS["setup_analysis"],
        submit=None,  # declared for the template the model chose (SetupRun.submit)
        parse=_unused,
        reply_text=setup_text,
        run=SetupRun,
    )
)
loop.register_task(
    TaskSpec(
        task="report_plan",
        instructions=TASK_INSTRUCTIONS["report_plan"],
        submit=loop.submit_decl(SubmitReportPlanArgs),
        parse=_unused,
        reply_text=_no_text,
        run=ReportPlanRun,
    )
)
# the plan of a report has its own route: say that it has a model path, and be that path
loop.advertise_task("report_plan")
rn.register_model_path(report_plan_candidate)
