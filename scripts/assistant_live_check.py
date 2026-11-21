#!/usr/bin/env python3
"""Check the assistant's model calls against the real Gemini API, with your own key.

    uv run python scripts/assistant_live_check.py

The tests of this repository never call Google: they use a fake model. This script is the one
place where the real API is called, and you run it yourself. It asks for your key at a prompt
that does not show what you type. The key itself is never an argument (an argument ends up in
shell history and in the process list), it is never printed, not even in part, and it is
never written to a file. The key is sent to Google only, in the ``x-goog-api-key`` header.

If you keep the key in an environment variable (for example one that your shell loads from
your own ``.env`` file), name the variable and the script reads the key from it:

    uv run python scripts/assistant_live_check.py --key-env GEMINI_API_KEY

Only the NAME of the variable is an argument, never its value.

What it sends: a few short invented sentences and invented placeholder values. Nothing of any
workspace. The calls with your real key spend a few thousand tokens of your quota.

Steps, in order:

1. the key check (``GET /v1beta/models/<model>``) with a key that is wrong on purpose;
2. the same call with your key;
3. one small ``generateContent`` through the server's own ``GeminiChatModel``;
4. one function-calling round with two of the assistant's tool schemas, answered with canned
   local results, in the default mode (``AUTO``);
5. the same round in the stricter mode (``VALIDATED``);
6. whether ``VALIDATED`` accepts the whole tool list of each task;
7. whether ``VALIDATED`` accepts the tool list of the dashboard chat, which is older than this
   script and was only ever tested against the fake model.

Each step prints PASS or FAIL, the HTTP status, the token counts when Google returned them
and, on a failure, one line with the reason. The script ends with a block that you can paste
back. That block holds no secret.

Exit code: 0 when every step passed, 1 when a step failed, 2 when the script could not ask
for the key.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import re
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import quote

import httpx

if TYPE_CHECKING:
    from mapi_server.services.chat.model import ChatModel, FunctionDecl

__all__ = [
    "BAD_KEY",
    "REMOVED",
    "Recorder",
    "StepResult",
    "error_class",
    "main",
    "paste_block",
    "read_key",
    "run_checks",
    "scrub",
]

SCRIPT_VERSION: Final = "1"
HOST: Final = "generativelanguage.googleapis.com"
ENDPOINT: Final = f"https://{HOST}"
"""The only host a key is ever sent to. There is no option to change it."""
DEFAULT_MODEL: Final = "gemini-4-neon"
"""The assistant's pinned model (paid tier only; it has no free tier)."""
MODEL_ID_RE: Final = r"^[a-z0-9][a-z0-9.\-]{1,62}$"
BAD_KEY: Final = "this-key-is-wrong-on-purpose-0000000000"
REMOVED: Final = "[key removed]"
ROUND_TOOLS: Final = ("recommend_models", "get_dataset_summary")
"""The two tool schemas of the function-calling round: one with lists of fixed choices, one
with an id and an optional number."""

_SYSTEM: Final = (
    "You are part of a connection test. Follow the instruction of the user exactly and keep "
    "every answer to one short sentence."
)
_ROUND_PROMPT: Final = (
    "This is a connection test with invented data. First call recommend_models with the goal "
    "'forecast'. Then answer with the title of the first item in the result."
)
_CANNED: Final[dict[str, dict[str, Any]]] = {
    # invented placeholder values: nothing here comes from a workspace
    "recommend_models": {
        "result": {
            "items": [
                {"kind": "template", "id": "example_forecast", "title": "Example forecast"},
                {"kind": "model", "id": "example.baseline", "title": "Example baseline"},
            ]
        }
    },
    "get_dataset_summary": {
        "result": {
            "name": "example_weekly",
            "rows": 104,
            "columns": [
                {"name": "week", "type": "date"},
                {"name": "sales", "type": "number"},
            ],
        }
    },
}
_SAFE_WORD: Final = re.compile(r"[^A-Za-z0-9_.\- ]")


# ============================================================================ nothing secret


def scrub(text: str, secrets: Sequence[str]) -> str:
    """``text`` without any of ``secrets``: each secret, its URL-encoded form and its
    ``repr`` are replaced by :data:`REMOVED`. Empty secrets are ignored."""
    out = text
    forms: set[str] = set()
    for secret in secrets:
        if secret:
            forms |= {secret, quote(secret, safe=""), repr(secret)[1:-1]}
    for form in sorted(forms, key=len, reverse=True):
        out = out.replace(form, REMOVED)
    return out


