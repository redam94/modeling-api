"""The assistant's model (v0.24 U2): what changed in the Gemini adapter for it, the factory
that builds one model per request with a person's own key, and the two local fakes.

The dashboard chat must not notice any of it: its request bodies for its own settings are
pinned here byte for byte, and its fake model still answers as before. No test reaches the
network (every model has an ``httpx.MockTransport``).
"""

from __future__ import annotations

import json
from typing import Any, get_args

import httpx
import pytest
from mapi_server.services.assistant.fake import (
    FAKE_ASSISTANT_MODEL_ID,
    FakeAssistantModel,
    FakeAssistantModels,
    FakeTurnStep,
    default_step,
)
from mapi_server.services.assistant.model import (
    ASSISTANT_FUNCTION_MODE,
    GeminiAssistantModels,
    build_assistant_models,
)
from mapi_server.services.assistant.prompt import page_note, system_prompt, task_of
from mapi_server.services.chat.fake import FAKE_MODEL_ID, FakeChatModel
from mapi_server.services.chat.gemini import (
    BLOCKED_FINISH_REASONS,
    INVALID_FINISH_REASONS,
    STRICT_BLOCKED_FINISH_REASONS,
    STRICT_INVALID_FINISH_REASONS,
    GeminiChatModel,
)
from mapi_server.services.chat.model import (
    MODEL_ERROR_MESSAGES,
    ChatModelError,
    FunctionCall,
    FunctionDecl,
    ModelErrorKind,
    ModelTurn,
    build_chat_model,
    dashboard_function_decls,
    function_response_turn,
    user_text_turn,
)
from mapi_server.settings import Settings
from mapi_spec.assistant import PageContext
from mapi_spec.assistant_tools import SUBMIT_RESULT, assistant_turn_declarations
from pydantic import SecretStr

KEY = "Kq7h.2mX9-vL4p.R8tW-1cN6.bZ3d-F5gJ.0uY7-eTzq7Q"  # a canary, not a key of any provider
SERVER_KEY = "SERVER-ONLY-dashboard-chat-key-0000"
SYSTEM = "fixed system text"
TOOL = FunctionDecl("get_thing", "Get a thing.", {"type": "object", "properties": {}})


def settings(**changes: Any) -> Settings:
    return Settings(database_url="postgresql://x/y", **changes)


def answer(*parts: dict[str, Any], finish: str = "STOP") -> dict[str, Any]:
    return {
        "candidates": [
            {"content": {"role": "model", "parts": list(parts)}, "finishReason": finish}
        ],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2, "totalTokenCount": 12},
    }


def serialised(model: GeminiChatModel, **kw: Any) -> bytes:
    """The request body exactly as :meth:`GeminiChatModel.generate` puts it on the wire."""
    return json.dumps(model.request_body(**kw), ensure_ascii=False, separators=(",", ":")).encode()


# ====================================================== the dashboard chat's requests, pinned


@pytest.mark.parametrize("level", ["omit", "minimal", "low"])
@pytest.mark.parametrize("mode", ["VALIDATED", "AUTO"])
@pytest.mark.parametrize("temperature", [0.0, 0.2, 1.0])
def test_the_dashboard_chats_request_bytes_are_what_they_always_were(
    level: Any, mode: Any, temperature: float
) -> None:
    """The body is written out here by hand, key by key, in the order v0.20 sends it. A
    differential run against the baseline tree compared 290 bodies (every thinking level,
    function mode, output limit and temperature of the chat, with and without tools) and
    found no difference; this test keeps it so."""
    model = GeminiChatModel(
        SecretStr(SERVER_KEY),
        "gemini-3.1-flash-lite",
        thinking_level=level,
        function_mode=mode,
        max_output_tokens=1024,
        temperature=temperature,
    )
    turns = [user_text_turn("How did TV do? é")]
    generation = f'"maxOutputTokens":1024,"temperature":{json.dumps(temperature)}'
    if level != "omit":
        generation += f',"thinkingConfig":{{"thinkingLevel":"{level}"}}'
    calling = '"mode":"VALIDATED","allowedFunctionNames":["get_thing"]'
    if mode == "AUTO":
        calling = '"mode":"AUTO"'
    want = (
        '{"systemInstruction":{"parts":[{"text":"fixed system text"}]},'
        '"contents":[{"role":"user","parts":[{"text":"How did TV do? é"}]}],'
        '"tools":[{"functionDeclarations":[{"name":"get_thing","description":"Get a thing.",'
        '"parametersJsonSchema":{"type":"object","properties":{}}}]}],'
        f'"toolConfig":{{"functionCallingConfig":{{{calling}}}}},'
        f'"generationConfig":{{{generation}}},"store":false}}'
    )
    assert serialised(model, system=SYSTEM, turns=turns, tools=[TOOL]) == want.encode()
    without = serialised(model, system=SYSTEM, turns=turns, tools=[])
    assert b'"tools"' not in without and b'"toolConfig"' not in without
    assert without.endswith(f'"generationConfig":{{{generation}}},"store":false}}'.encode())


