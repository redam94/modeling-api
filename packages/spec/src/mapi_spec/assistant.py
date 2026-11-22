"""The assistant across the app (v0.24): the contract shared by the server and the web app.

A person brings their own Gemini API key. With it, a language model helps on signed-in pages
with four tasks (:data:`AssistantTask`): explain a result or a failure and name the next step,
choose a model, set up an analysis from a dataset, and plan a report. Every task has a
deterministic path in the app, and every failure of the model path is a **fallback**
(:class:`AssistantFallback`), never an error page: the page then shows that deterministic path.

What is here:

* the key DTOs. :class:`AssistantKeySet` is the only place a key is accepted. Its field is a
  ``SecretStr`` with fixed validator messages, and no error it raises carries what was typed.
  :class:`AssistantKeyView` is the only thing ever returned: a hint (the last four
  characters), a status and a time;
* :data:`AssistantData`, the level an admin sets for each project: what the server may send to
  the model provider (never raw rows);
* availability (:class:`AssistantAvailability`), a turn (:class:`AssistantTurnRequest`,
  :class:`AssistantTurnResponse`) with its typed page context and signed history;
* the structured result of each task (:class:`Explanation`, :class:`ChooserPlan`,
  :class:`SetupPlan`; the report plan is :class:`~mapi_spec.reports.ReportNarrative`);
* :class:`Proposal`: an action the model proposes and the person confirms. A proposal names
  an existing operation and holds a body that the server validated with that operation's own
  DTO. The model never runs it: the browser calls the existing route with the person's
  session;
* the limits shared by the server and the web app.

No DTO here takes a tenant, a project or a user: they come from the session and the request's
project header. The tool declarations are in :mod:`mapi_spec.assistant_tools`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    field_validator,
    model_validator,
)

from mapi_spec._dto import EXAMPLE_TS, Id, RequestModel, ResponseModel, dto_examples
from mapi_spec._types import SLUG_RE, StrictModel
from mapi_spec.about import ChooserAnswer, ChooserResult
from mapi_spec.errors import ErrorCode
from mapi_spec.guided import GuidedAnswers
from mapi_spec.reports import ReportAudience, ReportLength, ReportNarrative
from mapi_spec.text_safety import normalize_untrusted_text

__all__ = [
    "ASSISTANT_CONVERSATION_ID_RE",
    "ASSISTANT_DATA_LEVELS",
    "ASSISTANT_DEFAULT_TOKENS_PER_DAY",
    "ASSISTANT_FALLBACK_CODES",
    "ASSISTANT_KEY_MAX_LEN",
    "ASSISTANT_KEY_MIN_LEN",
    "ASSISTANT_MAX_HISTORY_CHARS",
    "ASSISTANT_MAX_OUTPUT_TOKENS",
    "ASSISTANT_MAX_PROPOSALS",
    "ASSISTANT_MAX_REPLY_CHARS",
    "ASSISTANT_MAX_TOOL_CALLS",
    "ASSISTANT_MAX_TURNS",
    "ASSISTANT_MAX_USER_CHARS",
    "ASSISTANT_REQUEST_TIMEOUT_S",
    "ASSISTANT_SIG_RE",
    "ASSISTANT_TASK_DATA",
    "ASSISTANT_TOOL_RESULT_MAX_BYTES",
    "ASSISTANT_TURNS_PER_MINUTE",
    "ASSISTANT_TURN_DEADLINE_S",
    "KEY_CHARACTERS_MESSAGE",
    "KEY_LENGTH_MESSAGE",
    "KEY_TEXT_MESSAGE",
    "PROPOSAL_ID_RE",
    "AssistantAvailability",
    "AssistantData",
    "AssistantFallback",
    "AssistantFallbackKind",
    "AssistantKey",
    "AssistantKeySet",
    "AssistantKeyStatus",
    "AssistantKeyView",
    "AssistantMessage",
    "AssistantNextStep",
    "AssistantResult",
    "AssistantTask",
    "AssistantTurnRequest",
    "AssistantTurnResponse",
    "AssistantTurnTask",
    "AssistantUnavailableReason",
    "AssistantUsage",
    "ChooserPlan",
    "Explanation",
    "PageContext",
    "PageKind",
    "Proposal",
    "ProposalField",
    "ProposalOperation",
    "ProposalSummary",
    "ReportNarrativePlan",
    "ReportNarrativeRequest",
    "SetupPlan",
    "assistant_data_allows",
    "key_hint",
    "proposal_idempotency_key",
]

# ==================================================================================== limits

ASSISTANT_MAX_TOOL_CALLS: Final = 12
"""Most tool calls of one turn (read tools and proposals together)."""
ASSISTANT_REQUEST_TIMEOUT_S: Final = 60.0
"""Default time limit of one model call. Measured on ``gemini-4-neon`` with thinking level
``medium`` (2026-11-21): one call of a task took 3 to 29 seconds, so a limit of 30 seconds
ended about two turns of four with "did not answer in time"."""
ASSISTANT_TURN_DEADLINE_S: Final = 150.0
"""Default time limit of one turn, all model and tool calls included."""
ASSISTANT_MAX_OUTPUT_TOKENS: Final = 4096
"""Default answer tokens of one model call (a report plan needs more than the chat's 1024)."""
ASSISTANT_MAX_TURNS: Final = 20
ASSISTANT_MAX_USER_CHARS: Final = 2000
ASSISTANT_MAX_HISTORY_CHARS: Final = 24_000
"""Most characters of the ``messages`` of one request, all turns together."""
ASSISTANT_MAX_REPLY_CHARS: Final = 4000
ASSISTANT_TOOL_RESULT_MAX_BYTES: Final = 24_576
"""Most bytes of one tool result sent back to the model (``cap_tool_result``)."""
ASSISTANT_MAX_PROPOSALS: Final = 3
"""Most proposals of one turn."""
ASSISTANT_DEFAULT_TOKENS_PER_DAY: Final = 200_000
"""Default model tokens one person may spend in one workspace in a day."""
ASSISTANT_TURNS_PER_MINUTE: Final = 10
"""Default turns one person may start in one workspace in a minute."""

ASSISTANT_CONVERSATION_ID_RE: Final = r"^acv_[0-9a-z]{26}$"
ASSISTANT_SIG_RE: Final = r"^[A-Za-z0-9_-]{43}$"
"""An unpadded base64url HMAC-SHA-256: the signature of a turn the server returned."""
PROPOSAL_ID_RE: Final = r"^prp_[0-9a-z]{26}$"

_MAX_REASONS: Final = 5
_MAX_REASON_CHARS: Final = 400


def _clean(max_len: int) -> Any:
    """A ``mode="before"`` validator body: untrusted text, normalized to ``max_len`` characters
    (anything that is not a string is left for the type check to refuse)."""

    def check(v: Any) -> Any:
        return normalize_untrusted_text(v, max_len=max_len) if isinstance(v, str) else v

    return check


def _clean_each(max_len: int) -> Any:
    def check(v: Any) -> Any:
        if isinstance(v, list):
            return [
                normalize_untrusted_text(x, max_len=max_len) if isinstance(x, str) else x for x in v
            ]
        return v

    return check


# =================================================================================== the key

ASSISTANT_KEY_MIN_LEN: Final = 20
ASSISTANT_KEY_MAX_LEN: Final = 256
"""Bounds of a key's length. Google documents no key format (and two key types), so the check
is loose on purpose: a length, and only characters an HTTP header value can hold."""
_KEY_CHARS: Final = re.compile(r"[\x21-\x7e]+")
_NOT_TEXT: Final = "\x00not-text"

KEY_TEXT_MESSAGE: Final = "Enter the API key as text."
KEY_LENGTH_MESSAGE: Final = (
    f"An API key has between {ASSISTANT_KEY_MIN_LEN} and {ASSISTANT_KEY_MAX_LEN} characters. "
    "Copy the whole key and try again."
)
KEY_CHARACTERS_MESSAGE: Final = (
    "The API key has a space, a line break or a character that a key cannot have. Copy the "
    "key again."
)
"""The only messages a refused key gets. They are fixed text: the ``422`` answer of the server
returns ``loc`` and ``msg``, so a message must never be built from what was typed."""


def _wrap_key(value: object) -> SecretStr:
    """Hide the value before anything can fail on it. Every later error of the field then has
    a masked ``SecretStr`` as its input, never the text that was typed."""
    if isinstance(value, SecretStr):
        return value
    if isinstance(value, str):
        return SecretStr(value.strip())
    return SecretStr(_NOT_TEXT)


def _check_key(value: SecretStr) -> SecretStr:
    raw = value.get_secret_value()
    if raw == _NOT_TEXT:
        raise ValueError(KEY_TEXT_MESSAGE)
    if not ASSISTANT_KEY_MIN_LEN <= len(raw) <= ASSISTANT_KEY_MAX_LEN:
        raise ValueError(KEY_LENGTH_MESSAGE)
    if not _KEY_CHARS.fullmatch(raw):
        raise ValueError(KEY_CHARACTERS_MESSAGE)
    return value


AssistantKey = Annotated[SecretStr, AfterValidator(_check_key), BeforeValidator(_wrap_key)]
"""A person's API key as it arrives: masked first, then checked (order matters: the
``BeforeValidator`` is the outer one, so the checks only ever see a ``SecretStr``)."""

AssistantKeyStatus = Literal["none", "ok", "invalid", "unchecked"]
"""``none``: no key is stored. ``ok``: the provider accepted it at the last check.
``invalid``: the provider refused it (enter it again). ``unchecked``: it is stored, but the
check could not reach the provider."""


def key_hint(key: SecretStr) -> str:
    """The last four characters of a key: the only part of it that is ever stored in the
    clear or shown."""
    return key.get_secret_value()[-4:]


class AssistantKeySet(RequestModel):
    """``PUT /v1/tenants/{tenant_id}/assistant/key``: your own Gemini API key for this
    workspace. It replaces the key you stored before. It is stored sealed, it is never
    returned, and it is used for your own requests only.

    This model has no example and is in no exported schema file: a secret never round-trips
    through a dump (``model_dump`` and ``repr`` show ``**********``)."""

    key: AssistantKey = Field(..., description="The API key (write-only)")

    model_config = ConfigDict(hide_input_in_errors=True)


class AssistantKeyView(ResponseModel):
    """``GET`` and ``PUT /v1/tenants/{tenant_id}/assistant/key``: what the app may know about
    your key. Never the key."""

    hint: str | None = Field(
        None, pattern=r"^[\x21-\x7e]{4}$", description="The last four characters of the key"
    )
    status: AssistantKeyStatus
    checked_at: AwareDatetime | None = Field(
        None, description="When the provider last accepted or refused the key"
    )

    model_config = dto_examples(
        {"hint": "x7Qd", "status": "ok", "checked_at": EXAMPLE_TS},
        {"status": "none"},
        {"hint": "x7Qd", "status": "unchecked"},
    )

    @model_validator(mode="after")
    def _hint(self) -> AssistantKeyView:
        if (self.status == "none") != (self.hint is None):
            raise ValueError("a stored key has a hint, and only a stored key has one")
        if self.status == "none" and self.checked_at is not None:
            raise ValueError("no key was checked when none is stored")
        return self


# ============================================================================ the data level

AssistantData = Literal["off", "summaries", "details"]
"""What the server may send to the model provider about a project (an admin sets it for each
project; raw rows are never sent at any level):

* ``off``: only catalog text and the person's own words;
* ``summaries``: also names, the data schema, metrics, the scorecard, problems and chart
  captions;
* ``details``: also column profiles, the end of a run log and spec text.
"""

ASSISTANT_DATA_LEVELS: Final[tuple[AssistantData, ...]] = ("off", "summaries", "details")
"""The levels, from the least to the most."""


def assistant_data_allows(level: AssistantData, needed: AssistantData) -> bool:
    """May a project at ``level`` use something that needs ``needed``?"""
    return ASSISTANT_DATA_LEVELS.index(level) >= ASSISTANT_DATA_LEVELS.index(needed)


# =============================================================================== tasks, state

AssistantTask = Literal["explain", "choose_model", "setup_analysis", "report_plan"]
"""The tasks of v0.24. ``explain``: a result, a metric, a failed run or a validation error,
with the next step. ``choose_model``: a model for the data and the question.
``setup_analysis``: a Guided template and its answers from a dataset. ``report_plan``: the
narrative of a report (its own route)."""

AssistantTurnTask = Literal["explain", "choose_model", "setup_analysis"]
"""The tasks of ``POST /v1/assistant/turns``."""

ASSISTANT_TASK_DATA: Final[Mapping[AssistantTask, AssistantData]] = {
    "explain": "summaries",
    "choose_model": "off",
    "setup_analysis": "summaries",
    "report_plan": "summaries",
}
"""The least data level each task needs. Choosing a model needs only the catalog and the
person's words."""

AssistantUnavailableReason = Literal[
    "no_key", "key_invalid", "off", "project_data_off", "residency", "budget"
]
"""Why the assistant is not available to the caller. ``no_key``: no key is stored.
``key_invalid``: the provider refused the stored key. ``off``: the deployment or the operator
turned the assistant off. ``project_data_off``: the project sends nothing to the model.
``residency``: the workspace keeps its data in a region the model provider does not serve.
``budget``: today's allowance is spent."""

AssistantFallbackKind = Literal[
    "no_key",
    "key_invalid",
    "off",
    "project_data_off",
    "residency",
    "budget",
    "timeout",
    "model_error",
    "invalid_output",
    "blocked",
]
"""Why a task took its deterministic path: every :data:`AssistantUnavailableReason`, and what
can go wrong in a turn. ``timeout``: the model did not answer in time. ``model_error``: the
provider refused or failed the call. ``invalid_output``: the answer did not pass validation,
also after one repair round. ``blocked``: a safety rule of the provider stopped the answer."""

ASSISTANT_FALLBACK_CODES: Final[Mapping[AssistantFallbackKind, ErrorCode]] = {
    "no_key": ErrorCode.ASSISTANT_NO_KEY,
    "key_invalid": ErrorCode.ASSISTANT_KEY_INVALID,
    "off": ErrorCode.ASSISTANT_UNAVAILABLE,
    "project_data_off": ErrorCode.ASSISTANT_UNAVAILABLE,
    "residency": ErrorCode.ASSISTANT_UNAVAILABLE,
    "budget": ErrorCode.ASSISTANT_BUDGET_EXHAUSTED,
    "timeout": ErrorCode.ASSISTANT_UNAVAILABLE,
    "model_error": ErrorCode.ASSISTANT_UNAVAILABLE,
    "invalid_output": ErrorCode.ASSISTANT_UNAVAILABLE,
    "blocked": ErrorCode.ASSISTANT_UNAVAILABLE,
}
"""The error code whose plain words describe each fallback (the web app shows them beside the
deterministic result)."""


class AssistantFallback(ResponseModel):
    """The model path was not taken or did not finish: show the deterministic path of the
    task. ``code`` is set by the server from ``kind``."""

    kind: AssistantFallbackKind
    code: ErrorCode

    model_config = dto_examples({"kind": "no_key", "code": "ASSISTANT_NO_KEY"})

    @model_validator(mode="before")
    @classmethod
    def _fill(cls, data: Any) -> Any:
        if isinstance(data, dict) and "code" not in data:
            codes: Mapping[Any, ErrorCode] = ASSISTANT_FALLBACK_CODES
            kind = data.get("kind")
            if isinstance(kind, str) and kind in codes:
                return {**data, "code": codes[kind]}
        return data

    @model_validator(mode="after")
    def _code(self) -> AssistantFallback:
        if self.code is not ASSISTANT_FALLBACK_CODES[self.kind]:
            raise ValueError("the code of a fallback follows from its kind")
        return self


class AssistantAvailability(ResponseModel):
    """``GET /v1/assistant``: may the caller use the assistant in this project, and if not,
    why. ``tasks``: the tasks the project's data level allows. ``model`` is the model the
    assistant uses (also when the caller has no key yet: the page that asks for a key names
    it); ``needs_paid_key`` says that this model works only with a paid-tier key."""

    available: bool
    reason: AssistantUnavailableReason | None = None
    data: AssistantData = Field(..., description="The project's data level")
    key_status: AssistantKeyStatus = "none"
    model: str | None = Field(None, max_length=64)
    needs_paid_key: bool = Field(
        False, description="The model works only with a paid-tier API key of the provider"
    )
    tasks: list[AssistantTask] = Field(default_factory=list, max_length=4)

    model_config = dto_examples(
        {
            "available": True,
            "data": "summaries",
            "key_status": "ok",
            "model": "gemini-3.1-flash-lite",
            "tasks": ["explain", "choose_model", "setup_analysis", "report_plan"],
        },
        {"available": False, "reason": "no_key", "data": "summaries", "key_status": "none"},
    )

    @model_validator(mode="after")
    def _reason(self) -> AssistantAvailability:
        if self.available != (self.reason is None):
            raise ValueError("a reason is given exactly when the assistant is not available")
        if not self.available and self.tasks:
            raise ValueError("no task is offered when the assistant is not available")
        if len(set(self.tasks)) != len(self.tasks):
            raise ValueError("tasks must be unique")
        return self


# ===================================================================================== turns

PageKind = Literal["dataset", "spec", "run", "model", "exploration", "workflow", "report"]
"""What the page the person is on shows. The server reads the thing again with the person's
own permissions: the context is a pointer, never a source of facts."""

_VERSIONED: Final[frozenset[str]] = frozenset({"dataset", "spec", "model"})

_EX_CNV: Final = "acv_01jaf3t1v2w3x4y5z6a7b8c9d0"
_EX_SIG: Final = "q3Jx8m1V0bYH7kQf2nTzL5cWd9pR4sAe6uGiOjKvXyw"
_EX_PRP: Final = "prp_01jaf3t1v2w3x4y5z6a7b8c9d0"
_EX_MDL: Final = "mdl_01jaf3q2x8m9v7k5h4g3f2e1d0"
_EX_SPC: Final = "spc_01jaf3q2x8m9v7k5h4g3f2e1d0"


class PageContext(RequestModel):
    """The thing on the person's page: a kind, an id and, for a dataset, a spec or a model,
    its version (a spec's revision). No text."""

    kind: PageKind
    id: Id
    version: int | None = Field(None, ge=1)

    model_config = dto_examples(
        {"kind": "model", "id": _EX_MDL, "version": 3},
        {"kind": "run", "id": "run_01jaf3q2x8m9v7k5h4g3f2e1d0"},
    )

    @model_validator(mode="after")
    def _version(self) -> PageContext:
        if self.version is not None and self.kind not in _VERSIONED:
            raise ValueError(f"a {self.kind} has no version")
        return self


class AssistantMessage(RequestModel):
    """One turn of a conversation: plain text. A ``user`` turn has no ``sig``. An
    ``assistant`` turn carries the ``sig`` the server returned with it, unchanged (the server
    stores no conversation: the browser holds the history and the signature proves it)."""

    role: Literal["user", "assistant"]
    text: str = Field(..., min_length=1, max_length=ASSISTANT_MAX_REPLY_CHARS)
    sig: str | None = Field(None, pattern=ASSISTANT_SIG_RE)

    model_config = dto_examples(
        {"role": "user", "text": "Why did this run fail?"},
        {"role": "assistant", "text": "The data has no rows for March.", "sig": _EX_SIG},
    )

    @model_validator(mode="after")
    def _by_role(self) -> AssistantMessage:
        if self.role == "user":
            if self.sig is not None:
                raise ValueError("a user turn has no sig")
            if len(self.text) > ASSISTANT_MAX_USER_CHARS:
                raise ValueError(f"a user turn has at most {ASSISTANT_MAX_USER_CHARS} characters")
        elif self.sig is None:
            raise ValueError("an assistant turn needs the sig the server returned")
        return self


class AssistantTurnRequest(RequestModel):
    """``POST /v1/assistant/turns``: one turn of one task.

    ``messages`` is the conversation so far plus the new message: it starts and ends with a
    ``user`` turn and the roles alternate. ``conversation_id`` is ``None`` on the first
    message (the server makes one). ``context`` is what the person's page shows."""

    task: AssistantTurnTask
    context: PageContext | None = None
    conversation_id: str | None = Field(None, pattern=ASSISTANT_CONVERSATION_ID_RE)
    messages: list[AssistantMessage] = Field(..., min_length=1, max_length=ASSISTANT_MAX_TURNS)

    model_config = dto_examples(
        {
            "task": "explain",
            "context": {"kind": "model", "id": _EX_MDL, "version": 3},
            "messages": [{"role": "user", "text": "Can I trust this model?"}],
        },
        {
            "task": "choose_model",
            "conversation_id": _EX_CNV,
            "messages": [
                {"role": "user", "text": "I want to know what my TV spend adds."},
                {"role": "assistant", "text": "A marketing mix model fits.", "sig": _EX_SIG},
                {"role": "user", "text": "I have weekly data for six markets."},
            ],
        },
    )

    @model_validator(mode="after")
    def _conversation(self) -> AssistantTurnRequest:
        if self.messages[0].role != "user" or self.messages[-1].role != "user":
            raise ValueError("messages start and end with a user turn")
        for prev, turn in zip(self.messages, self.messages[1:], strict=False):
            if prev.role == turn.role:
                raise ValueError("user and assistant turns alternate")
        if sum(len(t.text) for t in self.messages) > ASSISTANT_MAX_HISTORY_CHARS:
            raise ValueError(
                f"the messages have more than {ASSISTANT_MAX_HISTORY_CHARS} characters"
            )
        return self


# ========================================================================= structured results

AssistantNextStep = Literal[
    "open_guided",
    "help_me_choose",
    "check_data",
    "add_data",
    "fix_spec",
    "fit_again",
    "open_scorecard",
    "open_explorer",
    "export_report",
    "ask_admin",
    "read_guide",
]
"""What the person can do next. The web app turns each into a link from its own list: a next
step is never a URL and never free text."""


class Explanation(ResponseModel):
    """The result of ``explain``. ``terms`` are glossary keys the app can explain;
    ``next`` are next steps, most useful first."""

    kind: Literal["explanation"] = "explanation"
    text: str = Field(..., min_length=1, max_length=ASSISTANT_MAX_REPLY_CHARS)
    terms: list[Annotated[str, Field(pattern=SLUG_RE, max_length=64)]] = Field(
        default_factory=list, max_length=8
    )
    next: list[AssistantNextStep] = Field(default_factory=list, max_length=3)

    model_config = dto_examples(
        {
            "kind": "explanation",
            "text": "The model did not settle on one answer, so its numbers can change if you "
            "fit it again.",
            "terms": ["r_hat"],
            "next": ["fit_again", "open_scorecard"],
        }
    )

    _text = field_validator("text", mode="before")(_clean(ASSISTANT_MAX_REPLY_CHARS))

    @model_validator(mode="after")
    def _unique(self) -> Explanation:
        if len(set(self.next)) != len(self.next) or len(set(self.terms)) != len(self.terms):
            raise ValueError("terms and next steps must be unique")
        return self


class ChooserPlan(ResponseModel):
    """The result of ``choose_model``: answers to the questions of "Help me choose", with the
    reasons. The server then ranks the catalog with the same function as "Help me choose"
    (``recommendations``), so the model cannot invent a recommendation."""

    kind: Literal["chooser"] = "chooser"
    answers: list[ChooserAnswer] = Field(default_factory=list, max_length=16)
    reasons: list[str] = Field(default_factory=list, max_length=_MAX_REASONS)
    recommendations: ChooserResult | None = None

    model_config = dto_examples(
        {
            "kind": "chooser",
            "answers": [{"question_id": "goal", "values": ["forecast"]}],
            "reasons": ["You want to know next quarter's sales."],
        }
    )

    _reasons = field_validator("reasons", mode="before")(_clean_each(_MAX_REASON_CHARS))

    @model_validator(mode="after")
    def _once(self) -> ChooserPlan:
        ids = [x.question_id for x in self.answers]
        if len(set(ids)) != len(ids):
            raise ValueError("answer each question at most once")
        return self


class SetupPlan(ResponseModel):
    """The result of ``setup_analysis``: a Guided template and its answers, as the Guided
    wizard sends them. The server builds the draft with the wizard's own function."""

    kind: Literal["setup"] = "setup"
    answers: GuidedAnswers
    reasons: list[str] = Field(default_factory=list, max_length=_MAX_REASONS)

    model_config = dto_examples(
        {
            "kind": "setup",
            "answers": {
                "template_id": "weekly_forecast",
                "name": "sales-forecast",
                "stored_dataset": "dataset://growth/sales_weekly",
                "answers": {"target": "sales", "date": "week"},
            },
            "reasons": ["Your data has one number for each week."],
        }
    )

    _reasons = field_validator("reasons", mode="before")(_clean_each(_MAX_REASON_CHARS))


AssistantResult = Annotated[Explanation | ChooserPlan | SetupPlan, Field(discriminator="kind")]

_RESULT_OF: Final[Mapping[str, str]] = {
    "explain": "explanation",
    "choose_model": "chooser",
    "setup_analysis": "setup",
}


# ================================================================================= proposals

ProposalOperation = Literal[
    "create_spec",
    "create_run",
    "explore_dataset_version",
    "explore_model_version",
    "create_model_report",
    "start_workflow_run",
]
"""The existing operations a proposal may name. Each changes something or spends compute, so
the person confirms it; the browser then calls that operation itself."""

_PATH_PARAMS: Final[frozenset[str]] = frozenset(
    {"dataset_id", "model_id", "version", "workflow_id"}
)


class ProposalField(StrictModel):
    """One setting of a proposal as the confirmation card lists it."""

    label: str = Field(..., min_length=1, max_length=80)
    value: str = Field(..., max_length=300)

    _label = field_validator("label", mode="before")(_clean(80))
    _value = field_validator("value", mode="before")(_clean(300))


class ProposalSummary(StrictModel):
    """What the confirmation card shows. The server writes it from the validated body, never
    from the model's prose."""

    action: str = Field(..., min_length=1, max_length=120)
    target: str = Field(..., min_length=1, max_length=300)
    settings: list[ProposalField] = Field(default_factory=list, max_length=12)

    _action = field_validator("action", mode="before")(_clean(120))
    _target = field_validator("target", mode="before")(_clean(300))


class Proposal(ResponseModel):
    """An action the model proposed. Nothing ran. When the person confirms, the browser calls
    ``operation_id`` with ``path_params`` and ``body`` and the header ``Idempotency-Key:
    asst-<id>`` (:func:`proposal_idempotency_key`), in the person's own session.

    ``body`` passed the operation's own request DTO on the server. ``fit_after`` (only with
    ``create_spec``): after the spec is saved, the same confirmation starts a fit of its
    first revision."""

    id: str = Field(..., pattern=PROPOSAL_ID_RE)
    operation_id: ProposalOperation
    path_params: dict[str, Id] = Field(default_factory=dict, max_length=4)
    body: dict[str, JsonValue]
    summary: ProposalSummary
    fit_after: bool = False

    model_config = dto_examples(
        {
            "id": _EX_PRP,
            "operation_id": "create_run",
            "body": {"kind": "fit", "spec_id": _EX_SPC, "revision": 2},
            "summary": {
                "action": "Fit the model",
                "target": "sales-forecast, revision 2",
                "settings": [{"label": "Kind", "value": "fit"}],
            },
        }
    )

    @model_validator(mode="after")
    def _shape(self) -> Proposal:
        if unknown := sorted(set(self.path_params) - _PATH_PARAMS):
            raise ValueError(f"unknown path parameters {unknown}")
        if self.fit_after and self.operation_id != "create_spec":
            raise ValueError("fit_after goes with create_spec only")
        return self


def proposal_idempotency_key(proposal_id: str) -> str:
    """The ``Idempotency-Key`` of the call that confirms a proposal: a second click, or a
    retry, returns the first result."""
    return f"asst-{proposal_id}"


class AssistantUsage(ResponseModel):
    """What one turn spent: counts only (all model calls of the turn together)."""

    input_tokens: int = Field(..., ge=0)
    output_tokens: int = Field(..., ge=0)
    thought_tokens: int = Field(..., ge=0)
    total_tokens: int = Field(..., ge=0, description="What the daily allowance counts")
    model_calls: int = Field(0, ge=0)
    tool_calls: int = Field(0, ge=0, le=ASSISTANT_MAX_TOOL_CALLS)
    model: str | None = Field(None, max_length=64)

    model_config = dto_examples(
        {
            "input_tokens": 3120,
            "output_tokens": 212,
            "thought_tokens": 0,
            "total_tokens": 3332,
            "model_calls": 3,
            "tool_calls": 2,
            "model": "gemini-3.1-flash-lite",
        }
    )


_EX_USAGE: Final[dict[str, Any]] = AssistantUsage.model_json_schema()["examples"][0]
_EX_NONE: Final[dict[str, Any]] = {
    "input_tokens": 0,
    "output_tokens": 0,
    "thought_tokens": 0,
    "total_tokens": 0,
}


class AssistantTurnResponse(ResponseModel):
    """The answer to an :class:`AssistantTurnRequest`: either the model's answer (``reply``,
    the structured ``result`` of the task and any ``proposals``) or a ``fallback``.

    Send ``reply`` back unchanged in the next request's ``messages``. With a ``fallback``
    there is no reply: show the deterministic path of the task."""

    conversation_id: str = Field(..., pattern=ASSISTANT_CONVERSATION_ID_RE)
    task: AssistantTurnTask
    reply: AssistantMessage | None = None
    result: AssistantResult | None = None
    proposals: list[Proposal] = Field(default_factory=list, max_length=ASSISTANT_MAX_PROPOSALS)
    fallback: AssistantFallback | None = None
    usage: AssistantUsage

    model_config = dto_examples(
        {
            "conversation_id": _EX_CNV,
            "task": "explain",
            "reply": {
                "role": "assistant",
                "text": "The model did not settle on one answer.",
                "sig": _EX_SIG,
            },
            "result": Explanation.model_json_schema()["examples"][0],
            "proposals": [Proposal.model_json_schema()["examples"][0]],
            "usage": _EX_USAGE,
        },
        {
            "conversation_id": _EX_CNV,
            "task": "choose_model",
            "fallback": {"kind": "no_key", "code": "ASSISTANT_NO_KEY"},
            "usage": _EX_NONE,
        },
    )

    @model_validator(mode="after")
    def _one(self) -> AssistantTurnResponse:
        if (self.reply is None) == (self.fallback is None):
            raise ValueError("a turn has either a reply or a fallback")
        if self.fallback is not None:
            if self.result is not None or self.proposals:
                raise ValueError("a fallback has no result and no proposals")
            return self
        assert self.reply is not None
        if self.reply.role != "assistant":
            raise ValueError("the reply is an assistant turn")
        if self.result is None or self.result.kind != _RESULT_OF[self.task]:
            raise ValueError(f"a reply to {self.task} has the result of that task")
        ids = [p.id for p in self.proposals]
        if len(set(ids)) != len(ids):
            raise ValueError("proposal ids must be unique")
        return self


# ========================================================================= the report plan


class ReportNarrativeRequest(RequestModel):
    """``POST /v1/models/{model_id}/versions/{version}/report-narrative``: plan the narrative
    of the report of a model version. ``use_assistant=false`` asks for the narrative the
    template writes (no model call)."""

    audience: ReportAudience = "business"
    length: ReportLength = "full"
    use_assistant: bool = True

    model_config = dto_examples(
        {"audience": "business", "length": "executive"},
        {"audience": "analyst", "length": "full", "use_assistant": False},
    )


class ReportNarrativePlan(ResponseModel):
    """A narrative to read and change before the export. ``narrative.source`` says who wrote
    it. With a ``fallback`` the model path did not finish and the template wrote it."""

    narrative: ReportNarrative
    fallback: AssistantFallback | None = None
    usage: AssistantUsage

    model_config = dto_examples(
        {
            "narrative": ReportNarrative.model_json_schema()["examples"][0],
            "usage": _EX_USAGE,
        }
    )

    @model_validator(mode="after")
    def _source(self) -> ReportNarrativePlan:
        if self.fallback is not None and self.narrative.source != "template":
            raise ValueError("after a fallback the narrative is the template's")
        return self
