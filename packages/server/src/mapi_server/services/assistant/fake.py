"""The assistant's local model (v0.24): for tests, development and browser tests.

``MAPI_ASSISTANT_PROVIDER=fake`` uses it (the settings refuse it in cloud deployments). It
makes no network call and speaks the provider-native turn shape of the Gemini adapter, so the
loop runs unchanged. It is the assistant's own: the dashboard chat's fake
(``services/chat/fake.py``) is a different class with a different default, and neither imports
the other's behaviour.

A person still needs a stored key with this provider (any key the fake key check accepts):
:class:`FakeAssistantModels` is asked for a model only after the key was opened, exactly as the
real factory is, so the "no key" and "key refused" states are the same in development. The key
is not kept and not looked at.

Three modes of :class:`FakeAssistantModel`:

* **scripted** — :class:`FakeTurnStep` items, one per model call: function calls, a text, or
  both, with a token count (optionally thought tokens, a finish reason or a model error);
* **decided** — ``decide(system, turns, tools)`` returns the step of each call (the injection
  tests use it for a model that obeys whatever reaches it as an instruction);
* **default** (neither) — a fixed behaviour for each of the four tasks
  (:func:`default_step`): read, then a valid ``submit_result``. It needs no key of a provider,
  so the web app and the browser tests can run every flow with it:

  * ``explain`` reads the thing the page note names (a model version, a run, a dataset), else
    ``explain_term``; the result says, in fixed words, what was read;
  * ``choose_model`` calls ``recommend_models`` with a goal it takes from the person's words
    (a few fixed key words; ``forecast`` without one), then gives that answer and one fixed
    reason for the first item of the app's ranking;
  * ``setup_analysis`` takes the dataset of the page note (else the first of
    ``list_datasets``) and calls ``detect_roles`` for one Guided template after the other,
    in a fixed order, until one fits the dataset and the app suggests an answer to each of
    its required questions; then it gives those answers. A word of the person's message
    puts a template first ("forecast": the weekly forecast; "media", "marketing", "spend"
    or "budget": the media mix), so one read is enough when the data fits it. When the
    server refuses the answers, it goes on with the next template once. The server builds
    the draft and the proposal to save it, as for a real model;
  * ``report_plan`` calls ``list_plots`` for the model version of the page note and gives a
    plan in fixed words that keeps every chart, in the order of the list. Its words hold no
    number, so the plan passes the checks of a real plan.

  A correction the server asks for is answered with the plain form for ``explain`` and with
  no result for ``choose_model`` and ``report_plan`` (the turn then takes its fallback).

Every call is recorded (:attr:`FakeAssistantModels.calls`: the system text and the turns the
model saw; :attr:`~FakeAssistantModels.tools_seen`: the declared function names), so tests can
assert what reached the model and how often it was called.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from mapi_spec.assistant_tools import SUBMIT_RESULT
from mapi_spec.guided import GUIDED_TEMPLATES
from pydantic import SecretStr

from mapi_server.services.assistant.prompt import PAGE_NOTE_PREFIX, task_of
from mapi_server.services.chat.model import (
    ChatModel,
    ChatModelError,
    FunctionCall,
    FunctionDecl,
    ModelErrorKind,
    ModelReply,
    ModelTurn,
    ModelUsage,
)

__all__ = [
    "FAKE_ASSISTANT_MODEL_ID",
    "Decide",
    "FakeAssistantModel",
    "FakeAssistantModels",
    "FakeTurnStep",
    "default_step",
]

FAKE_ASSISTANT_MODEL_ID: Final = "fake-assistant"


@dataclass
class FakeTurnStep:
    """One model call. ``calls`` are function calls ``(name, args)`` in order; ``text`` is
    answer text (a step may have both, like a real model). ``usage`` is the prompt plus answer
    tokens and ``thoughts`` the thinking tokens; the charged total is their sum. ``error``
    makes the call fail with that kind instead; with ``billed`` the error carries the step's
    usage. ``signature`` is put on each function-call part as ``thoughtSignature``."""

    calls: Sequence[tuple[str, dict[str, Any]]] = ()
    text: str | None = None
    usage: int = 50
    thoughts: int = 0
    finish_reason: str = "STOP"
    error: ModelErrorKind | None = None
    billed: bool = False
    signature: str | None = None


Decide = Callable[[str, Sequence[ModelTurn], Sequence[FunctionDecl]], FakeTurnStep]


@dataclass
class _Record:
    """What a factory and the models it built share: the script, how far it was played, and
    everything the models were asked."""

    script: list[FakeTurnStep] | None = None
    cursor: int = 0
    calls: list[tuple[str, tuple[ModelTurn, ...]]] = field(default_factory=list)
    tools_seen: list[tuple[str, ...]] = field(default_factory=list)
    built: int = 0
    asked: int = 0
    keep: int | None = None
    """Keep only the newest ``keep`` records (``None``: all of them, for tests)."""

    def note(self, system: str, turns: Sequence[ModelTurn], tools: Sequence[FunctionDecl]) -> None:
        self.asked += 1
        self.calls.append((system, tuple(turns)))
        self.tools_seen.append(tuple(t.name for t in tools))
        if self.keep is not None and len(self.calls) > self.keep:
            del self.calls[: -self.keep], self.tools_seen[: -self.keep]


class FakeAssistantModel(ChatModel):
    """The model of one request (see the module text)."""

    model_id = FAKE_ASSISTANT_MODEL_ID

    def __init__(
        self,
        script: Sequence[FakeTurnStep] | None = None,
        *,
        decide: Decide | None = None,
        on_generate: Callable[[int], Awaitable[None]] | None = None,
        record: _Record | None = None,
    ) -> None:
        self.decide = decide
        self.on_generate = on_generate
        self._record = record if record is not None else _Record()
        if record is None:
            self._record.script = list(script) if script is not None else None

    def __repr__(self) -> str:
        script = self._record.script
        mode = (
            "decide"
            if self.decide is not None
            else "default"
            if script is None
            else f"script[{len(script)}]"
        )
        return f"FakeAssistantModel({mode})"

    @property
    def calls(self) -> list[tuple[str, tuple[ModelTurn, ...]]]:
        return self._record.calls

    @property
    def tools_seen(self) -> list[tuple[str, ...]]:
        return self._record.tools_seen

    async def generate(
        self,
        *,
        system: str,
        turns: Sequence[ModelTurn],
        tools: Sequence[FunctionDecl],
        timeout_s: float,
    ) -> ModelReply:
        record = self._record
        n = record.asked
        if self.on_generate is not None:
            await self.on_generate(n)
        record.note(system, turns, tools)
        if self.decide is not None:
            step = self.decide(system, turns, tools)
        elif record.script is None:
            step = default_step(system, turns, tools)
        elif record.cursor < len(record.script):
            step = record.script[record.cursor]
            record.cursor += 1
        else:
            raise ChatModelError("bad_response")
        if step.error is not None:
            usage = _reply(step, n).usage if step.billed else None
            raise ChatModelError(step.error, usage=usage)
        return _reply(step, n)


class FakeAssistantModels:
    """The factory of ``MAPI_ASSISTANT_PROVIDER=fake`` (and of tests: pass a script or a
    ``decide`` function). Every model it builds shares one record, so a test sees all model
    calls of the app, whoever made them."""

    model_id = FAKE_ASSISTANT_MODEL_ID

    def __init__(
        self,
        script: Sequence[FakeTurnStep] | None = None,
        *,
        decide: Decide | None = None,
        on_generate: Callable[[int], Awaitable[None]] | None = None,
        keep: int | None = None,
    ) -> None:
        self.decide = decide
        self.on_generate = on_generate
        self._record = _Record(keep=keep)
        self.script = script

    def __repr__(self) -> str:
        return "FakeAssistantModels()"

    @property
    def script(self) -> list[FakeTurnStep] | None:
        """The steps still to play come from here, one per model call, whoever asks. Setting
        a script starts it from its first step."""
        return self._record.script

    @script.setter
    def script(self, script: Sequence[FakeTurnStep] | None) -> None:
        self._record.script = list(script) if script is not None else None
        self._record.cursor = 0

    @property
    def calls(self) -> list[tuple[str, tuple[ModelTurn, ...]]]:
        """``(system, turns)`` of every model call made through this factory, in order."""
        return self._record.calls

    @property
    def tools_seen(self) -> list[tuple[str, ...]]:
        return self._record.tools_seen

    @property
    def built(self) -> int:
        """How many models were built (one per turn that had a usable key)."""
        return self._record.built

    def build(self, key: SecretStr) -> ChatModel:
        # the key is not kept and not looked at: a local model has no provider to send it to
        self._record.built += 1
        return FakeAssistantModel(
            decide=self.decide, on_generate=self.on_generate, record=self._record
        )


def _reply(step: FakeTurnStep, n: int) -> ModelReply:
    parts: list[dict[str, Any]] = []
    calls: list[FunctionCall] = []
    if step.text is not None:
        parts.append({"text": step.text})
    for i, (name, args) in enumerate(step.calls):
        call = FunctionCall(id=f"fake-call-{n}-{i}", name=name, args=dict(args))
        calls.append(call)
        part: dict[str, Any] = {"functionCall": {"id": call.id, "name": name, "args": dict(args)}}
        if step.signature is not None:
            part["thoughtSignature"] = step.signature
        parts.append(part)
    usage = max(0, step.usage)
    thoughts = max(0, step.thoughts)
    output = usage // 5
    return ModelReply(
        turn=ModelTurn(role="model", parts=tuple(parts)),
        text=step.text or "",
        calls=tuple(calls),
        finish_reason=step.finish_reason,
        usage=ModelUsage(
            input=usage - output, output=output, thoughts=thoughts, cached=0, total=usage + thoughts
        ),
    )


# ================================================================================== default

_PAGE: Final = re.compile(
    rf"^{re.escape(PAGE_NOTE_PREFIX)}kind=([a-z]+) id=([A-Za-z0-9_.\-]+)(?: version=(\d+))?$"
)
_PAGE_TOOLS: Final[dict[str, tuple[str, str, bool]]] = {
    # page kind -> (tool, the name of its id argument, whether it takes a version)
    "model": ("get_model_version", "model_id", True),
    "run": ("get_run", "run_id", False),
    "dataset": ("get_dataset_summary", "dataset_id", True),
}
_DEFAULT_TERM: Final = "return_on_media"
_NEXT_OF: Final[dict[str, list[str]]] = {
    "get_model_version": ["open_scorecard", "open_explorer"],
    "get_run": ["fit_again", "check_data"],
    "get_dataset_summary": ["check_data", "open_guided"],
    "explain_term": ["read_guide"],
}


def _since_last_question(
    turns: Sequence[ModelTurn],
) -> tuple[tuple[str, str, str | None] | None, dict[str, list[dict[str, Any]]]]:
    """The page note of the newest question (kind, id, version) and the function responses
    after that question, by function name."""
    page: tuple[str, str, str | None] | None = None
    start = 0
    for i, turn in enumerate(turns):
        if turn.role != "user" or any("functionResponse" in p for p in turn.parts):
            continue
        texts = [p["text"] for p in turn.parts if isinstance(p.get("text"), str)]
        if not texts:
            continue
        start = i + 1
        page = None
        for text in texts:
            found = _PAGE.match(text)
            if found is not None:
                page = (found.group(1), found.group(2), found.group(3))
    results: dict[str, list[dict[str, Any]]] = {}
    for turn in turns[start:]:
        for part in turn.parts:
            resp = part.get("functionResponse")
            if isinstance(resp, dict) and isinstance(resp.get("response"), dict):
                results.setdefault(str(resp.get("name")), []).append(resp["response"])
    return page, results


def _tokens(turns: Sequence[ModelTurn]) -> int:
    """A deterministic token count: about four characters per token, at least 50."""
    size = sum(len(json.dumps(t.parts, sort_keys=True, default=str)) for t in turns)
    return max(50, size // 4)


def _first_read(
    page: tuple[str, str, str | None] | None, declared: set[str]
) -> tuple[str, dict[str, Any]] | None:
    if page is not None and page[0] in _PAGE_TOOLS:
        tool, id_arg, versioned = _PAGE_TOOLS[page[0]]
        if tool in declared:
            args: dict[str, Any] = {id_arg: page[1]}
            if versioned and page[2] is not None:
                args["version"] = int(page[2])
            return tool, args
    if "explain_term" in declared:
        return "explain_term", {"term": _DEFAULT_TERM}
    return None


def _question(turns: Sequence[ModelTurn]) -> str:
    """The person's newest words (without the page note)."""
    for turn in reversed(turns):
        if turn.role != "user" or any("functionResponse" in p for p in turn.parts):
            continue
        texts = [p["text"] for p in turn.parts if isinstance(p.get("text"), str)]
        words = [t for t in texts if not t.startswith(PAGE_NOTE_PREFIX)]
        if words:
            return " ".join(words)
    return ""


