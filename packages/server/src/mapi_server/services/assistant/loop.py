"""One assistant turn: the person's own model, the read tools, the proposals and the checks
around them (v0.24, S1 and S2).

:func:`run_turn` answers one :class:`~mapi_spec.assistant.AssistantTurnRequest` and always
returns an :class:`~mapi_spec.assistant.AssistantTurnResponse`: the model's answer, or a
**fallback** (the page then shows the deterministic path of the task). In order:

1. **who**: the signed-in person of the request (:func:`~.keys.person_of`: an API token, a
   client and a person outside the tenant are refused). The tenant, the project and the
   person of everything below come from the authenticated request, never from the body;
2. **history**: every assistant turn the browser sent back must carry the signature this
   server gave it, for this person, project and conversation (``400 CHAT_HISTORY_INVALID``);
3. **gates** (:func:`check_gates`), none of which calls the model: the provider is off or
   the operator's kill switch is off (``off``), the tenant's residency is not served
   (``residency``), the task has no model path yet or the project's data level is below the
   task's (``off`` / ``project_data_off``), no key or a refused key (``no_key`` /
   ``key_invalid``), today's allowance is spent (``budget``). Each answers ``200`` with that
   fallback;
4. the per-minute turn limit (``429 RATE_LIMITED``), counted only for a turn that reaches
   the model;
5. **the loop**: the fixed instructions (:func:`.prompt.system_prompt`), the history as text
   turns, the page note (typed ids, only after the server read that thing as the person) and
   the functions of the turn. Before every model call and every function call the caller is
   resolved again from the request (:func:`fresh_auth`, the check of
   :func:`~mapi_server.auth.request.still_authorized`): access that is gone ends the turn
   (``403``), and the roles the function calls are checked against are the roles of **now**,
   so a role taken away during a turn stops the next call that needs it. Then the browser's
   connection, the turn's deadline and the allowance. Each function call runs through
   :func:`.tools.call_tool` (permission checked again, as the person, in the request's
   project) and its capped result goes back only as ``functionResponse`` JSON. At most
   ``assistant_max_tool_calls`` calls and :data:`~mapi_spec.assistant.ASSISTANT_MAX_PROPOSALS`
   proposals; each call and the turn have a time limit;
6. **the result**: the model finishes with one ``submit_result`` call, checked by the task
   (:meth:`TaskRun.finish`): the task's argument model, then the server's own check of what
   the result claims (numbers, ids, a draft, a ranking). A result that fails, or an answer
   without a result, gets one repair round whose reasons go back in the function response;
   a second failure is the fallback ``invalid_output``. Text passes
   :func:`~mapi_server.services.chat.postfilter.clean_reply` and is signed.

Every model failure is a fallback (:data:`FALLBACK_OF_MODEL_ERROR`), never an error page: a
refused key marks the key ``invalid`` and answers ``key_invalid``. The first model call the
provider answers marks the key as used, and a key that was stored ``unchecked`` becomes ``ok``
(:func:`~.keys.mark_working`). Tokens are charged to the person's allowance after every model
call, also a failed one, and the turn's counts go to ``assistant_usage``. Nothing of a prompt,
an answer, a tool result or a key is logged: the log line of a turn holds counts and kinds
only.

A task has a model path when it is registered (:func:`register_task`); :mod:`.tasks`
registers the four tasks of v0.24 when this module is imported. :func:`run_task` is the loop
of one task for one request: :func:`run_turn` uses it for the turn route, and the plan of a
report's narrative uses it from its own route.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, get_args

from mapi_spec.api import RouteScope
from mapi_spec.assistant import (
    ASSISTANT_FALLBACK_CODES,
    ASSISTANT_MAX_PROPOSALS,
    ASSISTANT_MAX_REPLY_CHARS,
    ASSISTANT_MAX_TOOL_CALLS,
    ASSISTANT_TASK_DATA,
    AssistantAvailability,
    AssistantData,
    AssistantFallback,
    AssistantFallbackKind,
    AssistantKeyStatus,
    AssistantMessage,
    AssistantTask,
    AssistantTurnRequest,
    AssistantTurnResponse,
    AssistantTurnTask,
    AssistantUnavailableReason,
    AssistantUsage,
    PageContext,
    Proposal,
    assistant_data_allows,
)
from mapi_spec.assistant_tools import SUBMIT_RESULT, SUBMIT_RESULT_SUMMARY, function_parameters
from mapi_spec.errors import ErrorCode, MapiError
from pydantic import ValidationError

from mapi_server.auth.request import Credential, RequestAuth, _AuthFailure, _resolve
from mapi_server.db import models as m
from mapi_server.services.assistant import budget, keys, tools, usage
from mapi_server.services.assistant.history import (
    HistoryParty,
    assistant_history_key,
    new_conversation_id,
    proven_conversation,
    sign_turn,
    verify_history,
)
from mapi_server.services.assistant.keys import Person
from mapi_server.services.assistant.model import AssistantModels, model_for_person
from mapi_server.services.assistant.prompt import REPAIR_NO_RESULT, page_note, system_prompt
from mapi_server.services.assistant.validate import PAID_TIER_MODELS
from mapi_server.services.chat.model import (
    ChatModel,
    ChatModelError,
    FunctionCall,
    FunctionDecl,
    ModelErrorKind,
    ModelReply,
    ModelTurn,
    ModelUsage,
    function_response_turn,
    user_text_turn,
)
from mapi_server.services.chat.postfilter import clean_reply
from mapi_server.services.quotas import kill_switches
from mapi_server.services.runs import now

if TYPE_CHECKING:
    from fastapi import Request

    from mapi_server.context import ServerContext

__all__ = [
    "FALLBACK_OF_MODEL_ERROR",
    "Gates",
    "ResultInvalid",
    "TaskFallback",
    "TaskOutcome",
    "TaskRun",
    "TaskSpec",
    "advertise_task",
    "availability",
    "check_gates",
    "fresh_auth",
    "offered_tasks",
    "project_data_level",
    "register_task",
    "registered_tasks",
    "run_task",
    "run_turn",
    "unregister_task",
]

log = logging.getLogger(__name__)

FALLBACK_OF_MODEL_ERROR: Final[Mapping[ModelErrorKind, AssistantFallbackKind]] = {
    "timeout": "timeout",
    "rate_limited": "model_error",
    "unavailable": "model_error",
    "bad_response": "model_error",
    "cancelled": "model_error",
    "blocked": "blocked",
    "auth": "key_invalid",
}
"""The fallback of each way a model call can fail. ``auth``: the provider refused the
person's key (the key is then marked ``invalid``)."""
if set(FALLBACK_OF_MODEL_ERROR) != set(get_args(ModelErrorKind)):  # pragma: no cover
    raise RuntimeError("every model error kind needs a fallback")