def test_the_chat_model_the_settings_build_is_unchanged() -> None:
    built = build_chat_model(settings(chat_provider="gemini", gemini_api_key=SERVER_KEY))
    assert isinstance(built, GeminiChatModel)
    body = built.request_body(
        system=SYSTEM, turns=[user_text_turn("q")], tools=dashboard_function_decls()
    )
    assert list(body) == [
        "systemInstruction", "contents", "tools", "toolConfig", "generationConfig", "store",
    ]  # fmt: skip
    # the chat's own model, limit and sampling value; no thinking configuration by default
    assert body["generationConfig"] == {"maxOutputTokens": 1024, "temperature": 0.2}
    assert built.model_id == "gemini-3.1-flash-lite"
    assert len(body["tools"][0]["functionDeclarations"]) == 14


# ================================================================= what the assistant's needs


def test_no_sampling_value_is_sent_when_the_temperature_is_none() -> None:
    def generation(**kw: Any) -> dict[str, Any]:
        model = GeminiChatModel(SecretStr(KEY), "gemini-4-neon", **kw)
        body = model.request_body(system=SYSTEM, turns=[user_text_turn("q")], tools=[])
        out: dict[str, Any] = body["generationConfig"]
        return out

    assert generation(temperature=None) == {"maxOutputTokens": 1024}
    assert generation(temperature=0.0) == {"maxOutputTokens": 1024, "temperature": 0.0}
    assert generation() == {"maxOutputTokens": 1024, "temperature": 0.2}  # the default stays
    for level in ("medium", "high", "xhigh"):
        assert generation(temperature=None, thinking_level=level) == {
            "maxOutputTokens": 1024,
            "thinkingConfig": {"thinkingLevel": level},
        }
    for word in ("topP", "topK", "top_p", "top_k"):
        assert word not in json.dumps(generation(temperature=None, thinking_level="xhigh"))


@pytest.mark.parametrize(
    ("reason", "kind"),
    [
        ("PUP_LIMITED_DISABLED", "blocked"),
        ("OTHER", "bad_response"),
        ("IMAGE_OTHER", "bad_response"),
        ("NO_IMAGE", "bad_response"),
    ],
)
async def test_finish_reasons_the_adapter_did_not_know(reason: str, kind: str) -> None:
    transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json=answer({"text": "half an answer"}, finish=reason))
    )
    strict = GeminiChatModel(
        SecretStr(KEY), "gemini-4-neon", strict_finish=True, transport=transport
    )
    with pytest.raises(ChatModelError) as info:
        await strict.generate(system=SYSTEM, turns=[user_text_turn("q")], tools=[], timeout_s=5)
    assert info.value.kind == kind
    assert info.value.usage is not None and info.value.usage.total == 12  # billed: charged
    # the dashboard chat reads them as it always did: a reply with that finish reason
    chat = GeminiChatModel(SecretStr(KEY), "gemini-3.1-flash-lite", transport=transport)
    reply = await chat.generate(system=SYSTEM, turns=[user_text_turn("q")], tools=[], timeout_s=5)
    assert (reply.text, reply.finish_reason) == ("half an answer", reason)