def _ok(results: dict[str, list[dict[str, Any]]], name: str) -> dict[str, Any] | None:
    """The newest result of ``name`` that is not an error."""
    for response in reversed(results.get(name, [])):
        result = response.get("result")
        if isinstance(result, dict):
            return result
    return None


_GOAL_WORDS: Final[tuple[tuple[str, str], ...]] = (
    ("budget", "plan_budget"),
    ("campaign", "measure_impact"),
    ("launch", "measure_impact"),
    ("marketing", "explain_marketing"),
    ("media", "explain_marketing"),
    ("choose", "understand_choices"),
    ("forecast", "forecast"),
)
_DEFAULT_GOAL: Final = "forecast"


def _choose_step(
    turns: Sequence[ModelTurn], declared: set[str], results: dict[str, list[dict[str, Any]]]
) -> FakeTurnStep:
    words = _question(turns).lower()
    goal = next((value for word, value in _GOAL_WORDS if word in words), _DEFAULT_GOAL)
    answers: dict[str, Any] = {"goal": [goal]}
    if "recommend_models" in declared and "recommend_models" not in results:
        return FakeTurnStep(calls=[("recommend_models", answers)], usage=_tokens(turns))
    ranking = _ok(results, "recommend_models") or {}
    items = [i for i in ranking.get("items", []) if isinstance(i, dict) and i.get("id")]
    result = dict(answers)
    if items:
        result["reason_items"] = [str(items[0]["id"])]
        result["reasons"] = ["The local test assistant took the first item of the ranking."]
    return FakeTurnStep(calls=[(SUBMIT_RESULT, result)], usage=_tokens(turns))