_MODEL_GRACE_S: Final = 2.0
_TOOL_LIMIT_RESPONSE: Final[dict[str, Any]] = {
    "error": {
        "code": "TOOL_LIMIT",
        "message": f"No more function calls for this question. Call {SUBMIT_RESULT} with "
        "what you have.",
    }
}
_ACCEPTED: Final[dict[str, Any]] = {"result": {"accepted": True}}


# ==================================================================================== tasks


class ResultInvalid(ValueError):
    """A result the server's own check refused. ``message`` goes back to the model in the
    function response of the repair round: fixed words of the platform with field names, ids
    and counts, and at most text that a function of this turn already returned."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """The model path of one task: how its result is asked for and checked.

    ``instructions`` is the fixed section of the task in the system instruction (no text of
    a workspace); ``submit`` is the declaration of ``submit_result`` for the task (``None``
    when the declaration depends on the turn: see :meth:`TaskRun.submit`); ``parse`` turns
    its arguments into the task's result and raises ``ValidationError`` or ``ValueError``
    for a result that is not valid (it also cleans every text the person will see);
    ``reply_text`` is the text of the reply turn (what goes into the signed history).

    ``run`` makes the object that follows one turn of the task (:class:`TaskRun`: what the
    functions returned, the server's check of the result, the proposals that follow from
    it). The default only calls ``parse``."""

    task: AssistantTask
    instructions: str
    submit: FunctionDecl | None
    parse: Callable[[Mapping[str, Any]], Any]
    reply_text: Callable[[Any], str]
    run: Callable[[TaskSpec, tools.ToolEnv, PageContext | None], TaskRun] | None = None


class TaskRun:
    """One turn of one task: what the turn learned and how its result is checked.

    The loop makes one for each turn (:attr:`TaskSpec.run`) and calls :meth:`observe` after
    every function call, :meth:`submit` before every model call, :meth:`finish` for the
    arguments of ``submit_result`` and :meth:`proposals` once the result is valid. A subclass
    holds the server-side check of its task; no result reaches a person without it."""

    hidden: frozenset[str] = frozenset()
    """Functions of the task that the server calls itself and does not declare to the model
    (they stay among the functions of the turn, so the server's own call passes the same
    checks as a call of the model)."""

    def __init__(self, spec: TaskSpec, env: tools.ToolEnv, context: PageContext | None) -> None:
        self.spec = spec
        self.context = context
        del env  # a subclass may read the turn's first view of the request

    def submit(self) -> FunctionDecl | None:
        """The declaration of ``submit_result`` for the next model call (``None``: the task
        cannot take a result yet)."""
        return self.spec.submit

    def reminder(self) -> str:
        """What the model is told when it answers without a result (fixed text)."""
        return REPAIR_NO_RESULT

    def observe(self, name: str, args: Mapping[str, Any], outcome: tools.ToolOutcome) -> None:
        """One function call of the turn and what it returned."""

    async def finish(self, args: Mapping[str, Any], env: tools.ToolEnv) -> Any:
        """The checked result for the arguments of ``submit_result``. Raises
        :class:`ResultInvalid`, ``ValidationError`` or ``ValueError`` for a result that must
        not be shown."""
        return self.spec.parse(args)

    async def proposals(self, result: Any, env: tools.ToolEnv, so_far: int) -> list[Proposal]:
        """Proposals that follow from a valid result (built by :func:`.tools.call_tool`
        only). ``so_far``: how many proposals the turn already has."""
        return []


_TASKS: dict[str, TaskSpec] = {}


def register_task(spec: TaskSpec) -> None:
    """Give ``spec.task`` its model path (replacing one registered before)."""
    _TASKS[spec.task] = spec


def unregister_task(task: str) -> None:
    _TASKS.pop(task, None)


def registered_tasks() -> tuple[AssistantTurnTask, ...]:
    """The tasks of ``POST /v1/assistant/turns`` that have a model path, in the contract's
    order."""
    return tuple(t for t in get_args(AssistantTurnTask) if t in _TASKS)


_ADVERTISED: set[str] = set()


def advertise_task(task: AssistantTask) -> None:
    """Say in ``GET /v1/assistant`` that ``task`` has a model path although it is not a task
    of the turn route (``report_plan`` has its own route: the unit that serves it calls
    this). The data level of the project still decides whether the task is offered."""
    _ADVERTISED.add(task)


def offered_tasks() -> tuple[AssistantTask, ...]:
    """Every task with a model path (the registered ones and the advertised ones), in the
    contract's order."""
    return tuple(t for t in get_args(AssistantTask) if t in _TASKS or t in _ADVERTISED)


