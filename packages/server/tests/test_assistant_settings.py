"""v0.24 U1: the assistant's settings: defaults, the provider rules, the data default of each
profile, the residency rule shared with the dashboard chat, and the rule that nothing of the
assistant reads the server's own Gemini key."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import mapi_server
import pytest
from mapi_server.settings import ExecutorName, ObjectStoreKind, Profile, Settings
from mapi_spec import assistant as spec
from pydantic import ValidationError

SERVER_KEY = "AIzaTEST-server-own-key-7f3c"


@pytest.fixture(autouse=True)
def _no_cloud_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("K_SERVICE", "CLOUD_RUN_JOB", "MAPI_ASSISTANT_PROVIDER", "MAPI_CHAT_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


def multi_tenant(**kwargs: Any) -> Settings:
    return Settings(profile=Profile.MULTI_TENANT, trusted_proxies="none", **kwargs)


def test_defaults() -> None:
    s = Settings()
    # on by default (the owner's choice): it costs the platform nothing, because each person
    # brings their own key, and a person with no key gets the template path of every task
    assert s.assistant_provider == "gemini"
    # D5 and the owner's choice: a separate setting, pinned to Gemini 4 Neon; the dashboard
    # chat keeps its own model
    assert s.assistant_model == "gemini-4-neon"
    assert s.chat_model == Settings.model_fields["chat_model"].default == "gemini-3.1-flash-lite"
    assert s.assistant_thinking_level == "medium"
    assert s.assistant_request_timeout_s == spec.ASSISTANT_REQUEST_TIMEOUT_S == 60.0
    assert s.assistant_turn_deadline_s == spec.ASSISTANT_TURN_DEADLINE_S == 150.0
    assert s.assistant_max_output_tokens == spec.ASSISTANT_MAX_OUTPUT_TOKENS == 4096
    assert s.assistant_max_tool_calls == spec.ASSISTANT_MAX_TOOL_CALLS == 12
    assert s.assistant_tokens_per_day == spec.ASSISTANT_DEFAULT_TOKENS_PER_DAY == 200_000
    assert s.assistant_turns_per_minute == spec.ASSISTANT_TURNS_PER_MINUTE == 10
    assert s.assistant_key_sets_per_minute == 5
    assert s.assistant_data_default is None


def test_the_assistant_and_the_chat_are_configured_apart() -> None:
    # the assistant needs no server key (each person brings their own) and gives the chat none
    s = Settings(assistant_provider="gemini")
    assert (s.assistant_provider, s.chat_provider, s.gemini_api_key) == ("gemini", "off", None)
    with pytest.raises(ValidationError, match="MAPI_CHAT_PROVIDER=gemini needs"):
        Settings(assistant_provider="gemini", chat_provider="gemini")
    both = Settings(assistant_provider="off", chat_provider="gemini", gemini_api_key=SERVER_KEY)
    assert (both.assistant_provider, both.chat_provider) == ("off", "gemini")
    assert Settings(assistant_model="gemini-9-pro").chat_model == "gemini-3.1-flash-lite"
    assert Settings(chat_model="gemini-9-pro").assistant_model == "gemini-4-neon"
    # the chat's thinking level is its own (it may be minimal); the assistant's may not
    assert Settings(chat_thinking_level="minimal").assistant_thinking_level == "medium"
    assert Settings(assistant_thinking_level="xhigh").chat_thinking_level == "omit"


def test_the_data_default_follows_the_profile_unless_set() -> None:
    # D2: off in the multi-tenant profile, summaries elsewhere
    assert Settings().effective_assistant_data_default() == "summaries"
    assert Settings(profile=Profile.DEV).effective_assistant_data_default() == "summaries"
    assert multi_tenant().effective_assistant_data_default() == "off"
    assert multi_tenant(assistant_data_default="details").effective_assistant_data_default() == (
        "details"
    )
    assert Settings(assistant_data_default="off").effective_assistant_data_default() == "off"
    with pytest.raises(ValidationError):
        Settings(assistant_data_default="rows")


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"profile": Profile.MULTI_TENANT, "trusted_proxies": "none"}, "multi-tenant"),
        ({"executor": ExecutorName.CLOUDRUN_JOBS}, "cloudrun-jobs"),
        (
            {
                "object_store": ObjectStoreKind.GCS,
                "url_signer": "signer@p.iam.gserviceaccount.com",
                "url_uploader": "uploader@p.iam.gserviceaccount.com",
            },
            "gcs",
        ),
    ],
)
def test_the_fake_assistant_is_refused_where_the_fake_chat_is(
    kwargs: dict[str, Any], reason: str
) -> None:
    with pytest.raises(ValidationError, match="MAPI_ASSISTANT_PROVIDER=fake") as err:
        Settings(assistant_provider="fake", **kwargs)
    assert reason in str(err.value)
    with pytest.raises(ValidationError, match="MAPI_CHAT_PROVIDER=fake"):
        Settings(chat_provider="fake", **kwargs)
    assert Settings(assistant_provider="fake").assistant_provider == "fake"


def test_the_fake_assistant_is_refused_on_cloud_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K_SERVICE", "api")
    with pytest.raises(ValidationError, match="MAPI_ASSISTANT_PROVIDER=fake"):
        Settings(assistant_provider="fake")


def test_the_chat_residency_rule_applies_to_the_assistant() -> None:
    s = multi_tenant(assistant_provider="gemini")
    assert s.chat_allowed_residencies == ["us"]
    for residency in ("us", "eu", "europe-west1"):
        assert s.assistant_residency_allowed(residency) is s.chat_residency_allowed(residency)
    assert s.assistant_residency_allowed("us") and not s.assistant_residency_allowed("eu")
    wider = multi_tenant(assistant_provider="gemini", chat_allowed_residencies="us,eu")
    assert wider.assistant_residency_allowed("eu")


def test_the_multi_tenant_profile_pins_the_endpoint_for_the_assistant_too() -> None:
    with pytest.raises(ValidationError, match="only the default MAPI_GEMINI_ENDPOINT"):
        multi_tenant(assistant_provider="gemini", gemini_endpoint="https://proxy.example")


def test_limits_are_bounded() -> None:
    with pytest.raises(ValidationError, match="MAPI_ASSISTANT_REQUEST_TIMEOUT_S"):
        Settings(assistant_request_timeout_s=100, assistant_turn_deadline_s=90)
    for bad in (
        {"assistant_max_tool_calls": spec.ASSISTANT_MAX_TOOL_CALLS + 1},
        {"assistant_max_tool_calls": 0},
        {"assistant_key_sets_per_minute": 0},
        {"assistant_turns_per_minute": 0},
        {"assistant_tokens_per_day": 0},
        {"assistant_max_output_tokens": 8},
        {"assistant_model": "Not A Model"},
        {"assistant_thinking_level": "minimal"},  # Gemini 4 models answer 400 to it
        {"assistant_thinking_level": "omit"},
        {"assistant_provider": "openai"},
    ):
        with pytest.raises(ValidationError):
            Settings(**bad)


# ------------------------------------------------- the server's own key stays with the chat

_SERVER = Path(mapi_server.__file__).parent
_ASSISTANT_SOURCES = (*sorted((_SERVER / "services" / "assistant").rglob("*.py")),
                      _SERVER / "api" / "assistant.py")  # fmt: skip
_SERVER_KEY_NAMES = frozenset({"gemini_api_key", "build_chat_model", "chat_model"})
"""The setting, and the two names through which the chat's one model (built from that
setting) is reached. ``assistant_model`` is another name and is allowed."""


def _names(tree: ast.AST) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            out.add(node.id)
        elif isinstance(node, ast.Attribute):
            out.add(node.attr)
        elif isinstance(node, ast.alias):
            out.update((node.name.rsplit(".", 1)[-1], node.asname or ""))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.update(n for n in _SERVER_KEY_NAMES if node.value == n)
    return out


def test_nothing_of_the_assistant_reads_the_servers_own_key() -> None:
    assert len(_ASSISTANT_SOURCES) >= 4, _ASSISTANT_SOURCES
    for path in _ASSISTANT_SOURCES:
        used = _names(ast.parse(path.read_text("utf-8"))) & _SERVER_KEY_NAMES
        assert not used, f"{path.relative_to(_SERVER)} reaches the server's key: {sorted(used)}"


def test_the_guard_sees_each_way_to_the_servers_key() -> None:
    for source in (
        "key = settings.gemini_api_key",
        "from mapi_server.services.chat.model import build_chat_model",
        "model = request.app.state.chat_model",
        "key = getattr(settings, 'gemini_api_key')",
        "import mapi_server.services.chat.model as x\nx.build_chat_model(s)",
    ):
        assert _names(ast.parse(source)) & _SERVER_KEY_NAMES, source
    assert not _names(ast.parse("m = settings.assistant_model")) & _SERVER_KEY_NAMES