_SETUP_LAST: Final = ("campaign_impact", "weekly_forecast")
_SETUP_ORDER: Final[tuple[str, ...]] = (
    # the templates that ask the most of a dataset first: a dataset that fits one of them
    # would also "fit" the plain forecast, which is tried last
    *(t for t in GUIDED_TEMPLATES if t not in _SETUP_LAST),
    *_SETUP_LAST,
)
_SETUP_WORDS: Final[tuple[tuple[str, str], ...]] = (
    ("forecast", "weekly_forecast"),
    ("media", "geo_mmm"),
    ("marketing", "geo_mmm"),
    ("spend", "geo_mmm"),
    ("budget", "geo_mmm"),
)
_SETUP_FIXED: Final = frozenset(
    {"template_id", "dataset_id", "dataset_version", "analysis_name", "reasons"}
)


def _setup_order(words: str) -> list[str]:
    first = next((t for word, t in _SETUP_WORDS if word in words and t in GUIDED_TEMPLATES), None)
    return [*([first] if first else []), *(t for t in _SETUP_ORDER if t != first)]


def _fits(detected: dict[str, Any]) -> bool:
    issues = detected.get("issues")
    return not (
        isinstance(issues, list)
        and any(isinstance(i, dict) and i.get("severity") == "error" for i in issues)
    )