def submit_decl(args: type[Any]) -> FunctionDecl:
    """The declaration of ``submit_result`` with ``args`` as its argument model."""
    return FunctionDecl(
        name=SUBMIT_RESULT,
        description=SUBMIT_RESULT_SUMMARY,
        parameters_json_schema=dict(function_parameters(args)),
    )


# ==================================================================================== gates


@dataclass(frozen=True, slots=True)
class Gates:
    """What decides whether the caller may use the assistant in this project now.

    ``reason`` is ``None`` when they may. ``level`` is the project's data level, ``tasks``
    the tasks with a model path that level allows."""

    reason: AssistantUnavailableReason | None
    level: AssistantData
    key_status: AssistantKeyStatus
    tasks: tuple[AssistantTask, ...]
    model_id: str | None


async def project_data_level(ctx: ServerContext, auth: RequestAuth) -> AssistantData:
    """The data level of the request's project: what its admin set, else the deployment's
    default (``off`` in the multi-tenant profile, ``summaries`` elsewhere)."""
    default = ctx.settings.effective_assistant_data_default()
    scope = auth.scope
    if scope is None:
        return default
    async with ctx.db.tenant_session(scope.tenant_id) as s:
        project = await s.get(m.Project, (scope.tenant_id, scope.project_id))
    stored = project.assistant_data if project is not None else None
    if stored == "off":
        return "off"
    if stored == "summaries":
        return "summaries"
    if stored == "details":
        return "details"
    return default


async def check_gates(
    ctx: ServerContext, auth: RequestAuth, person: Person, models: AssistantModels | None
) -> Gates:
    """Read everything that decides, in the order of the module text. No model is called and
    no key is unsealed for use (the key's status is read)."""
    settings = ctx.settings
    level = await project_data_level(ctx, auth)
    tasks = tuple(
        t for t in offered_tasks() if assistant_data_allows(level, ASSISTANT_TASK_DATA[t])
    )
    model_id = models.model_id[:64] if models is not None else None

    def out(reason: AssistantUnavailableReason | None, status: AssistantKeyStatus) -> Gates:
        return Gates(reason, level, status, tasks if reason is None else (), model_id)

    async with ctx.db.tenant_session(person.tenant_id) as s:
        key_status = (await keys.view_for(ctx, s, auth)).status
    if models is None or settings.assistant_provider == "off":
        return out("off", key_status)
    async with ctx.db.session() as s:  # platform tables (the gateway role inside a request)
        switches = await kill_switches(s)
        tenant = await s.get(m.Tenant, person.tenant_id)
    if not switches.assistant_enabled:
        return out("off", key_status)
    residency = tenant.data_residency if tenant is not None else ""
    if not settings.assistant_residency_allowed(residency):
        return out("residency", key_status)
    if not tasks:
        return out("project_data_off", key_status)
    if key_status == "none":
        return out("no_key", key_status)
    if key_status == "invalid":
        return out("key_invalid", key_status)
    if await budget.exhausted(ctx, person):
        return out("budget", key_status)
    return out(None, key_status)