def test_the_strict_reasons_are_new_ones_only() -> None:
    strict = STRICT_BLOCKED_FINISH_REASONS | STRICT_INVALID_FINISH_REASONS
    assert strict == {"PUP_LIMITED_DISABLED", "OTHER", "IMAGE_OTHER", "NO_IMAGE"}
    assert not strict & (BLOCKED_FINISH_REASONS | INVALID_FINISH_REASONS)


@pytest.mark.parametrize("strict", [False, True])
async def test_a_cancelled_request_is_its_own_kind(strict: bool) -> None:
    transport = httpx.MockTransport(
        lambda r: httpx.Response(499, json={"error": {"code": 499, "status": "CANCELLED"}})
    )
    model = GeminiChatModel(
        SecretStr(KEY), "gemini-4-neon", strict_finish=strict, transport=transport
    )
    with pytest.raises(ChatModelError) as info:
        await model.generate(system=SYSTEM, turns=[user_text_turn("q")], tools=[], timeout_s=5)
    assert (info.value.kind, info.value.status) == ("cancelled", 499)
    assert str(info.value) == MODEL_ERROR_MESSAGES["cancelled"]  # fixed text
    assert set(MODEL_ERROR_MESSAGES) == set(get_args(ModelErrorKind))


async def test_thought_signatures_go_back_unchanged_in_every_later_call() -> None:
    """Gemini refuses a function-calling turn of a client-held history whose thought
    signatures were changed or dropped. The model's turn is kept as it came."""
    signed_call = {
        "functionCall": {"id": "c-1", "name": "get_thing", "args": {"n": 1}},
        "thoughtSignature": "c2lnbmF0dXJlLW9uZQ==",
    }
    thought = {"text": "thinking about it", "thought": True, "thoughtSignature": "dGhvdWdodA=="}
    second_call = {
        "functionCall": {"id": "c-2", "name": "get_thing", "args": {}},
        "thoughtSignature": "c2lnbmF0dXJlLXR3bw==",
    }
    answers = [answer(thought, signed_call), answer(second_call), answer({"text": "done"})]
    requests: list[dict[str, Any]] = []

    def provider(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=answers[len(requests) - 1])

    models = GeminiAssistantModels(settings(), transport=httpx.MockTransport(provider))
    model = models.build(SecretStr(KEY))
    turns: list[ModelTurn] = [user_text_turn("q")]
    for _ in range(2):
        reply = await model.generate(system=SYSTEM, turns=turns, tools=[TOOL], timeout_s=5)
        turns.append(reply.turn)
        turns.append(function_response_turn([(c, {"result": {"ok": True}}) for c in reply.calls]))
    reply = await model.generate(system=SYSTEM, turns=turns, tools=[TOOL], timeout_s=5)
    assert reply.text == "done"
    # call 2 carries the first model turn exactly: both parts, both signatures, the thought
    assert requests[1]["contents"][1] == {"role": "model", "parts": [thought, signed_call]}
    # call 3 carries both model turns exactly, in order, with the function responses between
    assert requests[2]["contents"][1] == {"role": "model", "parts": [thought, signed_call]}
    assert requests[2]["contents"][3] == {"role": "model", "parts": [second_call]}
    assert requests[2]["contents"][2]["parts"][0]["functionResponse"] == {
        "id": "c-1", "name": "get_thing", "response": {"result": {"ok": True}},
    }  # fmt: skip
    # thought text is never part of the answer
    first = GeminiChatModel(SecretStr(KEY), "gemini-4-neon")._parse(json.dumps(answers[0]).encode())
    assert first.text == "" and first.calls == (FunctionCall("c-1", "get_thing", {"n": 1}),)


# =============================================================================== the factory