def _setup_step(
    page: tuple[str, str, str | None] | None,
    turns: Sequence[ModelTurn],
    tools: Sequence[FunctionDecl],
    results: dict[str, list[dict[str, Any]]],
) -> FakeTurnStep:
    declared = {t.name: t for t in tools}
    nothing = FakeTurnStep(text="", usage=_tokens(turns))
    dataset_id = page[1] if page is not None and page[0] == "dataset" else None
    if dataset_id is None:
        listed = _ok(results, "list_datasets")
        if listed is None:
            if "list_datasets" in declared and "list_datasets" not in results:
                return FakeTurnStep(calls=[("list_datasets", {"limit": 5})], usage=_tokens(turns))
            return nothing
        ids = [d.get("id") for d in listed.get("items", []) if isinstance(d, dict)]
        if not ids or not isinstance(ids[0], str):
            return nothing
        dataset_id = ids[0]
    order = _setup_order(_question(turns).lower())
    detections = results.get("detect_roles", [])
    refused = len(results.get(SUBMIT_RESULT, []))
    if refused > 1:
        return nothing  # the server refused twice: the turn takes its fallback

    def next_template() -> FakeTurnStep:
        if "detect_roles" not in declared or len(detections) >= len(order):
            return nothing
        args = {"dataset_id": dataset_id, "template_id": order[len(detections)]}
        return FakeTurnStep(calls=[("detect_roles", args)], usage=_tokens(turns))

    if not detections:
        return next_template()
    detected = detections[-1].get("result")
    submit = declared.get(SUBMIT_RESULT)
    # the newest submit answer came after the newest detection: those answers were refused
    stale = refused and _newest(turns) == SUBMIT_RESULT
    if not isinstance(detected, dict) or not _fits(detected) or submit is None or stale:
        return next_template()
    # the result function now takes the answers of that template: give the app's suggestions
    schema = submit.parameters_json_schema
    wanted = schema.get("properties", {})
    template_id = str(detected.get("template_id", ""))
    result: dict[str, Any] = {
        "template_id": template_id,
        "dataset_id": dataset_id,
        "analysis_name": "assistant-" + template_id.replace("_", "-"),
        "reasons": ["The local test assistant used the answers that the app suggested."],
    }
    for question in detected.get("questions", []):
        if not isinstance(question, dict) or question.get("question_id") not in wanted:
            continue
        answer = question.get("answers") or question.get("answer")
        if answer not in (None, [], ""):
            result[str(question["question_id"])] = answer
    if set(schema.get("required", [])) - set(result) - _SETUP_FIXED:
        return next_template()  # the app has no suggestion for a required question
    return FakeTurnStep(calls=[(SUBMIT_RESULT, result)], usage=_tokens(turns))