async def availability(
    ctx: ServerContext, auth: RequestAuth, models: AssistantModels | None
) -> AssistantAvailability:
    """``GET /v1/assistant``: may the caller use the assistant in this project, and if not,
    why. The model id is given whenever the assistant is set up, also to a person with no
    key yet (the page that asks for the key names the model)."""
    person = keys.person_of(auth)
    gates = await check_gates(ctx, auth, person, models)
    return AssistantAvailability(
        available=gates.reason is None,
        reason=gates.reason,
        data=gates.level,
        key_status=gates.key_status,
        model=gates.model_id,
        needs_paid_key=gates.model_id in PAID_TIER_MODELS,
        tasks=list(gates.tasks),
    )


# ===================================================================================== state


@dataclass
class _Turn:
    """What one turn did so far (counts and results; never logged as text)."""

    deadline: float
    request_timeout: float
    max_output_tokens: int
    max_tool_calls: int
    model_calls: int = 0
    tool_calls: int = 0
    limit_rounds: int = 0
    repaired: bool = False
    used_key: bool = False
    #: when the turn opened the person's key: a status update of this turn is for that key,
    #: not for a key that the person stored later, during the turn
    key_opened_at: datetime | None = None
    usage_in: int = 0
    usage_out: int = 0
    usage_thoughts: int = 0
    usage_total: int = 0
    proposals: list[Proposal] = field(default_factory=list)

    def add(self, u: ModelUsage) -> None:
        self.usage_in += max(0, u.input)
        self.usage_out += max(0, u.output)
        self.usage_thoughts += max(0, u.thoughts)
        self.usage_total += max(0, u.total)

    @property
    def usage(self) -> ModelUsage:
        return ModelUsage(
            input=self.usage_in,
            output=self.usage_out,
            thoughts=self.usage_thoughts,
            cached=0,
            total=self.usage_total,
        )

    def remaining(self) -> float:
        return self.deadline - time.monotonic()


class _Fallback(Exception):
    """The turn ends with a fallback of this kind."""

    def __init__(self, kind: AssistantFallbackKind) -> None:
        super().__init__(kind)
        self.kind: AssistantFallbackKind = kind


TaskFallback = _Fallback
"""What a task raises from its check when the turn cannot give a result for a reason that is
not the model's (the catalog is not there, for example): the turn ends with that fallback."""


def _access_changed() -> MapiError:
    return MapiError(
        "Your access changed while the assistant was working. Sign in again and ask again.",
        code=ErrorCode.FORBIDDEN,
    )


async def fresh_auth(request: Request, auth: RequestAuth) -> RequestAuth | None:
    """The caller of ``request`` as the server resolves them **now**, or ``None`` when they
    no longer have the access ``auth`` had.

    It is the check of :func:`~mapi_server.auth.request.still_authorized` (the credential is
    read again from the request: a deleted or expired session, a disabled person, a lost
    membership and a suspended tenant all answer ``None``; no request is counted against a
    rate limit), and it returns what that check resolved instead of dropping it. The roles in
    it are the roles of now: the loop hands them to every function call that follows, so a
    role that was taken away during a turn stops the next call that needs it. The same
    person, the same credential and the same project are required."""
    if auth.access.scope in (RouteScope.PUBLIC, RouteScope.INTERNAL):
        return auth
    ctx: ServerContext = request.app.state.ctx
    fresh = RequestAuth(
        operation_id=auth.operation_id,
        access=auth.access,
        credential=Credential.ANONYMOUS,
        request_id=auth.request_id,
        client_ip=auth.client_ip,
        user_agent=auth.user_agent,
    )
    try:
        async with ctx.db.session() as s:
            await _resolve(s, ctx, request, fresh, now(), rate_limited=False)
    except (MapiError, _AuthFailure):
        return None
    same = (
        fresh.credential is auth.credential
        and fresh.scope == auth.scope
        and fresh.principal_id == auth.principal_id
    )
    return fresh if same else None