def _word(value: object, limit: int = 48) -> str:
    """A short plain token from something the provider sent (an error status, a reason)."""
    return _SAFE_WORD.sub("", str(value))[:limit]


def error_class(body: bytes | str | None) -> str:
    """The class of a provider error body: ``<status>/<reason>`` (for example
    ``INVALID_ARGUMENT/API_KEY_INVALID``), or the snake_case ``error.code`` of the newer
    error shape. Never the message. ``-`` when the body is not a provider error."""
    if not body:
        return "-"
    try:
        doc = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return "-"
    err = doc.get("error") if isinstance(doc, dict) else None
    if not isinstance(err, dict):
        return "-"
    parts: list[str] = []
    for value in (err.get("status"), err.get("code")):
        if isinstance(value, str) and value and _word(value) not in parts:
            parts.append(_word(value))
    details = err.get("details")
    if isinstance(details, list):
        for item in details:
            reason = item.get("reason") if isinstance(item, dict) else None
            if isinstance(reason, str) and reason and _word(reason) not in parts:
                parts.append(_word(reason))
    return "/".join(parts) or "-"


def _error_message(body: bytes | str | None) -> str:
    """The provider's own sentence about an error, cut short (shown only for a failed step,
    and only after :func:`scrub`)."""
    try:
        doc = json.loads(body or b"")
    except (ValueError, UnicodeDecodeError):
        return ""
    err = doc.get("error") if isinstance(doc, dict) else None
    message = err.get("message") if isinstance(err, dict) else None
    return " ".join(str(message).split())[:240] if isinstance(message, str) else ""


@dataclass(slots=True)
class StepResult:
    """One step of the check: what the owner reads and pastes back."""

    name: str
    passed: bool
    status: int | None = None
    tokens: dict[str, int] = field(default_factory=dict)
    reason: str = ""

    def line(self, number: int) -> str:
        parts = [f"{number}. {self.name}:", "PASS" if self.passed else "FAIL"]
        parts.append(f"http={self.status if self.status is not None else '-'}")
        if self.tokens:
            parts.append("tokens " + " ".join(f"{k}={v}" for k, v in self.tokens.items()))
        if self.reason:
            parts.append(f"({self.reason})")
        return " ".join(parts)


def paste_block(results: Sequence[StepResult], *, model: str, secrets: Sequence[str]) -> str:
    """The block the owner pastes back. Every line passes :func:`scrub`; if a secret were
    still in it, the block is replaced by one line that says so."""
    lines = [
        "----- paste from here -----",
        f"assistant live check v{SCRIPT_VERSION}, model {model}, host {HOST}",
        *(r.line(i) for i, r in enumerate(results, start=1)),
        "one turn per task: not in this version of the script",
        f"result: {sum(r.passed for r in results)} of {len(results)} steps passed",
        "----- to here -----",
    ]
    block = scrub("\n".join(lines), secrets)
    if any(s and s in block for s in secrets):  # cannot happen after scrub; fail closed
        return "the output held a secret and was not printed"
    return block


# ============================================================================== the network


