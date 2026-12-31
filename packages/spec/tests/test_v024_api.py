"""v0.24 HTTP contract: the assistant's endpoint table and access rules, how its rows join the
served tables one unit at a time, the project data level, the kill switch, the audit actions
and the exports."""

from __future__ import annotations

import re
import sys
import types
from pathlib import Path
from typing import Any

import mapi_spec
import pytest
from mapi_spec import api
from mapi_spec.admin import KillSwitches, KillSwitchUpdate
from mapi_spec.api import (
    CLIENT_OPERATIONS,
    DASHBOARD_TOKEN_ROUTES,
    ROUTE_ACCESS,
    SESSION_ONLY_OPERATIONS,
    TOKEN_TENANT_ROUTES,
    V024_ENDPOINTS,
    V024_SERVED_ENDPOINTS,
    V024_SERVED_OPERATIONS,
    V024_SESSION_ONLY_OPERATIONS,
    ProjectUpdate,
    RouteScope,
)
from mapi_spec.assistant import ASSISTANT_DATA_LEVELS
from mapi_spec.audit import AuditAction
from mapi_spec.errors import ErrorCode
from mapi_spec.jsonschema_export import API_SCHEMA_MODELS, export_schemas
from mapi_spec.tenancy import PROJECT_HEADER, Action, ResourceKind
from pydantic import BaseModel, ValidationError

pytestmark = pytest.mark.unit

_KEY = "/v1/tenants/{tenant_id}/assistant/key"
ROWS = {
    "get_assistant_key": ("GET", _KEY, "AssistantKeyView", 200),
    "put_assistant_key": ("PUT", _KEY, "AssistantKeyView", 200),
    "delete_assistant_key": ("DELETE", _KEY, None, 204),
    "get_assistant": ("GET", "/v1/assistant", "AssistantAvailability", 200),
    "post_assistant_turn": ("POST", "/v1/assistant/turns", "AssistantTurnResponse", 200),
    "create_report_narrative": (
        "POST",
        "/v1/models/{model_id}/versions/{version}/report-narrative",
        "ReportNarrativePlan",
        200,
    ),
}
KEY_ROUTES = {"get_assistant_key", "put_assistant_key", "delete_assistant_key"}
V020_SESSION_ONLY = {
    "post_dashboard_chat",
    "create_dashboard_read_token",
    "list_dashboard_chat_transcripts",
    "get_dashboard_chat_transcript",
    "delete_dashboard_chat_transcript",
    "list_dashboard_read_tokens",
    "revoke_dashboard_read_token",
}


def _check_tables(mod: Any) -> None:
    """What must hold of the served tables, whichever v0.24 rows are served."""
    served = mod.V024_SERVED_OPERATIONS
    ops = {e.operation_id for e in mod.V024_ENDPOINTS}
    assert served <= ops
    rows = tuple(e for e in mod.V024_ENDPOINTS if e.operation_id in served)
    assert rows == mod.V024_SERVED_ENDPOINTS
    assert mod.ENDPOINTS[len(mod.ENDPOINTS) - len(rows) :] == rows  # the last group
    assert mod.ALL_ENDPOINTS == mod.ENDPOINTS
    assert {e.operation_id for e in mod.ENDPOINTS} & ops == served
    assert set(mod.ROUTE_ACCESS) == {e.operation_id for e in mod.ENDPOINTS}
    assert set(mod.ROUTE_ACCESS) & ops == served
    assert V020_SESSION_ONLY | served == mod.SESSION_ONLY_OPERATIONS
    assert set(mod.ROUTE_ACCESS) >= mod.SESSION_ONLY_OPERATIONS
    keys = [(e.method, e.path) for e in mod.ENDPOINTS]
    assert len(keys) == len(set(keys))
    names = [e.operation_id for e in mod.ENDPOINTS]
    assert len(names) == len(set(names))
    assert not mod.CLIENT_OPERATIONS & ops


# ------------------------------------------------------------------------------- the table