# ================================================================================= the loop


def _model_turns(req: AssistantTurnRequest, note: str | None) -> list[ModelTurn]:
    """The history as text turns; the page note goes before the newest message."""
    turns: list[ModelTurn] = []
    last = len(req.messages) - 1
    for i, turn in enumerate(req.messages):
        if turn.role == "assistant":
            turns.append(ModelTurn(role="model", parts=({"text": turn.text},)))
        elif i == last and note is not None:
            turns.append(ModelTurn(role="user", parts=({"text": note}, {"text": turn.text})))
        else:
            turns.append(user_text_turn(turn.text))
    return turns


def _estimated_usage(
    system: str, turns: Sequence[ModelTurn], decls: Sequence[FunctionDecl], state: _Turn
) -> ModelUsage:
    """A conservative count for a model call that timed out after it was sent: the provider
    may still bill it, and the daily allowance must stay a bound. Input is the request's
    characters / 4 (the assistant's own instructions, turns and declarations); output is the
    most the model may write."""
    chars = len(system)
    chars += sum(len(json.dumps(list(t.parts), ensure_ascii=False)) for t in turns)
    chars += sum(
        len(d.name) + len(d.description) + len(json.dumps(d.parameters_json_schema)) for d in decls
    )
    tokens_in = chars // 4 + 1
    tokens_out = max(0, state.max_output_tokens)
    return ModelUsage(
        input=tokens_in, output=tokens_out, thoughts=0, cached=0, total=tokens_in + tokens_out
    )


async def _generate(
    model: ChatModel,
    system: str,
    turns: Sequence[ModelTurn],
    decls: Sequence[FunctionDecl],
    state: _Turn,
) -> ModelReply:
    remaining = state.remaining()
    if remaining <= 0:
        raise ChatModelError("timeout")  # nothing was sent: nothing to charge
    timeout = min(state.request_timeout, remaining)
    try:
        return await asyncio.wait_for(
            model.generate(
                system=system, turns=tuple(turns), tools=tuple(decls), timeout_s=timeout
            ),
            timeout=min(timeout + _MODEL_GRACE_S, remaining),
        )
    except TimeoutError:
        raise ChatModelError(
            "timeout", usage=_estimated_usage(system, turns, decls, state)
        ) from None
    except ChatModelError as exc:
        # a client-side timeout (no HTTP status): the request was sent and may be billed
        if exc.kind == "timeout" and exc.status is None and exc.usage is None:
            exc.usage = _estimated_usage(system, turns, decls, state)
        raise


async def _checkpoint(request: Request, env: tools.ToolEnv, state: _Turn) -> tools.ToolEnv:
    """Before every model call and every tool call: is the caller still who they were, is
    the browser still there, is there time left? Returns the turn's view of the request with
    the caller as resolved now (:func:`fresh_auth`): the next function call is checked
    against these roles, not against the roles the turn started with."""
    fresh = await fresh_auth(request, env.auth)
    if fresh is None:
        raise _access_changed()
    if await request.is_disconnected():
        raise _Fallback("timeout")  # nobody is waiting for the answer any more
    if state.remaining() <= 0:
        raise _Fallback("timeout")
    if fresh is env.auth:
        return env
    return replace(env, auth=fresh, ctx=env.ctx.for_request(fresh))


async def _call_tool(env: tools.ToolEnv, call: FunctionCall, state: _Turn) -> tools.ToolOutcome:
    args: Mapping[str, Any] = call.args if isinstance(call.args, Mapping) else {}
    remaining = state.remaining()
    if remaining <= 0:
        raise _Fallback("timeout")
    try:
        outcome = await asyncio.wait_for(
            tools.call_tool(env, call.name, args, proposals_so_far=len(state.proposals)),
            timeout=min(state.request_timeout, remaining),
        )
    except TimeoutError:
        if state.remaining() <= 0:
            raise _Fallback("timeout") from None
        return tools.ToolOutcome(
            {"error": {"code": "TIMEOUT", "message": "this took too long to read"}}, False
        )
    if outcome.proposal is not None:
        state.proposals.append(outcome.proposal)
    return outcome


def _repair_message(exc: Exception) -> str:
    """What the model is told about a result that failed: the fields and the rule that
    failed, never the values it sent."""
    if isinstance(exc, ResultInvalid):
        return ("The result is not valid. " + exc.message)[:1200]
    if isinstance(exc, ValidationError):
        problems = [
            f"{'.'.join(str(p) for p in e['loc']) or 'result'}: {e['msg']}"
            for e in exc.errors(include_input=False, include_url=False, include_context=False)
        ][:8]
        return "The result is not valid. " + "; ".join(problems)[:600]
    return "The result is not valid. Give a text for the person."