class Recorder(httpx.AsyncBaseTransport):
    """Passes every request on and remembers the last answer: its status and its body (the
    server's model class reports a kind and a status only, and a failed step needs the
    provider's error class). It also refuses any host but :data:`HOST`."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner
        self.status: int | None = None
        self.body: bytes = b""
        self.calls = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != HOST or request.url.scheme != "https":
            raise httpx.UnsupportedProtocol("the live check calls the Gemini API host only")
        self.status, self.body = None, b""
        self.calls += 1
        response = await self._inner.handle_async_request(request)
        body = await response.aread()
        await response.aclose()
        self.status, self.body = response.status_code, body
        # the body is decoded now: the headers that describe its encoding no longer apply
        headers = [
            (k, v)
            for k, v in response.headers.items()
            if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
        ]
        return httpx.Response(response.status_code, headers=headers, content=body, request=request)

    async def aclose(self) -> None:
        """Nothing: every step makes its own short-lived client, and each of them closes
        its transport when it ends. The one real connection pool must outlive them all, so
        it is closed once, by :meth:`close`."""

    async def close(self) -> None:
        await self._inner.aclose()


def _real_transport() -> httpx.AsyncBaseTransport:
    # no proxy variables, no redirects (the client below never follows one)
    return httpx.AsyncHTTPTransport(trust_env=False, retries=0)


async def check_key(
    key: str, model: str, *, transport: httpx.AsyncBaseTransport, timeout_s: float
) -> tuple[int | None, bytes, str]:
    """The key check the server will make when a person enters a key: ``GET
    /v1beta/models/<model>`` with the key in a header, no body. Returns the status, the body
    and, when there was no answer, the kind of failure."""
    url = f"{ENDPOINT}/v1beta/models/{model}"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            response = await client.get(
                url, headers={"x-goog-api-key": key, "Accept": "application/json"}
            )
    except httpx.TimeoutException:
        return None, b"", "timeout"
    except httpx.HTTPError as exc:
        return None, b"", type(exc).__name__
    return response.status_code, response.content, ""


# ================================================================================ the steps


def _usage(usage: Any) -> dict[str, int]:
    return {
        "in": int(usage.input),
        "out": int(usage.output),
        "thoughts": int(usage.thoughts),
        "total": int(usage.total),
    }


def _add(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {k: a.get(k, 0) + b.get(k, 0) for k in ("in", "out", "thoughts", "total")}


def _round_decls(names: Sequence[str]) -> list[FunctionDecl]:
    from mapi_server.services.chat.model import FunctionDecl
    from mapi_spec.assistant_tools import assistant_tool, function_parameters

    return [
        FunctionDecl(
            name=name,
            description=assistant_tool(name).summary_plain,
            parameters_json_schema=dict(function_parameters(assistant_tool(name).args)),
        )
        for name in names
    ]


def _task_decls(task: str) -> list[FunctionDecl]:
    from mapi_server.services.chat.model import FunctionDecl
    from mapi_spec.assistant_tools import assistant_function_declarations

    return [
        FunctionDecl(
            name=str(d["name"]),
            description=str(d["description"]),
            parameters_json_schema=dict(d["parameters"]),  # type: ignore[arg-type]
        )
        for d in assistant_function_declarations(
            task,  # type: ignore[arg-type]
            data="details",
            guided_locked=False,
        )
    ]


def _model(key: str, model: str, mode: str, transport: httpx.AsyncBaseTransport) -> ChatModel:
    from mapi_server.services.chat.gemini import GeminiChatModel
    from pydantic import SecretStr

    return GeminiChatModel(
        SecretStr(key),
        model,
        endpoint=ENDPOINT,
        # Gemini 4 models think on every call and reject "minimal": "low" is the cheapest level,
        # and the thinking counts against the output limit, so the limit leaves room for it.
        thinking_level="low",
        function_mode=mode,  # type: ignore[arg-type]
        max_output_tokens=2048,
        # in range, so a Gemini 4 model ignores it; an older model answers the same each time
        temperature=0.0,
        transport=transport,
    )


async def _guarded(
    name: str, recorder: Recorder, body: Callable[[], Awaitable[StepResult]]
) -> StepResult:
    """Run one step. A model error becomes a FAIL line with its kind, the HTTP status and
    the provider's error class; nothing else of the exception is shown."""
    from mapi_server.services.chat.model import ChatModelError

    try:
        return await body()
    except ChatModelError as exc:
        status = exc.status if exc.status is not None else recorder.status
        detail = _error_message(recorder.body)
        reason = f"{exc.kind}; {error_class(recorder.body)}" + (f"; {detail}" if detail else "")
        return StepResult(name, False, status, reason=reason)
    except Exception as exc:
        # the message of an unexpected exception is not shown: only its class
        return StepResult(name, False, recorder.status, reason=f"error {type(exc).__name__}")


async def step_generate(key: str, model: str, recorder: Recorder, timeout_s: float) -> StepResult:
    name = "small generateContent (GeminiChatModel)"

    async def body() -> StepResult:
        from mapi_server.services.chat.model import user_text_turn

        chat = _model(key, model, "AUTO", recorder)
        reply = await chat.generate(
            system=_SYSTEM,
            turns=[user_text_turn("Answer with the single word OK.")],
            tools=[],
            timeout_s=timeout_s,
        )
        ok = bool(reply.text.strip())
        reason = "" if ok else f"no text; finish reason {_word(reply.finish_reason)}"
        return StepResult(name, ok, recorder.status, _usage(reply.usage), reason)

    return await _guarded(name, recorder, body)