def test_the_v024_table_is_the_design() -> None:
    assert {
        e.operation_id: (e.method, e.path, e.response, e.success) for e in V024_ENDPOINTS
    } == ROWS
    assert "V024_ENDPOINTS" in api.__all__
    by_op = {e.operation_id: e for e in V024_ENDPOINTS}
    assert by_op["put_assistant_key"].request == "AssistantKeySet"
    assert by_op["post_assistant_turn"].request == "AssistantTurnRequest"
    assert by_op["create_report_narrative"].request == "ReportNarrativeRequest"
    for e in V024_ENDPOINTS:
        for param in re.findall(r"\{([^}]+)\}", e.path):
            assert re.fullmatch(r"[a-z_]+", param), e.path
        for name in (e.request, e.response):
            if name is not None:
                obj = getattr(api, name)
                assert isinstance(obj, type) and issubclass(obj, BaseModel), name
        assert (e.request is not None) == (e.method in ("POST", "PUT")), e.operation_id
        assert not e.paginated and not e.streaming  # one JSON answer for each request
        assert ErrorCode.NOT_FOUND in e.errors and ErrorCode.FORBIDDEN in e.errors
        # a tenant route names its tenant in the path; a project route takes the header
        assert (PROJECT_HEADER in e.headers) == (e.operation_id not in KEY_ROUTES)
        assert "Idempotency-Key" not in e.headers  # a key is never kept in a replay record
    put = by_op["put_assistant_key"]
    assert ErrorCode.ASSISTANT_KEY_INVALID in put.errors
    assert ErrorCode.SCHEMA_INVALID in put.errors
    # a turn that cannot use the model answers 200 with a fallback: no assistant error code
    for op in ("post_assistant_turn", "create_report_narrative"):
        assert not [c for c in by_op[op].errors if c.value.startswith("ASSISTANT_")], op
    # the new rows clash with no served row
    keys = {(e.method, e.path) for e in api.ENDPOINTS if e not in V024_ENDPOINTS}
    assert not keys & {(e.method, e.path) for e in V024_ENDPOINTS}
    assert not [e for e in V024_ENDPOINTS if "/shared/" in e.path or "share" in e.operation_id]


def test_the_access_rules_of_v024() -> None:
    access = api._V024_ACCESS
    assert set(access) == set(ROWS)
    for op in KEY_ROUTES:  # your own key: any member of the tenant
        assert access[op].scope is RouteScope.TENANT
        assert access[op].resource is None and access[op].action is None
    for op in ("get_assistant", "post_assistant_turn"):  # any member of the project
        assert access[op].scope is RouteScope.PROJECT
        assert (access[op].resource, access[op].action) == (ResourceKind.PROJECT, Action.READ)
    narrative = access["create_report_narrative"]
    assert narrative == ROUTE_ACCESS["create_model_report"]  # as the export itself
    assert (narrative.resource, narrative.action) == (ResourceKind.MODEL, Action.READ)


def test_every_v024_route_needs_a_signed_in_session() -> None:
    assert set(ROWS) == V024_SESSION_ONLY_OPERATIONS
    assert not CLIENT_OPERATIONS & V024_SESSION_ONLY_OPERATIONS
    assert not TOKEN_TENANT_ROUTES & V024_SESSION_ONLY_OPERATIONS
    assert not DASHBOARD_TOKEN_ROUTES & V024_SESSION_ONLY_OPERATIONS
    for op in V024_SESSION_ONLY_OPERATIONS:  # a session-only route resolves a credential
        assert api._V024_ACCESS[op].scope in (RouteScope.TENANT, RouteScope.PROJECT), op
    for name in (
        "V024_SERVED_ENDPOINTS",
        "V024_SERVED_OPERATIONS",
        "V024_SESSION_ONLY_OPERATIONS",
        "AssistantAvailability",
        "AssistantKeyView",
        "AssistantTurnRequest",
        "AssistantTurnResponse",
        "Proposal",
        "ReportNarrative",
        "ReportNarrativePlan",
        "ReportNarrativeRequest",
    ):
        assert name in api.__all__, name