def _not_ready(run: TaskRun) -> dict[str, Any]:
    return {"error": {"code": "NOT_READY", "message": run.reminder()[:600]}}


async def _loop(
    ctx: ServerContext,
    request: Request,
    person: Person,
    run: TaskRun,
    env: tools.ToolEnv,
    model: ChatModel,
    system: str,
    tool_decls: Sequence[FunctionDecl],
    turns: list[ModelTurn],
    state: _Turn,
) -> Any:
    """Model calls and tool calls until the model gives a valid result. Raises
    :class:`_Fallback` when the turn cannot finish."""
    max_model_calls = state.max_tool_calls + 4
    while True:
        env = await _checkpoint(request, env, state)
        if await budget.exhausted(ctx, person):
            raise _Fallback("budget")
        if state.model_calls >= max_model_calls:
            raise _Fallback("invalid_output")
        submit = run.submit()
        decls = [*tool_decls, submit] if submit is not None else list(tool_decls)
        try:
            reply = await _generate(model, system, turns, decls, state)
        except ChatModelError as exc:
            if exc.usage is not None:
                # a blocked, unusable or timed-out call is still billed
                state.model_calls += 1
                state.add(exc.usage)
                await budget.charge(ctx, person, exc.usage)
            log.warning("assistant model call failed: kind=%s status=%s", exc.kind, exc.status)
            if exc.kind == "auth":
                async with ctx.db.tenant_session(person.tenant_id) as s:
                    await keys.mark_invalid(s, env.auth, stored_before=state.key_opened_at)
            raise _Fallback(FALLBACK_OF_MODEL_ERROR[exc.kind]) from None
        state.model_calls += 1
        state.add(reply.usage)
        await budget.charge(ctx, person, reply.usage)
        if not state.used_key:
            state.used_key = True
            async with ctx.db.tenant_session(person.tenant_id) as s:
                # the provider answered with this key: it is used, and no longer unchecked
                await keys.mark_working(s, env.auth, stored_before=state.key_opened_at)
        turns.append(reply.turn)  # unchanged: thought signatures go back as they came
        if not reply.calls:
            if state.repaired:
                raise _Fallback("invalid_output")
            state.repaired = True
            turns.append(user_text_turn(run.reminder()))
            continue
        if state.tool_calls >= state.max_tool_calls and not any(
            c.name == SUBMIT_RESULT for c in reply.calls
        ):
            state.limit_rounds += 1
            if state.limit_rounds > 1:  # it was told; stop instead of asking again
                raise _Fallback("invalid_output")
        results: list[tuple[FunctionCall, dict[str, Any]]] = []
        result: Any = None
        have_result = False
        for call in reply.calls:
            if call.name == SUBMIT_RESULT:
                if have_result:
                    results.append((call, _ACCEPTED))
                    continue
                if run.submit() is None:  # the task cannot take a result yet
                    results.append((call, _not_ready(run)))
                    continue
                try:
                    result = await run.finish(
                        call.args if isinstance(call.args, Mapping) else {}, env
                    )
                except (ValidationError, ValueError) as exc:
                    if state.repaired:
                        raise _Fallback("invalid_output") from None
                    state.repaired = True
                    results.append(
                        (
                            call,
                            {"error": {"code": "INVALID_RESULT", "message": _repair_message(exc)}},
                        )
                    )
                    continue
                have_result = True
                results.append((call, _ACCEPTED))
                continue
            if state.tool_calls >= state.max_tool_calls:
                results.append((call, _TOOL_LIMIT_RESPONSE))
                continue
            env = await _checkpoint(request, env, state)
            state.tool_calls += 1
            outcome = await _call_tool(env, call, state)
            run.observe(call.name, call.args if isinstance(call.args, Mapping) else {}, outcome)
            results.append((call, outcome.response))
        if have_result:
            env = await _checkpoint(request, env, state)
            for proposal in await run.proposals(result, env, len(state.proposals)):
                state.proposals.append(proposal)
            return result
        turns.append(function_response_turn(results))


def _usage_dto(state: _Turn, model_id: str | None) -> AssistantUsage:
    u = state.usage
    return AssistantUsage(
        input_tokens=u.input,
        output_tokens=u.output,
        thought_tokens=u.thoughts,
        total_tokens=u.total,
        model_calls=state.model_calls,
        tool_calls=max(0, min(state.tool_calls, ASSISTANT_MAX_TOOL_CALLS)),
        model=model_id[:64] if model_id else None,
    )


