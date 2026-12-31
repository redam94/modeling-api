"""The v0.23 REST contract of report templates and report export: the endpoint table, who
may call what (decision D4), the DTOs and the audit actions."""

from __future__ import annotations

import re

import pytest
from mapi_spec import api
from mapi_spec.api import (
    CLIENT_OPERATIONS,
    DASHBOARD_TOKEN_ROUTES,
    ROUTE_ACCESS,
    SESSION_ONLY_OPERATIONS,
    V023_ENDPOINTS,
    RouteScope,
)
from mapi_spec.audit import AuditAction
from mapi_spec.errors import ErrorCode
from mapi_spec.jsonschema_export import API_SCHEMA_MODELS, SCHEMA_MODELS
from mapi_spec.reports import (
    MAX_REPORT_ATTACHED_BYTES,
    MAX_REPORT_CHART_PNG_BYTES,
    REPORT_CONTENT_TYPES,
    REPORT_EXPORT_BODY_MAX_BYTES,
    ReportExport,
    ReportExportRequest,
    ReportTemplate,
    ReportTemplateCreate,
    ReportTemplateUploadRequest,
    UploadedTemplateChoice,
)
from mapi_spec.tenancy import Action, ProjectRole, ResourceKind, can
from mapi_spec.tokens import scope_allows
from mapi_spec.xrjson import MAX_XRJSON_BYTES
from pydantic import BaseModel, ValidationError

pytestmark = pytest.mark.unit

ROWS = {
    "create_report_template_upload": ("POST", "/v1/report-templates/uploads",
                                      "ReportTemplateUploadTicket", 201),
    "create_report_template": ("POST", "/v1/report-templates", "ReportTemplate", 202),
    "list_report_templates": ("GET", "/v1/report-templates", "list[ReportTemplate]", 200),
    "get_report_template": ("GET", "/v1/report-templates/{template_id}", "ReportTemplate", 200),
    "delete_report_template": ("DELETE", "/v1/report-templates/{template_id}", None, 204),
    "preview_report_template": ("GET", "/v1/report-templates/{template_id}/preview", None, 200),
    "create_model_report": ("POST", "/v1/models/{model_id}/versions/{version}/reports",
                            "ReportExport", 200),
    "get_report": ("GET", "/v1/reports/{report_id}", "ReportExport", 200),
    "download_report": ("GET", "/v1/reports/{report_id}/download", None, 200),
}  # fmt: skip
EDITOR_ONLY = {"create_report_template_upload", "create_report_template", "delete_report_template"}
RTP = "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1"


def test_the_v023_table_is_the_design() -> None:
    assert {
        e.operation_id: (e.method, e.path, e.response, e.success) for e in V023_ENDPOINTS
    } == ROWS
    end = len(api.ENDPOINTS) - len(api.V024_SERVED_ENDPOINTS)  # the served v0.24 rows follow
    assert api.ENDPOINTS[end - len(V023_ENDPOINTS) : end] == V023_ENDPOINTS
    assert "V023_ENDPOINTS" in api.__all__
    keys = [(e.method, e.path) for e in api.ENDPOINTS]
    assert len(keys) == len(set(keys))
    by_op = {e.operation_id: e for e in V023_ENDPOINTS}
    export = by_op["create_model_report"]
    assert {"Idempotency-Key", "Prefer"} <= set(export.headers)
    assert ErrorCode.QUOTA_EXCEEDED in export.errors and ErrorCode.CONFLICT in export.errors
    assert ErrorCode.QUOTA_EXCEEDED in by_op["create_report_template_upload"].errors
    for e in V023_ENDPOINTS:
        for param in re.findall(r"\{([^}]+)\}", e.path):
            assert re.fullmatch(r"[a-z_]+", param), e.path
        for name in (e.request, e.response):
            if name is not None:
                inner = re.sub(r"^(?:Page|list)\[(\w+)\]$", r"\1", name)
                model = getattr(api, inner)
                assert issubclass(model, BaseModel) and f"api-{inner}.json" in API_SCHEMA_MODELS
    assert {"report-job.json", "report-result.json", "template-check-job.json",
            "template-inspection.json"} <= set(SCHEMA_MODELS)  # fmt: skip


@pytest.mark.parametrize("operation", sorted(ROWS))
def test_roles_follow_decision_d4(operation: str) -> None:
    """Any project member from viewer up reads templates, exports, reads and downloads;
    an editor uploads and deletes templates; a client does nothing."""
    access = ROUTE_ACCESS[operation]
    assert access.scope is RouteScope.PROJECT and not access.also
    assert access.resource is not None and access.action is not None
    allowed = {role for role in ProjectRole if can(role, access.action, access.resource)}
    everyone = {ProjectRole.VIEWER, ProjectRole.EDITOR, ProjectRole.RUNNER, ProjectRole.ADMIN}
    if operation in EDITOR_ONLY:
        assert allowed == everyone - {ProjectRole.VIEWER}, operation
        assert access.resource is ResourceKind.LIBRARY
    else:
        assert allowed == everyone, operation
        assert access.action is Action.READ
    assert ProjectRole.CLIENT not in allowed