def _newest(turns: Sequence[ModelTurn]) -> str | None:
    """The name of the function whose response is the last one the model was sent."""
    for turn in reversed(turns):
        names = [
            str(p["functionResponse"].get("name")) for p in turn.parts if "functionResponse" in p
        ]
        if names:
            return names[-1]
    return None


def _report_step(
    page: tuple[str, str, str | None] | None,
    turns: Sequence[ModelTurn],
    declared: set[str],
    results: dict[str, list[dict[str, Any]]],
) -> FakeTurnStep:
    if page is None or page[0] != "model" or "list_plots" not in declared:
        return FakeTurnStep(text="", usage=_tokens(turns))
    if "list_plots" not in results:
        args: dict[str, Any] = {"model_id": page[1]}
        if page[2] is not None:
            args["version"] = int(page[2])
        return FakeTurnStep(calls=[("list_plots", args)], usage=_tokens(turns))
    listed = _ok(results, "list_plots") or {}
    ids = [str(c["id"]) for c in listed.get("items", []) if isinstance(c, dict) and c.get("id")]
    result = {
        "summary": [
            "This is the local test assistant. It read the charts of this report and wrote "
            "this plan without a language model.",
        ],
        "chart_ids": ids,
        "findings": ["The local test assistant read this chart." for _ in ids],
        "order": ids,
        "leave_out": [],
        "recommendations": ["Read the checks of the model before you use these results."],
    }
    return FakeTurnStep(calls=[(SUBMIT_RESULT, result)], usage=_tokens(turns))


def default_step(
    system: str, turns: Sequence[ModelTurn], tools: Sequence[FunctionDecl]
) -> FakeTurnStep:
    """The unscripted behaviour: read, then a valid result (see the module text)."""
    declared = {t.name for t in tools}
    task = task_of(system)
    page, results = _since_last_question(turns)
    if task in ("choose_model", "setup_analysis", "report_plan"):
        if task == "setup_analysis":
            return _setup_step(page, turns, tools, results)
        if SUBMIT_RESULT in results:
            # the server refused the result: this model has no better one, the turn falls back
            return FakeTurnStep(text="", usage=_tokens(turns))
        if SUBMIT_RESULT not in declared:
            return FakeTurnStep(text="", usage=_tokens(turns))
        if task == "choose_model":
            return _choose_step(turns, declared, results)
        return _report_step(page, turns, declared, results)
    if task != "explain" or SUBMIT_RESULT not in declared:
        # a task this local model has no result for: say nothing, the loop falls back
        return FakeTurnStep(text="", usage=_tokens(turns))
    if SUBMIT_RESULT in results:  # the server asked for a correction: give the plain form
        return FakeTurnStep(
            calls=[(SUBMIT_RESULT, {"text": "This is the local test assistant."})],
            usage=_tokens(turns),
        )
    read = _first_read(page, declared)
    if read is not None and not results:
        return FakeTurnStep(calls=[read], usage=_tokens(turns))
    name = next(iter(results), None)
    ok = bool(name) and any("result" in r for r in results.get(str(name), []))
    if name is None:
        text = "This is the local test assistant. It had nothing to read for this question."
    elif ok:
        text = (
            "This is the local test assistant. It read what your page shows and found it. "
            "A real model would explain it here in plain words."
        )
    else:
        text = (
            "This is the local test assistant. It could not read what your page shows, so "
            "it has nothing to explain."
        )
    return FakeTurnStep(
        calls=[
            (SUBMIT_RESULT, {"text": text, "terms": [], "next": _NEXT_OF.get(str(name), [])[:3]})
        ],
        usage=_tokens(turns),
    )