async def _record_quietly(ctx: ServerContext, person: Person, state: _Turn, fallback: bool) -> None:
    """The turn's counts. A failure to write them is logged, never raised: the person's
    answer does not depend on a usage row."""
    try:
        await usage.record(ctx, person, state.usage, tool_calls=state.tool_calls, fallback=fallback)
    except Exception as exc:
        log.warning("assistant usage row not written: error=%s", type(exc).__name__)


def _log_turn(task: str, state: _Turn, outcome: str) -> None:
    log.info(
        "assistant turn: task=%s model_calls=%d tool_calls=%d proposals=%d tokens=%d outcome=%s",
        task,
        state.model_calls,
        state.tool_calls,
        len(state.proposals),
        state.usage_total,
        outcome,
    )


@dataclass
class TaskOutcome:
    """How one task of one request ended: a checked ``result`` with its ``proposals``, or
    the ``fallback`` and its kind. ``usage`` is what it spent.

    A fallback is already counted. A result is not: the caller builds its answer first and
    then calls :meth:`settle` (``ok=False`` when the answer could not be built, which makes
    the turn a fallback)."""

    task: AssistantTask
    usage: AssistantUsage
    result: Any = None
    proposals: tuple[Proposal, ...] = ()
    fallback: AssistantFallbackKind | None = None
    _ctx: ServerContext | None = None
    _person: Person | None = None
    _state: _Turn | None = None
    _settled: bool = False

    async def settle(self, *, ok: bool) -> None:
        """Write the counts of a turn that got a result (once)."""
        if self._settled or self._ctx is None or self._person is None or self._state is None:
            return
        self._settled = True
        await _record_quietly(self._ctx, self._person, self._state, not ok)
        _log_turn(self.task, self._state, "ok" if ok else "invalid_output")


async def run_task(
    ctx: ServerContext,
    request: Request,
    auth: RequestAuth,
    models: AssistantModels | None,
    *,
    task: AssistantTask,
    context: PageContext | None,
    turns: Callable[[str | None], list[ModelTurn]],
    run: Callable[[TaskSpec, tools.ToolEnv, PageContext | None], TaskRun] | None = None,
    env_extra: Mapping[str, Any] | None = None,
) -> TaskOutcome:
    """One task for the signed-in person of ``auth`` in the request's project: the gates,
    the per-minute limit, the loop and the server's check of the result (see the module
    text, steps 3 to 6).

    ``turns`` builds what the model is told from the page note (``None`` when the page is
    not named: no context, a thing the person cannot read, or the data level ``off``);
    ``run`` replaces the task's own :attr:`TaskSpec.run` (a route that knows more about the
    turn passes it); ``env_extra`` sets fields of the turn's :class:`~.tools.ToolEnv`.

    Raises ``403`` (not a signed-in member; access lost during the turn) and ``429
    RATE_LIMITED``; everything else is a :class:`TaskOutcome`."""
    settings = ctx.settings
    person = keys.person_of(auth)
    scope = auth.scope
    if scope is None or scope.tenant_id != person.tenant_id:
        raise MapiError("the assistant works in a project", code=ErrorCode.FORBIDDEN)
    state = _Turn(
        deadline=time.monotonic() + settings.assistant_turn_deadline_s,
        request_timeout=settings.assistant_request_timeout_s,
        max_output_tokens=settings.assistant_max_output_tokens,
        max_tool_calls=min(settings.assistant_max_tool_calls, ASSISTANT_MAX_TOOL_CALLS),
    )
    model_id = models.model_id if models is not None else None

    async def fall_back(kind: AssistantFallbackKind, *, record: bool = True) -> TaskOutcome:
        if record:
            await _record_quietly(ctx, person, state, True)
        _log_turn(task, state, kind)
        return TaskOutcome(task=task, usage=_usage_dto(state, model_id), fallback=kind)

    # ---- gates: none of them calls the model
    gates = await check_gates(ctx, auth, person, models)
    spec = _TASKS.get(task)
    if gates.reason in ("off", "residency"):
        # the assistant is not there for this tenant at all: nothing is counted
        return await fall_back(gates.reason, record=False)
    if spec is None:
        return await fall_back("off", record=False)
    if not assistant_data_allows(gates.level, ASSISTANT_TASK_DATA[task]):
        return await fall_back("project_data_off")
    if gates.reason is not None:
        return await fall_back(gates.reason)
    assert models is not None
    state.key_opened_at = now()
    async with ctx.db.tenant_session(person.tenant_id) as s:
        model = await model_for_person(models, ctx, s, auth)
    if model is None:  # the key went between the two reads
        return await fall_back("no_key")
    await budget.count_turn(ctx, person)

    # ---- what the model gets, and the loop (nothing below is an error page)
    try:
        locked = await tools.guided_locked_for(ctx, auth)
        declared = tools.declared_tools(task, level=gates.level, guided_locked=locked, auth=auth)
        env = tools.ToolEnv(
            ctx=ctx,
            auth=auth,
            task=task,
            level=gates.level,
            declared=frozenset(t.name for t in declared),
            guided_locked=locked,
        )
        if env_extra:
            env = replace(env, **env_extra)
        named: PageContext | None = None
        note: str | None = None
        if (
            context is not None
            and gates.level != "off"
            and await tools.context_readable(env, context)
        ):
            named = context
            note = page_note(context)
        following = (run or spec.run or TaskRun)(spec, env, named)
        tool_decls = [
            FunctionDecl(
                name=t.name,
                description=t.summary_plain,
                parameters_json_schema=dict(function_parameters(t.args)),
            )
            for t in declared
            if t.name not in following.hidden
        ]
        system = system_prompt(task, spec.instructions)
        result = await _loop(
            ctx, request, person, following, env, model, system, tool_decls, turns(note), state
        )
    except _Fallback as exc:
        return await fall_back(exc.kind)
    except MapiError:
        await _record_quietly(ctx, person, state, True)
        _log_turn(task, state, "refused")
        raise
    except Exception as exc:  # never an error page for a turn that got this far
        log.warning("assistant turn failed: error=%s", type(exc).__name__)
        return await fall_back("model_error")
    return TaskOutcome(
        task=task,
        usage=_usage_dto(state, model.model_id),
        result=result,
        proposals=tuple(state.proposals[:ASSISTANT_MAX_PROPOSALS]),
        _ctx=ctx,
        _person=person,
        _state=state,
    )