def test_no_client_share_link_or_dashboard_token_route() -> None:
    ops = set(ROWS)
    assert not ops & CLIENT_OPERATIONS
    assert not ops & set(DASHBOARD_TOKEN_ROUTES)
    assert not ops & SESSION_ONLY_OPERATIONS  # API tokens may use them, by their scopes
    assert not [e for e in V023_ENDPOINTS if "/shared/" in e.path or "share" in e.operation_id]
    assert all(ROUTE_ACCESS[op].scope is not RouteScope.PUBLIC for op in ops)


def test_token_scopes_follow_the_library_and_model_rules() -> None:
    def may(scope: str, operation: str) -> bool:
        access = ROUTE_ACCESS[operation]
        assert access.resource is not None and access.action is not None
        return scope_allows([scope], access.action.value, access.resource.value)

    for operation in sorted(set(ROWS) - EDITOR_ONLY):
        assert may("models:read", operation), operation
        assert not may("dashboard:dsh_01jaf3q2x8m9v7k5h4g3f2e1d0", operation)
        assert not may("score:*", operation)
    for operation in sorted(EDITOR_ONLY):
        assert may("admin", operation)
        for scope in ("models:read", "runs:create", "datasets:write", "plugins:publish"):
            assert not may(scope, operation), (scope, operation)


def test_ids_are_checked_by_their_patterns() -> None:
    assert ReportTemplateCreate(template_id=RTP).template_id == RTP
    for bad in ("light", "rtp_short", "rpt_01jbz3q2x8m9v7k5h4g3f2e1d1", "../" + RTP):
        with pytest.raises(ValidationError):
            ReportTemplateCreate(template_id=bad)
        with pytest.raises(ValidationError):
            UploadedTemplateChoice(template_id=bad)
    with pytest.raises(ValidationError):
        ReportExport.model_validate({**ReportExport.model_json_schema()["examples"][0], "id": RTP})


def test_request_limits() -> None:
    ok = ReportTemplateUploadRequest(name="  Brand‮ deck ", format="pdf", size_bytes=10)
    assert ok.name == "Brand deck" and ok.pdf.margins.left == 10 and ok.pdf.text_tone == "dark"
    for bad in ({"format": "potx"}, {"size_bytes": 0}, {"name": ""}, {"extra": 1}):
        with pytest.raises(ValidationError):
            ReportTemplateUploadRequest.model_validate(
                {"name": "x", "format": "pptx", "size_bytes": 1, **bad}
            )
    assert ReportExportRequest(format="pptx").template.kind == "builtin"
    image = {"plot_id": "core.fan", "png_base64": "aGVsbG8="}
    assert len(ReportExportRequest(format="pdf", images=[image]).images) == 1
    with pytest.raises(ValidationError, match="one picture"):
        ReportExportRequest(format="pdf", images=[image, image])
    with pytest.raises(ValidationError):
        ReportExportRequest(format="pdf", images=[{**image, "png_base64": "not base64!"}])
    # all the pictures together may be 6 MiB, and the body holds them as base64
    half = "A" * (4 * (MAX_REPORT_ATTACHED_BYTES // 2 // 3))
    two = [{"plot_id": f"p{i}", "png_base64": half} for i in range(2)]
    assert len(ReportExportRequest(format="pdf", images=two).images) == 2
    with pytest.raises(ValidationError, match="larger than"):
        ReportExportRequest(
            format="pdf", images=[{"plot_id": f"p{i}", "png_base64": half} for i in range(3)]
        )
    with pytest.raises(ValidationError):  # one picture over the whole allowance
        ReportExportRequest(
            format="pdf", images=[{"plot_id": "p", "png_base64": half * 2 + "AAAA"}]
        )
    assert MAX_REPORT_ATTACHED_BYTES <= MAX_REPORT_CHART_PNG_BYTES  # the run's own limit
    assert MAX_REPORT_ATTACHED_BYTES * 4 // 3 < REPORT_EXPORT_BODY_MAX_BYTES
    # held in memory before the caller is known: not above the largest body before v0.23
    assert REPORT_EXPORT_BODY_MAX_BYTES <= 2 * MAX_XRJSON_BYTES + 256 * 1024
    assert REPORT_CONTENT_TYPES["pdf"] == "application/pdf"
    assert REPORT_CONTENT_TYPES["pptx"].endswith("presentationml.presentation")


def test_a_template_view_round_trips() -> None:
    for example in ReportTemplate.model_json_schema()["examples"]:
        template = ReportTemplate.model_validate(example)
        assert ReportTemplate.model_validate_json(template.model_dump_json()) == template
    assert (
        ReportTemplate.model_validate(
            {"id": "x", "name": "x", "formats": ["pdf"], "state": "refused", "later": 1}
        ).state
        == "refused"
    )  # a newer server may add fields


def test_audit_actions() -> None:
    values = {a.value for a in AuditAction if a.value.startswith(("report.", "report_template."))}
    assert values == {
        "report_template.upload",
        "report_template.refuse",
        "report_template.delete",
        "report.export",
        "report.download",
    }
    assert len({a.value for a in AuditAction}) == len(list(AuditAction))