async def step_round(
    key: str, model: str, mode: str, recorder: Recorder, timeout_s: float
) -> StepResult:
    name = f"function-calling round, mode {mode}"

    async def body() -> StepResult:
        from mapi_server.services.chat.model import function_response_turn, user_text_turn
        from mapi_spec.assistant_tools import assistant_tool
        from pydantic import ValidationError

        chat = _model(key, model, mode, recorder)
        decls = _round_decls(ROUND_TOOLS)
        turns = [user_text_turn(_ROUND_PROMPT)]
        first = await chat.generate(system=_SYSTEM, turns=turns, tools=decls, timeout_s=timeout_s)
        tokens = _usage(first.usage)
        if not first.calls:
            reason = f"the model answered without a tool call; finish {_word(first.finish_reason)}"
            return StepResult(name, False, recorder.status, tokens, reason)
        answers = []
        for call in first.calls:
            if call.name not in ROUND_TOOLS:
                return StepResult(
                    name, False, recorder.status, tokens, "a call to a tool that was not declared"
                )
            try:
                assistant_tool(call.name).args.model_validate(call.args)
            except ValidationError as exc:
                where = ",".join(_word(".".join(map(str, e["loc"]))) for e in exc.errors()[:3])
                return StepResult(
                    name, False, recorder.status, tokens,
                    f"the arguments of {call.name} do not match its schema at: {where}",
                )  # fmt: skip
            answers.append((call, _CANNED[call.name]))
        turns = [*turns, first.turn, function_response_turn(answers)]
        second = await chat.generate(system=_SYSTEM, turns=turns, tools=decls, timeout_s=timeout_s)
        tokens = _add(tokens, _usage(second.usage))
        ok = bool(second.text.strip()) or bool(second.calls)
        ids = "with call ids" if all(c.id for c in first.calls) else "without call ids"
        reason = f"{len(first.calls)} call(s) {ids}" if ok else "no answer after the tool result"
        return StepResult(name, ok, recorder.status, tokens, reason)

    return await _guarded(name, recorder, body)


async def step_task_tools(
    key: str, model: str, task: str, recorder: Recorder, timeout_s: float
) -> StepResult:
    """Does the stricter mode accept a whole tool list (the provider compiles every declared
    schema together, and refuses a list that is too complex)? ``task`` is an assistant task,
    or ``dashboard chat`` for the 14 tools of the dashboard chat."""
    name = f"VALIDATED accepts the tools of {task}"

    async def body() -> StepResult:
        from mapi_server.services.chat.model import dashboard_function_decls, user_text_turn

        decls = list(dashboard_function_decls()) if task == DASHBOARD_CHAT else _task_decls(task)
        chat = _model(key, model, "VALIDATED", recorder)
        reply = await chat.generate(
            system=_SYSTEM,
            turns=[user_text_turn("Do not call a tool. Answer with the single word OK.")],
            tools=decls,
            timeout_s=timeout_s,
        )
        return StepResult(
            name, True, recorder.status, _usage(reply.usage), f"{len(decls)} tools declared"
        )

    return await _guarded(name, recorder, body)


# ---------------------------------------------------------------------- one turn per task
# Later units add one real assistant turn for each task here (explain, choose a model, set up
# an analysis, plan a report), run through the server's assistant loop with canned tool
# results. Each is a function ``(key, model, recorder, timeout_s) -> StepResult`` added to
# this tuple; :func:`run_checks` runs them after the steps above, and :func:`paste_block`
# then stops saying that they are not in the script.
_EXPLAIN_QUESTION: Final = (
    "A weekly sales forecast has a holdout error of 6 percent. Explain in two short sentences "
    "what that means for a person who plans stock. This is a check of the connection: there "
    "is no workspace data, so do not look for any."
)
_NO_DATA: Final[dict[str, Any]] = {
    "result": {"note": "This check has no workspace data. Answer from what you know."}
}
MAX_TURN_CALLS: Final = 4