async def test_the_factory_builds_the_assistants_model_with_the_given_key_only() -> None:
    seen: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=answer({"text": "ok"}))

    cfg = settings(
        chat_provider="gemini",
        gemini_api_key=SERVER_KEY,  # the dashboard chat's key is set, and must not be used
        assistant_thinking_level="high",
        assistant_max_output_tokens=2048,
    )
    models = build_assistant_models(cfg, transport=httpx.MockTransport(provider))
    assert isinstance(models, GeminiAssistantModels)
    assert models.model_id == "gemini-4-neon" == cfg.assistant_model
    assert SERVER_KEY not in repr(models) + repr(vars(models)) and KEY not in repr(vars(models))
    model = models.build(SecretStr(KEY))
    assert KEY not in repr(model)
    await model.generate(system=SYSTEM, turns=[user_text_turn("q")], tools=[TOOL], timeout_s=5)
    [request] = seen
    assert request.headers["x-goog-api-key"] == KEY
    assert str(request.url) == f"{cfg.gemini_endpoint}/v1beta/models/gemini-4-neon:generateContent"
    assert KEY not in str(request.url) and KEY not in request.content.decode()
    assert SERVER_KEY not in str(request.headers) + request.content.decode()
    sent = json.loads(request.content)
    assert sent["generationConfig"] == {
        "maxOutputTokens": 2048,
        "thinkingConfig": {"thinkingLevel": "high"},
    }
    assert sent["toolConfig"]["functionCallingConfig"] == {
        "mode": ASSISTANT_FUNCTION_MODE,
        "allowedFunctionNames": ["get_thing"],
    }
    assert ASSISTANT_FUNCTION_MODE == "VALIDATED"
    # two people, two models: nothing is shared or cached
    assert models.build(SecretStr(KEY)) is not model


def test_the_factory_follows_the_provider_setting() -> None:
    assert settings().assistant_provider == "gemini"  # the default
    assert isinstance(build_assistant_models(settings()), GeminiAssistantModels)
    assert build_assistant_models(settings(assistant_provider="off")) is None
    fake = build_assistant_models(settings(assistant_provider="fake"))
    assert isinstance(fake, FakeAssistantModels)
    assert fake.model_id == FAKE_ASSISTANT_MODEL_ID
    # no key is needed to build a factory: each person brings their own
    assert settings().gemini_api_key is None


def test_every_declared_argument_schema_can_be_sent() -> None:
    """The declarations of a turn (the tools and ``submit_result``) are plain objects."""
    for level in ("off", "summaries", "details"):
        for locked in (False, True):
            decls = assistant_turn_declarations("explain", data=level, guided_locked=locked)  # type: ignore[arg-type]
            assert decls[-1]["name"] == SUBMIT_RESULT
            assert len({d["name"] for d in decls}) == len(decls)
            for d in decls:
                params = d["parameters"]
                assert isinstance(params, dict) and params["type"] == "object"
                assert "$ref" not in json.dumps(params) and "anyOf" not in json.dumps(params)


# ================================================================================== the fakes


async def test_the_dashboard_chat_keeps_its_own_fake_and_its_default() -> None:
    chat = build_chat_model(settings(chat_provider="fake"))
    assert type(chat) is FakeChatModel and chat.model_id == FAKE_MODEL_ID == "fake-chat"
    assert not isinstance(chat, FakeAssistantModel)
    # its unscripted default still starts by reading the latest readout of the dashboard
    reply = await chat.generate(
        system=SYSTEM, turns=[user_text_turn("How did TV do?")],
        tools=dashboard_function_decls(), timeout_s=5,
    )  # fmt: skip
    assert [(c.name, c.args) for c in reply.calls] == [("get_latest_readout", {})]
    readout = {"seq": 12, "snapshot": {"tiles": [{"key": "roi", "label": "Return", "value": 2}]}}
    turns = [
        user_text_turn("How did TV do?"),
        reply.turn,
        function_response_turn([(reply.calls[0], {"result": readout})]),
    ]
    final = await chat.generate(
        system=SYSTEM, turns=turns, tools=dashboard_function_decls(), timeout_s=5
    )
    assert final.calls == ()
    assert final.text == (
        "Readout 12 is the latest readout.\n- Return: 2\nCheck these numbers on the dashboard."
    )
    # given the assistant's functions it does not know what to do with them (it is not theirs)
    assistant_tools = [FunctionDecl(SUBMIT_RESULT, "x", {"type": "object"})]
    lost = await FakeChatModel().generate(
        system=system_prompt("explain"), turns=[user_text_turn("q")], tools=assistant_tools,
        timeout_s=5,
    )  # fmt: skip
    assert lost.calls == ()


