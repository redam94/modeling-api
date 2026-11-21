"""scripts/assistant_live_check.py against a local fake of the Gemini API (httpx.MockTransport).

No test here calls Google. The fake checks what the script sends (the host, the header that
carries the key, the function-calling mode, the tool schemas) and answers in the shapes of
Google's reference. The key used here is invented.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from mapi_spec.assistant_tools import FUNCTION_SCHEMA_KEYWORDS
from mapi_spec.dashboard_tools import DASHBOARD_TOOL_NAMES

from .conftest import ROOT, load_script

# invented; its ends are unusual on purpose, so a part of it in the output is found
KEY = "ZQXJWV-live-check-TEST-ONLY-9f8e7d6c5b4a-VWJXQZ"
HOST = "generativelanguage.googleapis.com"
USAGE = {"promptTokenCount": 40, "candidatesTokenCount": 6, "totalTokenCount": 46}


@pytest.fixture(scope="module")
def check() -> ModuleType:
    return load_script("scripts/assistant_live_check.py", "mapi_devtools_assistant_live_check")


def _bad_key(message: str = "API key not valid. Please pass a valid API key.") -> httpx.Response:
    return httpx.Response(
        400,
        json={
            "error": {
                "code": 400,
                "message": message,
                "status": "INVALID_ARGUMENT",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "API_KEY_INVALID",
                        "domain": "googleapis.com",
                    }
                ],
            }
        },
    )


def _text(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": USAGE,
        },
    )


def _call(args: dict[str, Any]) -> httpx.Response:
    part = {
        "functionCall": {"id": "call_1", "name": "recommend_models", "args": args},
        "thoughtSignature": "c2lnbmF0dXJl",
    }
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}],
            "usageMetadata": USAGE,
        },
    )


def _submit(args: dict[str, Any]) -> httpx.Response:
    part = {
        "functionCall": {"id": "call_9", "name": "submit_result", "args": args},
        "thoughtSignature": "c2lnbmF0dXJl",
    }
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}],
            "usageMetadata": USAGE,
        },
    )


class FakeGemini:
    """Enough of the Gemini API for the script, and a record of what was sent."""

    def __init__(self, **options: Any) -> None:
        self.options = options
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict[str, Any]] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = request.headers.get("x-goog-api-key")
        if request.method == "GET":
            if key != KEY:
                return _bad_key()
            if self.options.get("echo_key"):  # a provider that repeats the key in its message
                return _bad_key(f"API key {KEY} is not valid")
            return httpx.Response(200, json={"name": "models/gemini-3.1-flash-lite"})
        body = json.loads(request.content)
        self.bodies.append(body)
        if key != KEY and not self.options.get("raise_with_key"):
            return _bad_key()  # the server's own key check sends the wrong key once
        if self.options.get("raise_with_key"):
            raise httpx.ConnectError(f"could not connect with x-goog-api-key {KEY}")
        if self.options.get("refuse_generate"):
            return _bad_key(f"the request with key {KEY} has a schema that is too complex")
        if "tools" not in body or "Do not call a tool" in json.dumps(body["contents"]):
            return _text("OK")
        declared = [d["name"] for tool in body["tools"] for d in tool["functionDeclarations"]]
        if "submit_result" in declared:  # a turn of a task: the model gives its result
            return _submit({"text": "The forecast is usually within 6 percent.", "terms": []})
        if any("functionResponse" in p for c in body["contents"] for p in c["parts"]):
            return _text("Example forecast")
        return _call(self.options.get("call_args", {"goal": ["forecast"]}))


async def _run(check: ModuleType, fake: FakeGemini) -> tuple[list[Any], str]:
    lines: list[str] = []
    results = await check.run_checks(KEY, transport=fake.transport(), emit=lines.append)
    block = check.paste_block(results, model="gemini-3.1-flash-lite", secrets=(KEY,))
    return results, "\n".join(lines) + "\n" + block


def _no_key_in(text: str) -> None:
    assert KEY not in text
    for size in (6, 8, 12):  # not even a part of it, from either end
        assert KEY[:size] not in text and KEY[-size:] not in text


# ------------------------------------------------------------------------------- the run


async def test_every_step_passes_against_a_provider_that_follows_the_reference(
    check: ModuleType,
) -> None:
    fake = FakeGemini()
    results, output = await _run(check, fake)
    assert [r.passed for r in results] == [True] * 13
    assert [r.name for r in results] == [
        "key check refuses a wrong key",
        "key check accepts your key",
        "small generateContent (GeminiChatModel)",
        "function-calling round, mode AUTO",
        "function-calling round, mode VALIDATED",
        "VALIDATED accepts the tools of explain",
        "VALIDATED accepts the tools of choose_model",
        "VALIDATED accepts the tools of setup_analysis",
        "VALIDATED accepts the tools of report_plan",
        "VALIDATED accepts the tools of dashboard chat",
        "the server's key check says 'refused' for a wrong key",
        "the server's key check says 'ok' for your key",
        "one turn of the task explain (the assistant's model, prompt and tools)",
    ]
    assert results[9].reason == "14 tools declared"
    assert results[0].status == 400 and "INVALID_ARGUMENT/API_KEY_INVALID" in results[0].reason
    assert results[1].status == 200
    assert results[2].tokens == {"in": 40, "out": 6, "thoughts": 0, "total": 46}
    assert results[3].tokens["total"] == 92  # two model calls
    assert "1 call(s) with call ids" in results[3].reason
    assert "result: 13 of 13 steps passed" in output
    assert results[12].reason.startswith("a valid result after 1 model call(s) and 0 tool call(s)")
    assert results[10].reason == "verdict refused" and results[10].status == 400
    assert results[11].reason == "verdict ok" and results[11].status == 200
    assert "one turn per task: not in this version of the script" in output
    assert "----- paste from here -----" in output and "----- to here -----" in output
    for i in range(1, 14):
        assert f"\n{i}. " in "\n" + output
    _no_key_in(output)


async def test_the_key_travels_in_the_header_only_and_to_one_host(check: ModuleType) -> None:
    fake = FakeGemini()
    await _run(check, fake)
    first, *rest = fake.requests
    assert first.method == "GET" and first.headers["x-goog-api-key"] == check.BAD_KEY
    assert first.url.path == f"/v1beta/models/{check.DEFAULT_MODEL}" and first.content == b""
    # the one other request with the wrong key is the server's own key check
    wrong = [r for r in rest if r.headers["x-goog-api-key"] == check.BAD_KEY]
    assert len(wrong) == 1 and wrong[0].method == "POST"
    assert {r.headers["x-goog-api-key"] for r in rest if r not in wrong} == {KEY}
    for request in fake.requests:
        assert request.url.host == HOST and request.url.scheme == "https"
        assert not request.url.query and "key" not in str(request.url)
        assert KEY not in str(request.url)
        assert KEY.encode() not in request.content  # never in a body
    posts = [r for r in fake.requests if r.method == "POST"]
    assert {r.url.path for r in posts} == {f"/v1beta/models/{check.DEFAULT_MODEL}:generateContent"}


async def test_every_request_is_one_that_a_gemini_4_model_accepts(check: ModuleType) -> None:
    """The pinned model rejects the thinking level "minimal" and wants no out-of-range sampling
    value; its thinking counts against the output limit."""
    fake = FakeGemini()
    await _run(check, fake)
    assert check.DEFAULT_MODEL == "gemini-4-neon"
    bodies = [json.loads(r.content) for r in fake.requests if r.method == "POST"]
    assert bodies
    key_checks = [b for b in bodies if b["generationConfig"]["maxOutputTokens"] == 1]
    assert len(key_checks) == 2  # the server's own check: a wrong key, then the real one

    def declares_submit(body: dict[str, Any]) -> bool:
        return any(
            d["name"] == "submit_result"
            for tool in body.get("tools", [])
            for d in tool["functionDeclarations"]
        )

    turns = [b for b in bodies if declares_submit(b)]
    assert len(turns) == 1  # the turn of a task, with the assistant's own settings
    for body in bodies:
        generation = body["generationConfig"]
        assert generation.get("temperature", 0.0) == 0.0
        assert "topP" not in generation and "topK" not in generation
        if body in turns:
            # the server's defaults for the assistant: no sampling value at all
            assert generation["thinkingConfig"] == {"thinkingLevel": "medium"}
            assert "temperature" not in generation and generation["maxOutputTokens"] == 4096
            continue
        assert generation["thinkingConfig"] == {"thinkingLevel": "low"}
        if body in key_checks:
            assert "temperature" not in generation and "tools" not in body
        else:
            assert generation["maxOutputTokens"] >= 2048


async def test_the_round_runs_in_both_modes_with_two_declared_schemas(check: ModuleType) -> None:
    fake = FakeGemini()
    await _run(check, fake)
    rounds = [
        b for b in fake.bodies
        if "tools" in b and len(b["tools"][0]["functionDeclarations"]) == 2
    ]  # fmt: skip
    assert len(rounds) == 4  # a call and its answer, in two modes
    modes = [b["toolConfig"]["functionCallingConfig"]["mode"] for b in rounds]
    assert modes == ["AUTO", "AUTO", "VALIDATED", "VALIDATED"]
    assert "allowedFunctionNames" not in rounds[0]["toolConfig"]["functionCallingConfig"]
    assert rounds[2]["toolConfig"]["functionCallingConfig"]["allowedFunctionNames"] == [
        "recommend_models",
        "get_dataset_summary",
    ]
    # the answer to the call is canned, carries the call's id and holds invented values only
    answered = rounds[1]["contents"][-1]["parts"][0]["functionResponse"]
    assert answered["id"] == "call_1" and answered["name"] == "recommend_models"
    assert answered["response"]["result"]["items"][0]["title"] == "Example forecast"
    # the model's turn went back as it came, thought signature included
    assert rounds[1]["contents"][1]["parts"][0]["thoughtSignature"] == "c2lnbmF0dXJl"

    def nodes(schema: dict[str, Any]) -> Any:
        yield schema
        for sub in schema.get("properties", {}).values():
            yield from nodes(sub)
        if "items" in schema:
            yield from nodes(schema["items"])

    declared = 0
    # the last two bodies are the server's own key check (no tools); before them, the
    # dashboard chat's list
    with_tools = [b for b in fake.bodies if "tools" in b]
    assert ["tools" in b for b in fake.bodies[-3:]] == [False, False, True]
    # the last body with tools is the turn of a task (the assistant's tools and the result
    # function); before it, the dashboard chat's list
    *assistant_bodies, dashboard, turn = with_tools
    assistant_bodies.append(turn)
    assert turn["tools"][0]["functionDeclarations"][-1]["name"] == "submit_result"
    for body in assistant_bodies:
        for decl in body.get("tools", [{}])[0].get("functionDeclarations", []):
            assert set(decl) == {"name", "description", "parametersJsonSchema"}
            declared += 1
            for node in nodes(decl["parametersJsonSchema"]):
                assert set(node) <= FUNCTION_SCHEMA_KEYWORDS, (decl["name"], sorted(node))
    assert declared > 30  # the two of the round, and the list of each of the four tasks
    # the last call declares the dashboard chat's own tools, unchanged
    names = [d["name"] for d in dashboard["tools"][0]["functionDeclarations"]]
    assert names == list(DASHBOARD_TOOL_NAMES) and len(names) == 14


async def test_arguments_that_do_not_match_the_schema_fail_the_round(check: ModuleType) -> None:
    fake = FakeGemini(call_args={"goal": "not_a_goal", "budget": 5})
    results, output = await _run(check, fake)
    failed = [r for r in results if not r.passed]
    assert [r.name for r in failed] == [
        "function-calling round, mode AUTO",
        "function-calling round, mode VALIDATED",
    ]
    assert "do not match its schema at:" in failed[0].reason
    assert "goal" in failed[0].reason and "not_a_goal" not in failed[0].reason  # where, not what
    assert "result: 11 of 13 steps passed" in output


# ------------------------------------------------------------------------- nothing secret


async def test_a_provider_message_that_repeats_the_key_is_scrubbed(check: ModuleType) -> None:
    fake = FakeGemini(echo_key=True, refuse_generate=True)
    results, output = await _run(check, fake)
    assert not results[1].passed and results[1].status == 400
    assert check.REMOVED in results[1].reason
    assert not results[2].passed and "auth; INVALID_ARGUMENT/API_KEY_INVALID" in results[2].reason
    assert check.REMOVED in results[2].reason
    # only the two wrong-key steps (the listing call and the server's own check) pass
    assert sum(r.passed for r in results) == 2
    _no_key_in(output)


async def test_an_exception_that_holds_the_key_is_not_shown(check: ModuleType) -> None:
    fake = FakeGemini(raise_with_key=True)
    results, output = await _run(check, fake)
    assert [r.passed for r in results[:2]] == [True, True]
    assert not any(r.passed for r in results[2:])
    assert all("unavailable" in r.reason for r in results[2:10])  # the kind, never the message
    # the server's own key check turns a network failure into "unchecked", never into a message
    assert [r.reason for r in results[10:12]] == ["verdict unchecked", "verdict unchecked"]
    assert not results[12].passed and "unavailable" in results[12].reason
    assert "could not connect" not in output and "x-goog-api-key" not in output
    _no_key_in(output)


async def test_no_answer_from_the_key_check_names_the_failure_only(check: ModuleType) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"dns failure for {KEY}")

    status, body, failure = await check.check_key(
        KEY, "gemini-3.1-flash-lite", transport=httpx.MockTransport(refuse), timeout_s=1.0
    )
    assert (status, body, failure) == (None, b"", "ConnectError")


def test_scrub_removes_every_form_of_a_secret(check: ModuleType) -> None:
    odd = "a b/c+d=e"
    assert check.scrub(f"key={KEY}!", (KEY,)) == f"key={check.REMOVED}!"
    assert check.scrub("x a%20b%2Fc%2Bd%3De y", (odd,)) == f"x {check.REMOVED} y"
    assert check.scrub(f"{KEY} and {odd}", (KEY, odd)) == f"{check.REMOVED} and {check.REMOVED}"
    assert check.scrub(f"{KEY}{KEY}", (KEY,)) == check.REMOVED * 2
    assert check.scrub("nothing here", (KEY, "")) == "nothing here"
    assert check.scrub(repr(ValueError(KEY)), (KEY,)) == f"ValueError('{check.REMOVED}')"


def test_the_error_class_is_never_the_message(check: ModuleType) -> None:
    old = _bad_key(f"API key {KEY} not valid").content
    assert check.error_class(old) == "INVALID_ARGUMENT/API_KEY_INVALID"
    new = json.dumps({"error": {"code": "authentication", "message": f"bad key {KEY}"}})
    assert check.error_class(new) == "authentication"
    both = json.dumps({"error": {"code": 404, "status": "NOT_FOUND", "message": "no model"}})
    assert check.error_class(both) == "NOT_FOUND"
    odd = json.dumps({"error": {"status": f"X {KEY} <b>" + "y" * 200}})
    assert len(check.error_class(odd)) <= 48 and "<" not in check.error_class(odd)
    for junk in (None, b"", b"<html>", b"[1]", b'{"error": "text"}', b"\xff\xfe"):
        assert check.error_class(junk) == "-"


def test_the_paste_block_holds_no_secret(check: ModuleType) -> None:
    results = [
        check.StepResult("a step", True, 200, {"in": 1, "out": 2, "thoughts": 0, "total": 3}),
        check.StepResult("another", False, 400, reason=f"the server said {KEY}"),
        check.StepResult("no answer", False, None, reason="timeout"),
    ]
    block = check.paste_block(results, model="gemini-3.1-flash-lite", secrets=(KEY,))
    _no_key_in(block)
    assert "1. a step: PASS http=200 tokens in=1 out=2 thoughts=0 total=3" in block
    assert f"2. another: FAIL http=400 (the server said {check.REMOVED})" in block
    assert "3. no answer: FAIL http=- (timeout)" in block
    assert "result: 1 of 3 steps passed" in block


# ------------------------------------------------------------------------------- the key


def test_the_key_is_asked_at_a_prompt_only_in_a_terminal(check: ModuleType) -> None:
    def never(prompt: str) -> str:
        raise AssertionError("no prompt without a terminal")

    assert check.read_key(isatty=lambda: False, prompt=never) is None
    assert check.read_key(isatty=lambda: True, prompt=lambda _: f"  {KEY}\n") == KEY
    assert check.read_key(isatty=lambda: True, prompt=lambda _: "   ") is None


def test_help_does_not_ask_for_a_key(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def never(*_: Any, **__: Any) -> str:
        raise AssertionError("--help must not ask for a key")

    monkeypatch.setattr(check.getpass, "getpass", never)
    with pytest.raises(SystemExit) as stop:
        check.main(["--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    # the one key option takes the NAME of an environment variable (the owner asked for it)
    assert "--model" in out and "prompt" in out
    assert "--key-env NAME" in out and "--key " not in out and "--key=" not in out


def test_a_key_on_the_command_line_is_refused_and_not_repeated(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check, "run_checks", None)  # nothing may run
    for argv in (["--key", KEY], [f"--key={KEY}"], [KEY], ["--api-key", KEY], ["--mod", KEY]):
        with pytest.raises(SystemExit) as stop:
            check.main(argv)
        assert stop.value.code == 2
        captured = capsys.readouterr()
        _no_key_in(captured.out + captured.err)
        assert "never an option" in captured.err


def test_without_a_terminal_the_script_stops_before_any_call(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check, "read_key", lambda: None)
    monkeypatch.setattr(check, "run_checks", None)  # calling it would raise
    monkeypatch.setenv("GEMINI_API_KEY", KEY)  # an environment variable is not a source
    monkeypatch.setenv("MAPI_GEMINI_API_KEY", KEY)
    assert check.main([]) == 2
    captured = capsys.readouterr()
    assert "terminal" in captured.err and captured.out == ""
    _no_key_in(captured.err)
    assert check.main(["--model", "Not A Model"]) == 2
    assert check.main(["--timeout", "0"]) == 2


def test_main_prints_the_block_and_the_exit_code_says_pass_or_fail(
    check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check, "read_key", lambda: KEY)
    for options, code, count in (({}, 0, "13 of 13"), ({"refuse_generate": True}, 1, "3 of 13")):
        fake = FakeGemini(**options)
        monkeypatch.setattr(check, "_real_transport", fake.transport)
        assert check.main([]) == code
        captured = capsys.readouterr()
        assert f"result: {count} steps passed" in captured.out
        _no_key_in(captured.out + captured.err)


class ClosingTransport(httpx.AsyncBaseTransport):
    """A transport that, like a real connection pool, must not be used after it is closed."""

    def __init__(self, fake: FakeGemini) -> None:
        self.fake = fake
        self.closed = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.closed:
            raise RuntimeError("the transport was closed before the last call")
        return self.fake.handle(request)

    async def aclose(self) -> None:
        self.closed += 1


async def test_the_connection_stays_open_until_the_last_step(check: ModuleType) -> None:
    # every step opens and closes its own client; the one real transport must outlive them
    inner = ClosingTransport(FakeGemini())
    lines: list[str] = []
    results = await check.run_checks(KEY, transport=inner, emit=lines.append)
    assert [r.passed for r in results] == [True] * 13, lines
    assert inner.closed == 1  # once, when the run is over


async def test_the_recorder_refuses_any_other_host(check: ModuleType) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    recorder = check.Recorder(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=recorder) as client:
        for url in ("https://example.com/v1beta/models/x", f"http://{HOST}/v1beta/models/x"):
            with pytest.raises(httpx.UnsupportedProtocol):
                await client.get(url, headers={"x-goog-api-key": KEY})
    assert seen == [] and recorder.calls == 0


def test_the_script_has_no_other_way_to_take_or_keep_a_key() -> None:
    source = (ROOT / "scripts" / "assistant_live_check.py").read_text("utf-8")
    banned_words = (
        "getenv", "open(", "write_text", "write_bytes", "logging", "input(",
        "sys.argv", "?key=", "follow_redirects=True", "trust_env=True",
    )  # fmt: skip
    for banned in banned_words:
        assert banned not in source, banned
    assert source.count("getpass.getpass") == 1
    # the environment is read in one place only: the variable that --key-env names
    assert source.count("os.environ") == 1 and "def key_from_env(" in source
    assert Path(ROOT / "scripts" / "assistant_live_check.py").stat().st_size < 40_000


def test_the_key_can_come_from_an_environment_variable_that_is_named(check: ModuleType) -> None:
    env = {"GEMINI_API_KEY": f"  {KEY}\n", "EMPTY": "  "}
    assert check.key_from_env("GEMINI_API_KEY", env) == KEY
    assert check.key_from_env("EMPTY", env) is None
    assert check.key_from_env("NOT_SET", env) is None
    # the option takes the NAME of a variable; a key put there by mistake is not a name
    assert check.key_from_env(KEY, {KEY: "x"}) is None
    assert check.key_from_env("lower_case", {"lower_case": KEY}) is None


def test_a_variable_that_is_not_set_stops_the_script_and_says_nothing_secret(
    check: ModuleType, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NO_SUCH_KEY_FOR_THIS_TEST", raising=False)
    assert check.main(["--key-env", "NO_SUCH_KEY_FOR_THIS_TEST"]) == 2
    out = capsys.readouterr()
    assert "not set" in out.err and out.out == ""
    # a key given where the name belongs is refused, and is not repeated
    assert check.main(["--key-env", KEY]) == 2
    out = capsys.readouterr()
    _no_key_in(out.err + out.out)