async def run_turn(
    ctx: ServerContext,
    request: Request,
    auth: RequestAuth,
    req: AssistantTurnRequest,
    models: AssistantModels | None,
) -> AssistantTurnResponse:
    """Answer one turn for the signed-in person of ``auth`` in the request's project (see the
    module text). Raises ``403`` (not a signed-in member; access lost during the turn), ``400
    CHAT_HISTORY_INVALID`` and ``429 RATE_LIMITED``; everything else is a ``200`` with the
    answer or a fallback."""
    person = keys.person_of(auth)
    scope = auth.scope
    if scope is None or scope.tenant_id != person.tenant_id:
        raise MapiError("the assistant works in a project", code=ErrorCode.FORBIDDEN)
    party = HistoryParty(person.tenant_id, scope.project_id, person.user_id)
    key = assistant_history_key(ctx.secrets)
    verify_history(key, party, req)
    conversation_id = (
        req.conversation_id
        if proven_conversation(req) and req.conversation_id is not None
        else new_conversation_id()
    )

    def fallen(kind: AssistantFallbackKind, spent: AssistantUsage) -> AssistantTurnResponse:
        return AssistantTurnResponse(
            conversation_id=conversation_id,
            task=req.task,
            fallback=AssistantFallback(kind=kind, code=ASSISTANT_FALLBACK_CODES[kind]),
            usage=spent,
        )

    outcome = await run_task(
        ctx,
        request,
        auth,
        models,
        task=req.task,
        context=req.context,
        turns=lambda note: _model_turns(req, note),
    )
    if outcome.fallback is not None:
        return fallen(outcome.fallback, outcome.usage)

    # ---- the answer
    spec = _TASKS[req.task]
    try:
        text = clean_reply(spec.reply_text(outcome.result))[:ASSISTANT_MAX_REPLY_CHARS].strip()
        index = len(req.messages)
        response = AssistantTurnResponse(
            conversation_id=conversation_id,
            task=req.task,
            reply=AssistantMessage(
                role="assistant",
                text=text,
                sig=sign_turn(key, party, conversation_id, index, text),
            ),
            result=outcome.result,
            proposals=list(outcome.proposals),
            usage=outcome.usage,
        )
    except (ValidationError, ValueError):
        await outcome.settle(ok=False)
        return fallen("invalid_output", outcome.usage)
    await outcome.settle(ok=True)
    return response


# The tasks of v0.24 register their model paths when this module is imported, so every user of
# the loop (the routes, the tests) has them. The import is at the end because the tasks are
# written with the names above.
from mapi_server.services.assistant import tasks as _tasks  # noqa: E402,F401