def _decls(*names: str) -> list[FunctionDecl]:
    return [FunctionDecl(n, n, {"type": "object"}) for n in (*names, SUBMIT_RESULT)]


def test_the_assistants_default_reads_what_the_page_shows_then_gives_a_result() -> None:
    system = system_prompt("explain")
    assert task_of(system) == "explain" and task_of("no task here") is None
    note = page_note(PageContext(kind="model", id="mdl_01jaf3q2x8m9v7k5h4g3f2e1d0", version=3))
    assert note == "PAGE: kind=model id=mdl_01jaf3q2x8m9v7k5h4g3f2e1d0 version=3"
    question = ModelTurn(role="user", parts=({"text": note}, {"text": "Can I trust this?"}))
    first = default_step(system, [question], _decls("get_model_version", "explain_term"))
    assert list(first.calls) == [
        ("get_model_version", {"model_id": "mdl_01jaf3q2x8m9v7k5h4g3f2e1d0", "version": 3})
    ]
    call = FunctionCall("c", "get_model_version", dict(first.calls[0][1]))
    for response, word in (({"result": {"version": 3}}, "found"), ({"error": {}}, "could not")):
        turns = [question, function_response_turn([(call, response)])]
        last = default_step(system, turns, _decls("get_model_version", "explain_term"))
        [(name, args)] = last.calls
        assert name == SUBMIT_RESULT and word in args["text"]
        assert args["next"] == ["open_scorecard", "open_explorer"] and args["terms"] == []
    # no page: a word of the app; no read tool at all: a result straight away
    plain = [user_text_turn("What is this?")]
    assert default_step(system, plain, _decls("explain_term")).calls[0][0] == "explain_term"
    assert default_step(system, plain, _decls()).calls[0][0] == SUBMIT_RESULT
    # a run page whose tool is not offered falls back to the word of the app
    run_note = page_note(PageContext(kind="run", id="run_01jaf3q2x8m9v7k5h4g3f2e1d0"))
    on_run = [ModelTurn(role="user", parts=({"text": run_note}, {"text": "Why?"}))]
    assert default_step(system, on_run, _decls("get_run")).calls[0] == (
        "get_run", {"run_id": "run_01jaf3q2x8m9v7k5h4g3f2e1d0"},
    )  # fmt: skip
    assert default_step(system, on_run, _decls("explain_term")).calls[0][0] == "explain_term"


async def test_a_scripted_fake_plays_its_steps_and_records_what_it_saw() -> None:
    models = FakeAssistantModels(
        [FakeTurnStep(calls=[("a", {"x": 1})], usage=100, thoughts=20, signature="c2ln"),
         FakeTurnStep(error="blocked", usage=30, billed=True)]
    )  # fmt: skip
    one, two = models.build(SecretStr(KEY)), models.build(SecretStr(KEY))
    reply = await one.generate(
        system="s", turns=[user_text_turn("q")], tools=_decls("a"), timeout_s=1
    )
    assert reply.turn.parts[0]["thoughtSignature"] == "c2ln"
    assert (reply.usage.total, reply.usage.thoughts) == (120, 20)
    with pytest.raises(ChatModelError) as info:  # the script is the factory's: the next step
        await two.generate(system="s", turns=[user_text_turn("q")], tools=_decls("a"), timeout_s=1)
    assert info.value.kind == "blocked" and info.value.usage is not None
    with pytest.raises(ChatModelError):  # past the end of the script
        await two.generate(system="s", turns=[user_text_turn("q")], tools=_decls("a"), timeout_s=1)
    assert len(models.calls) == 3 and models.built == 2
    assert models.tools_seen[0] == ("a", SUBMIT_RESULT)
    assert KEY not in repr(models) + repr(one) + repr(vars(models))
    models.script = [FakeTurnStep(text="again")]  # a new script starts at its first step
    again = await one.generate(system="s", turns=[user_text_turn("q")], tools=[], timeout_s=1)
    assert again.text == "again"