# ------------------------------------------------------------- joining the served tables


def test_the_served_tables_hold_only_the_served_rows() -> None:
    _check_tables(api)
    assert SESSION_ONLY_OPERATIONS == V020_SESSION_ONLY | V024_SERVED_OPERATIONS
    assert tuple(e.operation_id for e in V024_SERVED_ENDPOINTS) == tuple(
        op for op in ROWS if op in V024_SERVED_OPERATIONS
    )


_UNIT_LINE = re.compile(r'^    # (keys|loop|reports): +("[a-z_]+",(?: "[a-z_]+",)*)$', re.M)


def _api_with(units: set[str]) -> Any:
    """The API module as it is after ``units`` add their line to ``_V024_SERVED``."""
    path = Path(api.__file__)
    source = path.read_text("utf-8")
    found = {m.group(1) for m in _UNIT_LINE.finditer(source)}
    served_now = set(V024_SERVED_OPERATIONS)
    pending = {"keys", "loop", "reports"} - {
        unit
        for unit, ops in (
            ("keys", KEY_ROUTES),
            ("loop", {"get_assistant", "post_assistant_turn"}),
            ("reports", {"create_report_narrative"}),
        )
        if ops <= served_now
    }
    assert pending <= found, "the line of a unit that is not served yet is missing"

    def activate(m: re.Match[str]) -> str:
        return f"    {m.group(2)}" if m.group(1) in units else m.group(0)

    module = types.ModuleType("mapi_spec._api_staged")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    try:
        exec(compile(_UNIT_LINE.sub(activate, source), str(path), "exec"), module.__dict__)
    finally:
        del sys.modules[module.__name__]
    return module


@pytest.mark.parametrize(
    "units",
    [{"keys"}, {"loop"}, {"reports"}, {"keys", "loop"}, {"loop", "reports"},
     {"keys", "loop", "reports"}],
    ids=lambda u: "+".join(sorted(u)),
)  # fmt: skip
def test_a_unit_joins_the_served_tables_with_one_line(units: set[str]) -> None:
    staged = _api_with(units)
    expected = set(V024_SERVED_OPERATIONS)
    if "keys" in units:
        expected |= KEY_ROUTES
    if "loop" in units:
        expected |= {"get_assistant", "post_assistant_turn"}
    if "reports" in units:
        expected |= {"create_report_narrative"}
    assert expected == staged.V024_SERVED_OPERATIONS
    _check_tables(staged)
    for op in expected:
        assert staged.ROUTE_ACCESS[op] == staged._V024_ACCESS[op]
        assert staged.route_access(op).scope.value in ("tenant", "project")

    # the tables before v0.24 do not move
    def rows(table: Any) -> list[tuple[str, str, str]]:
        return [(e.method, e.path, e.operation_id) for e in table]

    assert rows(staged.ENDPOINTS[: len(staged.ENDPOINTS) - len(expected)]) == rows(
        e for e in api.ENDPOINTS if e not in V024_ENDPOINTS
    )


# ----------------------------------------------------------------------- the secret request


def test_the_key_request_is_not_exported_and_has_no_schema_file() -> None:
    assert api.AssistantKeySet is mapi_spec.AssistantKeySet
    assert "AssistantKeySet" not in api.__all__  # a secret has no example to round-trip
    assert "api-AssistantKeySet.json" not in API_SCHEMA_MODELS
    schemas = export_schemas()
    assert "api-AssistantKeyView.json" in schemas
    assert not [name for name in schemas if "KeySet" in name]
    view = schemas["api-AssistantKeyView.json"]
    assert set(view["properties"]) == {"hint", "status", "checked_at"}