async def turn_explain(key: str, model: str, recorder: Recorder, timeout_s: float) -> StepResult:
    """One turn of the task ``explain`` as the server runs it: the assistant's own model
    settings, its system prompt and its tool list, until the model gives its result through
    ``submit_result``. Tool calls are answered here with invented placeholder values."""
    name = "one turn of the task explain (the assistant's model, prompt and tools)"

    async def body() -> StepResult:
        from mapi_server.services.assistant.model import GeminiAssistantModels
        from mapi_server.services.assistant.prompt import system_prompt
        from mapi_server.services.chat.model import (
            FunctionDecl,
            function_response_turn,
            user_text_turn,
        )
        from mapi_server.settings import Settings
        from mapi_spec.assistant_tools import (
            SUBMIT_RESULT,
            SUBMIT_RESULT_ARGS,
            assistant_turn_declarations,
        )
        from pydantic import SecretStr, ValidationError

        settings = Settings(assistant_provider="gemini", assistant_model=model)
        chat = GeminiAssistantModels(settings, transport=recorder).build(SecretStr(key))
        decls = [
            FunctionDecl(
                name=str(d["name"]),
                description=str(d["description"]),
                parameters_json_schema=dict(d["parameters"]),  # type: ignore[arg-type]
            )
            for d in assistant_turn_declarations("explain", data="details", guided_locked=False)
        ]
        system = system_prompt("explain")
        turns = [user_text_turn(_EXPLAIN_QUESTION)]
        tokens: dict[str, int] = {}
        tool_calls = 0
        for model_calls in range(1, MAX_TURN_CALLS + 1):
            reply = await chat.generate(
                system=system, turns=turns, tools=decls, timeout_s=timeout_s
            )
            tokens = _add(tokens, _usage(reply.usage)) if tokens else _usage(reply.usage)
            submit = [c for c in reply.calls if c.name == SUBMIT_RESULT]
            if submit:
                try:
                    SUBMIT_RESULT_ARGS["explain"].model_validate(submit[0].args)
                except ValidationError as exc:
                    where = ",".join(_word(".".join(map(str, e["loc"]))) for e in exc.errors()[:3])
                    reason = f"the result does not match its schema at: {where}"
                    return StepResult(name, False, recorder.status, tokens, reason)
                reason = (
                    f"a valid result after {model_calls} model call(s) "
                    f"and {tool_calls} tool call(s); {len(decls)} tools declared"
                )
                return StepResult(name, True, recorder.status, tokens, reason)
            if not reply.calls:
                reason = f"the model answered in text, not through {SUBMIT_RESULT}"
                return StepResult(name, False, recorder.status, tokens, reason)
            tool_calls += len(reply.calls)
            answers = [(call, _CANNED.get(call.name, _NO_DATA)) for call in reply.calls]
            turns = [*turns, reply.turn, function_response_turn(answers)]
        reason = f"no result after {MAX_TURN_CALLS} model calls"
        return StepResult(name, False, recorder.status, tokens, reason)

    return await _guarded(name, recorder, body)


TASK_TURNS: Final[tuple[Callable[[str, str, Recorder, float], Awaitable[StepResult]], ...]] = (
    turn_explain,
)

TASKS: Final = ("explain", "choose_model", "setup_analysis", "report_plan")
DASHBOARD_CHAT: Final = "dashboard chat"


async def run_checks(
    key: str,
    *,
    model: str = DEFAULT_MODEL,
    timeout_s: float = 30.0,
    transport: httpx.AsyncBaseTransport | None = None,
    emit: Callable[[str], None] = print,
) -> list[StepResult]:
    """Every step, in order. ``transport`` replaces the network (tests). Each finished step
    is given to ``emit`` as one line, already without the key."""
    recorder = Recorder(transport if transport is not None else _real_transport())
    secrets = (key,)
    results: list[StepResult] = []

    def done(result: StepResult) -> None:
        result.reason = scrub(result.reason, secrets)
        results.append(result)
        emit(scrub(result.line(len(results)), secrets))

    try:
        # 1. a key that is wrong on purpose must be refused
        status, body, failure = await check_key(
            BAD_KEY, model, transport=recorder, timeout_s=timeout_s
        )
        refused = status in (400, 401, 403)
        done(
            StepResult(
                "key check refuses a wrong key",
                refused,
                status,
                reason=failure or f"error class {error_class(body)}",
            )
        )
        # 2. the real key
        status, body, failure = await check_key(key, model, transport=recorder, timeout_s=timeout_s)
        reason = failure
        if status == 200:
            reason = "the model is listed"
        elif status is not None:
            reason = f"error class {error_class(body)}; {_error_message(body)}"
        done(StepResult("key check accepts your key", status == 200, status, reason=reason))
        # 3 to 5: the server's own model class
        done(await step_generate(key, model, recorder, timeout_s))
        for mode in ("AUTO", "VALIDATED"):
            done(await step_round(key, model, mode, recorder, timeout_s))
        # 6. the whole tool list of each task, in the stricter mode
        for task in (*TASKS, DASHBOARD_CHAT):
            done(await step_task_tools(key, model, task, recorder, timeout_s))
        # the request that the server itself sends when a person saves a key
        done(await step_server_key_check(BAD_KEY, "refused", model, recorder, timeout_s))
        done(await step_server_key_check(key, "ok", model, recorder, timeout_s))
        for turn in TASK_TURNS:
            done(await turn(key, model, recorder, timeout_s))
    finally:
        await recorder.close()
    return results