def test_the_new_dtos_are_exported_with_examples() -> None:
    schemas = export_schemas()
    for name in (
        "AssistantAvailability",
        "AssistantFallback",
        "AssistantKeyView",
        "AssistantMessage",
        "AssistantTurnRequest",
        "AssistantTurnResponse",
        "AssistantUsage",
        "ChooserPlan",
        "Explanation",
        "PageContext",
        "Proposal",
        "ReportNarrative",
        "ReportNarrativePlan",
        "ReportNarrativeRequest",
        "SetupPlan",
    ):
        assert schemas[f"api-{name}.json"]["examples"], name
        assert getattr(mapi_spec.api, name) is getattr(api, name)
    for name in ("ASSISTANT_TOOLS", "AssistantToolDecl", "AssistantData", "ReportNarrative",
                 "Proposal", "assistant_tools_for"):  # fmt: skip
        assert name in mapi_spec.__all__, name


# --------------------------------------------------------------- the project's data level


def test_a_project_update_sets_the_data_level() -> None:
    for level in ASSISTANT_DATA_LEVELS:
        assert ProjectUpdate(assistant_data=level).assistant_data == level
    assert ProjectUpdate(assistant_data="off").model_fields_set == {"assistant_data"}
    for bad in ("everything", "", "OFF", True, 2):
        with pytest.raises(ValidationError):
            ProjectUpdate.model_validate({"assistant_data": bad})


def test_a_project_update_without_a_data_level_is_what_it_was() -> None:
    update = ProjectUpdate.model_validate({"description": "EU and UK"})
    assert update.assistant_data is None
    assert update.model_dump(exclude_unset=True) == {"description": "EU and UK"}
    assert ProjectUpdate.model_validate({"guided_locked": True}).guided_locked is True
    with pytest.raises(ValidationError):  # still: at least one field
        ProjectUpdate.model_validate({})
    with pytest.raises(ValidationError):
        ProjectUpdate.model_validate({"assistant_key": "x"})


# ---------------------------------------------------------------------------- kill switch


def test_the_assistant_kill_switch_is_on_by_default_and_independent() -> None:
    assert KillSwitches().assistant_enabled is True
    # a document stored before v0.24 has no assistant_enabled: the assistant stays on
    legacy = {k: v for k, v in KillSwitches().model_dump().items() if k != "assistant_enabled"}
    assert KillSwitches.model_validate(legacy).assistant_enabled is True
    off = KillSwitchUpdate(assistant_enabled=False, reason="provider incident")
    now = KillSwitches().model_validate({"updated_at": "2026-11-21T10:00:00Z"}).updated_at
    assert now is not None
    switches = off.apply(KillSwitches(), now=now, by=None)
    assert switches.assistant_enabled is False
    assert switches.chat_enabled is True and switches.untrusted_execution_enabled is True


def test_the_other_switches_keep_their_meaning() -> None:
    now = KillSwitches().model_validate({"updated_at": "2026-11-21T10:00:00Z"}).updated_at
    assert now is not None
    current = KillSwitches(assistant_enabled=False)
    chat_off = KillSwitchUpdate(chat_enabled=False, reason="provider incident").apply(
        current, now=now, by=None
    )
    assert chat_off.chat_enabled is False and chat_off.assistant_enabled is False  # kept
    back = KillSwitchUpdate(assistant_enabled=True, reason="incident over").apply(
        chat_off, now=now, by=None
    )
    assert back.assistant_enabled is True and back.chat_enabled is False


# --------------------------------------------------------------------------------- audit


def test_the_audit_actions_of_the_key() -> None:
    assert AuditAction.ASSISTANT_KEY_SET.value == "assistant.key_set"
    assert AuditAction.ASSISTANT_KEY_DELETE.value == "assistant.key_delete"
    assert AuditAction.ASSISTANT_KEY_REFUSED.value == "assistant.key_refused"
    assert not [a for a in AuditAction if a.value.startswith("assistant.turn")]  # not audited
    assert AuditAction.REPORT_EXPORT.value == "report.export"  # the actions before stay
    assert AuditAction.DASHBOARD_CHAT_SETTINGS.value == "dashboard.chat_settings"
    values = [a.value for a in AuditAction]
    assert len(values) == len(set(values))