async def step_server_key_check(
    key: str, expected: str, model: str, recorder: Recorder, timeout_s: float
) -> StepResult:
    """The server's own check of a key that a person saves (``services/assistant/validate.py``:
    one minimal ``generateContent``), with a wrong key and with the real one."""
    from mapi_server.services.assistant.validate import GeminiKeyValidator
    from pydantic import SecretStr

    name = f"the server's key check says {expected!r} for " + (
        "a wrong key" if expected == "refused" else "your key"
    )
    recorder.status, recorder.body = None, b""
    validator = GeminiKeyValidator(
        endpoint=ENDPOINT, model_id=model, timeout_s=timeout_s, transport=recorder
    )
    verdict = await validator.check(SecretStr(key))
    reason = f"verdict {verdict}"
    if verdict != expected and recorder.body:
        reason += f"; error class {error_class(recorder.body)}"
    return StepResult(name, verdict == expected, recorder.status, reason=reason)


# ================================================================================= the key


def read_key(
    *,
    isatty: Callable[[], bool] | None = None,
    prompt: Callable[[str], str] = getpass.getpass,
) -> str | None:
    """Ask for the key at a prompt that does not show it. ``None`` when there is no terminal
    (a pipe would show the key, and a redirect could store it) or nothing was typed."""
    if not (isatty or sys.stdin.isatty)():
        return None
    value = prompt("Gemini API key (it is not shown): ").strip()
    return value or None


ENV_NAME_RE: Final = r"[A-Z_][A-Z0-9_]{0,63}"


def key_from_env(name: str, environ: Mapping[str, str] | None = None) -> str | None:
    """The key from the environment variable ``name`` (``--key-env``). ``None`` when the name
    is not a plain variable name, or the variable is not set or is empty."""
    if not re.fullmatch(ENV_NAME_RE, name):
        return None
    value = (os.environ if environ is None else environ).get(name, "").strip()
    return value or None


class _QuietParser(argparse.ArgumentParser):
    """A parser that never repeats what was typed: someone may put a key on the command line
    by mistake, and the usual error message would print it."""

    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        self.exit(
            2,
            "An option was not understood. The key is never an option: the script asks for "
            "it at a prompt. Run with --help.\n",
        )


def _parser() -> argparse.ArgumentParser:
    parser = _QuietParser(
        prog="assistant_live_check.py",
        allow_abbrev=False,
        description="Check the assistant's model calls against the real Gemini API with your "
        "own key. The script asks for the key at a prompt that does not show it. The key "
        "itself is never an option. With --key-env the script reads it from an environment "
        "variable that you name.",
    )
    parser.add_argument(
        "--key-env",
        metavar="NAME",
        default=None,
        help="read the key from the environment variable NAME, not from the prompt (give the "
        "name of the variable, never the key)",
    )
    parser.add_argument(
        "--model", default=DEFAULT_MODEL, help=f"the Gemini model id (default: {DEFAULT_MODEL})"
    )
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="seconds to wait for each call (default: 30)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not re.fullmatch(MODEL_ID_RE, args.model):
        print("The model id is not valid.", file=sys.stderr)
        return 2
    if not 1 <= args.timeout <= 120:
        print("Give a time limit between 1 and 120 seconds.", file=sys.stderr)
        return 2
    if args.key_env is not None:
        key = key_from_env(args.key_env)
        if key is None:
            print(
                "The environment variable that you named is not set, is empty, or its name is "
                "not a plain variable name. Give the name of the variable, never the key.",
                file=sys.stderr,
            )
            return 2
    else:
        key = read_key()
        if key is None:
            print(
                "Run this script in a terminal and type or paste the key at the prompt, or name "
                "an environment variable that holds it with --key-env. The key cannot come "
                "from a pipe, a file or an option.",
                file=sys.stderr,
            )
            return 2
    print("Calling the Gemini API. This takes up to a few minutes.")
    try:
        results = asyncio.run(run_checks(key, model=args.model, timeout_s=args.timeout))
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 1
    except Exception as exc:
        # never the message: it could quote a header or a URL
        print(f"The check stopped: {scrub(type(exc).__name__, (key,))}", file=sys.stderr)
        return 1
    print()
    print(paste_block(results, model=args.model, secrets=(key,)))
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
