"""REST DTOs for the HTTP API (``/v1``; plan §8.2): M1 (v0.2), M2 (v0.3) and the M3 (v0.4)
contracts.

Conventions shared by every endpoint (see ``docs/reference/http-api.md``):

* **Requests** reject unknown fields (``extra="forbid"``); **responses** ignore unknown
  fields when parsed by a client, so older clients keep working when the server adds fields.
* Every resource carries ``tenant_id`` and ``project_id``. M1 is single-tenant: both are
  :data:`DEFAULT_TENANT_ID` / :data:`DEFAULT_PROJECT_ID`, but the identity is in every row
  and key so M2 can add row-level security without migrations churn.
* Lists return :class:`Page` (``items`` + opaque ``next_cursor``); errors are RFC 7807
  :class:`~mapi_spec.errors.Problem` documents with stable codes.
* Timestamps are timezone-aware RFC 3339 strings in UTC.

:data:`M1_ENDPOINTS`, :data:`M2_ENDPOINTS` (v0.3), :data:`M3_ENDPOINTS` (guided mode and
integrations, v0.4), :data:`M35_ENDPOINTS` (workflows, governance, explorers,
optimisation and About cards, v0.5), :data:`M4_ENDPOINTS` (tree datasets) and
:data:`V011_ENDPOINTS` (run tracking, v0.11) and :data:`V014_ENDPOINTS` (media, run
comparison, experiments and saved views, v0.14) and :data:`V015_ENDPOINTS` (resumable uploads and
image collections, v0.15) and :data:`V016_ENDPOINTS` (client dashboards and share links, v0.16)
and :data:`V017_ENDPOINTS` (dashboards for any model type, v0.17) and :data:`V018_ENDPOINTS`
(the library, catalog extensions, recipe previews, onboarding and samples, v0.18) and
:data:`V019_ENDPOINTS` (uploaded code, v0.19) are the machine-readable endpoint tables;
:data:`ENDPOINTS` (= :data:`ALL_ENDPOINTS`) is all of them. The server's route table and the
reference docs are tested against them. :data:`ROUTE_ACCESS` gives every operation its
tenant/project scope and the permission it checks. From v0.3 every M1 resource is
project-scoped: the project comes from the path or the ``X-Mapi-Project`` header
(:func:`mapi_spec.tenancy.resolve_project_scope`).
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Any, Final, Generic, Literal, TypeVar

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from mapi_spec._dto import Id as Id  # re-exported: clients annotate ids with it
from mapi_spec._dto import RequestModel as _Request
from mapi_spec._dto import ResponseModel as _Response
from mapi_spec._dto import Sha256 as Sha256
from mapi_spec._dto import TenantId as TenantId
from mapi_spec._dto import dto_examples as _examples
from mapi_spec._dto import new_id
from mapi_spec._types import (
    Duration,
    LabelKey,
    LabelValue,
    MetricName,
    Sha256Hex,
    Slug,
    StrictModel,
    unique,
)
from mapi_spec.about import (
    About,
    AboutKind,
    ChooserQuestionnaire,
    ChooserResult,
    DatasetAbout,
    DatasetAboutUpdate,
)
from mapi_spec.actuals import ForecastConditioning
from mapi_spec.admin import (
    ExecutorEvidence,
    ExecutorEvidenceUpdate,
    ExecutorHealth,
    ExecutorUpdate,
    KillSwitches,
    KillSwitchUpdate,
)
from mapi_spec.assistant import (
    AssistantAvailability,
    AssistantData,
    AssistantFallback,
    AssistantKeyView,
    AssistantMessage,
    AssistantTurnRequest,
    AssistantTurnResponse,
    AssistantUsage,
    ChooserPlan,
    Explanation,
    PageContext,
    Proposal,
    ReportNarrativePlan,
    ReportNarrativeRequest,
    SetupPlan,
)
from mapi_spec.assistant import AssistantKeySet as AssistantKeySet  # a secret: not in __all__
from mapi_spec.audit import AuditEvent
from mapi_spec.auth import PubSubPushEnvelope, SessionInfo
from mapi_spec.calibration import (
    PRIORS_POINTER,
    BusinessPriors,
    LiftTest,
    PriorTranslationResult,
)
from mapi_spec.capabilities import Capabilities, Diagnostic
from mapi_spec.catalog import (
    CatalogDiagnostic,
    ModelCatalogEntry,
    PlotCatalogEntry,
    StepCatalogEntry,
)
from mapi_spec.chat import (
    ChatAvailability,
    ChatRequest,
    ChatResponse,
    ChatSettingsUpdate,
    ChatSettingsView,
    ChatTranscript,
    ChatTranscriptSummary,
    ReadToken,
    ReadTokenCreate,
    ReadTokenCreated,
)
from mapi_spec.collection import MAX_BLOB_QUERY, CollectionInfo, CollectionSource
from mapi_spec.coords import DataSummary
from mapi_spec.cost import CostTotals, RunCost
from mapi_spec.dashboard_v2 import (
    BatchSubmit,
    BatchTemplate,
    DashboardPresets,
    DashboardSpecV2,
    DashboardUpgrade,
    ScenarioRowsRequest,
    SourceCatalog,
)
from mapi_spec.dashboards import (
    SHARE_SESSION_HEADER,
    ActualsSubmit,
    ActualsTemplate,
    ClientDashboard,
    Dashboard,
    DashboardCreate,
    DashboardDraftUpdate,
    DashboardGrant,
    DashboardGrid,
    DashboardRefitRequest,
    DashboardRevision,
    DashboardShare,
    DashboardShareCreate,
    DashboardShareCreated,
    DashboardSummary,
    DashboardValidation,
    Readout,
    ReadoutHeader,
    ReadoutList,
    RefitRequestDecision,
    ScenarioSave,
    ShareSession,
    ShareSessionCreate,
    WhatIfRequest,
    WhatIfResult,
)
from mapi_spec.endpoints import (
    Endpoint,
    EndpointPromote,
    EndpointRevision,
    EndpointRollback,
    EndpointSchema,
    EndpointScoreCall,
    EndpointValidation,
    EvaluationPolicy,
    ModelInputSchema,
)
from mapi_spec.errors import ErrorCode, Issue, Problem
from mapi_spec.executor import RunEventType, RunKind
from mapi_spec.explore import DataExploreRequest, ModelCompareRequest, ModelExploreRequest
from mapi_spec.governance import (
    ApprovalCreate,
    CheckResult,
    EvidencePack,
    EvidencePackRequest,
    GovernanceCheckDef,
    GovernancePolicy,
    GovernancePolicyCreate,
    GovernancePolicyUpdate,
    ModelValidation,
    ValidationNote,
    ValidationRequest,
)
from mapi_spec.guided import (
    ColumnProfile,
    DetectRolesRequest,
    GuidedAnswers,
    GuidedDraft,
    GuidedTemplate,
    RoleSuggestions,
)
from mapi_spec.ingest import (
    AssemblySource,
    DimMapping,
    Hdf5Coord,
    Hdf5Mapping,
    Hdf5Var,
    IngestAssembly,
    IngestMapping,
    InspectedArray,
    UploadInspection,
    VarMapping,
    WideVarMapping,
)
from mapi_spec.library import (
    ChartPreview,
    ChartPreviewRequest,
    LibraryCreate,
    LibraryItem,
    LibraryRevision,
    LibraryRevisionCreate,
    LibraryUseRequest,
    LibraryUseResult,
    LibraryValidateRequest,
    LibraryValidation,
)
from mapi_spec.media import (
    MAX_API_MEDIA_BYTES,
    MAX_MEDIA_CAPTION_CHARS,
    MediaContentType,
    MediaKind,
    check_media,
)
from mapi_spec.onboarding import OnboardingPatch, OnboardingState
from mapi_spec.optimize import OptimizeRequest, OptimizeResult
from mapi_spec.plots import PlotSpec
from mapi_spec.plugins import (
    OverlayPin,
    Plugin,
    PluginClaim,
    PluginDecision,
    PluginDecisionRecord,
    PluginSettings,
    PluginSettingsPatch,
    PluginUploadComplete,
    PluginUploadTicket,
    PluginUploadTicketRequest,
    PluginUsage,
    PluginVersion,
    PluginVersionSummary,
    PluginYank,
    VerifiedUploader,
)
from mapi_spec.quotas import QuotaLimitStatus, QuotaPolicy, QuotaPolicyUpsert
from mapi_spec.reports import (
    ReportExport,
    ReportExportRequest,
    ReportNarrative,
    ReportTemplate,
    ReportTemplateCreate,
    ReportTemplateUploadRequest,
    ReportTemplateUploadTicket,
)
from mapi_spec.resources import ResourceClass
from mapi_spec.run import BundleManifest, ChainProgress, FailureClass, RunnerPhase, RunState
from mapi_spec.samples import SampleInfo
from mapi_spec.schema import DataSchema
from mapi_spec.scorecard import PromotionGateDecision, Scorecard, ScorecardItem
from mapi_spec.sharing import (
    EmbedView,
    PlotEmbed,
    PlotEmbedCreate,
    PlotEmbedCreated,
    PlotRenderRequest,
    SavedPlot,
    SavedPlotCreate,
)
from mapi_spec.snippets import Snippet, SnippetSet
from mapi_spec.spec import CONTRACT_VERSION, DocumentKind, ScoreRequest
from mapi_spec.storage import Crc32c, SignedPut
from mapi_spec.tenancy import (
    DEFAULT_RESIDENCY,
    PROJECT_HEADER,
    Action,
    Capability,
    Membership,
    Principal,
    Project,
    ProjectRole,
    ResidencyRegion,
    ResourceKind,
    Tenant,
    TenantStatus,
    TrustTier,
)
from mapi_spec.tokens import ApiToken, TokenCreate, TokenCreated
from mapi_spec.tracking import (
    MAX_COMPARE_KEYS,
    MAX_COMPARE_MEDIA_ITEMS,
    MAX_COMPARE_MEDIA_KEYS,
    MAX_COMPARE_PARAMS,
    MAX_COMPARE_RUNS,
    MAX_COMPARE_SERIES,
    MAX_EXPERIMENT_DESCRIPTION_CHARS,
    MAX_EXPERIMENT_NAME_CHARS,
    MAX_EXPERIMENT_RUNS_WRITE,
    MAX_PARAMS_PER_WRITE,
    MAX_POINTS_PER_WRITE,
    MAX_RUN_COLUMNS,
    MAX_RUN_FILTERS,
    MAX_RUN_NAME_CHARS,
    MAX_RUN_NOTE_CHARS,
    MAX_SERIES_PER_HISTORY,
    MAX_TAG_VALUE_CHARS,
    MAX_TAGS_PER_RUN,
    RESERVED_TAG_PREFIX,
    LogFieldValue,
    LogLevel,
    MetricKey,
    MetricLabels,
    ParamKey,
    ParamValue,
    TagKey,
    check_tag_key,
    parse_run_filter,
    parse_run_order,
    parse_run_ref,
)
from mapi_spec.tree import DataLayout, TreeSchema
from mapi_spec.trust import (
    EmailVerify,
    GdprExport,
    GdprExportRequest,
    SignupAccepted,
    SignupRequest,
    SignupReview,
    SignupReviewDecision,
    TenantDeletion,
    TenantDeletionRequest,
    VerificationResult,
    VerificationStatus,
    VerificationUpdate,
)
from mapi_spec.validate import ResolvedSpec
from mapi_spec.views import ExplorerIndex
from mapi_spec.webhooks import (
    Webhook,
    WebhookCreate,
    WebhookCreated,
    WebhookDelivery,
    WebhookEnvelope,
    WebhookUpdate,
)
from mapi_spec.whatif import GuidedCompile
from mapi_spec.workflow import (
    NodeRun,
    ScheduleCreate,
    ScheduleUpdate,
    TriggerCreate,
    Workflow,
    WorkflowCreate,
    WorkflowRevision,
    WorkflowRevisionCreate,
    WorkflowRun,
    WorkflowRunCreate,
    WorkflowSchedule,
    WorkflowTrigger,
    WorkflowUpdate,
    WorkflowValidateRequest,
    WorkflowValidation,
)
from mapi_spec.workflow_nodes import NodeImplementation
from mapi_spec.workflow_templates import WorkflowTemplate
from mapi_spec.xrjson import XrJsonDataset

__all__ = [
    "ALL_ENDPOINTS",
    "API_PREFIX",
    "ARTIFACT_LINK_TTL",
    "CLIENT_OPERATIONS",
    "DASHBOARD_TOKEN_ROUTES",
    "DEFAULT_PROJECT_ID",
    "DEFAULT_TENANT_ID",
    "ENDPOINTS",
    "IDEMPOTENCY_KEY_HEADER",
    "IDEMPOTENCY_KEY_RE",
    "IDEMPOTENCY_TTL_SECONDS",
    "LAST_EVENT_ID_HEADER",
    "M1_ENDPOINTS",
    "M2_ENDPOINTS",
    "M3_ENDPOINTS",
    "M4_ENDPOINTS",
    "M35_ENDPOINTS",
    "MAX_PREFER_WAIT_SECONDS",
    "PAGE_LIMIT_DEFAULT",
    "PAGE_LIMIT_MAX",
    "PREFERENCE_APPLIED_HEADER",
    "PREFER_HEADER",
    "PROJECT_HEADER",
    "ROUTE_ACCESS",
    "RUN_CREATE_KINDS",
    "SCORE_SUMMARY_MAX_BYTES",
    "SCORE_SUMMARY_MAX_CELLS",
    "SCORE_SUMMARY_OUTPUT",
    "SESSION_ONLY_OPERATIONS",
    "SSE_HEARTBEAT",
    "SSE_HEARTBEAT_SECONDS",
    "SSE_RETRY_MS",
    "TOKEN_TENANT_ROUTES",
    "V011_ENDPOINTS",
    "V014_ENDPOINTS",
    "V015_ENDPOINTS",
    "V016_ENDPOINTS",
    "V017_ENDPOINTS",
    "V018_ENDPOINTS",
    "V019_ENDPOINTS",
    "V020_ENDPOINTS",
    "V023_ENDPOINTS",
    "V024_ENDPOINTS",
    "V024_SERVED_ENDPOINTS",
    "V024_SERVED_OPERATIONS",
    "V024_SESSION_ONLY_OPERATIONS",
    "V03_ENDPOINTS",
    "V04_ENDPOINTS",
    "About",
    "AboutKind",
    "ActualsSubmit",
    "ActualsTemplate",
    "AdminUsageReport",
    "ApiToken",
    "ApprovalCreate",
    "ArtifactLink",
    "AssemblySource",
    "AssistantAvailability",
    "AssistantData",
    "AssistantFallback",
    "AssistantKeyView",
    "AssistantMessage",
    "AssistantTurnRequest",
    "AssistantTurnResponse",
    "AssistantUsage",
    "AuditEvent",
    "BatchSubmit",
    "BatchTemplate",
    "BlobMissing",
    "BlobQuery",
    "CatalogAbout",
    "CatalogDiagnostic",
    "CatalogResponse",
    "ChartPreview",
    "ChartPreviewRequest",
    "ChatAvailability",
    "ChatRequest",
    "ChatResponse",
    "ChatSettingsUpdate",
    "ChatSettingsView",
    "ChatTranscript",
    "ChatTranscriptSummary",
    "CheckResult",
    "ChooserPlan",
    "ChooserQuestionnaire",
    "ChooserResult",
    "ClientDashboard",
    "ClientTenant",
    "ColumnProfile",
    "CompareMedia",
    "CompareMetric",
    "CompareParam",
    "CompareSeries",
    "CompareSummary",
    "CostTotals",
    "Dashboard",
    "DashboardCreate",
    "DashboardDraftUpdate",
    "DashboardGrant",
    "DashboardGrid",
    "DashboardPresets",
    "DashboardRefitRequest",
    "DashboardRevision",
    "DashboardShare",
    "DashboardShareCreate",
    "DashboardShareCreated",
    "DashboardSpecV2",
    "DashboardSummary",
    "DashboardUpgrade",
    "DashboardValidation",
    "DataExploreRequest",
    "Dataset",
    "DatasetAbout",
    "DatasetAboutUpdate",
    "DatasetCreate",
    "DatasetVersion",
    "DatasetVersionCreate",
    "DatasetVersionStatus",
    "DetectRolesRequest",
    "DimMapping",
    "EmailVerify",
    "EmbedView",
    "Endpoint",
    "EndpointDecl",
    "EndpointPromote",
    "EndpointRevision",
    "EndpointRollback",
    "EndpointSchema",
    "EndpointScoreCall",
    "EndpointValidation",
    "EvaluationPolicy",
    "EvidencePack",
    "EvidencePackRequest",
    "ExecutorEvidence",
    "ExecutorEvidenceUpdate",
    "ExecutorHealth",
    "ExecutorUpdate",
    "Experiment",
    "ExperimentCreate",
    "ExperimentPatch",
    "ExperimentRunsResult",
    "ExperimentRunsWrite",
    "Explanation",
    "Exploration",
    "ExplorerIndex",
    "GdprExport",
    "GdprExportRequest",
    "GlobalSpend",
    "GovernanceCheckDef",
    "GovernancePolicy",
    "GovernancePolicyCreate",
    "GovernancePolicyUpdate",
    "GuidedAnswers",
    "GuidedCompile",
    "GuidedDraft",
    "GuidedTemplate",
    "Hdf5Coord",
    "Hdf5Mapping",
    "Hdf5Var",
    "Health",
    "HealthCheck",
    "IngestAssembly",
    "IngestMapping",
    "InspectedArray",
    "KillSwitchUpdate",
    "KillSwitches",
    "LibraryCreate",
    "LibraryItem",
    "LibraryRevision",
    "LibraryRevisionCreate",
    "LibraryUseRequest",
    "LibraryUseResult",
    "LibraryValidateRequest",
    "LibraryValidation",
    "Lineage",
    "LogLine",
    "Me",
    "MeProject",
    "MeTenant",
    "MediaKeySummary",
    "MediaWrite",
    "Membership",
    "MembershipCreate",
    "MembershipUpdate",
    "MetricHistory",
    "MetricHistorySeries",
    "MetricPointIn",
    "MetricSeries",
    "MetricsWrite",
    "MetricsWriteResult",
    "Model",
    "ModelCompareRequest",
    "ModelExploreRequest",
    "ModelInputSchema",
    "ModelValidation",
    "ModelVersion",
    "NodeImplementation",
    "NodeRun",
    "ObjectRef",
    "OnboardingPatch",
    "OnboardingState",
    "Optimization",
    "OptimizeRequest",
    "OptimizeResult",
    "OverlayPin",
    "Page",
    "PageContext",
    "ParamsWrite",
    "ParamsWriteResult",
    "PlotEmbed",
    "PlotEmbedCreate",
    "PlotEmbedCreated",
    "PlotListItem",
    "PlotRender",
    "PlotRenderRequest",
    "PlotSpec",
    "PlotValidateResponse",
    "Plugin",
    "PluginClaim",
    "PluginDecision",
    "PluginDecisionRecord",
    "PluginSettings",
    "PluginSettingsPatch",
    "PluginUploadComplete",
    "PluginUploadTicket",
    "PluginUploadTicketRequest",
    "PluginUsage",
    "PluginVersion",
    "PluginVersionSummary",
    "PluginYank",
    "PriorTranslation",
    "PriorTranslationRequest",
    "ProgressSnapshot",
    "Project",
    "ProjectCreate",
    "ProjectUpdate",
    "PromotionGateDecision",
    "Proposal",
    "PubSubPushEnvelope",
    "QuotaLimitStatus",
    "QuotaPolicy",
    "QuotaPolicyUpsert",
    "ReadToken",
    "ReadTokenCreate",
    "ReadTokenCreated",
    "Readout",
    "ReadoutHeader",
    "ReadoutList",
    "RefitRequestDecision",
    "ReportExport",
    "ReportExportRequest",
    "ReportNarrative",
    "ReportNarrativePlan",
    "ReportNarrativeRequest",
    "ReportTemplate",
    "ReportTemplateCreate",
    "ReportTemplateUploadRequest",
    "ReportTemplateUploadTicket",
    "RoleSuggestions",
    "RouteAccess",
    "RouteScope",
    "Run",
    "RunCompare",
    "RunCost",
    "RunCreate",
    "RunEventView",
    "RunKeyCount",
    "RunKeys",
    "RunMedia",
    "RunParam",
    "RunPatch",
    "RunRetry",
    "RunView",
    "RunViewCreate",
    "RunViewPatch",
    "RunViewQuery",
    "SampleInfo",
    "SavedPlot",
    "SavedPlotCreate",
    "ScenarioRowsRequest",
    "ScenarioSave",
    "ScheduleCreate",
    "ScheduleUpdate",
    "ScoreCall",
    "ScoreCallResult",
    "ScoreInline",
    "ScoreSummary",
    "ScoreSummaryTable",
    "Scorecard",
    "ScorecardItem",
    "SessionInfo",
    "SetupPlan",
    "ShareSession",
    "ShareSessionCreate",
    "SignupAccepted",
    "SignupRequest",
    "SignupReview",
    "SignupReviewDecision",
    "Snippet",
    "SnippetSet",
    "SourceCatalog",
    "SpecCreate",
    "SpecDoc",
    "SpecRevision",
    "SpecRevisionCreate",
    "SseEventName",
    "StageSchema",
    "Tenant",
    "TenantAdminUpdate",
    "TenantCost",
    "TenantCreate",
    "TenantDeletion",
    "TenantDeletionRequest",
    "TenantUpdate",
    "TokenCreate",
    "TokenCreated",
    "TrackingFrame",
    "TriggerCreate",
    "UploadCreate",
    "UploadInspection",
    "UploadSession",
    "UsageReport",
    "ValidateRequest",
    "ValidateResponse",
    "ValidationNote",
    "ValidationRequest",
    "VarMapping",
    "VerificationResult",
    "VerificationStatus",
    "VerificationUpdate",
    "VerifiedUploader",
    "Webhook",
    "WebhookCreate",
    "WebhookCreated",
    "WebhookDelivery",
    "WebhookEnvelope",
    "WebhookUpdate",
    "WhatIfRequest",
    "WhatIfResult",
    "WideVarMapping",
    "Workflow",
    "WorkflowCreate",
    "WorkflowRevision",
    "WorkflowRevisionCreate",
    "WorkflowRun",
    "WorkflowRunCreate",
    "WorkflowSchedule",
    "WorkflowTemplate",
    "WorkflowTrigger",
    "WorkflowUpdate",
    "WorkflowValidateRequest",
    "WorkflowValidation",
    "check_idempotency_key",
    "encode_sse",
    "loc_to_pointer",
    "new_id",
    "parse_last_event_id",
    "parse_prefer_wait",
    "route_access",
]

API_PREFIX: Final = "/v1"
DEFAULT_TENANT_ID: Final = "default"
DEFAULT_PROJECT_ID: Final = "default"

IDEMPOTENCY_KEY_HEADER: Final = "Idempotency-Key"
IDEMPOTENCY_TTL_SECONDS: Final = 24 * 3600
IDEMPOTENCY_KEY_RE: Final = re.compile(r"^[\x21-\x7e]{1,255}$")
"""1-255 printable, non-space ASCII characters."""
ARTIFACT_LINK_TTL: Final = timedelta(minutes=15)
"""Lifetime of signed artifact URLs handed to clients."""
LAST_EVENT_ID_HEADER: Final = "Last-Event-ID"
PREFER_HEADER: Final = "Prefer"
PREFERENCE_APPLIED_HEADER: Final = "Preference-Applied"
MAX_PREFER_WAIT_SECONDS: Final = 60
PAGE_LIMIT_DEFAULT: Final = 50
PAGE_LIMIT_MAX: Final = 200
SSE_HEARTBEAT_SECONDS: Final = 15
SSE_RETRY_MS: Final = 3000
SSE_HEARTBEAT: Final = ": keepalive\n\n"
"""Comment frame sent every :data:`SSE_HEARTBEAT_SECONDS` when no event was sent."""


# ===================================================================================== examples

_TS = "2026-10-15T09:30:00Z"
_RUN_ID = "run_01jaf3q2x8m9v7k5h4g3f2e1d0"
_DS_ID = "ds_01jaf3a1b2c3d4e5f6g7h8j9k0"
_SPEC_ID = "spc_01jaf3b1c2d3e4f5g6h7j8k9m0"
_MODEL_ID = "mdl_01jaf3c1d2e3f4g5h6j7k8m9n0"
_UPLOAD_ID = "upl_01jaf3d1e2f3g4h5j6k7m8n9p0"
_SHA = "sha256:" + "3f" * 32
_COLLECTION_INFO_EXAMPLE: Final[dict[str, Any]] = {
    "n_images": 1200,
    "dim": "image",
    "var": "pixels",
    "label": True,
    "split": True,
    "classes": [{"label": "bottle", "count": 700}, {"label": "can", "count": 500}],
    "splits": {"train": 960, "test": 240},
    "mode": "rgb",
    "size": [64, 64],
    "min_size": [48, 48],
    "max_size": [512, 512],
    "formats": {"jpeg": 1150, "png": 50},
    "total_bytes": 52428800,
    "packs": [
        {
            "digest": "5d" * 32,
            "size": 52430000,
            "crc32c": "4waSgw==",
            "md5": "XrY7u+Ae7tCTyyK7j1rNww==",
            "entries": 1200,
            "images": 1200,
            "source": "upload",
            "input": "part.0000",
        }
    ],
    "new_images": 1200,
    "reused_images": 0,
    "manifest_sha256": "7a" * 32,
}
_SCHEMA_EXAMPLE: dict[str, Any] = {
    "dims": {
        "market": {"kind": "categorical"},
        "date": {"kind": "time", "policy": "extend", "freq": "D"},
    },
    "vars": {
        "revenue": {"dims": ["market", "date"], "dtype": "float64", "role": "target"},
    },
}
_E33_YAML_SHORT = (
    "apiVersion: mapi/v1\nkind: ModelSpec\nmetadata: {name: eu-geo-mmm, project: default}\n"
    "data:\n  dataset: dataset://default/eu_media_daily@latest\n"
    "model:\n  use: mmm.bayesian@^1.3\n"
)

T = TypeVar("T")


class Page(_Response, Generic[T]):  # noqa: UP046 - explicit TypeVar keeps pydantic naming stable
    """One page of a list endpoint. Pass ``next_cursor`` back as ``?cursor=`` for the next
    page; ``None`` means this is the last page. ``?limit=`` defaults to 50 (max 200)."""

    items: list[T]
    next_cursor: str | None = None

    model_config = _examples({"items": [], "next_cursor": "eyJpZCI6InJ1bl8wMWphZiJ9"})


class ObjectRef(_Response):
    """A stored object exposed through ``…/artifacts/{name}`` (fetch it as an ArtifactLink)."""

    name: str = Field(..., max_length=1024, examples=["preview.json"])
    size: int = Field(..., ge=0)
    content_type: str | None = None
    crc32c: Crc32c | None = None

    model_config = _examples(
        {"name": "preview.json", "size": 20480, "content_type": "application/json"}
    )


class ArtifactLink(_Response):
    """A short-lived, generation-pinned signed GET URL for one artifact (HTTP Range works)."""

    name: str = Field(..., max_length=1024)
    url: str
    method: Literal["GET"] = "GET"
    expires_at: AwareDatetime
    size: int = Field(..., ge=0)
    content_type: str | None = None
    crc32c: Crc32c
    generation: int = Field(..., ge=1)

    model_config = _examples(
        {
            "name": "bundle.zarr.zip",
            "url": "http://127.0.0.1:4443/download/storage/v1/b/mapi-local-bundles/o/"
            "t%2Fdefault%2Fmodels%2Fmdl_01%2F1%2Fbundle.zarr.zip?generation=7&X-Goog-Signature=…",
            "expires_at": "2026-10-15T09:45:00Z",
            "size": 2097152,
            "content_type": "application/zip",
            "crc32c": "4waSgw==",
            "generation": 7,
        }
    )


class HealthCheck(_Response):
    status: Literal["ok", "degraded", "fail"]
    detail: str | None = Field(None, max_length=500)
    latency_ms: float | None = Field(None, ge=0)

    model_config = _examples({"status": "ok", "latency_ms": 1.2})


class Health(_Response):
    """``/healthz`` (process liveness) and ``/readyz`` (dependencies) body."""

    status: Literal["ok", "degraded", "fail"]
    version: str
    contract_version: str = CONTRACT_VERSION
    api_version: Literal["v1"] = "v1"
    checks: dict[str, HealthCheck] = Field(default_factory=dict)

    model_config = _examples(
        {
            "status": "ok",
            "version": "0.2.0",
            "contract_version": "0.2",
            "api_version": "v1",
            "checks": {
                "postgres": {"status": "ok", "latency_ms": 1.2},
                "object_store": {"status": "ok", "latency_ms": 3.4},
            },
        }
    )


# ====================================================================================== datasets


class DatasetCreate(_Request):
    """Create an (empty) dataset; data arrives as versions."""

    name: Slug
    description: str | None = Field(None, max_length=4000)
    labels: dict[LabelKey, LabelValue] = Field(default_factory=dict, max_length=64)

    model_config = _examples(
        {"name": "eu_media_daily", "description": "Daily spend and revenue per market"}
    )


class Dataset(_Response):
    id: Id
    tenant_id: TenantId
    project_id: TenantId
    name: Slug
    ref: str = Field(..., description="dataset://project/name (append @vN to pin)")
    description: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    latest_version: int | None = Field(None, ge=1)
    created_at: AwareDatetime
    updated_at: AwareDatetime
    about: DatasetAbout | None = Field(
        None, description="M3.5: the description plus a summary generated from the schema"
    )

    model_config = _examples(
        {
            "id": _DS_ID,
            "tenant_id": "default",
            "project_id": "default",
            "name": "eu_media_daily",
            "ref": "dataset://default/eu_media_daily",
            "latest_version": 3,
            "created_at": _TS,
            "updated_at": _TS,
        }
    )


class UploadCreate(_Request):
    """Ask for a signed PUT URL into the quarantine bucket for one file."""

    filename: str = Field(..., min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f]+$")
    content_type: str = Field("application/octet-stream", max_length=128)
    size_bytes: int = Field(..., ge=1)

    model_config = _examples(
        {"filename": "eu_media_daily.csv", "content_type": "text/csv", "size_bytes": 5242880}
    )


class UploadSession(_Response):
    """Where to PUT the file. ``upload.headers`` must be sent verbatim; the URL expires."""

    id: Id
    tenant_id: TenantId
    project_id: TenantId
    dataset_id: Id
    filename: str
    content_type: str
    size_bytes: int
    status: Literal["pending", "uploaded", "consumed", "expired"]
    upload: SignedPut
    expires_at: AwareDatetime
    created_at: AwareDatetime
    received: bool | None = Field(
        None,
        description="v0.15 (get_upload, renew_upload): the file arrived in the quarantine bucket",
        exclude_if=lambda v: v is None,
    )

    model_config = _examples(
        {
            "id": _UPLOAD_ID,
            "tenant_id": "default",
            "project_id": "default",
            "dataset_id": _DS_ID,
            "filename": "eu_media_daily.csv",
            "content_type": "text/csv",
            "size_bytes": 5242880,
            "status": "pending",
            "upload": {
                "method": "PUT",
                "url": "http://127.0.0.1:4443/upload/storage/v1/b/mapi-local-quarantine/o"
                "?name=t%2Fdefault%2Fuploads%2Fupl_01&X-Goog-Signature=…",
                "name": f"t/default/uploads/{_UPLOAD_ID}",
                "expires_at": "2026-10-15T10:30:00Z",
                "headers": {
                    "content-type": "text/csv",
                    "x-goog-if-generation-match": "0",
                    "x-goog-content-length-range": "0,5242880",
                },
                "max_bytes": 5242880,
            },
            "expires_at": "2026-10-15T10:30:00Z",
            "created_at": _TS,
        }
    )


class DatasetVersionCreate(_Request):
    """Turn finished uploads into a new version via a sandboxed ingest run (202).

    Exactly one of: ``upload_id`` + ``mapping`` (one file), ``assembly`` (M4: several
    files combined per node into one version, see :class:`IngestAssembly`), or
    ``collection`` (v0.15: an image collection from a manifest and image parts, see
    :class:`~mapi_spec.collection.CollectionSource`).
    """

    upload_id: Id | None = None
    mapping: IngestMapping | None = None
    message: str | None = Field(None, max_length=2000)
    assembly: IngestAssembly | None = Field(
        None,
        description="M4: several uploads combined into one (tree) version",
        exclude_if=lambda v: v is None,
    )
    collection: CollectionSource | None = Field(
        None,
        description="v0.15: an image collection (a manifest upload and image part uploads)",
        exclude_if=lambda v: v is None,
    )

    model_config = _examples(
        {
            "upload_id": _UPLOAD_ID,
            "mapping": IngestMapping.model_json_schema()["examples"][0],
            "message": "Q3 refresh",
        },
        {
            "assembly": IngestAssembly.model_json_schema()["examples"][0],
            "message": "2024 and 2025 cubes plus the instrument",
        },
        {
            "collection": {
                "manifest_upload_id": _UPLOAD_ID,
                "part_upload_ids": ["upl_01jaf3d1e2f3g4h5j6k7m8n9p1"],
                "options": {"label_column": "label", "split_column": "split", "size": [64, 64]},
            },
            "message": "Product photos, October",
        },
    )

    @model_validator(mode="after")
    def _one_source(self) -> DatasetVersionCreate:
        single = self.upload_id is not None or self.mapping is not None
        given = int(single) + (self.assembly is not None) + (self.collection is not None)
        if given > 1:
            raise ValueError(
                "give one of: upload_id and mapping, assembly, or collection - not several"
            )
        if (
            self.assembly is None
            and self.collection is None
            and (self.upload_id is None or self.mapping is None)
        ):
            raise ValueError(
                "give upload_id and mapping (one file), assembly (several) or collection "
                "(an image collection)"
            )
        return self

    @property
    def upload_ids(self) -> list[str]:
        """Every upload this version consumes (source order; a collection: manifest, parts)."""
        if self.assembly is not None:
            return [src.upload_id for src in self.assembly.sources]
        if self.collection is not None:
            return self.collection.upload_ids
        return [self.upload_id] if self.upload_id is not None else []


class DatasetVersionStatus(StrEnum):
    INGESTING = "ingesting"
    READY = "ready"
    FAILED = "failed"


class DatasetVersion(_Response):
    """An immutable, content-addressed version (``data.zarr.zip`` + schema + profile)."""

    dataset_id: Id
    tenant_id: TenantId
    project_id: TenantId
    version: int = Field(..., ge=1)
    ref: str = Field(..., description="dataset://project/name@vN")
    status: DatasetVersionStatus
    sha256: Sha256 | None = None
    size_bytes: int | None = Field(None, ge=0)
    data_schema: DataSchema | None = None
    summary: DataSummary | None = None
    profile: ObjectRef | None = None
    preview: ObjectRef | None = None
    ingest_run_id: Id | None = None
    issues: list[Issue] = Field(default_factory=list)
    message: str | None = None
    created_at: AwareDatetime
    ready_at: AwareDatetime | None = None
    layout: DataLayout = Field(
        "dataset",
        description="M4: 'tree' versions hold an xr.DataTree (tree_schema; data_schema is "
        "then the root node's schema). v0.15: 'collection' versions are image collections "
        "(collection; data_schema has the virtual pixels variable)",
    )
    tree_schema: TreeSchema | None = Field(None, description="M4: the schema of a tree version")
    sources: list[Id] = Field(
        default_factory=list, description="M4: the uploads the version was built from"
    )
    collection: CollectionInfo | None = Field(
        None,
        description="v0.15: what an image collection version holds (layout 'collection')",
        exclude_if=lambda v: v is None,
    )

    model_config = _examples(
        {
            "dataset_id": _DS_ID,
            "tenant_id": "default",
            "project_id": "default",
            "version": 3,
            "ref": "dataset://default/eu_media_daily@v3",
            "status": "ready",
            "sha256": _SHA,
            "size_bytes": 1048576,
            "data_schema": _SCHEMA_EXAMPLE,
            "summary": {
                "vars": ["revenue"],
                "coords": {"market": {"kind": "categorical", "size": 2, "values": ["de", "fr"]}},
            },
            "preview": {"name": "preview.json", "size": 20480, "content_type": "application/json"},
            "ingest_run_id": _RUN_ID,
            "issues": [],
            "created_at": _TS,
            "ready_at": "2026-10-15T09:31:10Z",
            "sources": [_UPLOAD_ID],
        },
        {
            "dataset_id": _DS_ID,
            "tenant_id": "default",
            "project_id": "default",
            "version": 4,
            "ref": "dataset://default/lens_cubes@v4",
            "status": "ready",
            "sha256": _SHA,
            "size_bytes": 4194304,
            "data_schema": {},
            "layout": "tree",
            "tree_schema": {
                "nodes": {
                    "/": {},
                    "/observations": {
                        "dims": {"row": {"kind": "index"}, "col": {"kind": "index"}},
                        "vars": {"image": {"dims": ["row", "col"], "dtype": "float32"}},
                    },
                    "/psf": {
                        "dims": {"prow": {"kind": "index"}, "pcol": {"kind": "index"}},
                        "vars": {"psf": {"dims": ["prow", "pcol"], "dtype": "float64"}},
                    },
                }
            },
            "sources": [_UPLOAD_ID, "upl_01jaf3d1e2f3g4h5j6k7m8n9p1"],
            "ingest_run_id": _RUN_ID,
            "issues": [],
            "created_at": _TS,
            "ready_at": "2026-10-15T09:31:10Z",
        },
        {
            "dataset_id": _DS_ID,
            "tenant_id": "default",
            "project_id": "default",
            "version": 5,
            "ref": "dataset://default/product_photos@v5",
            "status": "ready",
            "sha256": _SHA,
            "size_bytes": 52428800,
            "layout": "collection",
            "collection": _COLLECTION_INFO_EXAMPLE,
            "sources": [_UPLOAD_ID, "upl_01jaf3d1e2f3g4h5j6k7m8n9p1"],
            "ingest_run_id": _RUN_ID,
            "issues": [],
            "created_at": _TS,
            "ready_at": "2026-10-15T09:40:10Z",
        },
    )


class BlobQuery(_Request):
    """Which images (by sha256) a collection version of the dataset does not hold (v0.15).

    ``base_version``: ``None`` compares with the latest READY collection version; ``0``
    compares with nothing (every image is missing).
    """

    sha256: list[Sha256Hex] = Field(..., min_length=1, max_length=MAX_BLOB_QUERY)
    base_version: int | None = Field(None, ge=0)

    model_config = _examples({"sha256": ["ab" * 32, "cd" * 32], "base_version": None})

    @field_validator("sha256")
    @classmethod
    def _unique(cls, v: list[str]) -> list[str]:
        if dups := unique(v):
            raise ValueError(f"sha256 values must be unique: {dups[:5]}")
        return v


class BlobMissing(_Response):
    """The answer to :class:`BlobQuery` (v0.15). Upload only the ``missing`` images."""

    base_version: int | None = Field(
        ..., description="The version compared with (none: no base, every image is missing)"
    )
    missing: list[Sha256Hex] = Field(..., description="Missing digests, in query order")
    present: int = Field(..., ge=0)

    model_config = _examples({"base_version": 4, "missing": ["cd" * 32], "present": 1})


# ========================================================================================= specs


class SpecCreate(_Request):
    """Create a spec document with its first revision (YAML 1.2 or JSON text)."""

    yaml: str = Field(..., min_length=1, max_length=256 * 1024)
    message: str | None = Field(None, max_length=2000)

    model_config = _examples({"yaml": _E33_YAML_SHORT, "message": "first draft"})


class SpecRevisionCreate(_Request):
    """Add an immutable revision. ``parent_revision`` guards against lost updates (409)."""

    yaml: str = Field(..., min_length=1, max_length=256 * 1024)
    parent_revision: int = Field(..., ge=1)
    message: str | None = Field(None, max_length=2000)

    model_config = _examples({"yaml": _E33_YAML_SHORT, "parent_revision": 1, "message": "tune"})


class SpecRevision(_Response):
    """One immutable, canonically hashed revision. ``issues`` holds its static validation."""

    spec_id: Id
    tenant_id: TenantId
    project_id: TenantId
    revision: int = Field(..., ge=1)
    ref: str = Field(..., description="spec://project/name@rN")
    kind: DocumentKind
    hash: Sha256
    yaml: str
    document: dict[str, JsonValue]
    valid: bool
    issues: list[Issue] = Field(default_factory=list)
    parent_revision: int | None = None
    message: str | None = None
    created_at: AwareDatetime

    model_config = _examples(
        {
            "spec_id": _SPEC_ID,
            "tenant_id": "default",
            "project_id": "default",
            "revision": 2,
            "ref": "spec://default/eu-geo-mmm@r2",
            "kind": "ModelSpec",
            "hash": _SHA,
            "yaml": _E33_YAML_SHORT,
            "document": {"apiVersion": "mapi/v1", "kind": "ModelSpec"},
            "valid": True,
            "issues": [],
            "parent_revision": 1,
            "created_at": _TS,
        }
    )


class SpecDoc(_Response):
    """A named spec and its latest revision."""

    id: Id
    tenant_id: TenantId
    project_id: TenantId
    name: Slug
    kind: DocumentKind
    ref: str = Field(..., description="spec://project/name")
    latest_revision: int = Field(..., ge=1)
    latest: SpecRevision | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime

    model_config = _examples(
        {
            "id": _SPEC_ID,
            "tenant_id": "default",
            "project_id": "default",
            "name": "eu-geo-mmm",
            "kind": "ModelSpec",
            "ref": "spec://default/eu-geo-mmm",
            "latest_revision": 2,
            "created_at": _TS,
            "updated_at": _TS,
        }
    )


class ValidateRequest(_Request):
    """Synchronous static validation of a document (exactly one of ``yaml``/``document``).

    ``dataset`` overrides the dataset version whose stored schema is the raw input schema
    (default: the spec's own ``data.dataset`` reference, resolved now).
    """

    yaml: str | None = Field(None, min_length=1, max_length=256 * 1024)
    document: dict[str, JsonValue] | None = None
    dataset: str | None = Field(None, examples=["dataset://default/eu_media_daily@v3"])

    model_config = _examples({"yaml": _E33_YAML_SHORT})

    @model_validator(mode="after")
    def _one(self) -> ValidateRequest:
        if (self.yaml is None) == (self.document is None):
            raise ValueError("give exactly one of 'yaml' or 'document'")
        return self


class StageSchema(_Response):
    """The data schema after one pipeline step (``raw`` = after binding, before any step)."""

    name: str
    data_schema: DataSchema | None = Field(None, description="None when the effect is dynamic")
    split: bool = Field(False, description="The train/holdout split happens after this stage")

    model_config = _examples({"name": "weekly", "data_schema": _SCHEMA_EXAMPLE, "split": True})


class ValidateResponse(_Response):
    """Every problem at once, located by JSON pointers, plus per-stage schemas."""

    valid: bool
    kind: DocumentKind | None = None
    hash: Sha256 | None = None
    issues: list[Issue] = Field(default_factory=list)
    stages: list[StageSchema] = Field(default_factory=list)
    resolved: ResolvedSpec | None = None
    catalog_digest: Sha256 | None = None

    model_config = _examples(
        {
            "valid": False,
            "kind": "ModelSpec",
            "hash": _SHA,
            "issues": [
                {
                    "code": "LEAKAGE_RISK",
                    "severity": "error",
                    "pointer": "/pipeline/2",
                    "message": "stateful step 'scale_y' runs before the split",
                    "suggested_action": "move the split to after 'weekly'",
                }
            ],
            "stages": [{"name": "raw", "data_schema": _SCHEMA_EXAMPLE, "split": False}],
            "catalog_digest": "sha256:" + "cd" * 32,
        }
    )


# ========================================================================================== runs

RUN_CREATE_KINDS: Final = frozenset(
    {RunKind.FIT, RunKind.VALIDATE, RunKind.SCORE, RunKind.EVALUATE, RunKind.DERIVE, RunKind.RENDER}
)
"""Kinds accepted by ``POST /v1/runs`` in M1 (ingest runs are created by dataset versions)."""

_SPEC_KINDS = frozenset({RunKind.FIT, RunKind.VALIDATE})


class RunCreate(_Request):
    """Submit a run. Send an ``Idempotency-Key`` header: a retry with the same key and body
    returns the original run (200); the same key with a different body is 409
    ``IDEMPOTENCY_CONFLICT``. Keys are scoped to the project and kept for 24 h.

    * ``fit`` / ``validate`` (sandboxed dry-run): ``spec_id`` + ``revision``;
    * ``score``: ``model_version_id`` + ``request``;
    * ``evaluate`` / ``derive`` / ``render``: ``model_version_id`` (+ ``params``).
    """

    kind: RunKind
    spec_id: Id | None = None
    revision: int | None = Field(None, ge=1)
    model_version_id: Id | None = None
    request: ScoreRequest | None = None
    params: dict[str, JsonValue] = Field(default_factory=dict)
    resource_class: ResourceClass | None = None
    timeout: Duration | None = None
    labels: dict[LabelKey, LabelValue] = Field(default_factory=dict, max_length=64)
    experiment_id: Id | None = Field(
        None, description="Experiment of the new run (v0.14; not an archived one)"
    )

    model_config = _examples(
        {"kind": "fit", "spec_id": _SPEC_ID, "revision": 2, "resource_class": "M"},
        {
            "kind": "score",
            "model_version_id": "mv_01jaf3e1f2g3h4j5k6m7n8p9q0",
            "request": {
                "apiVersion": "mapi/v1",
                "kind": "ScoreRequest",
                "model": "model://default/eu-geo-mmm@v1",
                "mode": "forecast",
                "horizon": {"dim": "time", "periods": 8},
            },
        },
    )

    @model_validator(mode="after")
    def _shape(self) -> RunCreate:
        if self.kind not in RUN_CREATE_KINDS:
            raise ValueError(f"runs of kind {self.kind.value!r} cannot be created via POST /runs")
        has_spec = self.spec_id is not None or self.revision is not None
        if self.kind in _SPEC_KINDS:
            if self.spec_id is None or self.revision is None:
                raise ValueError(f"{self.kind.value} runs need spec_id and revision")
            if self.model_version_id is not None or self.request is not None:
                raise ValueError(f"{self.kind.value} runs take a spec, not a model version")
            return self
        if has_spec:
            raise ValueError(f"{self.kind.value} runs take a model_version_id, not a spec")
        if self.model_version_id is None:
            raise ValueError(f"{self.kind.value} runs need model_version_id")
        if (self.kind is RunKind.SCORE) != (self.request is not None):
            raise ValueError("'request' is required for score runs and only allowed for them")
        return self


class RunRetry(_Request):
    """``POST /runs/{id}:retry``: a *new* run from a failed one, optionally one class up."""

    resource_class: ResourceClass | None = None
    seed: int | None = Field(None, ge=0, lt=2**32)
    reason: str | None = Field(None, max_length=500)

    model_config = _examples({"resource_class": "L", "reason": "RESOURCE_EXHAUSTED at M"})


class ProgressSnapshot(_Response):
    """Latest coalesced progress (one upserted row per run)."""

    seq: int = Field(..., ge=0)
    phase: RunnerPhase
    fraction: float | None = Field(None, ge=0, le=1)
    message: str | None = None
    eta_seconds: float | None = Field(None, ge=0)
    chains: list[ChainProgress] = Field(default_factory=list)
    updated_at: AwareDatetime

    model_config = _examples(
        {
            "seq": 42,
            "phase": "sample",
            "fraction": 0.4,
            "message": "drawing samples",
            "eta_seconds": 95,
            "chains": [
                {"chain": 0, "draws_done": 400, "draws_total": 1000, "divergences": 0},
                {"chain": 1, "draws_done": 380, "draws_total": 1000, "divergences": 1},
            ],
            "updated_at": _TS,
        }
    )


class Run(_Response):
    """A unit of work and its lifecycle (see the state machine in ``mapi_spec.run``)."""

    id: Id
    tenant_id: TenantId
    project_id: TenantId
    kind: RunKind
    state: RunState
    failure_class: FailureClass | None = None
    problem: Problem | None = None
    attempt: int = Field(..., ge=1)
    spec_id: Id | None = None
    spec_revision: int | None = None
    spec_hash: Sha256 | None = None
    model_version_id: Id | None = None
    dataset_id: Id | None = None
    output_model_version_id: Id | None = Field(
        None, description="The model version a successful fit produced"
    )
    parent_run_id: Id | None = None
    retry_of: Id | None = None
    resource_class: ResourceClass
    timeout: Duration
    executor: str | None = None
    progress: ProgressSnapshot | None = None
    cost: RunCost = Field(default_factory=RunCost)
    labels: dict[str, str] = Field(default_factory=dict)
    name: str | None = Field(
        None, max_length=MAX_RUN_NAME_CHARS, description="Display name (v0.11)"
    )
    note: str | None = Field(
        None, max_length=MAX_RUN_NOTE_CHARS, description="Free-text note (untrusted text, v0.11)"
    )
    tags: dict[str, str] = Field(
        default_factory=dict, description="Mutable run tags (v0.11; labels stay create-only)"
    )
    experiment_id: Id | None = Field(None, description="Experiment of the run (v0.14)")
    columns: dict[str, float | str | None] | None = Field(
        None,
        description="Values of the requested `column` refs (list_runs only), keyed by "
        "RunRef.text()",
        exclude_if=lambda v: v is None,
    )
    created_at: AwareDatetime
    queued_at: AwareDatetime | None = None
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    updated_at: AwareDatetime

    model_config = _examples(
        {
            "id": _RUN_ID,
            "tenant_id": "default",
            "project_id": "default",
            "kind": "fit",
            "state": "running",
            "name": "weekly sales, adstock 4",
            "tags": {"team": "growth", "stage": "candidate"},
            "attempt": 1,
            "spec_id": _SPEC_ID,
            "spec_revision": 2,
            "spec_hash": _SHA,
            "resource_class": "M",
            "timeout": "45m",
            "executor": "local-process",
            "progress": ProgressSnapshot.model_json_schema()["examples"][0],
            "cost": {"estimated": True},
            "created_at": _TS,
            "queued_at": _TS,
            "started_at": "2026-10-15T09:30:05Z",
            "updated_at": "2026-10-15T09:31:00Z",
        },
        {
            "id": _RUN_ID,
            "tenant_id": "default",
            "project_id": "default",
            "kind": "fit",
            "state": "failed",
            "failure_class": "resource_exhausted",
            "problem": {
                "type": "urn:mapi:error:RESOURCE_EXHAUSTED",
                "title": "Run exhausted its resources",
                "status": 507,
                "code": "RESOURCE_EXHAUSTED",
                "detail": "the worker was killed (exit 137); retry at class L",
            },
            "attempt": 1,
            "resource_class": "M",
            "timeout": "45m",
            "created_at": _TS,
            "finished_at": "2026-10-15T09:40:00Z",
            "updated_at": "2026-10-15T09:40:00Z",
        },
    )


class RunEventView(_Response):
    """A persisted run event (``id`` is the SSE event id, increasing per run)."""

    id: int = Field(..., ge=1)
    run_id: Id
    attempt: int = Field(..., ge=1)
    seq: int = Field(..., ge=0)
    ts: AwareDatetime
    type: RunEventType
    payload: dict[str, JsonValue] = Field(default_factory=dict)

    model_config = _examples(
        {
            "id": 17,
            "run_id": _RUN_ID,
            "attempt": 1,
            "seq": 3,
            "ts": _TS,
            "type": "state",
            "payload": {"phase": "sample"},
        }
    )


class LogLine(_Response):
    """One captured line. ``line`` is untrusted text: render it as text only."""

    run_id: Id
    attempt: int = Field(..., ge=1)
    seq: int = Field(..., ge=0)
    ts: AwareDatetime
    stream: Literal["stdout", "stderr", "system", "user"]
    line: str = Field(..., max_length=4096)
    truncated: bool = False
    level: LogLevel | None = Field(None, description="Only on stream 'user' (v0.11)")
    fields: dict[str, LogFieldValue] | None = Field(
        None,
        description="Structured fields of a 'user' line (v0.11)",
        exclude_if=lambda v: v is None,
    )

    model_config = _examples(
        {
            "run_id": _RUN_ID,
            "attempt": 1,
            "seq": 120,
            "ts": _TS,
            "stream": "stderr",
            "line": "Sampling 4 chains for 400 tune and 1000 draw iterations",
        },
        {
            "run_id": _RUN_ID,
            "attempt": 1,
            "seq": 121,
            "ts": _TS,
            "stream": "user",
            "line": "grid point 3 failed: the model did not converge",
            "level": "warning",
            "fields": {"point": 3},
        },
    )


class SseEventName(StrEnum):
    """``event:`` names on ``GET /v1/runs/{id}/events`` (``text/event-stream``).

    ``snapshot`` (the full :class:`Run`, no id) is sent first on every connection; run-event
    types carry ``id:`` = :attr:`RunEventView.id`; ``tracking`` (a :class:`TrackingFrame`, no
    id, v0.11) tells that metric series, params or tags changed; ``end`` is sent once the run
    is terminal, then the server closes the stream. The ``metrics``, ``params`` and ``tags``
    run events are not stored as events, so they have no frame name of their own.
    """

    SNAPSHOT = "snapshot"
    STATE = "state"
    PROGRESS = "progress"
    LOG = "log"
    DIAGNOSTIC = "diagnostic"
    WARNING = "warning"
    CHECKPOINT = "checkpoint"
    METRIC = "metric"
    COMPLETE = "complete"
    ERROR = "error"
    TRACKING = "tracking"
    END = "end"


def encode_sse(
    event: SseEventName | str,
    data: BaseModel | dict[str, Any],
    *,
    id: int | str | None = None,
    retry_ms: int | None = None,
) -> str:
    """Serialise one SSE frame (``data`` is single-line compact JSON)."""
    name = SseEventName(event).value
    body = (
        data.model_dump_json(by_alias=True) if isinstance(data, BaseModel) else _compact_json(data)
    )
    lines = []
    if id is not None:
        text = str(id)
        if "\n" in text or "\r" in text:
            raise ValueError("SSE ids must be single-line")
        lines.append(f"id: {text}")
    if retry_ms is not None:
        lines.append(f"retry: {int(retry_ms)}")
    lines.append(f"event: {name}")
    lines.append(f"data: {body}")
    return "\n".join(lines) + "\n\n"


def _compact_json(data: dict[str, Any]) -> str:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False, default=str)


def parse_last_event_id(value: str | None) -> int | None:
    """Parse a ``Last-Event-ID`` header; anything but a positive integer means "from start"."""
    if value is None or not value.strip().isdigit():
        return None
    n = int(value.strip())
    return n if n > 0 else None


def check_idempotency_key(value: str) -> str:
    """Validate an ``Idempotency-Key`` header value (raises ``ValueError``)."""
    if not IDEMPOTENCY_KEY_RE.match(value):
        raise ValueError("Idempotency-Key must be 1-255 printable ASCII characters")
    return value


def loc_to_pointer(loc: tuple[str | int, ...] | list[str | int]) -> str:
    """Turn a request-validation location (``("body", "kind")``) into an RFC 6901 pointer
    (``/body/kind``) for ``Issue.pointer`` in 422 ``SCHEMA_INVALID`` problems."""
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in loc)


_WAIT_RE = re.compile(r"(?:^|[,;\s])wait\s*=\s*(\d{1,6})(?=$|[,;\s])", re.IGNORECASE)


def parse_prefer_wait(value: str | None) -> int | None:
    """``Prefer: wait=N`` (RFC 7240) capped at :data:`MAX_PREFER_WAIT_SECONDS`; else ``None``."""
    if not value:
        return None
    m = _WAIT_RE.search(value)
    if m is None:
        return None
    return min(int(m.group(1)), MAX_PREFER_WAIT_SECONDS)


# ======================================================================================== models


class Lineage(_Response):
    """Everything a model version came from (plan §8.6)."""

    run_id: Id
    attempt: int = Field(..., ge=1)
    spec_hash: Sha256
    dataset_sha: Sha256 | None = None
    side_tables: dict[str, Sha256] = Field(default_factory=dict)
    plugin: str | None = Field(None, examples=["mmm.bayesian@1.3.2"])
    base_image: str | None = None
    overlay_hash: Sha256 | None = None
    catalog_digest: Sha256 | None = None
    seed: int | None = None
    engine: str | None = None
    executor: str | None = None
    resource_class: ResourceClass | None = None
    lib_versions: dict[str, str] = Field(default_factory=dict)
    evaluation_of: Id | None = Field(
        None, description="evaluate_then_refit: the evaluation model version this refit pairs"
    )
    overlays: list[OverlayPin] = Field(
        default_factory=list,
        max_length=8,
        description="v0.19: the uploaded plugin versions the run used (from the control "
        "plane's runs.overlays; overlay_hash is deprecated and always null for new rows)",
        exclude_if=lambda v: not v,
    )

    model_config = _examples(
        {
            "run_id": _RUN_ID,
            "attempt": 1,
            "spec_hash": _SHA,
            "dataset_sha": "sha256:" + "ef" * 32,
            "plugin": "mmm.bayesian@1.3.2",
            "base_image": "base-bayes@2026.10",
            "seed": 20261014,
            "engine": "nutpie",
            "executor": "local-process",
            "resource_class": "M",
            "lib_versions": {"pymc": "5.25.1"},
        }
    )


class Model(_Response):
    """A registry entry grouping the versions fitted from one spec name."""

    id: Id
    tenant_id: TenantId
    project_id: TenantId
    name: Slug
    ref: str = Field(..., description="model://project/name (append @vN or @latest)")
    latest_version: int | None = Field(None, ge=1)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    model_config = _examples(
        {
            "id": _MODEL_ID,
            "tenant_id": "default",
            "project_id": "default",
            "name": "eu-geo-mmm",
            "ref": "model://default/eu-geo-mmm",
            "latest_version": 1,
            "created_at": _TS,
            "updated_at": _TS,
        }
    )


class ModelVersion(_Response):
    """A verified bundle: signed manifest, diagnostics, scorecard, lineage and metrics."""

    id: Id
    model_id: Id
    tenant_id: TenantId
    project_id: TenantId
    version: int = Field(..., ge=1)
    ref: str = Field(..., description="model://project/name@vN")
    status: Literal["ready", "partial"]
    run_id: Id
    spec_hash: Sha256
    manifest: BundleManifest
    capabilities: Capabilities | None = None
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    scorecard: Scorecard | None = None
    lineage: Lineage
    metrics: dict[MetricName, float] = Field(default_factory=dict)
    artifacts: list[ObjectRef] = Field(default_factory=list)
    created_at: AwareDatetime

    model_config = _examples(
        {
            "id": "mv_01jaf3e1f2g3h4j5k6m7n8p9q0",
            "model_id": _MODEL_ID,
            "tenant_id": "default",
            "project_id": "default",
            "version": 1,
            "ref": "model://default/eu-geo-mmm@v1",
            "status": "ready",
            "run_id": _RUN_ID,
            "spec_hash": _SHA,
            "manifest": BundleManifest.model_json_schema()["examples"][0],
            "diagnostics": [
                {
                    "code": "RHAT_OK",
                    "severity": "info",
                    "metric": "r_hat_max",
                    "value": 1.004,
                    "threshold": 1.01,
                    "message_expert": "max r-hat 1.004",
                    "message_plain": "All chains converged to the same answer.",
                }
            ],
            "scorecard": Scorecard.model_json_schema()["examples"][0],
            "lineage": Lineage.model_json_schema()["examples"][0],
            "metrics": {"mape": 0.14, "coverage_90": 0.88},
            "artifacts": [
                {"name": "bundle.zarr.zip", "size": 2097152, "content_type": "application/zip"}
            ],
            "created_at": _TS,
        }
    )


class ScoreInline(_Request):
    """Values typed in rather than uploaded: small XrJSON datasets (up to 5 MB each) under
    the spec's canonical names, checked against the version's input contract
    (``GET …/inputs``) and stored as run inputs, as an endpoint's inline payloads are."""

    data: XrJsonDataset | None = None
    scenario: XrJsonDataset | None = None

    model_config = _examples(
        {
            "data": {
                "coords": {
                    "market": {"dims": ["market"], "data": ["de"]},
                    "time": {"dims": ["time"], "data": ["2026-01-04", "2026-01-11"]},
                },
                "data_vars": {
                    "spend": {"dims": ["market", "time"], "data": [[1200.0, 1350.0]]},
                },
            }
        }
    )


class ScoreCall(_Request):
    """Body of ``POST /v1/models/{model_id}/versions/{version}:score``.

    Send ``Prefer: wait=N`` (N ≤ 60) to wait for the result: the response is 200 with
    outputs if the run finished in time, else 202 with the run (poll it or follow its SSE).
    ``inline`` carries ``data``/``scenario`` typed in instead of named as datasets; the
    request then names neither.
    """

    request: ScoreRequest
    inline: ScoreInline | None = None
    resource_class: ResourceClass | None = None
    timeout: Duration | None = None
    labels: dict[LabelKey, LabelValue] = Field(default_factory=dict, max_length=64)

    @model_validator(mode="after")
    def _inline(self) -> ScoreCall:
        if self.inline is None:
            return self
        for name in ("data", "scenario"):
            if getattr(self.inline, name) is not None and getattr(self.request, name) is not None:
                raise ValueError(f"{name} is both inline and a dataset reference: send one")
        if self.request.mode in ("filter", "evaluate") and self.inline.data is not None:
            raise ValueError(
                f"mode {self.request.mode!r} needs data as a dataset:// reference (upload it)"
            )
        return self

    model_config = _examples(
        {
            "request": {
                "apiVersion": "mapi/v1",
                "kind": "ScoreRequest",
                "model": "model://default/eu-geo-mmm@v1",
                "mode": "forecast",
                "horizon": {"dim": "time", "periods": 8},
                "output": {"kind": "expected", "summary": ["mean", "hdi_90"]},
            }
        }
    )


SCORE_SUMMARY_OUTPUT: Final = "summary.json"
"""The score run output holding :class:`ScoreSummary` (plain JSON, read by the API)."""
SCORE_SUMMARY_MAX_CELLS: Final = 100_000
"""Cells a :class:`ScoreSummary` carries at most; larger results set ``truncated``."""
SCORE_SUMMARY_MAX_BYTES: Final = 8 * 1024 * 1024
"""The largest ``summary.json`` the API inlines in a :class:`ScoreCallResult`."""

SummaryCell = str | int | float | bool | None


class ScoreSummaryTable(_Response):
    """One output variable's summary as a table: the coordinate columns (one per dim), then
    one column per statistic (``mean``, ``hdi_90_lower``, ...). Dates are ISO text.
    ``period``: the variable is a circular output (``OutputDecl.circular``), summarised on the
    circle (see the field). ``dims`` and ``time_dim`` say which columns are coordinates and
    which one is time; a server that predates them leaves both out. ``plots``: the recipe ids
    of the run's rendered plots (``plots.json``) that draw this variable, so a client can show
    them next to the table."""

    variable: str = Field(..., max_length=256)
    columns: list[str] = Field(..., max_length=256)
    rows: list[list[SummaryCell]]
    dims: list[str] | None = Field(
        None,
        max_length=64,
        description="The coordinate columns (the leading columns); the rest are statistics",
        exclude_if=lambda v: v is None,
    )
    time_dim: str | None = Field(
        None,
        max_length=256,
        description="The dim that is time, when there is one",
        exclude_if=lambda v: v is None,
    )
    period: float | None = Field(
        None,
        gt=0,
        description="Set for a circular output (an angle that wraps at one turn, in the "
        "output's units): the statistics are on the circle. `mean` is the circular mean, the "
        "intervals are centred on it, and every value is in [0, period). An interval with "
        "lower > upper crosses the seam (from 350 to 10 degrees)",
        exclude_if=lambda v: v is None,
    )
    plots: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_.\-]{1,128}$")]] | None = Field(
        None,
        max_length=16,
        description="Recipe ids of the run's plots that draw this output (sci.area_map, "
        "core.roc_pr, ...)",
        exclude_if=lambda v: v is None,
    )

    model_config = _examples(
        {
            "variable": "revenue",
            "columns": ["geo", "time", "mean", "hdi_90_lower", "hdi_90_upper"],
            "rows": [["de", "2026-01-05", 1520.4, 1402.1, 1633.9]],
            "dims": ["geo", "time"],
            "time_dim": "time",
        }
    )


class ScoreSummary(_Response):
    """The requested summary of a score run as plain tables (``summary.json``), inlined in
    :class:`ScoreCallResult` so spreadsheets, BI tools and curl callers get numbers without
    zarr or Arrow. ``truncated``: more than :data:`SCORE_SUMMARY_MAX_CELLS` cells (use the
    ``score.zarr.zip`` output for everything). ``conditioning`` (forecasts): what the
    forecast was conditioned on - the end of the fitted history and the actuals the request
    supplied (:mod:`mapi_spec.actuals`); ``actuals`` holds those values next to the
    predictions they compare with."""

    tables: list[ScoreSummaryTable] = Field(default_factory=list, max_length=1000)
    truncated: bool = False
    conditioning: ForecastConditioning | None = None
    actuals: list[ScoreSummaryTable] = Field(
        default_factory=list,
        max_length=16,
        description="Forecasts with actuals: the actuals the request supplied, as tables named "
        "after the prediction variable they compare with (its coordinate columns, then "
        "`actual`), in the output's names and original units. Predictions on those periods "
        "are one-step-ahead: what the model expected before seeing each actual",
    )

    model_config = _examples(
        {
            "tables": [
                {
                    "variable": "revenue",
                    "columns": ["geo", "time", "mean", "hdi_90_lower", "hdi_90_upper"],
                    "rows": [["de", "2026-01-05", 1520.4, 1402.1, 1633.9]],
                }
            ],
            "truncated": False,
        },
        {
            "tables": [
                {
                    "variable": "y_hat",
                    "columns": ["t", "median", "q5", "q95"],
                    "rows": [
                        ["1961-01-01", 447.2, 424.9, 469.5],
                        ["1961-04-01", 461.8, 431.0, 492.6],
                    ],
                }
            ],
            "truncated": False,
            "conditioning": ForecastConditioning.model_json_schema()["examples"][0],
        },
    )


class ScoreCallResult(_Response):
    """``done`` with output links (200), or the still-running run (202). ``summary`` is the
    requested summary (mean and HDI by default) inline, once the run succeeded."""

    done: bool
    run: Run
    outputs: list[ArtifactLink] = Field(default_factory=list)
    summary: ScoreSummary | None = None

    model_config = _examples(
        {
            "done": True,
            "run": {
                **Run.model_json_schema()["examples"][0],
                "kind": "score",
                "state": "succeeded",
                "progress": None,
            },
            "outputs": [ArtifactLink.model_json_schema()["examples"][0]],
        }
    )


# ========================================================================================= plots


class PlotListItem(_Response):
    """A plot available for a model version; fetch the sanitized :class:`PlotSpec` at href."""

    id: str = Field(..., pattern=r"^[A-Za-z0-9_.\-]{1,128}$")
    title: str = Field(..., max_length=300)
    kind: Literal["vega-lite", "plotly"]
    persona: Literal["guided", "expert", "both"] = "both"
    recipe: str | None = Field(None, max_length=128)
    caption_plain: str | None = Field(None, max_length=4000)
    href: str

    model_config = _examples(
        {
            "id": "core.ppc_fan",
            "title": "Posterior predictive fan",
            "kind": "vega-lite",
            "persona": "both",
            "recipe": "core.ppc_fan@1.0.0",
            "href": "/v1/models/mdl_01/versions/1/plots/core.ppc_fan",
        }
    )


class PlotValidateResponse(_Response):
    """Result of ``POST /v1/plots:validate`` (the server-side plot sanitizer)."""

    valid: bool
    issues: list[Issue] = Field(default_factory=list)
    sanitized: PlotSpec | None = None

    model_config = _examples(
        {
            "valid": False,
            "issues": [
                {
                    "code": "PLOT_UNSAFE",
                    "pointer": "/spec/data/url",
                    "message": "URL data sources are not allowed",
                }
            ],
        }
    )


# ======================================================================================= catalog


class CatalogResponse(_Response):
    """The static catalog the control plane validates against (no plugin code involved)."""

    digest: Sha256
    models: list[ModelCatalogEntry] = Field(default_factory=list)
    steps: list[StepCatalogEntry] = Field(default_factory=list)
    plots: list[PlotCatalogEntry] = Field(default_factory=list)
    generated_at: AwareDatetime | None = None

    model_config = _examples(
        {
            "digest": "sha256:" + "cd" * 32,
            "steps": [
                {
                    "id": "core.log1p",
                    "version": "1.0.0",
                    "kind": "value",
                    "stateful": False,
                    "invertible": True,
                }
            ],
            "plots": [{"id": "core.ppc_fan", "title": "PPC fan"}],
            "models": [],
        }
    )

    @field_validator("models", "steps", "plots", mode="before")
    @classmethod
    def _list(cls, v: Any) -> Any:
        return [] if v is None else v


# ===================================================================================== endpoints


@dataclass(frozen=True, slots=True)
class EndpointDecl:
    """One row of an endpoint table (used to test the server routes and the docs).

    ``response`` names a DTO (``Page[X]`` for lists); ``None`` means no JSON body
    (``204``, ``302``) or a server-defined body (``/internal/events``)."""

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    operation_id: str
    summary: str
    response: str | None
    success: int
    request: str | None = None
    errors: tuple[ErrorCode, ...] = ()
    headers: tuple[str, ...] = ()
    paginated: bool = False
    streaming: bool = False
    query: tuple[str, ...] = field(default=())


_E = ErrorCode
_NF = (_E.NOT_FOUND,)
_BODY = (_E.SCHEMA_INVALID,)
_PAGE = ("limit", "cursor")

M1_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    EndpointDecl("GET", "/healthz", "health", "Process liveness", "Health", 200),
    EndpointDecl("GET", "/readyz", "ready", "Dependencies reachable (503 if not)", "Health", 200),
    # identity / catalog
    EndpointDecl(
        "GET", "/v1/projects", "list_projects", "List projects", "Page[Project]", 200,
        paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/projects/{project_id}", "get_project", "Get a project", "Project", 200,
        errors=_NF,
    ),
    EndpointDecl("GET", "/v1/catalog", "get_catalog", "Full catalog", "CatalogResponse", 200),
    EndpointDecl(
        "GET", "/v1/catalog/models", "list_catalog_models", "Model plugins",
        "Page[ModelCatalogEntry]", 200, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/catalog/models/{model_id}/{version}", "get_catalog_model",
        "One model plugin version (manifest, sanitized schemas)", "ModelCatalogEntry", 200,
        errors=_NF,
    ),
    EndpointDecl(
        "GET", "/v1/catalog/steps", "list_catalog_steps", "Steps", "Page[StepCatalogEntry]",
        200, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/catalog/plots", "list_catalog_plots", "Plot recipes",
        "Page[PlotCatalogEntry]", 200, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/catalog/plots/{plot_id}/{version}/example", "get_catalog_plot_example",
        "A plot recipe rendered on synthetic example data", "PlotSpec", 200, errors=_NF,
    ),
    EndpointDecl(
        "GET", "/v1/schemas/{name}", "get_schema", "Exported JSON Schema (e.g. modelspec.json)",
        None, 200, errors=_NF,
    ),
    # datasets
    EndpointDecl(
        "POST", "/v1/datasets", "create_dataset", "Create a dataset", "Dataset", 201,
        request="DatasetCreate", errors=(*_BODY, _E.CONFLICT),
    ),
    EndpointDecl(
        "GET", "/v1/datasets", "list_datasets", "List datasets", "Page[Dataset]", 200,
        paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/datasets/{dataset_id}", "get_dataset", "Get a dataset", "Dataset", 200,
        errors=_NF,
    ),
    EndpointDecl(
        "POST", "/v1/datasets/{dataset_id}/uploads", "create_upload",
        "Signed PUT URL into quarantine", "UploadSession", 201, request="UploadCreate",
        errors=(*_BODY, *_NF, _E.PAYLOAD_TOO_LARGE, _E.QUOTA_EXCEEDED),
    ),
    EndpointDecl(
        "POST", "/v1/datasets/{dataset_id}/versions", "create_dataset_version",
        "Ingest an upload as a new version (starts an ingest run)", "DatasetVersion", 202,
        request="DatasetVersionCreate",
        errors=(*_BODY, *_NF, _E.CONFLICT, _E.CAPABILITY_UNSUPPORTED, _E.PAYLOAD_TOO_LARGE),
        headers=("Idempotency-Key",),
    ),
    EndpointDecl(
        "GET", "/v1/datasets/{dataset_id}/versions", "list_dataset_versions",
        "List versions", "Page[DatasetVersion]", 200, errors=_NF, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/datasets/{dataset_id}/versions/{version}", "get_dataset_version",
        "Schema, summary, profile and preview refs", "DatasetVersion", 200, errors=_NF,
    ),
    EndpointDecl(
        "GET", "/v1/datasets/{dataset_id}/versions/{version}/artifacts/{name}",
        "get_dataset_artifact", "Signed URL for data.zarr.zip / preview / profile / schema",
        "ArtifactLink", 200, errors=_NF,
    ),
    # specs
    EndpointDecl(
        "POST", "/v1/specs:validate", "validate_spec",
        "Synchronous static validation (issues at JSON pointers, per-stage schemas)",
        "ValidateResponse", 200, request="ValidateRequest",
        errors=(_E.SPEC_PARSE_ERROR, _E.PAYLOAD_TOO_LARGE, _E.SCHEMA_INVALID),
    ),
    EndpointDecl(
        "POST", "/v1/specs", "create_spec", "Create a spec with revision 1", "SpecDoc", 201,
        request="SpecCreate",
        errors=(_E.SPEC_PARSE_ERROR, _E.PAYLOAD_TOO_LARGE, _E.SCHEMA_INVALID, _E.CONFLICT),
    ),
    EndpointDecl(
        "GET", "/v1/specs", "list_specs", "List specs", "Page[SpecDoc]", 200,
        paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/specs/{spec_id}", "get_spec", "Get a spec", "SpecDoc", 200, errors=_NF,
    ),
    EndpointDecl(
        "POST", "/v1/specs/{spec_id}/revisions", "create_spec_revision",
        "Add an immutable revision (409 if parent_revision is stale)", "SpecRevision", 201,
        request="SpecRevisionCreate",
        errors=(*_NF, _E.SPEC_PARSE_ERROR, _E.PAYLOAD_TOO_LARGE, _E.SCHEMA_INVALID, _E.CONFLICT),
    ),
    EndpointDecl(
        "GET", "/v1/specs/{spec_id}/revisions", "list_spec_revisions", "List revisions",
        "Page[SpecRevision]", 200, errors=_NF, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/specs/{spec_id}/revisions/{revision}", "get_spec_revision",
        "Get one revision", "SpecRevision", 200, errors=_NF,
    ),
    EndpointDecl(
        "POST", "/v1/specs/{spec_id}/revisions/{revision}:dry-run", "dry_run_spec",
        "Sandboxed dry-run (a 'validate' run)", "Run", 202, errors=(*_NF, _E.QUOTA_EXCEEDED),
        headers=("Idempotency-Key",),
    ),
    # runs
    EndpointDecl(
        "POST", "/v1/runs", "create_run", "Submit a run (200 on idempotent replay)", "Run", 201,
        request="RunCreate",
        errors=(*_BODY, *_NF, _E.IDEMPOTENCY_CONFLICT, _E.QUOTA_EXCEEDED, _E.MODE_NOT_SUPPORTED,
                _E.LEAKAGE_RISK, _E.UNSEEN_LEVELS, _E.COORD_NOT_ALLOWED, _E.HORIZON_EXCEEDS_FIT,
                _E.MISSING_FUTURE_COVARIATE, _E.RECURSIVE_UNSUPPORTED, _E.ACTUALS_NOT_SUPPORTED,
                _E.ACTUALS_INVALID),
        headers=("Idempotency-Key",),
    ),
    EndpointDecl(
        "GET", "/v1/runs", "list_runs",
        "List runs (filters: kind, state, spec, parent, experiment, name, tags, metric/param "
        "search)",
        "Page[Run]", 200, errors=_BODY, paginated=True,
        query=(*_PAGE, "kind", "state", "spec_id", "parent_run_id", "name", "tag", "filter",
               "order_by", "column", "experiment_id"),
    ),
    EndpointDecl("GET", "/v1/runs/{run_id}", "get_run", "Get a run", "Run", 200, errors=_NF),
    EndpointDecl(
        "GET", "/v1/runs/{run_id}/events", "run_events",
        "SSE stream (Accept: text/event-stream) or JSON page of persisted events",
        "Page[RunEventView]", 200, errors=_NF, headers=("Last-Event-ID",), paginated=True,
        streaming=True, query=("after", "limit"),
    ),
    EndpointDecl(
        "GET", "/v1/runs/{run_id}/logs", "run_logs", "Captured log lines (untrusted text)",
        "Page[LogLine]", 200, errors=_NF, paginated=True,
        query=(*_PAGE, "attempt", "stream", "level", "include_user"),
    ),
    EndpointDecl(
        "GET", "/v1/runs/{run_id}/plots", "list_run_plots",
        "Sanitized plots a finished run rendered (score/evaluate fans, counterfactuals)",
        "Page[PlotSpec]", 200, errors=(*_NF, _E.INTEGRITY_FAILURE), paginated=True,
        query=_PAGE,
    ),
    EndpointDecl(
        "POST", "/v1/runs/{run_id}:cancel", "cancel_run", "Request cancellation (idempotent)",
        "Run", 202, errors=(*_NF, _E.CONFLICT),
    ),
    EndpointDecl(
        "POST", "/v1/runs/{run_id}:resume", "resume_run", "Resume a PARTIAL run", "Run", 202,
        errors=(*_NF, _E.CONFLICT),
    ),
    EndpointDecl(
        "POST", "/v1/runs/{run_id}:retry", "retry_run", "New run from a failed one", "Run", 201,
        request="RunRetry", errors=(*_BODY, *_NF, _E.CONFLICT), headers=("Idempotency-Key",),
    ),
    # models
    EndpointDecl(
        "GET", "/v1/models", "list_models", "List models", "Page[Model]", 200,
        paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/models/{model_id}", "get_model", "Get a model", "Model", 200, errors=_NF,
    ),
    EndpointDecl(
        "GET", "/v1/models/{model_id}/versions", "list_model_versions", "List versions",
        "Page[ModelVersion]", 200, errors=_NF, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/models/{model_id}/versions/{version}", "get_model_version",
        "Signed manifest, diagnostics, scorecard, lineage, metrics", "ModelVersion", 200,
        errors=_NF,
    ),
    EndpointDecl(
        "GET", "/v1/models/{model_id}/versions/{version}/artifacts/{name}",
        "get_model_artifact", "Signed URL for a bundle object or ui/ view (name may contain /)",
        "ArtifactLink", 200, errors=(*_NF, _E.INTEGRITY_FAILURE),
    ),
    EndpointDecl(
        "POST", "/v1/models/{model_id}/versions/{version}:score", "score_model",
        "Score with replayed preprocessing (Prefer: wait=N → 200 if done, else 202)",
        "ScoreCallResult", 200, request="ScoreCall",
        errors=(*_BODY, *_NF, _E.MODE_NOT_SUPPORTED, _E.UNSEEN_LEVELS, _E.COORD_NOT_ALLOWED,
                _E.HORIZON_EXCEEDS_FIT, _E.MISSING_FUTURE_COVARIATE,
                _E.NON_CONTIGUOUS_EXTENSION, _E.CAPABILITY_UNSUPPORTED,
                _E.RECURSIVE_UNSUPPORTED, _E.QUOTA_EXCEEDED, _E.ACTUALS_NOT_SUPPORTED,
                _E.ACTUALS_INVALID, _E.PAYLOAD_TOO_LARGE),
        headers=("Prefer", "Idempotency-Key"),
    ),
    EndpointDecl(
        "GET", "/v1/models/{model_id}/versions/{version}/inputs", "get_model_inputs",
        "What a score call can send: the input contract, the fitted coordinates and the input "
        "table", "ModelInputSchema", 200, errors=(*_NF, _E.CAPABILITY_UNSUPPORTED),
        query=("periods",),
    ),
    # plots
    EndpointDecl(
        "GET", "/v1/models/{model_id}/versions/{version}/plots", "list_plots",
        "Plots of a model version", "Page[PlotListItem]", 200, errors=_NF, paginated=True,
        query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/models/{model_id}/versions/{version}/plots/{plot_id}", "get_plot",
        "A sanitized PlotSpec (render it in the plot sandbox origin)", "PlotSpec", 200,
        errors=_NF,
    ),
    EndpointDecl(
        "POST", "/v1/plots:validate", "validate_plot", "Run the plot sanitizer",
        "PlotValidateResponse", 200, request="PlotSpec", errors=_BODY,
    ),
)  # fmt: skip
"""The M1 endpoint table. ``request``/``response`` name DTOs in this module."""


# ================================================================================ M2: identity
#
# Multi-tenant additions (v0.3). Tenant-level resources live under /v1/tenants/{tenant_id};
# project-scoped resources (every M1 resource, tokens, usage) act in the project selected by
# the X-Mapi-Project header (see mapi_spec.tenancy.resolve_project_scope); operator
# endpoints live under /v1/admin; the browser session (BFF) under /auth.

_USR = "usr_01jaf3a9b8c7d6e5f4g3h2j1k0"
_EMAIL_RE = r"^[^@\s]{1,64}@[^@\s]{1,255}$"


class MeProject(_Response):
    """A project the caller can act in, with the caller's effective role there."""

    tenant_id: TenantId
    project_id: TenantId
    name: str
    role: ProjectRole

    model_config = _examples(
        {"tenant_id": "acme", "project_id": "growth", "name": "Growth", "role": "runner"}
    )


class ClientTenant(_Response):
    """The tenant as a caller whose every grant there is the ``client`` role sees it (v0.16):
    its id, name and status only. The trust tier, residency and the operator's status
    reason are the tenant's own business."""

    id: TenantId
    name: str = Field(..., min_length=1, max_length=200)
    status: TenantStatus = TenantStatus.ACTIVE

    model_config = _examples({"id": "acme", "name": "Acme Retail", "status": "active"})


class MeTenant(_Response):
    """A tenant the caller belongs to; ``role`` is the tenant-wide role (``None`` when the
    caller only has project memberships). ``tenant`` is a :class:`ClientTenant` when every
    grant of the caller in the tenant is the ``client`` role."""

    tenant: Tenant | ClientTenant
    role: ProjectRole | None = None
    projects: list[MeProject] = Field(default_factory=list)

    model_config = _examples(
        {
            "tenant": Tenant.model_json_schema()["examples"][0],
            "role": None,
            "projects": [MeProject.model_json_schema()["examples"][0]],
        }
    )


class Me(_Response):
    """``GET /v1/me``: who the caller is and where they may act.

    For a token, ``tenants`` holds exactly the token's project and ``token`` the token
    itself (its scopes narrow every role shown here).
    """

    principal: Principal
    auth: Literal["session", "token", "service"]
    operator: bool = False
    tenants: list[MeTenant] = Field(default_factory=list)
    token: ApiToken | None = None
    # v0.19: whether this deployment accepts uploaded code at all, and whether it runs it on
    # local-process because the dev-only MAPI_DEV_ALLOW_LOCAL_UNTRUSTED flag is set (the web
    # then shows a dev banner: that isolation is a process, not a sandbox)
    plugins_enabled: bool = True
    dev_untrusted_code: bool = False
    # v0.19: the operator paused uploaded code (kill switch "Allow uploaded code to run" off):
    # checks of uploads stay queued, and the web and the CLI say "Paused by the platform"
    plugins_paused: bool = False

    model_config = _examples(
        {
            "principal": {
                "kind": "user",
                "id": _USR,
                "issuer": "https://accounts.google.com",
                "subject": "110169484474386276334",
                "email": "ana@acme.example",
                "email_verified": True,
                "name": "Ana Analyst",
            },
            "auth": "session",
            "operator": False,
            "tenants": [MeTenant.model_json_schema()["examples"][0]],
        }
    )


class TenantCreate(_Request):
    """``POST /v1/admin/tenants`` (operators). ``initial_admin_email`` is invited as tenant
    admin; the invitation is claimed at first login with that verified e-mail."""

    id: TenantId
    name: str = Field(..., min_length=1, max_length=200)
    trust_tier: TrustTier = TrustTier.VERIFIED
    data_residency: ResidencyRegion = DEFAULT_RESIDENCY
    initial_admin_email: str | None = Field(None, max_length=320, pattern=_EMAIL_RE)

    model_config = _examples(
        {
            "id": "acme",
            "name": "Acme Retail",
            "trust_tier": "verified",
            "data_residency": "eu",
            "initial_admin_email": "it@acme.example",
        }
    )


class TenantUpdate(_Request):
    """``PATCH /v1/tenants/{tenant_id}`` (tenant admins): the display name only."""

    name: str = Field(..., min_length=1, max_length=200)

    model_config = _examples({"name": "Acme Retail Group"})


class TenantAdminUpdate(_Request):
    """``PATCH /v1/admin/tenants/{tenant_id}`` (operators). Changing ``data_residency`` only
    affects where *new* runs are placed; moving stored data is a separate procedure."""

    name: str | None = Field(None, min_length=1, max_length=200)
    trust_tier: TrustTier | None = None
    status: TenantStatus | None = None
    status_reason: str | None = Field(None, max_length=500)
    data_residency: ResidencyRegion | None = None

    model_config = _examples(
        {"status": "suspended", "status_reason": "payment overdue"},
        {"trust_tier": "internal"},
    )

    @model_validator(mode="after")
    def _some(self) -> TenantAdminUpdate:
        if not self.model_fields_set:
            raise ValueError("give at least one field to change")
        if (
            self.status is not None
            and self.status is not TenantStatus.ACTIVE
            and not self.status_reason
        ):
            raise ValueError("suspending or deleting a tenant needs a status_reason")
        return self


class ProjectCreate(_Request):
    """``POST /v1/tenants/{tenant_id}/projects`` (tenant admins)."""

    id: TenantId
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(None, max_length=4000)
    guided_locked: bool | None = Field(
        None, description="M3: show only Guided mode to non-admins (default: not locked)"
    )

    model_config = _examples(
        {"id": "growth", "name": "Growth", "description": "EU media mix models"}
    )


class ProjectUpdate(_Request):
    """``PATCH /v1/tenants/{tenant_id}/projects/{project_id}`` (project admins)."""

    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = Field(None, max_length=4000)
    guided_locked: bool | None = Field(
        None, description="M3: persona lock (audited as project.guided_lock)"
    )
    assistant_data: AssistantData | None = Field(
        None,
        description="v0.24: what the assistant may send to the model provider about this "
        "project: off (catalog text and the person's own words only), summaries (also names, "
        "schema, metrics, scorecard, problems and captions) or details (also column "
        "profiles, the end of a run log and spec text). Never raw rows",
    )

    model_config = _examples(
        {"description": "EU and UK media mix models"},
        {"guided_locked": True},
        {"assistant_data": "summaries"},
    )

    @model_validator(mode="after")
    def _some(self) -> ProjectUpdate:
        if not self.model_fields_set:
            raise ValueError("give at least one field to change")
        return self


class MembershipCreate(_Request):
    """Add a member (tenant-wide or to one project, by path). Give a known ``principal_id``
    or an ``email`` to invite (claimed at first login with that verified e-mail)."""

    principal_id: Id | None = Field(None, pattern=r"^(?:usr|sa)_[0-9a-z]{26}$")
    email: str | None = Field(None, max_length=320, pattern=_EMAIL_RE)
    role: ProjectRole
    capabilities: list[Capability] = Field(
        default_factory=list,
        description="M3.5: e.g. reviewer (approves model validations)",
        exclude_if=lambda v: not v,
    )

    model_config = _examples(
        {"email": "ana@acme.example", "role": "runner"},
        {"principal_id": _USR, "role": "viewer"},
    )

    @model_validator(mode="after")
    def _one(self) -> MembershipCreate:
        if (self.principal_id is None) == (self.email is None):
            raise ValueError("give exactly one of 'principal_id' or 'email'")
        return self


class MembershipUpdate(_Request):
    """Change a member's role (the last admin of a tenant or project cannot be demoted)
    and, from M3.5, their capabilities (``reviewer``)."""

    role: ProjectRole | None = None
    capabilities: list[Capability] | None = None

    model_config = _examples({"role": "editor"}, {"capabilities": ["reviewer"]})

    @model_validator(mode="after")
    def _some(self) -> MembershipUpdate:
        if self.role is None and self.capabilities is None:
            raise ValueError("give a role, capabilities or both")
        return self


# =================================================================================== M2: usage

UsagePeriod = Literal["day", "month"]
UsageGroupBy = Literal["resource_class", "project", "day", "token", "run"]


class UsageReport(_Response):
    """``GET /v1/usage`` (one project) and ``GET /v1/tenants/{tenant_id}/usage`` (whole
    tenant): ledger totals for one UTC period and the quota limits in force now.

    Query: ``period=day|month`` (default ``month``), ``start`` (an RFC 3339 instant inside
    the period; default: now), ``group_by``.
    """

    tenant_id: TenantId
    project_id: TenantId | None = None
    period: UsagePeriod
    start: AwareDatetime
    end: AwareDatetime
    totals: CostTotals
    group_by: UsageGroupBy | None = None
    groups: dict[str, CostTotals] = Field(default_factory=dict)
    price_versions: list[str] = Field(default_factory=list)
    quotas: list[QuotaLimitStatus] = Field(default_factory=list)

    model_config = _examples(
        {
            "tenant_id": "acme",
            "project_id": "growth",
            "period": "month",
            "start": "2026-10-01T00:00:00Z",
            "end": "2026-11-01T00:00:00Z",
            "totals": CostTotals.model_json_schema()["examples"][0],
            "group_by": "resource_class",
            "groups": {"M": CostTotals.model_json_schema()["examples"][0]},
            "price_versions": ["cloudrun-list-2026-10"],
            "quotas": [QuotaLimitStatus.model_json_schema()["examples"][0]],
        }
    )

    @model_validator(mode="after")
    def _window(self) -> UsageReport:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class GlobalSpend(_Response):
    """Platform spend in the current window of the global spend cap: what the kill switch
    compares against ``global_spend_cap_micros`` (``actual`` and ``adjustment`` entries in
    ``spend_cap_currency``). ``fraction`` is ``spent / cap``; null without a cap."""

    period: UsagePeriod
    start: AwareDatetime
    end: AwareDatetime
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    spent_micros: int
    cap_micros: int | None = Field(None, ge=0)
    fraction: float | None = Field(None, ge=0)

    model_config = _examples(
        {
            "period": "day",
            "start": "2026-10-15T00:00:00Z",
            "end": "2026-10-16T00:00:00Z",
            "currency": "USD",
            "spent_micros": 350_000_000,
            "cap_micros": 500_000_000,
            "fraction": 0.7,
        }
    )


class TenantCost(_Response):
    """One tenant's ledger totals for the period (one row per currency)."""

    tenant_id: TenantId
    name: str | None = None
    trust_tier: TrustTier | None = None
    totals: CostTotals

    model_config = _examples(
        {
            "tenant_id": "acme",
            "name": "Acme Corp",
            "trust_tier": "verified",
            "totals": CostTotals.model_json_schema()["examples"][0],
        }
    )


class AdminUsageReport(_Response):
    """``GET /v1/admin/usage`` (operators): cost by tenant for one UTC period, biggest spender
    first, and the current spend against the global spend cap.

    Query: ``period=day|month`` (default ``month``) and ``start`` (an instant inside the
    period; default: now). Tenants without ledger entries in the period are not listed;
    ``totals`` has one row per currency. ``spend_cap`` always covers the cap's current window.
    """

    period: UsagePeriod
    start: AwareDatetime
    end: AwareDatetime
    totals: list[CostTotals] = Field(default_factory=list)
    tenants: list[TenantCost] = Field(default_factory=list)
    price_versions: list[str] = Field(default_factory=list)
    spend_cap: GlobalSpend

    model_config = _examples(
        {
            "period": "month",
            "start": "2026-10-01T00:00:00Z",
            "end": "2026-11-01T00:00:00Z",
            "totals": [CostTotals.model_json_schema()["examples"][0]],
            "tenants": [TenantCost.model_json_schema()["examples"][0]],
            "price_versions": ["cloudrun-list-2026-10"],
            "spend_cap": GlobalSpend.model_json_schema()["examples"][0],
        }
    )

    @model_validator(mode="after")
    def _window(self) -> AdminUsageReport:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


# ========================================================================== M2: route access


class RouteScope(StrEnum):
    """What a route needs before its permission check (see :data:`ROUTE_ACCESS`)."""

    PUBLIC = "public"
    """No credentials (health, schemas, the login flow)."""
    AUTHENTICATED = "authenticated"
    """Any principal; results are filtered to what the caller can see."""
    TENANT = "tenant"
    """``{tenant_id}`` from the path; tenant-level grants."""
    PROJECT = "project"
    """The project from the path or ``X-Mapi-Project`` (or the token's binding)."""
    PLATFORM = "platform"
    """Platform operators only."""
    INTERNAL = "internal"
    """Internal services only (Pub/Sub OIDC push, orchestrator)."""


@dataclass(frozen=True, slots=True)
class RouteAccess:
    """How one operation is scoped and authorized.

    ``resource``/``action`` name the :data:`~mapi_spec.tenancy.PERMISSIONS` entry checked
    with :meth:`~mapi_spec.tenancy.AuthContext.allows`; ``None`` means membership in the
    scope suffices (lists are filtered by visibility). Handlers add the secondary checks in
    ``also`` when they apply (e.g. a ``score`` run also needs ``run`` on the model).
    ``name_param`` is the path parameter that names the resource, passed as
    ``resource_name`` so targeted scopes (``score:<model id>``) can match it.
    """

    scope: RouteScope
    resource: ResourceKind | None = None
    action: Action | None = None
    also: tuple[tuple[ResourceKind, Action], ...] = ()
    name_param: str | None = None

    def __post_init__(self) -> None:
        if (self.resource is None) != (self.action is None):
            raise ValueError("resource and action go together")


# ====================================================================================== M2 table

_FB = (_E.FORBIDDEN,)
_PH = (PROJECT_HEADER,)

M2_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    # identity
    EndpointDecl(
        "GET", "/v1/me", "get_me", "The caller, their tenants, projects and roles", "Me", 200,
        errors=(_E.UNAUTHENTICATED,),
    ),
    EndpointDecl(
        "GET", "/v1/tenants", "list_tenants", "Tenants the caller belongs to", "Page[Tenant]",
        200, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/tenants/{tenant_id}", "get_tenant", "Get a tenant", "Tenant", 200,
        errors=_NF,
    ),
    EndpointDecl(
        "PATCH", "/v1/tenants/{tenant_id}", "update_tenant", "Rename a tenant (tenant admin)",
        "Tenant", 200, request="TenantUpdate", errors=(*_BODY, *_NF, *_FB),
    ),
    EndpointDecl(
        "GET", "/v1/tenants/{tenant_id}/projects", "list_tenant_projects",
        "Projects of a tenant visible to the caller", "Page[Project]", 200, errors=_NF,
        paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "POST", "/v1/tenants/{tenant_id}/projects", "create_project",
        "Create a project (tenant admin)", "Project", 201, request="ProjectCreate",
        errors=(*_BODY, *_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "PATCH", "/v1/tenants/{tenant_id}/projects/{project_id}", "update_project",
        "Rename or describe a project (project admin)", "Project", 200,
        request="ProjectUpdate", errors=(*_BODY, *_NF, *_FB),
    ),
    EndpointDecl(
        "DELETE", "/v1/tenants/{tenant_id}/projects/{project_id}", "delete_project",
        "Delete an empty project (tenant admin; 409 while it holds data)", None, 204,
        errors=(*_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "GET", "/v1/tenants/{tenant_id}/members", "list_tenant_members",
        "Tenant-wide members", "Page[Membership]", 200, errors=_NF, paginated=True,
        query=_PAGE,
    ),
    EndpointDecl(
        "POST", "/v1/tenants/{tenant_id}/members", "add_tenant_member",
        "Grant a tenant-wide role (tenant admin)", "Membership", 201,
        request="MembershipCreate", errors=(*_BODY, *_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "PATCH", "/v1/tenants/{tenant_id}/members/{principal_id}", "update_tenant_member",
        "Change a tenant-wide role (tenant admin)", "Membership", 200,
        request="MembershipUpdate", errors=(*_BODY, *_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "DELETE", "/v1/tenants/{tenant_id}/members/{principal_id}", "remove_tenant_member",
        "Remove a tenant-wide role (409 for the last admin)", None, 204,
        errors=(*_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "GET", "/v1/tenants/{tenant_id}/projects/{project_id}/members", "list_members",
        "Project members (including tenant-wide grants)", "Page[Membership]", 200,
        errors=_NF, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "POST", "/v1/tenants/{tenant_id}/projects/{project_id}/members", "add_member",
        "Grant a project role (project admin)", "Membership", 201,
        request="MembershipCreate", errors=(*_BODY, *_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "PATCH", "/v1/tenants/{tenant_id}/projects/{project_id}/members/{principal_id}",
        "update_member", "Change a project role (project admin)", "Membership", 200,
        request="MembershipUpdate", errors=(*_BODY, *_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "DELETE", "/v1/tenants/{tenant_id}/projects/{project_id}/members/{principal_id}",
        "remove_member", "Remove a project role (409 for the last admin)", None, 204,
        errors=(*_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "GET", "/v1/tenants/{tenant_id}/usage", "get_tenant_usage",
        "Cost and quota of the whole tenant for a period (tenant admin)", "UsageReport", 200,
        errors=(*_NF, *_FB), query=("period", "start", "group_by"),
    ),
    EndpointDecl(
        "GET", "/v1/tenants/{tenant_id}/audit", "list_tenant_audit",
        "The tenant's audit log (tenant admin)", "Page[AuditEvent]", 200,
        errors=(*_NF, *_FB), paginated=True,
        query=(*_PAGE, "project_id", "actor_id", "action", "outcome", "since", "until"),
    ),
    # tokens (project-scoped)
    EndpointDecl(
        "GET", "/v1/tokens", "list_tokens",
        "The caller's tokens in the project (all=true: everyone's, project admin)",
        "Page[ApiToken]", 200, paginated=True, query=(*_PAGE, "all", "status"), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/tokens", "create_token", "Mint a token (the secret is shown once)",
        "TokenCreated", 201, request="TokenCreate", errors=(*_BODY, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "GET", "/v1/tokens/{token_id}", "get_token", "Get a token (never its secret)",
        "ApiToken", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "DELETE", "/v1/tokens/{token_id}", "revoke_token", "Revoke a token (idempotent)",
        None, 204, errors=(*_NF, *_FB), headers=_PH,
    ),
    # usage (project-scoped)
    EndpointDecl(
        "GET", "/v1/usage", "get_usage", "Cost and quota of the project for a period",
        "UsageReport", 200, query=("period", "start", "group_by"), headers=_PH,
    ),
    # operators
    EndpointDecl(
        "GET", "/v1/admin/tenants", "admin_list_tenants", "All tenants (filters: status, tier)",
        "Page[Tenant]", 200, errors=_FB, paginated=True,
        query=(*_PAGE, "status", "trust_tier"),
    ),
    EndpointDecl(
        "POST", "/v1/admin/tenants", "admin_create_tenant", "Create a tenant", "Tenant", 201,
        request="TenantCreate", errors=(*_BODY, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "GET", "/v1/admin/tenants/{tenant_id}", "admin_get_tenant", "Get any tenant", "Tenant",
        200, errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "PATCH", "/v1/admin/tenants/{tenant_id}", "admin_update_tenant",
        "Change a tenant's tier, status or residency", "Tenant", 200,
        request="TenantAdminUpdate", errors=(*_BODY, *_NF, *_FB),
    ),
    EndpointDecl(
        "GET", "/v1/admin/quotas", "admin_list_quotas", "Quota policies (filters: scope, subject)",
        "Page[QuotaPolicy]", 200, errors=_FB, paginated=True,
        query=(*_PAGE, "scope", "subject_id"),
    ),
    EndpointDecl(
        "PUT", "/v1/admin/quotas", "admin_put_quota", "Create or replace one quota policy",
        "QuotaPolicy", 200, request="QuotaPolicyUpsert", errors=(*_BODY, *_FB),
    ),
    EndpointDecl(
        "DELETE", "/v1/admin/quotas/{scope}/{subject_id}", "admin_delete_quota",
        "Remove a policy (the tier default applies again)", None, 204, errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "GET", "/v1/admin/kill-switches", "admin_get_kill_switches", "Current kill switches",
        "KillSwitches", 200, errors=_FB,
    ),
    EndpointDecl(
        "PUT", "/v1/admin/kill-switches", "admin_put_kill_switches",
        "Flip kill switches (audited; reason required)", "KillSwitches", 200,
        request="KillSwitchUpdate", errors=(*_BODY, *_FB),
    ),
    EndpointDecl(
        "GET", "/v1/admin/executors", "admin_list_executors",
        "Executor health, caps and conformance", "Page[ExecutorHealth]", 200, errors=_FB,
        paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/admin/executors/{name}", "admin_get_executor", "One executor",
        "ExecutorHealth", 200, errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "GET", "/v1/admin/executors/{name}/evidence", "admin_get_executor_evidence",
        "The conformance and security-suite reports recorded for an executor",
        "ExecutorEvidence", 200, errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "PUT", "/v1/admin/executors/{name}/evidence", "admin_put_executor_evidence",
        "Record suite results (audited); shared tiers need both, passing, for the current caps",
        "ExecutorEvidence", 200, request="ExecutorEvidenceUpdate", errors=(*_BODY, *_FB),
    ),
    EndpointDecl(
        "GET", "/v1/admin/usage", "admin_get_usage",
        "Cost by tenant for a period and current spend against the global cap",
        "AdminUsageReport", 200, errors=_FB, query=("period", "start"),
    ),
    EndpointDecl(
        "PUT", "/v1/admin/executors/{name}", "admin_put_executor",
        "Enable or disable an executor (audited; reason required)", "ExecutorHealth", 200,
        request="ExecutorUpdate", errors=(*_BODY, *_NF, *_FB),
    ),
    EndpointDecl(
        "GET", "/v1/admin/audit", "admin_list_audit", "The platform audit log",
        "Page[AuditEvent]", 200, errors=_FB, paginated=True,
        query=(*_PAGE, "tenant_id", "project_id", "actor_id", "action", "outcome", "since",
               "until"),
    ),
    # browser session (BFF)
    EndpointDecl(
        "GET", "/auth/login", "auth_login",
        "Start OIDC sign-in (302 to the identity provider; Authorization Code + PKCE)",
        None, 302, query=("return_to",),
    ),
    EndpointDecl(
        "GET", "/auth/callback", "auth_callback",
        "Finish sign-in: verify state, exchange the code, set the session cookie, 302 back",
        None, 302, errors=(_E.UNAUTHENTICATED,), query=("code", "state", "error"),
    ),
    EndpointDecl(
        "POST", "/auth/logout", "auth_logout", "End the session and clear the cookie", None,
        204,
    ),
    EndpointDecl(
        "GET", "/auth/session", "auth_session", "Is the browser signed in, as whom",
        "SessionInfo", 200,
    ),
    # internal
    EndpointDecl(
        "POST", "/internal/events", "ingest_event",
        "Pub/Sub push of run events (OIDC-authenticated service account only)", None, 200,
        request="PubSubPushEnvelope", errors=(_E.UNAUTHENTICATED, _E.SCHEMA_INVALID),
    ),
)  # fmt: skip
"""The M2 endpoint table (additive to :data:`M1_ENDPOINTS`)."""

V03_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = M1_ENDPOINTS + M2_ENDPOINTS
"""Every endpoint of the v0.3 API (M1 + M2)."""


# ===================================================================================== M3: DTOs
#
# Guided mode and integrations (v0.4). The building blocks live in their own modules
# (mapi_spec.guided, .calibration, .whatif, .endpoints, .snippets, .webhooks, .sharing,
# .trust, .scorecard, .ingest) and are re-exported here; the DTOs below wrap a Run.


class PriorTranslationRequest(_Request):
    """``POST /v1/guided/prior-translations``: start a sandboxed ``translate_priors`` run.

    Give the spec as a saved revision (``spec_id`` + ``revision``) or an unsaved
    ``document`` (a guided draft); ``dataset`` overrides its ``data.dataset``.
    """

    spec_id: Id | None = None
    revision: int | None = Field(None, ge=1)
    document: dict[str, JsonValue] | None = None
    dataset: str | None = Field(None, max_length=512, examples=["dataset://growth/eu@v3"])
    business_priors: BusinessPriors
    lift_tests: list[LiftTest] = Field(default_factory=list, max_length=500)
    draws: int = Field(500, ge=50, le=2000)
    seed: int | None = Field(None, ge=0, lt=2**32)
    resource_class: ResourceClass | None = None

    model_config = _examples(
        {
            "spec_id": _SPEC_ID,
            "revision": 2,
            "business_priors": BusinessPriors.model_json_schema()["examples"][0],
            "draws": 500,
        }
    )

    @model_validator(mode="after")
    def _one(self) -> PriorTranslationRequest:
        saved = self.spec_id is not None or self.revision is not None
        if saved == (self.document is not None):
            raise ValueError("give either spec_id and revision, or document")
        if saved and (self.spec_id is None or self.revision is None):
            raise ValueError("spec_id and revision go together")
        return self


class PriorTranslation(_Response):
    """``GET /v1/guided/prior-translations/{run_id}`` (and the ``202`` of the POST): the run
    and, once it succeeded, the translated priors with their preview. Apply ``result.priors``
    at ``apply_at`` (``mapi_spec.calibration.apply_prior_translation``)."""

    run: Run
    done: bool
    result: PriorTranslationResult | None = None
    apply_at: str = PRIORS_POINTER

    model_config = _examples(
        {
            "run": {**Run.model_json_schema()["examples"][0], "kind": "translate_priors",
                    "state": "succeeded", "progress": None},
            "done": True,
            "result": PriorTranslationResult.model_json_schema()["examples"][0],
        }
    )  # fmt: skip


class PlotRender(_Response):
    """``POST /v1/plots:render`` (``Prefer: wait=N``) and ``GET /v1/plots/renders/{run_id}``:
    the ``render`` run and, when done, signed links to ``renders/<plot>.<format>``."""

    done: bool
    run: Run
    format: Literal["png", "svg", "pdf"]
    outputs: list[ArtifactLink] = Field(default_factory=list)

    model_config = _examples(
        {
            "done": True,
            "run": {**Run.model_json_schema()["examples"][0], "kind": "render",
                    "state": "succeeded", "progress": None},
            "format": "pdf",
            "outputs": [
                {**ArtifactLink.model_json_schema()["examples"][0],
                 "name": "renders/mmm.response_curves.pdf", "content_type": "application/pdf"}
            ],
        }
    )  # fmt: skip


# ==================================================================================== M3 table

_ALIAS = "/v1/endpoints/{alias}"
_WH = "/v1/webhooks/{webhook_id}"
_TEN = "/v1/tenants/{tenant_id}"
_SCORE_ERRORS = (*_BODY, *_NF, _E.MODE_NOT_SUPPORTED, _E.UNSEEN_LEVELS, _E.COORD_NOT_ALLOWED,
                 _E.HORIZON_EXCEEDS_FIT, _E.MISSING_FUTURE_COVARIATE,
                 _E.NON_CONTIGUOUS_EXTENSION, _E.CAPABILITY_UNSUPPORTED,
                 _E.RECURSIVE_UNSUPPORTED, _E.QUOTA_EXCEEDED, _E.PAYLOAD_TOO_LARGE,
                 _E.ACTUALS_NOT_SUPPORTED, _E.ACTUALS_INVALID)  # fmt: skip

M3_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    # guided mode
    EndpointDecl(
        "GET", "/v1/guided/templates", "list_guided_templates",
        "Guided templates (geo marketing mix, weekly forecast, demand by store, choice)",
        "Page[GuidedTemplate]", 200, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/guided/templates/{template_id}", "get_guided_template",
        "One template: questions, spec template, scorecard checks, UI levels",
        "GuidedTemplate", 200, errors=_NF,
    ),
    EndpointDecl(
        "POST", "/v1/guided/detect-roles", "detect_roles",
        "Suggest a column for every question from column profiles", "RoleSuggestions", 200,
        request="DetectRolesRequest", errors=(*_BODY, *_NF), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/guided/drafts", "create_guided_draft",
        "Answers -> ingest mapping + ModelSpec draft (+ YAML); stores nothing", "GuidedDraft",
        200, request="GuidedAnswers",
        errors=(*_BODY, *_NF, _E.GUIDED_ANSWERS_INVALID), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/guided/requests:compile", "compile_guided_request",
        "What-if scenario, forecast or preset -> the ScoreRequest it stands for ('Run exact')",
        "ScoreRequest", 200, request="GuidedCompile",
        errors=(*_BODY, _E.MISSING_FUTURE_COVARIATE), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/guided/prior-translations", "create_prior_translation",
        "Business priors -> model-space priors + prior predictive (a translate_priors run)",
        "PriorTranslation", 202, request="PriorTranslationRequest",
        errors=(*_BODY, *_NF, _E.BUSINESS_PRIORS_INVALID, _E.CALIBRATION_UNSUPPORTED,
                _E.QUOTA_EXCEEDED),
        headers=(*_PH, IDEMPOTENCY_KEY_HEADER),
    ),
    EndpointDecl(
        "GET", "/v1/guided/prior-translations/{run_id}", "get_prior_translation",
        "The translation run and, once done, its priors and preview", "PriorTranslation", 200,
        errors=_NF, headers=_PH,
    ),
    # endpoints and aliases
    EndpointDecl(
        "GET", "/v1/endpoints", "list_endpoints", "Endpoints of the project",
        "Page[Endpoint]", 200, paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "GET", _ALIAS, "get_endpoint", "An endpoint and the version it serves", "Endpoint", 200,
        errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "PUT", _ALIAS, "promote_endpoint",
        "Create or promote (gated on the scorecard; override = admin + reason, audited)",
        "Endpoint", 200, request="EndpointPromote",
        errors=(*_BODY, *_NF, *_FB, _E.CONFLICT, _E.PROMOTION_BLOCKED, _E.OVERRIDE_REQUIRED,
                _E.NOT_VALIDATED),
        headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _ALIAS, "delete_endpoint", "Delete the alias (model versions stay)", None,
        204, errors=(*_NF, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "GET", _ALIAS + "/history", "list_endpoint_history",
        "Promotions and rollbacks, newest first", "Page[EndpointRevision]", 200, errors=_NF,
        paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "POST", _ALIAS + "/score", "score_endpoint",
        "Score the current version (Prefer: wait=N -> 200 if done, else 202 with the run)",
        "ScoreCallResult", 200, request="EndpointScoreCall", errors=_SCORE_ERRORS,
        headers=(*_PH, PREFER_HEADER, IDEMPOTENCY_KEY_HEADER),
    ),
    EndpointDecl(
        "GET", _ALIAS + "/schema", "get_endpoint_schema",
        "Input schema of the current version and an example payload", "EndpointSchema", 200,
        errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _ALIAS + "/validate", "validate_endpoint_request",
        "Static checks of a score call without running it", "EndpointValidation", 200,
        request="EndpointScoreCall", errors=(*_BODY, *_NF, _E.PAYLOAD_TOO_LARGE), headers=_PH,
    ),
    EndpointDecl(
        "POST", _ALIAS + "/rollback", "rollback_endpoint",
        "Point the alias back at an earlier revision's version (audited)", "Endpoint", 200,
        request="EndpointRollback", errors=(*_BODY, *_NF, *_FB, _E.CONFLICT, _E.NOT_VALIDATED),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _ALIAS + "/snippets", "list_endpoint_snippets",
        "Python, TypeScript, curl, R, Apps Script and notebook code for the endpoint",
        "SnippetSet", 200, errors=_NF, query=("language", "base_url"), headers=_PH,
    ),
    # webhooks
    EndpointDecl(
        "GET", "/v1/webhooks", "list_webhooks", "Webhooks of the project", "Page[Webhook]", 200,
        errors=_FB, paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/webhooks", "create_webhook", "Add a webhook (the secret is shown once)",
        "WebhookCreated", 201, request="WebhookCreate",
        errors=(*_BODY, *_FB, _E.WEBHOOK_URL_BLOCKED), headers=_PH,
    ),
    EndpointDecl(
        "GET", _WH, "get_webhook", "A webhook (never its secret)", "Webhook", 200,
        errors=(*_NF, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "PATCH", _WH, "update_webhook", "Change URL, events or active", "Webhook", 200,
        request="WebhookUpdate", errors=(*_BODY, *_NF, *_FB, _E.WEBHOOK_URL_BLOCKED),
        headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _WH, "delete_webhook", "Delete a webhook and its delivery log", None, 204,
        errors=(*_NF, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "POST", _WH + ":rotate-secret", "rotate_webhook_secret",
        "New secret (shown once); the old one signs too for 24 h", "WebhookCreated", 200,
        errors=(*_NF, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "GET", _WH + "/deliveries", "list_webhook_deliveries",
        "Delivery log, newest first (filter: status)", "Page[WebhookDelivery]", 200,
        errors=(*_NF, *_FB), paginated=True, query=(*_PAGE, "status"), headers=_PH,
    ),
    EndpointDecl(
        "POST", _WH + "/deliveries/{delivery_id}:replay", "replay_webhook_delivery",
        "Send an event again (a new delivery, replay_of set)", "WebhookDelivery", 202,
        errors=(*_NF, *_FB, _E.WEBHOOK_URL_BLOCKED), headers=_PH,
    ),
    # plots: saving, rendering, embeds
    EndpointDecl(
        "POST", "/v1/plots", "create_saved_plot",
        "Save a model version's plot or a user-authored PlotSpec", "SavedPlot", 201,
        request="SavedPlotCreate", errors=(*_BODY, *_NF, _E.PLOT_UNSAFE), headers=_PH,
    ),
    EndpointDecl(
        "GET", "/v1/plots", "list_saved_plots", "Saved plots", "Page[SavedPlot]", 200,
        paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "GET", "/v1/plots/{plot_id}", "get_saved_plot", "A saved plot with its sanitized spec",
        "SavedPlot", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "DELETE", "/v1/plots/{plot_id}", "delete_saved_plot",
        "Delete a saved plot (revokes its embeds)", None, 204, errors=(*_NF, *_FB),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/plots:render", "render_plot",
        "PNG, SVG or PDF in the sandbox (Prefer: wait=N -> 200 if done, else 202)",
        "PlotRender", 200, request="PlotRenderRequest",
        errors=(*_BODY, *_NF, _E.PLOT_UNSAFE, _E.MODE_NOT_SUPPORTED, _E.QUOTA_EXCEEDED),
        headers=(*_PH, PREFER_HEADER, IDEMPOTENCY_KEY_HEADER),
    ),
    EndpointDecl(
        "GET", "/v1/plots/renders/{run_id}", "get_plot_render",
        "A render run and links to its files", "PlotRender", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/plots/{plot_id}/embeds", "create_plot_embed",
        "Tokenised read-only link (platform recipes only; shown once)", "PlotEmbedCreated",
        201, request="PlotEmbedCreate", errors=(*_BODY, *_NF, *_FB, _E.EMBED_NOT_ALLOWED),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", "/v1/plots/{plot_id}/embeds", "list_plot_embeds", "Embed links of a plot",
        "Page[PlotEmbed]", 200, errors=_NF, paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "DELETE", "/v1/plots/{plot_id}/embeds/{embed_id}", "revoke_plot_embed",
        "Revoke an embed link (idempotent)", None, 204, errors=(*_NF, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "GET", "/v1/embeds/{embed_token}", "get_embed",
        "Public: the embedded plot with inline data (410 when expired or revoked)",
        "EmbedView", 200, errors=(*_NF, _E.LINK_EXPIRED, _E.RATE_LIMITED),
    ),
    # trust lifecycle
    EndpointDecl(
        "POST", "/auth/signup", "signup",
        "Self-service sign-up (same answer for new and known addresses)", "SignupAccepted",
        202, request="SignupRequest",
        errors=(*_BODY, _E.EMAIL_NOT_ALLOWED, _E.TERMS_NOT_ACCEPTED, _E.RATE_LIMITED),
    ),
    EndpointDecl(
        "POST", "/auth/verify-email", "verify_email",
        "Verify the address; creates a public-tier tenant", "VerificationResult", 200,
        request="EmailVerify", errors=(*_BODY, _E.LINK_EXPIRED, _E.RATE_LIMITED),
    ),
    EndpointDecl(
        "GET", _TEN + "/verification", "get_tenant_verification",
        "E-mail and identity verification, and whether code upload is allowed",
        "VerificationStatus", 200, errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "PUT", "/v1/admin/tenants/{tenant_id}/verification", "admin_put_tenant_verification",
        "Record identity verification (operators; audited)", "VerificationStatus", 200,
        request="VerificationUpdate", errors=(*_BODY, *_NF, *_FB),
    ),
    EndpointDecl(
        "POST", _TEN + "/deletion", "request_tenant_deletion",
        "Schedule deletion of the whole tenant (grace period, then purge)", "TenantDeletion",
        202, request="TenantDeletionRequest", errors=(*_BODY, *_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "GET", _TEN + "/deletion", "get_tenant_deletion",
        "Deletion state and progress per store", "TenantDeletion", 200, errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "DELETE", _TEN + "/deletion", "cancel_tenant_deletion",
        "Cancel a scheduled deletion (within the grace period)", "TenantDeletion", 200,
        errors=(*_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "POST", _TEN + "/exports", "create_tenant_export",
        "GDPR export of everything the tenant stored", "GdprExport", 202,
        request="GdprExportRequest", errors=(*_BODY, *_NF, *_FB, _E.QUOTA_EXCEEDED),
    ),
    EndpointDecl(
        "GET", _TEN + "/exports", "list_tenant_exports",
        "The tenant's GDPR exports, newest first (GET one for its download link)",
        "Page[GdprExport]", 200, errors=(*_NF, *_FB), paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", _TEN + "/exports/{export_id}", "get_tenant_export",
        "An export and, once ready, its download link", "GdprExport", 200,
        errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "GET", "/v1/admin/signups", "admin_list_signups",
        "Sign-ups, newest first; filter by review state (the Sybil review queue)",
        "Page[SignupReview]", 200, errors=_FB, paginated=True,
        query=(*_PAGE, "review", "tenant_id"),
    ),
    EndpointDecl(
        "POST", "/v1/admin/signups/{signup_id}/review", "admin_review_signup",
        "Approve or reject a sign-up (a rejection suspends its tenant; audited)",
        "SignupReview", 200, request="SignupReviewDecision",
        errors=(*_BODY, *_NF, *_FB, _E.CONFLICT),
    ),
    EndpointDecl(
        "POST", "/v1/admin/tenants/{tenant_id}/deletion/retry", "admin_retry_tenant_deletion",
        "Restart a failed tenant purge (operators; audited)", "TenantDeletion", 202,
        errors=(*_NF, *_FB, _E.CONFLICT),
    ),
)  # fmt: skip
"""The M3 endpoint table (guided mode and integrations; additive to :data:`V03_ENDPOINTS`)."""

# ==================================================================================== M3.5: DTOs
#
# Workflows, governance, explorers, budget optimisation and About cards (v0.5). The
# building blocks live in their own modules (mapi_spec.about, .abouts, .workflow,
# .workflow_nodes, .workflow_templates, .governance, .explore, .views, .optimize,
# .splitplan, .stattests) and are re-exported here; the DTOs below wrap a Run.


class CatalogAbout(_Response):
    """``GET /v1/catalog/abouts``: one catalog item's About card (``kind`` + ``id``)."""

    kind: AboutKind
    id: str = Field(..., max_length=128)
    about: About

    model_config = _examples(
        {"kind": "step", "id": "core.resample", "about": About.model_json_schema()["examples"][0]}
    )


class Exploration(_Response):
    """``POST …/explore`` (``202``) and ``GET /v1/explorations/{run_id}``: the ``explore``
    run and, once done, its index and signed links to every section view."""

    run: Run
    done: bool
    target: Literal["dataset", "model"]
    ref: str = Field(..., max_length=512)
    index: ExplorerIndex | None = None
    views: list[ArtifactLink] = Field(default_factory=list)

    model_config = _examples(
        {
            "run": {**Run.model_json_schema()["examples"][0], "kind": "explore",
                    "state": "succeeded", "progress": None},
            "done": True,
            "target": "dataset",
            "ref": "dataset://growth/weekly_sales@v4",
            "index": {"target": "dataset", "ref": "dataset://growth/weekly_sales@v4",
                      "sections": [{"section": "stationarity",
                                    "view": "ui/explore/stationarity.json"}]},
            "views": [{**ArtifactLink.model_json_schema()["examples"][0],
                       "name": "ui/explore/stationarity.json"}],
        }
    )  # fmt: skip


class Optimization(_Response):
    """``POST …:optimize`` (``Prefer: wait=N``: ``200`` when done, else ``202``) and
    ``GET /v1/optimizations/{run_id}``: the ``optimize`` run and, once done, the plan."""

    run: Run
    done: bool
    request: OptimizeRequest
    result: OptimizeResult | None = None

    model_config = _examples(
        {
            "run": {**Run.model_json_schema()["examples"][0], "kind": "optimize",
                    "state": "succeeded", "progress": None},
            "done": True,
            "request": OptimizeRequest.model_json_schema()["examples"][0],
            "result": OptimizeResult.model_json_schema()["examples"][0],
        }
    )  # fmt: skip


# =================================================================================== M3.5 table

_WF = "/v1/workflows/{workflow_id}"
_WFR = "/v1/workflow-runs/{run_id}"
_MV = "/v1/models/{model_id}/versions/{version}"
_VAL = "/v1/validations/{validation_id}"
_POL = "/v1/governance/policies"
_TPOL = "/v1/tenants/{tenant_id}/governance/policies"
_RUNH = (PROJECT_HEADER, IDEMPOTENCY_KEY_HEADER)

M35_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    # About cards and the chooser
    EndpointDecl(
        "GET", "/v1/catalog/abouts", "list_catalog_abouts",
        "About cards of catalog items (filter: kind)", "Page[CatalogAbout]", 200,
        paginated=True, query=(*_PAGE, "kind"),
    ),
    EndpointDecl(
        "GET", "/v1/catalog/chooser", "get_chooser",
        "The Help-me-choose questions", "ChooserQuestionnaire", 200,
    ),
    EndpointDecl(
        "GET", "/v1/catalog/recommendations", "recommend_catalog_items",
        "Ranked recommendations for chooser answers (query: one parameter per question)",
        "ChooserResult", 200, errors=(_E.CHOOSER_ANSWER_INVALID,),
        query=("kind", "limit", "goal", "data_shape", "frequency", "history", "drivers",
               "uncertainty", "experience", "speed"),
    ),
    EndpointDecl(
        "GET", "/v1/catalog/workflow-nodes", "list_workflow_nodes",
        "Workflow node implementations with ports, parameters and About cards",
        "Page[NodeImplementation]", 200, paginated=True, query=(*_PAGE, "kind"),
    ),
    EndpointDecl(
        "GET", "/v1/catalog/workflow-nodes/{node_id}", "get_workflow_node",
        "One node implementation", "NodeImplementation", 200, errors=_NF,
    ),
    EndpointDecl(
        "GET", "/v1/catalog/governance-checks", "list_governance_checks",
        "The governance check catalog", "Page[GovernanceCheckDef]", 200, paginated=True,
        query=_PAGE,
    ),
    # datasets: About and the Data Explorer
    EndpointDecl(
        "GET", "/v1/datasets/{dataset_id}/about", "get_dataset_about",
        "The owner's description and the generated summary of the latest version",
        "DatasetAbout", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "PATCH", "/v1/datasets/{dataset_id}/about", "update_dataset_about",
        "Change the owner's description", "DatasetAbout", 200, request="DatasetAboutUpdate",
        errors=(*_BODY, *_NF, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/datasets/{dataset_id}/versions/{version}/explore",
        "explore_dataset_version", "Compute Data Explorer sections (an explore run)",
        "Exploration", 202, request="DataExploreRequest",
        errors=(*_BODY, *_NF, _E.EXPLORE_INVALID, _E.QUOTA_EXCEEDED), headers=_RUNH,
    ),
    EndpointDecl(
        "GET", "/v1/explorations/{run_id}", "get_exploration",
        "An explore run and, once done, links to its views", "Exploration", 200, errors=_NF,
        headers=_PH,
    ),
    # models: the Model Explorer and budget optimisation
    EndpointDecl(
        "POST", _MV + "/explore", "explore_model_version",
        "Compute Model Explorer sections (an explore run)", "Exploration", 202,
        request="ModelExploreRequest",
        errors=(*_BODY, *_NF, _E.EXPLORE_INVALID, _E.CAPABILITY_UNSUPPORTED, _E.QUOTA_EXCEEDED),
        headers=_RUNH,
    ),
    # v0.23: the Explorer reopens what was already computed for a version (no `?run=` needed).
    EndpointDecl(
        "GET", _MV + "/explorations", "list_model_explorations",
        "The finished explore runs of a model version, newest first, with their indexes",
        "Page[Exploration]", 200, errors=_NF, headers=_PH, paginated=True, query=("limit",),
    ),
    EndpointDecl(
        "POST", "/v1/models:compare", "compare_model_versions",
        "Compare several model versions side by side (an explore run: metrics, ranking, "
        "Diebold-Mariano tests)", "Exploration", 202, request="ModelCompareRequest",
        errors=(*_BODY, *_NF, _E.EXPLORE_INVALID, _E.QUOTA_EXCEEDED), headers=_RUNH,
    ),
    EndpointDecl(
        "POST", _MV + ":optimize", "optimize_model_version",
        "Optimise a budget across channels (Prefer: wait=N -> 200 if done, else 202)",
        "Optimization", 200, request="OptimizeRequest",
        errors=(*_BODY, *_NF, _E.OPTIMIZE_INFEASIBLE, _E.CAPABILITY_UNSUPPORTED,
                _E.QUOTA_EXCEEDED),
        headers=(*_RUNH, PREFER_HEADER),
    ),
    EndpointDecl(
        "GET", "/v1/optimizations/{run_id}", "get_optimization",
        "An optimize run and, once done, its plan", "Optimization", 200, errors=_NF,
        headers=_PH,
    ),
    # workflows
    EndpointDecl(
        "GET", "/v1/workflows", "list_workflows", "Workflows of the project",
        "Page[Workflow]", 200, paginated=True, query=(*_PAGE, "archived"), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/workflows", "create_workflow",
        "Create a workflow from a document, YAML text or a gallery template", "Workflow", 201,
        request="WorkflowCreate", errors=(*_BODY, *_NF, _E.WORKFLOW_INVALID, _E.CONFLICT,
                                          _E.SPEC_PARSE_ERROR, _E.PAYLOAD_TOO_LARGE),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/workflows:validate", "validate_workflow",
        "Static checks of a workflow document (JSON pointers); stores nothing",
        "WorkflowValidation", 200, request="WorkflowValidateRequest",
        errors=(*_BODY, _E.SPEC_PARSE_ERROR, _E.PAYLOAD_TOO_LARGE), headers=_PH,
    ),
    EndpointDecl(
        "GET", _WF, "get_workflow", "A workflow", "Workflow", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "PATCH", _WF, "update_workflow", "Change the description or archive it", "Workflow",
        200, request="WorkflowUpdate", errors=(*_BODY, *_NF), headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _WF, "delete_workflow",
        "Delete a workflow (its runs, schedules and triggers go with it)", None, 204,
        errors=(*_NF, *_FB, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "GET", _WF + "/revisions", "list_workflow_revisions", "Revisions, newest first",
        "Page[WorkflowRevision]", 200, errors=_NF, paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "POST", _WF + "/revisions", "create_workflow_revision",
        "Save a new revision (validated; errors make it unrunnable)", "WorkflowRevision", 201,
        request="WorkflowRevisionCreate",
        errors=(*_BODY, *_NF, _E.CONFLICT, _E.SPEC_PARSE_ERROR, _E.PAYLOAD_TOO_LARGE),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _WF + "/revisions/{revision}", "get_workflow_revision",
        "A revision with its validation", "WorkflowRevision", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _WF + "/runs", "start_workflow_run",
        "Run a revision (a workflow parent run)", "WorkflowRun", 202,
        request="WorkflowRunCreate",
        errors=(*_BODY, *_NF, _E.WORKFLOW_INVALID, _E.WORKFLOW_NOT_RUNNABLE, _E.QUOTA_EXCEEDED,
                _E.IDEMPOTENCY_CONFLICT),
        headers=_RUNH,
    ),
    EndpointDecl(
        "GET", _WF + "/runs", "list_workflow_runs", "Runs of a workflow, newest first",
        "Page[WorkflowRun]", 200, errors=_NF, paginated=True, query=(*_PAGE, "status"),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _WFR, "get_workflow_run",
        "A workflow run with every node, decision and output", "WorkflowRun", 200,
        errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _WFR + ":cancel", "cancel_workflow_run",
        "Cancel a workflow run and its running children", "WorkflowRun", 202,
        errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "GET", _WFR + "/events", "workflow_run_events",
        "Workflow run events (SSE, Last-Event-ID)", None, 200, errors=_NF,
        headers=(*_PH, LAST_EVENT_ID_HEADER), streaming=True, query=("after", "limit"),
    ),
    EndpointDecl(
        "GET", _WFR + "/nodes", "list_workflow_node_runs", "The node runs of a workflow run",
        "Page[NodeRun]", 200, errors=_NF, paginated=True, query=(*_PAGE, "status"),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _WFR + "/nodes/{node_id}", "get_workflow_node_run",
        "One node's status, result and outputs", "NodeRun", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _WFR + "/nodes/{node_id}/outputs/{port}", "get_workflow_node_output",
        "A signed link to a node output's object", "ArtifactLink", 200, errors=_NF,
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _WF + "/schedules", "list_workflow_schedules", "Cron schedules",
        "Page[WorkflowSchedule]", 200, errors=_NF, paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "POST", _WF + "/schedules", "create_workflow_schedule",
        "Run the workflow on a cron schedule", "WorkflowSchedule", 201,
        request="ScheduleCreate", errors=(*_BODY, *_NF, _E.SCHEDULE_INVALID), headers=_PH,
    ),
    EndpointDecl(
        "PATCH", _WF + "/schedules/{schedule_id}", "update_workflow_schedule",
        "Change or pause a schedule", "WorkflowSchedule", 200, request="ScheduleUpdate",
        errors=(*_BODY, *_NF, _E.SCHEDULE_INVALID), headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _WF + "/schedules/{schedule_id}", "delete_workflow_schedule",
        "Delete a schedule", None, 204, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _WF + "/triggers", "list_workflow_triggers", "Dataset triggers",
        "Page[WorkflowTrigger]", 200, errors=_NF, paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "POST", _WF + "/triggers", "create_workflow_trigger",
        "Run the workflow when a dataset gets a new version", "WorkflowTrigger", 201,
        request="TriggerCreate", errors=(*_BODY, *_NF, _E.SCHEDULE_INVALID), headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _WF + "/triggers/{trigger_id}", "delete_workflow_trigger",
        "Delete a trigger", None, 204, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", "/v1/workflow-templates", "list_workflow_templates",
        "The gallery of workflow templates", "Page[WorkflowTemplate]", 200, paginated=True,
        query=_PAGE,
    ),
    EndpointDecl(
        "GET", "/v1/workflow-templates/{template_id}", "get_workflow_template",
        "One gallery template", "WorkflowTemplate", 200, errors=_NF,
    ),
    # governance: project policies
    EndpointDecl(
        "GET", _POL, "list_policies",
        "Policies in force in the project (its own and the tenant's)",
        "Page[GovernancePolicy]", 200, paginated=True, query=(*_PAGE, "scope"), headers=_PH,
    ),
    EndpointDecl(
        "POST", _POL, "create_policy", "Add a project policy (version 1)", "GovernancePolicy",
        201, request="GovernancePolicyCreate", errors=(*_BODY, *_FB, _E.POLICY_INVALID),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _POL + "/{policy_id}", "get_policy", "The latest version of a policy",
        "GovernancePolicy", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "PUT", _POL + "/{policy_id}", "update_policy",
        "Save a new version (expected_version guards concurrent edits)", "GovernancePolicy",
        200, request="GovernancePolicyUpdate",
        errors=(*_BODY, *_NF, *_FB, _E.CONFLICT, _E.POLICY_INVALID), headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _POL + "/{policy_id}", "delete_policy",
        "Retire a policy (its versions stay for audit)", None, 204, errors=(*_NF, *_FB),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _POL + "/{policy_id}/versions", "list_policy_versions",
        "Every version of a policy, newest first", "Page[GovernancePolicy]", 200, errors=_NF,
        paginated=True, query=_PAGE, headers=_PH,
    ),
    # governance: tenant-wide policies
    EndpointDecl(
        "GET", _TPOL, "list_tenant_policies", "Tenant-wide policies (every project's floor)",
        "Page[GovernancePolicy]", 200, errors=(*_NF, *_FB), paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "POST", _TPOL, "create_tenant_policy", "Add a tenant-wide policy", "GovernancePolicy",
        201, request="GovernancePolicyCreate",
        errors=(*_BODY, *_NF, *_FB, _E.POLICY_INVALID),
    ),
    EndpointDecl(
        "GET", _TPOL + "/{policy_id}", "get_tenant_policy", "A tenant-wide policy",
        "GovernancePolicy", 200, errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "PUT", _TPOL + "/{policy_id}", "update_tenant_policy",
        "Save a new version of a tenant-wide policy", "GovernancePolicy", 200,
        request="GovernancePolicyUpdate",
        errors=(*_BODY, *_NF, *_FB, _E.CONFLICT, _E.POLICY_INVALID),
    ),
    EndpointDecl(
        "DELETE", _TPOL + "/{policy_id}", "delete_tenant_policy",
        "Retire a tenant-wide policy", None, 204, errors=(*_NF, *_FB),
    ),
    # governance: validations, approvals, evidence
    EndpointDecl(
        "POST", _MV + "/validations", "request_model_validation",
        "Submit a model version: runs the policy checks as a governance workflow",
        "ModelValidation", 202, request="ValidationRequest",
        errors=(*_BODY, *_NF, _E.VALIDATION_TRANSITION_INVALID, _E.POLICY_INVALID,
                _E.QUOTA_EXCEEDED),
        headers=_RUNH,
    ),
    EndpointDecl(
        "GET", _MV + "/validations", "list_model_validations",
        "Validations of a model version, newest first", "Page[ModelValidation]", 200,
        errors=_NF, paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "GET", "/v1/validations", "list_validations",
        "Validations of the project (filter: status, e.g. the reviewers' queue)",
        "Page[ModelValidation]", 200, paginated=True, query=(*_PAGE, "status"), headers=_PH,
    ),
    EndpointDecl(
        "GET", _VAL, "get_validation", "A validation: status, results, approvals, history",
        "ModelValidation", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _VAL + "/evidence", "list_validation_evidence",
        "Every check result with its evidence", "Page[CheckResult]", 200, errors=_NF,
        paginated=True, query=_PAGE, headers=_PH,
    ),
    EndpointDecl(
        "POST", _VAL + ":cancel", "cancel_validation", "Stop running checks (back to draft)",
        "ModelValidation", 200, request="ValidationNote",
        errors=(*_BODY, *_NF, _E.VALIDATION_TRANSITION_INVALID), headers=_PH,
    ),
    EndpointDecl(
        "POST", _VAL + ":resubmit", "resubmit_validation",
        "Run the checks again after a failure or a rejection", "ModelValidation", 202,
        request="ValidationNote",
        errors=(*_BODY, *_NF, _E.VALIDATION_TRANSITION_INVALID, _E.QUOTA_EXCEEDED),
        headers=_RUNH,
    ),
    EndpointDecl(
        "POST", _VAL + "/approvals", "decide_validation",
        "A reviewer approves or rejects (never the submitter; audited)", "ModelValidation",
        200, request="ApprovalCreate",
        errors=(*_BODY, *_NF, *_FB, _E.SELF_APPROVAL_FORBIDDEN,
                _E.VALIDATION_TRANSITION_INVALID, _E.CONFLICT),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", _VAL + ":deprecate", "deprecate_validation",
        "Retire a validated model version (audited with the reason)", "ModelValidation", 200,
        request="ValidationNote",
        errors=(*_BODY, *_NF, *_FB, _E.VALIDATION_TRANSITION_INVALID), headers=_PH,
    ),
    EndpointDecl(
        "POST", _VAL + "/evidence-pack", "export_evidence_pack",
        "The audit export (JSON, and a signed link to the HTML rendering)", "EvidencePack",
        200, request="EvidencePackRequest", errors=(*_BODY, *_NF), headers=_PH,
    ),
)  # fmt: skip
"""The M3.5 endpoint table (workflows, governance, explorers, optimisation, About cards;
additive to :data:`V04_ENDPOINTS`)."""

_UPL = "/v1/datasets/{dataset_id}/uploads/{upload_id}"

M4_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    EndpointDecl(
        "POST", _UPL + "/inspect", "inspect_upload",
        "List the groups and arrays of an upload (an inspect run; a finished inspection "
        "is returned as-is)", "Run", 202,
        errors=(*_NF, _E.CONFLICT, _E.QUOTA_EXCEEDED), headers=_RUNH,
    ),
    EndpointDecl(
        "GET", _UPL + "/inspection", "get_upload_inspection",
        "The groups and arrays an inspect run found (409 NOT_READY while it runs)",
        "UploadInspection", 200, errors=(*_NF, _E.NOT_READY), headers=_PH,
    ),
)  # fmt: skip
"""The M4 endpoint table (tree datasets: upload inspection; part of :data:`ENDPOINTS`)."""


# =========================================================================== v0.11: run tracking
#
# User-defined metrics (series of points keyed by metric key + labels), write-once params,
# mutable tags, the run name and note. Keys, limits and the list_runs search grammar live in
# mapi_spec.tracking; the run-event payloads in mapi_spec.run.


class MetricSeries(_Response):
    """Summary of one metric series (key + labels) of a run; the newest attempt that logged it."""

    key: MetricKey
    labels: dict[str, str] = Field(default_factory=dict)
    attempt: int = Field(..., ge=1)
    count: int = Field(..., ge=0, description="Stored points")
    last: float = Field(..., description="Value of the newest point (by time, then step)")
    last_step: int | None = Field(None, description="Step of the newest point; null for a scalar")
    min: float
    max: float
    first_ts: AwareDatetime
    last_ts: AwareDatetime

    model_config = _examples(
        {
            "key": "step_size",
            "labels": {"chain": "0"},
            "attempt": 1,
            "count": 1400,
            "last": 0.31,
            "last_step": 1400,
            "min": 0.02,
            "max": 1.2,
            "first_ts": _TS,
            "last_ts": "2026-10-15T09:31:00Z",
        },
        {
            "key": "rmse",
            "attempt": 1,
            "count": 1,
            "last": 12.7,
            "last_step": None,
            "min": 12.7,
            "max": 12.7,
            "first_ts": _TS,
            "last_ts": _TS,
        },
    )


class MetricHistorySeries(_Response):
    """The points of one series, in step order (downsampled to ``max_points`` with LTTB)."""

    labels: dict[str, str] = Field(default_factory=dict)
    attempt: int = Field(..., ge=1)
    count: int = Field(..., ge=0, description="Stored points (before downsampling)")
    downsampled: bool = False
    steps: list[int | None]
    values: list[float]
    ts: list[AwareDatetime]

    model_config = _examples(
        {
            "labels": {"chain": "0"},
            "attempt": 1,
            "count": 3,
            "downsampled": False,
            "steps": [1, 2, 3],
            "values": [0.9, 0.6, 0.45],
            "ts": [_TS, _TS, _TS],
        }
    )


class MetricHistory(_Response):
    """``GET /v1/runs/{run_id}/metrics/{key}``: every series of one metric key."""

    run_id: Id
    key: MetricKey
    series: list[MetricHistorySeries] = Field(
        default_factory=list, max_length=MAX_SERIES_PER_HISTORY
    )
    truncated: bool = Field(False, description="More series exist than were returned")

    model_config = _examples(
        {
            "run_id": _RUN_ID,
            "key": "step_size",
            "series": [MetricHistorySeries.model_json_schema()["examples"][0]],
        }
    )


class MetricPointIn(_Request):
    """One metric point written through the API (``step`` null = a scalar, newest wins)."""

    key: MetricKey
    value: float = Field(..., allow_inf_nan=False)
    step: int | None = Field(None, ge=0)
    ts: AwareDatetime | None = Field(None, description="Defaults to the time of the request")
    labels: MetricLabels = Field(default_factory=dict)

    model_config = _examples(
        {"key": "revenue_lift", "value": 0.042, "labels": {"region": "north"}},
        {"key": "loss", "value": 1.23, "step": 400},
    )


class MetricsWrite(_Request):
    """``POST /v1/runs/{run_id}/metrics``: log metric points to a run (any state)."""

    metrics: list[MetricPointIn] = Field(..., min_length=1, max_length=MAX_POINTS_PER_WRITE)

    model_config = _examples(
        {"metrics": [{"key": "revenue_lift", "value": 0.042}, {"key": "loss", "value": 1.23,
                                                               "step": 400}]}
    )  # fmt: skip


class MetricsWriteResult(_Response):
    """Points stored, and points that repeated an existing (series, step) and were ignored."""

    accepted: int = Field(..., ge=0)
    duplicates: int = Field(..., ge=0)

    model_config = _examples({"accepted": 2, "duplicates": 0})


class RunParam(_Response):
    """One run parameter. ``value`` is the text form; ``value_num`` is set for numbers."""

    key: ParamKey
    value: str
    value_num: float | None = None
    source: Literal["runner", "api"]
    logged_at: AwareDatetime

    model_config = _examples(
        {"key": "fit.draws", "value": "1000", "value_num": 1000.0, "source": "runner",
         "logged_at": _TS},
        {"key": "settings.adstock.l_max", "value": "4", "value_num": 4.0, "source": "runner",
         "logged_at": _TS},
    )  # fmt: skip


class ParamsWrite(_Request):
    """``POST /v1/runs/{run_id}/params``: params are write-once (a different value is a 409)."""

    params: dict[ParamKey, ParamValue] = Field(..., min_length=1, max_length=MAX_PARAMS_PER_WRITE)

    model_config = _examples({"params": {"analyst": "kim", "holdout_weeks": 8}})


class ParamsWriteResult(_Response):
    """Params stored, and params already stored with the same value."""

    accepted: int = Field(..., ge=0)
    unchanged: int = Field(..., ge=0)

    model_config = _examples({"accepted": 2, "unchanged": 0})


class RunPatch(_Request):
    """Merge patch: a field left out is unchanged; ``null`` clears name/note; a tag set to
    ``null`` is deleted. ``experiment_id`` (v0.14) moves the run to another experiment;
    ``null`` takes it out of its experiment."""

    name: str | None = Field(None, max_length=MAX_RUN_NAME_CHARS)
    note: str | None = Field(None, max_length=MAX_RUN_NOTE_CHARS)
    tags: dict[TagKey, Annotated[str, Field(max_length=MAX_TAG_VALUE_CHARS)] | None] | None = Field(
        None, max_length=MAX_TAGS_PER_RUN
    )
    experiment_id: Id | None = None

    model_config = _examples(
        {"name": "weekly sales, adstock 4", "tags": {"stage": "candidate", "old": None}},
        {"note": "Holdout error is high in week 52 (holiday)."},
        {"experiment_id": "exp_01jaf3f1g2h3j4k5m6n7p8q9r0"},
    )

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str | None) -> str | None:
        return (v.strip() or None) if v is not None else None

    @field_validator("tags")
    @classmethod
    def _not_reserved(cls, v: dict[str, str | None] | None) -> dict[str, str | None] | None:
        bad = sorted(k for k in v or {} if k.startswith(RESERVED_TAG_PREFIX))
        if bad:
            raise ValueError(f"tag keys {bad} are reserved (prefix {RESERVED_TAG_PREFIX!r})")
        return v

    @model_validator(mode="after")
    def _some_field(self) -> RunPatch:
        if not self.model_fields_set:
            raise ValueError("set at least one of name, note, tags or experiment_id")
        return self


class TrackingFrame(_Response):
    """Data of the SSE ``tracking`` frame: the series that changed since the last frame, and
    whether params, tags or (v0.14) media changed (fetch them again)."""

    run_id: Id
    series: list[MetricSeries] = Field(default_factory=list, max_length=200)
    params: bool = False
    tags: bool = False
    media: bool = Field(False, description="Media changed since the last frame (v0.14)")

    model_config = _examples(
        {
            "run_id": _RUN_ID,
            "series": [MetricSeries.model_json_schema()["examples"][0]],
            "params": True,
        }
    )


_RUNS = "/v1/runs/{run_id}"

V011_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    EndpointDecl(
        "PATCH", _RUNS, "update_run", "Set the name, note or tags of a run (merge patch)",
        "Run", 200, request="RunPatch", errors=(*_NF, *_BODY), headers=_PH,
    ),
    EndpointDecl(
        "GET", _RUNS + "/metrics", "list_run_metrics",
        "Metric series of a run with their summaries (order: key, labels)",
        "Page[MetricSeries]", 200, errors=_NF, headers=_PH, paginated=True,
        query=(*_PAGE, "key", "attempt"),
    ),
    EndpointDecl(
        "GET", _RUNS + "/metrics/{key}", "get_metric_history",
        "Points of one metric key, every series downsampled to max_points",
        "MetricHistory", 200, errors=(*_NF, *_BODY), headers=_PH,
        query=("max_points", "attempt", "label"),
    ),
    EndpointDecl(
        "POST", _RUNS + "/metrics", "log_run_metrics",
        "Log metric points to a run (also after it finished)", "MetricsWriteResult", 200,
        request="MetricsWrite", errors=(*_NF, *_BODY, _E.QUOTA_EXCEEDED), headers=_PH,
    ),
    EndpointDecl(
        "GET", _RUNS + "/params", "list_run_params", "Params of a run (order: key)",
        "Page[RunParam]", 200, errors=_NF, headers=_PH, paginated=True,
        query=(*_PAGE, "prefix"),
    ),
    EndpointDecl(
        "POST", _RUNS + "/params", "log_run_params",
        "Log params to a run (write-once: a different value is a 409)", "ParamsWriteResult",
        200, request="ParamsWrite",
        errors=(*_NF, *_BODY, _E.CONFLICT, _E.QUOTA_EXCEEDED), headers=_PH,
    ),
)  # fmt: skip
"""The v0.11 endpoint table (run tracking; part of :data:`ENDPOINTS`)."""

# =================================== v0.14: media, experiments, saved views, comparison
#
# Media a run logged (images and tables; names, limits and the byte checks live in
# mapi_spec.media), experiments (named groups of runs), saved run views (a list_runs query
# with a name) and the run comparison.

_EXP_ID = "exp_01jaf3f1g2h3j4k5m6n7p8q9r0"
_VIEW_ID = "rv_01jaf3g1h2j3k4m5n6p7q8r9s0"
_MEDIA_ID = "rm_01jaf3h1j2k3m4n5p6q7r8s9t0"
_RUN_ID_2 = "run_01jaf3q2x8m9v7k5h4g3f2e1d1"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class RunMedia(_Response):
    """An image or a table a run logged. ``caption`` is untrusted text; ``url`` is a signed GET
    of the stored copy (verify ``size`` and ``crc32c`` after the download)."""

    id: Id
    run_id: Id
    attempt: int = Field(..., ge=1)
    key: MetricKey
    labels: dict[str, str] = Field(default_factory=dict)
    step: int | None = None
    kind: MediaKind
    content_type: MediaContentType
    size: int = Field(..., ge=1)
    sha256: Sha256
    crc32c: Crc32c
    width: int | None = None
    height: int | None = None
    caption: str | None = None
    source: Literal["runner", "api"]
    created_at: AwareDatetime
    url: str | None = Field(None, exclude_if=lambda v: v is None)
    expires_at: AwareDatetime | None = Field(None, exclude_if=lambda v: v is None)

    model_config = _examples(
        {
            "id": _MEDIA_ID,
            "run_id": _RUN_ID,
            "attempt": 1,
            "key": "samples",
            "labels": {"split": "val"},
            "step": 3,
            "kind": "image",
            "content_type": "image/png",
            "size": 12034,
            "sha256": _SHA,
            "crc32c": "4waSgw==",
            "width": 64,
            "height": 64,
            "caption": "Predicted classes, epoch 3",
            "source": "runner",
            "created_at": _TS,
            "url": "http://127.0.0.1:4443/download/storage/v1/b/mapi-local-bundles/o/t%2Fdefault"
            "%2Frun-media%2Frun_01jaf3q2x8m9v7k5h4g3f2e1d0%2F" + "3f" * 32 + ".png?alt=media",
            "expires_at": "2026-10-15T09:45:00Z",
        },
        {
            "id": _MEDIA_ID,
            "run_id": _RUN_ID,
            "attempt": 1,
            "key": "confusion_counts",
            "kind": "table",
            "content_type": "application/json",
            "size": 412,
            "sha256": _SHA,
            "crc32c": "4waSgw==",
            "source": "api",
            "created_at": _TS,
        },
    )


class MediaKeySummary(_Response):
    """One media series (key + labels) of a run: how many items and which steps."""

    key: MetricKey
    labels: dict[str, str] = Field(default_factory=dict)
    kind: MediaKind
    count: int = Field(..., ge=0)
    first_step: int | None = None
    last_step: int | None = None
    last_created_at: AwareDatetime

    model_config = _examples(
        {
            "key": "samples",
            "labels": {"split": "val"},
            "kind": "image",
            "count": 5,
            "first_step": 0,
            "last_step": 4,
            "last_created_at": _TS,
        }
    )


class MediaWrite(_Request):
    """``POST /v1/runs/{run_id}/media``: log one image (PNG/JPEG) or table (JSON) to a run.

    ``data`` is the standard base64 of the bytes (at most :data:`MAX_API_MEDIA_BYTES` decoded).
    A table is UTF-8 JSON of a :class:`~mapi_spec.media.MediaTable`.
    """

    key: MetricKey
    kind: MediaKind
    content_type: MediaContentType
    data: str = Field(..., min_length=4, max_length=4 * ((MAX_API_MEDIA_BYTES + 2) // 3))
    step: int | None = Field(None, ge=0)
    labels: MetricLabels = Field(default_factory=dict)
    caption: str | None = Field(None, max_length=MAX_MEDIA_CAPTION_CHARS)

    model_config = _examples(
        {
            "key": "confusion_counts",
            "kind": "table",
            "content_type": "application/json",
            "data": "eyJjb2x1bW5zIjpbImNsYXNzIiwibiJdLCJyb3dzIjpbWyJjYXQiLDNdXX0=",
            "caption": "Holdout counts per class",
        },
        {
            "key": "samples",
            "kind": "image",
            "content_type": "image/png",
            "data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNgAAAAAgAB"
            "4iG8MwAAAABJRU5ErkJggg==",
            "step": 0,
        },
    )

    @model_validator(mode="after")
    def _bytes(self) -> MediaWrite:
        data = self.decoded()
        if len(data) > MAX_API_MEDIA_BYTES:
            raise ValueError(
                f"the media has {len(data):,} bytes; the API accepts at most "
                f"{MAX_API_MEDIA_BYTES:,} (log larger images from the run)"
            )
        check_media(self.kind, self.content_type, data)
        return self

    def decoded(self) -> bytes:
        """The bytes of ``data`` (strict standard base64; :class:`ValueError` otherwise)."""
        try:
            return base64.b64decode(self.data, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("data is not standard base64") from None


def _experiment_name(v: str | None) -> str | None:
    if v is None:
        return None
    out = v.strip()
    if not out:
        raise ValueError("the name is empty")
    if _CONTROL.search(out):
        raise ValueError("the name contains a control character")
    return out


class Experiment(_Response):
    """A named group of runs in a project (v0.14). A run is in at most one experiment."""

    id: Id
    name: str
    description: str | None = Field(None, description="Untrusted text")
    archived: bool = Field(False, description="An archived experiment accepts no new runs")
    created_by: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    run_count: int = Field(0, ge=0)
    last_run_at: AwareDatetime | None = None

    model_config = _examples(
        {
            "id": _EXP_ID,
            "name": "adstock length study",
            "description": "Compare adstock lengths 2, 4 and 8 on weekly sales.",
            "archived": False,
            "created_by": "usr_01jaf3a9b8c7d6e5f4g3h2j1k0",
            "created_at": _TS,
            "updated_at": _TS,
            "run_count": 6,
            "last_run_at": "2026-10-15T10:30:00Z",
        }
    )


class ExperimentCreate(_Request):
    """``POST /v1/experiments``: names are unique in a project (case is ignored)."""

    name: str = Field(..., min_length=1, max_length=MAX_EXPERIMENT_NAME_CHARS)
    description: str | None = Field(None, max_length=MAX_EXPERIMENT_DESCRIPTION_CHARS)

    model_config = _examples(
        {"name": "adstock length study", "description": "Compare adstock lengths 2, 4 and 8."}
    )

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        out = _experiment_name(v)
        assert out is not None
        return out


class ExperimentPatch(_Request):
    """Merge patch of an experiment: a field left out is unchanged; ``description: null``
    clears the description (``name: null`` and ``archived: null`` change nothing)."""

    name: str | None = Field(None, min_length=1, max_length=MAX_EXPERIMENT_NAME_CHARS)
    description: str | None = Field(None, max_length=MAX_EXPERIMENT_DESCRIPTION_CHARS)
    archived: bool | None = None

    model_config = _examples({"name": "adstock study (final)"}, {"archived": True})

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return _experiment_name(v)

    @model_validator(mode="after")
    def _some_field(self) -> ExperimentPatch:
        if not self.model_fields_set:
            raise ValueError("set at least one of name, description or archived")
        return self


class ExperimentRunsWrite(_Request):
    """``POST /v1/experiments/{experiment_id}/runs``: move runs into the experiment (``add``;
    a run leaves its previous experiment) or out of it (``remove``)."""

    add: list[Id] = Field(default_factory=list, max_length=MAX_EXPERIMENT_RUNS_WRITE)
    remove: list[Id] = Field(default_factory=list, max_length=MAX_EXPERIMENT_RUNS_WRITE)

    model_config = _examples({"add": [_RUN_ID, _RUN_ID_2]}, {"remove": [_RUN_ID]})

    @model_validator(mode="after")
    def _ids(self) -> ExperimentRunsWrite:
        if not self.add and not self.remove:
            raise ValueError("give at least one run id in add or remove")
        both = sorted(set(self.add) & set(self.remove))
        if both:
            raise ValueError(f"run ids {both} are in add and in remove")
        return self


class ExperimentRunsResult(_Response):
    """Runs moved, and the ids that are not runs of the project (nothing was done for them)."""

    added: int = Field(..., ge=0)
    removed: int = Field(..., ge=0)
    missing: list[Id] = Field(default_factory=list)

    model_config = _examples({"added": 2, "removed": 0})


class RunViewQuery(StrictModel):
    """The ``list_runs`` query of a saved view; every filter, order and column is parsed with
    the run-search grammar of :mod:`mapi_spec.tracking` at validation."""

    kind: RunKind | None = None
    state: RunState | None = None
    name: str | None = Field(None, max_length=MAX_RUN_NAME_CHARS)
    spec_id: Id | None = None
    experiment_id: Id | None = None
    parent_run_id: Id | None = None
    tags: list[str] = Field(default_factory=list, max_length=16)
    filters: list[str] = Field(default_factory=list, max_length=MAX_RUN_FILTERS)
    order_by: str | None = Field(None, max_length=512)
    columns: list[str] = Field(default_factory=list, max_length=MAX_RUN_COLUMNS)

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_extra={
            "examples": [
                {
                    "kind": "fit",
                    "filters": ["metric.rmse < 15"],
                    "order_by": "metric.rmse",
                    "columns": ["metric.rmse"],
                },
                {"tags": ["team:growth", "candidate"], "state": "succeeded"},
            ]
        },
    )

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        for item in v:
            key, _, _ = item.partition(":")
            check_tag_key(key, reserved=True)
        return v

    @field_validator("filters")
    @classmethod
    def _filters(cls, v: list[str]) -> list[str]:
        for item in v:
            parse_run_filter(item)
        return v

    @field_validator("order_by")
    @classmethod
    def _order(cls, v: str | None) -> str | None:
        if v is not None:
            parse_run_order(v)
        return v

    @field_validator("columns")
    @classmethod
    def _columns(cls, v: list[str]) -> list[str]:
        for item in v:
            parse_run_ref(item)
        return v


_VIEW_QUERY_EXAMPLE: dict[str, Any] = {
    "kind": "fit",
    "experiment_id": _EXP_ID,
    "filters": ["metric.rmse < 15", "param.settings.adstock.l_max >= 4"],
    "order_by": "metric.rmse",
    "columns": ["metric.rmse", "metric.loss{split=val}.min", "param.settings.adstock.l_max"],
}


class RunView(_Response):
    """A saved runs-table view: a name and a ``list_runs`` query, shared in the project."""

    id: Id
    name: str
    experiment_id: Id | None = Field(None, description="The experiment the view belongs to")
    query: RunViewQuery
    created_by: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime

    model_config = _examples(
        {
            "id": _VIEW_ID,
            "name": "best adstock fits",
            "experiment_id": _EXP_ID,
            "query": _VIEW_QUERY_EXAMPLE,
            "created_by": "usr_01jaf3a9b8c7d6e5f4g3h2j1k0",
            "created_at": _TS,
            "updated_at": _TS,
        }
    )


class RunViewCreate(_Request):
    """``POST /v1/run-views``: names are unique per project and experiment (case is ignored)."""

    name: str = Field(..., min_length=1, max_length=MAX_EXPERIMENT_NAME_CHARS)
    experiment_id: Id | None = None
    query: RunViewQuery

    model_config = _examples(
        {"name": "best adstock fits", "experiment_id": _EXP_ID, "query": _VIEW_QUERY_EXAMPLE}
    )

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        out = _experiment_name(v)
        assert out is not None
        return out


class RunViewPatch(_Request):
    """Change the name or the query of a saved view."""

    name: str | None = Field(None, min_length=1, max_length=MAX_EXPERIMENT_NAME_CHARS)
    query: RunViewQuery | None = None

    model_config = _examples({"name": "best fits"}, {"query": {"order_by": "-metric.r2"}})

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return _experiment_name(v)

    @model_validator(mode="after")
    def _some_field(self) -> RunViewPatch:
        if self.name is None and self.query is None:
            raise ValueError("set the name or the query")
        return self


class RunKeyCount(_Response):
    """A metric series, param key or tag key, and how many runs have it."""

    key: str
    labels: dict[str, str] = Field(default_factory=dict)
    runs: int = Field(..., ge=0)

    model_config = _examples(
        {"key": "loss", "labels": {"split": "val"}, "runs": 8}, {"key": "team", "runs": 5}
    )


class RunKeys(_Response):
    """``GET /v1/run-keys``: the tracked keys of the runs of a project (or an experiment),
    most common first; the column picker of the runs table reads it."""

    metrics: list[RunKeyCount] = Field(default_factory=list, max_length=500)
    params: list[RunKeyCount] = Field(default_factory=list, max_length=500)
    tags: list[RunKeyCount] = Field(default_factory=list, max_length=200)
    truncated: bool = Field(False, description="A list was capped")

    model_config = _examples(
        {
            "metrics": [
                {"key": "rmse", "runs": 12},
                {"key": "loss", "labels": {"split": "val"}, "runs": 8},
            ],
            "params": [{"key": "settings.adstock.l_max", "runs": 12}],
            "tags": [{"key": "team", "runs": 5}],
        }
    )


class CompareSummary(MetricSeries):
    """The summary of one metric series of one compared run."""

    run_id: Id

    model_config = _examples(
        {**MetricSeries.model_json_schema()["examples"][1], "run_id": _RUN_ID},
        {**MetricSeries.model_json_schema()["examples"][0], "run_id": _RUN_ID_2},
    )


class CompareSeries(_Response):
    """The history of one series of one compared run (``steps`` and ``values`` have equal
    lengths; downsampled to ``max_points``)."""

    run_id: Id
    labels: dict[str, str] = Field(default_factory=dict)
    attempt: int = Field(..., ge=1)
    count: int = Field(..., ge=0, description="Stored points (before downsampling)")
    downsampled: bool = False
    steps: list[int | None]
    values: list[float]

    model_config = _examples(
        {"run_id": _RUN_ID, "labels": {"split": "val"}, "attempt": 1, "count": 3,
         "steps": [1, 2, 3], "values": [0.9, 0.6, 0.45]}
    )  # fmt: skip

    @model_validator(mode="after")
    def _columns(self) -> CompareSeries:
        if len(self.steps) != len(self.values):
            raise ValueError("steps and values must have the same length")
        return self


class CompareMetric(_Response):
    """Every series of one metric key, over the compared runs."""

    key: MetricKey
    series: list[CompareSeries] = Field(
        default_factory=list, max_length=MAX_COMPARE_RUNS * MAX_COMPARE_SERIES
    )

    model_config = _examples(
        {"key": "loss", "series": [CompareSeries.model_json_schema()["examples"][0]]}
    )


class CompareParam(_Response):
    """One param key over the compared runs (run id -> text value; ``null``: not logged)."""

    key: str
    values: dict[str, str | None]
    differs: bool = Field(..., description="Two runs have different values (or one has none)")

    model_config = _examples(
        {"key": "settings.adstock.l_max", "values": {_RUN_ID: "4", _RUN_ID_2: "8"},
         "differs": True},
        {"key": "fit.draws", "values": {_RUN_ID: "1000", _RUN_ID_2: None}, "differs": True},
    )  # fmt: skip


class CompareMedia(_Response):
    """One media series (key + labels) of one compared run, thinned evenly (the last is kept)."""

    run_id: Id
    key: MetricKey
    labels: dict[str, str] = Field(default_factory=dict)
    kind: MediaKind
    items: list[RunMedia] = Field(default_factory=list, max_length=MAX_COMPARE_MEDIA_ITEMS)

    model_config = _examples(
        {
            "run_id": _RUN_ID,
            "key": "samples",
            "labels": {"split": "val"},
            "kind": "image",
            "items": [RunMedia.model_json_schema()["examples"][0]],
        }
    )


class RunCompare(_Response):
    """``GET /v1/run-compare``: runs side by side (summaries, histories, params, media)."""

    runs: list[Run] = Field(..., min_length=2, max_length=MAX_COMPARE_RUNS)
    summaries: list[CompareSummary] = Field(default_factory=list, max_length=1000)
    metrics: list[CompareMetric] = Field(default_factory=list, max_length=MAX_COMPARE_KEYS)
    params: list[CompareParam] = Field(default_factory=list, max_length=MAX_COMPARE_PARAMS)
    media: list[CompareMedia] = Field(
        default_factory=list, max_length=MAX_COMPARE_RUNS * MAX_COMPARE_MEDIA_KEYS * 16
    )
    truncated: dict[Literal["summaries", "series", "params", "media"], bool] = Field(
        default_factory=dict, description="True for a part that was capped"
    )

    model_config = _examples(
        {
            "runs": [
                Run.model_json_schema()["examples"][0],
                {**Run.model_json_schema()["examples"][0], "id": _RUN_ID_2, "state": "succeeded"},
            ],
            "summaries": [{**MetricSeries.model_json_schema()["examples"][1], "run_id": _RUN_ID}],
            "metrics": [
                {
                    "key": "loss",
                    "series": [
                        {"run_id": _RUN_ID, "labels": {"split": "val"}, "attempt": 1,
                         "count": 3, "steps": [1, 2, 3], "values": [0.9, 0.6, 0.45]},
                        {"run_id": _RUN_ID_2, "labels": {"split": "val"}, "attempt": 1,
                         "count": 3, "steps": [1, 2, 3], "values": [0.8, 0.5, 0.41]},
                    ],
                }
            ],
            "params": [CompareParam.model_json_schema()["examples"][0]],
            "media": [CompareMedia.model_json_schema()["examples"][0]],
            "truncated": {"params": False},
        }
    )  # fmt: skip


_EXP = "/v1/experiments/{experiment_id}"

V014_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    EndpointDecl(
        "GET", _RUNS + "/media", "list_run_media",
        "Media (images, tables) of a run (order: key, labels, step)", "Page[RunMedia]", 200,
        errors=_NF, headers=_PH, paginated=True,
        query=(*_PAGE, "key", "kind", "attempt", "links"),
    ),
    EndpointDecl(
        "GET", _RUNS + "/media/{media_id}", "get_run_media",
        "One media item of a run, with a signed download link", "RunMedia", 200, errors=_NF,
        headers=_PH,
    ),
    EndpointDecl(
        "POST", _RUNS + "/media", "log_run_media",
        "Log an image or a table to a run (also after it finished)", "RunMedia", 201,
        request="MediaWrite",
        errors=(*_NF, *_BODY, _E.QUOTA_EXCEEDED, _E.PAYLOAD_TOO_LARGE), headers=_PH,
    ),
    EndpointDecl(
        "GET", _RUNS + "/media-keys", "list_run_media_keys",
        "Media series of a run with their counts and steps (order: key, labels)",
        "Page[MediaKeySummary]", 200, errors=_NF, headers=_PH, paginated=True,
        query=(*_PAGE, "attempt"),
    ),
    EndpointDecl(
        "GET", "/v1/run-compare", "compare_runs",
        "Compare 2 to 10 runs: metric summaries and histories, params and media",
        "RunCompare", 200, errors=(*_NF, *_BODY), headers=_PH,
        query=("run", "key", "media_key", "max_points", "params"),
    ),
    EndpointDecl(
        "GET", "/v1/run-keys", "list_run_keys",
        "Metric, param and tag keys of the runs of a project or an experiment", "RunKeys", 200,
        errors=_BODY, headers=_PH, query=("experiment_id", "prefix"),
    ),
    EndpointDecl(
        "GET", "/v1/experiments", "list_experiments", "List experiments (newest first)",
        "Page[Experiment]", 200, headers=_PH, paginated=True,
        query=(*_PAGE, "name", "archived"),
    ),
    EndpointDecl(
        "POST", "/v1/experiments", "create_experiment", "Create an experiment", "Experiment",
        201, request="ExperimentCreate", errors=(*_BODY, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "GET", _EXP, "get_experiment", "Get an experiment", "Experiment", 200, errors=_NF,
        headers=_PH,
    ),
    EndpointDecl(
        "PATCH", _EXP, "update_experiment",
        "Rename, describe, archive or unarchive an experiment", "Experiment", 200,
        request="ExperimentPatch", errors=(*_NF, *_BODY, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _EXP, "delete_experiment",
        "Delete an experiment (its runs stay; its saved views are deleted)", None, 204,
        errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _EXP + "/runs", "update_experiment_runs",
        "Add runs to an experiment or remove them", "ExperimentRunsResult", 200,
        request="ExperimentRunsWrite", errors=(*_NF, *_BODY, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "GET", "/v1/run-views", "list_run_views", "List saved run views (order: name)",
        "Page[RunView]", 200, headers=_PH, paginated=True, query=(*_PAGE, "experiment_id"),
    ),
    EndpointDecl(
        "POST", "/v1/run-views", "create_run_view", "Save a run view", "RunView", 201,
        request="RunViewCreate", errors=(*_BODY, _E.CONFLICT, _E.QUOTA_EXCEEDED), headers=_PH,
    ),
    EndpointDecl(
        "PATCH", "/v1/run-views/{view_id}", "update_run_view",
        "Rename a saved run view or change its query", "RunView", 200,
        request="RunViewPatch", errors=(*_NF, *_BODY, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "DELETE", "/v1/run-views/{view_id}", "delete_run_view", "Delete a saved run view",
        None, 204, errors=_NF, headers=_PH,
    ),
)  # fmt: skip
"""The v0.14 endpoint table (media, comparison, experiments, saved views; part of
:data:`ENDPOINTS`)."""

_UPLOAD = "/v1/datasets/{dataset_id}/uploads/{upload_id}"
V015_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    EndpointDecl(
        "GET", _UPLOAD, "get_upload",
        "An upload and whether its file arrived (resume an upload)", "UploadSession", 200,
        errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _UPLOAD + "/renew", "renew_upload",
        "Sign a fresh PUT URL for an upload whose file did not arrive", "UploadSession", 200,
        errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/datasets/{dataset_id}/blobs/missing", "find_missing_images",
        "Which images (by sha256) a collection version does not hold", "BlobMissing", 200,
        request="BlobQuery", errors=(*_BODY, *_NF, _E.CONFLICT), headers=_PH,
    ),
)  # fmt: skip
"""The v0.15 endpoint table (resumable uploads, image collections; part of
:data:`ENDPOINTS`)."""

# ======================================================== v0.16: client dashboards, share links
#
# The DTOs live in mapi_spec.dashboards (re-exported here). Project routes act in the
# X-Mapi-Project project and name the dashboard with {dashboard_id}; /v1/share-sessions and
# /v1/shared/... are public routes authorised by a share session (X-Mapi-Share) instead.

_DSH = "/v1/dashboards/{dashboard_id}"
_SH = (SHARE_SESSION_HEADER,)
_IF_MATCH = "If-Match"
_DASH_RUN_ERRORS = (
    _E.DASHBOARD_INPUT_DISABLED,
    _E.DASHBOARD_LIVE_PAUSED,
    _E.DASHBOARD_RUN_LIMIT,
    _E.QUOTA_EXCEEDED,
    _E.IDEMPOTENCY_CONFLICT,
)
# v0.19 (D16): a dashboard whose readouts or model used uploaded code is refused (403) on
# share links, share sessions and every client-reachable read or input
_UC = _E.UPLOADED_CODE_NOT_SHAREABLE
_SHARE_ERRORS = (_E.UNAUTHENTICATED, _E.LINK_EXPIRED, _E.RATE_LIMITED, _UC)
_RQ = ("kind", "before_seq", "limit")

V016_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    # analyst: dashboards, revisions, grants, share links (clients list and read too)
    EndpointDecl(
        "GET", "/v1/dashboards", "list_dashboards",
        "Dashboards of the project (a client sees only the published ones granted to them)",
        "Page[DashboardSummary]", 200, headers=_PH, paginated=True, query=(*_PAGE, "status"),
    ),
    EndpointDecl(
        "POST", "/v1/dashboards", "create_dashboard", "Create a dashboard draft", "Dashboard",
        201, request="DashboardCreate",
        errors=(*_BODY, _E.CONFLICT, _E.DASHBOARD_LAYOUT_RETIRED), headers=_PH,
    ),
    EndpointDecl(
        "GET", _DSH, "get_dashboard",
        "A dashboard (viewers and up: Dashboard; a client: ClientDashboard)", "Dashboard", 200,
        errors=(*_NF, _UC), headers=_PH,
    ),
    EndpointDecl(
        "PUT", _DSH + "/draft", "update_dashboard_draft",
        "Replace the draft spec (If-Match: the draft_etag)", "Dashboard", 200,
        request="DashboardDraftUpdate",
        errors=(*_BODY, *_NF, _E.DASHBOARD_SPEC_STALE, _E.PRECONDITION_FAILED,
                _E.DASHBOARD_LAYOUT_RETIRED),
        headers=(*_PH, _IF_MATCH),
    ),
    EndpointDecl(
        "POST", _DSH + ":validate", "validate_dashboard",
        "Check whether the draft can be published", "DashboardValidation", 200, errors=_NF,
        headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + ":publish", "publish_dashboard",
        "Publish the draft as a new revision (needs runner; queues a baseline readout)",
        "Dashboard", 200,
        errors=(*_NF, *_FB, _E.SCHEMA_INVALID, _E.NOT_READY, _E.CONFLICT,
                _E.DASHBOARD_SPEC_STALE),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + ":archive", "archive_dashboard",
        "Archive a dashboard (revokes its share links)", "Dashboard", 200, errors=_NF,
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _DSH + "/revisions", "list_dashboard_revisions",
        "Published revisions (newest first)", "Page[DashboardRevision]", 200, errors=_NF,
        headers=_PH, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", _DSH + "/grants", "list_dashboard_grants", "Client users who see the dashboard",
        "Page[DashboardGrant]", 200, errors=_NF, headers=_PH, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "PUT", _DSH + "/grants/{user_id}", "put_dashboard_grant",
        "Grant the dashboard to a member of the project (idempotent)", "DashboardGrant", 200,
        errors=(*_NF, _E.CONFLICT, _UC), headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _DSH + "/grants/{user_id}", "delete_dashboard_grant",
        "Take the dashboard away from a user (idempotent)", None, 204, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _DSH + "/shares", "list_dashboard_shares", "Share links (never their tokens)",
        "Page[DashboardShare]", 200, errors=_NF, headers=_PH, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "POST", _DSH + "/shares", "create_dashboard_share",
        "Create a share link (its token is shown once)", "DashboardShareCreated", 201,
        request="DashboardShareCreate",
        errors=(*_BODY, *_NF, *_FB, _E.DASHBOARD_NOT_PUBLISHED, _UC), headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + "/shares/{share_id}:revoke", "revoke_dashboard_share",
        "Revoke a share link (idempotent; the next request with it fails)", "DashboardShare",
        200, errors=_NF, headers=_PH,
    ),
    # inputs (clients too): the grid, what-ifs, scenarios, actuals
    EndpointDecl(
        "GET", _DSH + "/grid", "get_dashboard_grid",
        "The response grid of the pinned version, clipped to the dashboard's channels",
        "DashboardGrid", 200, errors=(*_NF, _E.DASHBOARD_INPUT_DISABLED, _UC), headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + "/whatif:evaluate", "evaluate_dashboard_whatif",
        "Evaluate a spend plan on the grid (no run, nothing saved)", "WhatIfResult", 200,
        request="WhatIfRequest",
        errors=(*_BODY, *_NF, _E.SCENARIO_OUT_OF_RANGE, _E.DASHBOARD_INPUT_DISABLED, _UC),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + "/scenarios", "save_dashboard_scenario",
        "Save a scenario as a private readout (exact: a score run; Prefer: wait=N -> 200 "
        "with the readout if done, else 202 with its header)", "Readout", 200,
        request="ScenarioSave",
        errors=(*_BODY, *_NF, _E.SCENARIO_OUT_OF_RANGE, *_DASH_RUN_ERRORS, _UC),
        headers=(*_PH, IDEMPOTENCY_KEY_HEADER, PREFER_HEADER),
    ),
    EndpointDecl(
        "GET", _DSH + "/actuals/template", "get_dashboard_actuals_template",
        "The table an actuals upload fills in, and what happens to the numbers",
        "ActualsTemplate", 200, errors=(*_NF, _E.DASHBOARD_INPUT_DISABLED, _UC), headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + "/actuals", "submit_dashboard_actuals",
        "Send new actuals: a readout compares (or conditions) the model on them; optionally "
        "ask the analyst for a refit", "ReadoutHeader", 202, request="ActualsSubmit",
        errors=(*_BODY, *_NF, _E.ACTUALS_INVALID, _E.ACTUALS_NOT_SUPPORTED,
                _E.PAYLOAD_TOO_LARGE, *_DASH_RUN_ERRORS, _UC),
        headers=(*_PH, IDEMPOTENCY_KEY_HEADER),
    ),
    # readouts
    EndpointDecl(
        "GET", _DSH + "/readouts", "list_dashboard_readouts",
        "Readouts newest first (published, plus the caller's private ones; analysts: all)",
        "ReadoutList", 200, errors=(*_NF, _UC), headers=_PH, query=(*_RQ, "visibility"),
    ),
    EndpointDecl(
        "GET", _DSH + "/readouts/{seq}", "get_dashboard_readout",
        "One readout with its snapshot (poll it while it is being built)", "Readout", 200,
        errors=(*_NF, _UC), headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + "/readouts/{seq}:publish", "publish_dashboard_readout",
        "Publish a readout that waits for review into the history", "ReadoutHeader", 200,
        errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + "/readouts/{seq}:hide", "hide_dashboard_readout",
        "Hide a readout from clients (kept for audit)", "ReadoutHeader", 200,
        errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + ":refresh", "refresh_dashboard",
        "Queue a refresh readout of the published revision", "ReadoutHeader", 202,
        errors=(*_NF, _E.DASHBOARD_NOT_PUBLISHED, *_DASH_RUN_ERRORS),
        headers=(*_PH, IDEMPOTENCY_KEY_HEADER),
    ),
    # refit requests made with actuals uploads (editors decide; approval needs runner)
    EndpointDecl(
        "GET", _DSH + "/refit-requests", "list_dashboard_refit_requests",
        "Refit requests (newest first)", "Page[DashboardRefitRequest]", 200, errors=_NF,
        headers=_PH, paginated=True, query=(*_PAGE, "status"),
    ),
    EndpointDecl(
        "POST", _DSH + "/refit-requests/{request_id}:approve",
        "approve_dashboard_refit_request",
        "Approve a refit request: publish its readout, ingest the numbers as a dataset version "
        "and start the refit workflow as you", "DashboardRefitRequest", 200,
        request="RefitRequestDecision",
        errors=(*_NF, *_FB, _E.CONFLICT, _E.WORKFLOW_NOT_RUNNABLE, _E.QUOTA_EXCEEDED,
                _E.IDEMPOTENCY_CONFLICT),
        headers=(*_PH, IDEMPOTENCY_KEY_HEADER),
    ),
    EndpointDecl(
        "POST", _DSH + "/refit-requests/{request_id}:reject", "reject_dashboard_refit_request",
        "Reject a refit request (nothing runs)", "DashboardRefitRequest", 200,
        request="RefitRequestDecision", errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    # share links (public; the session in X-Mapi-Share authorises)
    EndpointDecl(
        "POST", "/v1/share-sessions", "create_share_session",
        "Public: exchange a share token (and its passcode) for a short-lived session",
        "ShareSession", 200, request="ShareSessionCreate",
        errors=(*_BODY, *_NF, _E.LINK_EXPIRED, _E.SHARE_PASSCODE_REQUIRED,
                _E.SHARE_PASSCODE_INVALID, _E.SHARE_LOCKED, _E.RATE_LIMITED, _UC),
    ),
    EndpointDecl(
        "POST", "/v1/share-sessions:refresh", "refresh_share_session",
        "Public: a fresh session while the link is valid", "ShareSession", 200,
        errors=_SHARE_ERRORS, headers=_SH,
    ),
    EndpointDecl(
        "GET", "/v1/shared/dashboard", "get_shared_dashboard",
        "Public: the shared dashboard (published revision)", "ClientDashboard", 200,
        errors=_SHARE_ERRORS, headers=_SH,
    ),
    EndpointDecl(
        "GET", "/v1/shared/readouts", "list_shared_readouts",
        "Public: published readouts and this link's private ones", "ReadoutList", 200,
        errors=_SHARE_ERRORS, headers=_SH, query=_RQ,
    ),
    EndpointDecl(
        "GET", "/v1/shared/readouts/{seq}", "get_shared_readout", "Public: one readout",
        "Readout", 200, errors=(*_NF, *_SHARE_ERRORS), headers=_SH,
    ),
    EndpointDecl(
        "GET", "/v1/shared/grid", "get_shared_grid",
        "Public: the response grid (the link must allow what-ifs)", "DashboardGrid", 200,
        errors=(*_SHARE_ERRORS, _E.DASHBOARD_INPUT_DISABLED), headers=_SH,
    ),
    EndpointDecl(
        "POST", "/v1/shared/whatif:evaluate", "evaluate_shared_whatif",
        "Public: evaluate a spend plan on the grid (no run)", "WhatIfResult", 200,
        request="WhatIfRequest",
        errors=(*_BODY, *_SHARE_ERRORS, _E.SCENARIO_OUT_OF_RANGE, _E.DASHBOARD_INPUT_DISABLED),
        headers=_SH,
    ),
    EndpointDecl(
        "POST", "/v1/shared/scenarios", "save_shared_scenario",
        "Public: save a scenario as this link's private readout (Prefer: wait=N)", "Readout",
        200, request="ScenarioSave",
        errors=(*_BODY, *_SHARE_ERRORS, _E.SCENARIO_OUT_OF_RANGE, *_DASH_RUN_ERRORS),
        headers=(*_SH, IDEMPOTENCY_KEY_HEADER, PREFER_HEADER),
    ),
    EndpointDecl(
        "GET", "/v1/shared/actuals/template", "get_shared_actuals_template",
        "Public: the actuals template (the link must allow uploads)", "ActualsTemplate", 200,
        errors=(*_SHARE_ERRORS, _E.DASHBOARD_INPUT_DISABLED), headers=_SH,
    ),
    EndpointDecl(
        "POST", "/v1/shared/actuals", "submit_shared_actuals",
        "Public: send new actuals (the readout waits for the analyst's review)",
        "ReadoutHeader", 202, request="ActualsSubmit",
        errors=(*_BODY, *_SHARE_ERRORS, _E.ACTUALS_INVALID, _E.ACTUALS_NOT_SUPPORTED,
                _E.PAYLOAD_TOO_LARGE, *_DASH_RUN_ERRORS),
        headers=(*_SH, IDEMPOTENCY_KEY_HEADER),
    ),
)  # fmt: skip
"""The v0.16 endpoint table (client dashboards, readouts, refit requests and share links;
part of :data:`ENDPOINTS`)."""

# ======================================================== v0.17: dashboards for any model type
#
# Layout 2 DTOs live in mapi_spec.dashboard_v2 (re-exported here). The existing actuals routes
# dispatch on the layout; /grid, /whatif:evaluate and /scenarios answer
# DASHBOARD_INPUT_DISABLED on layout 2 presets other than mmm_planner.

_V017_RUN_ERRORS = (*_DASH_RUN_ERRORS, _E.DASHBOARD_INPUT_INVALID, _E.PAYLOAD_TOO_LARGE)

V017_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    # analyst: presets, the source catalog and the layout 2 upgrade
    EndpointDecl(
        "GET", "/v1/dashboards:presets", "list_dashboard_presets",
        "Presets that fit a model version (or an endpoint), best first, and the compiled "
        "layout 2 spec of the first (nothing is saved)", "DashboardPresets", 200,
        errors=(*_NF, *_BODY), headers=_PH, query=("model_id", "version", "alias"),
    ),
    EndpointDecl(
        "GET", _DSH + "/sources", "get_dashboard_sources",
        "What the draft's model version offers to panels and inputs (outputs, metrics, "
        "scorecard checks, pictures, inputs)", "SourceCatalog", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + ":upgrade", "upgrade_dashboard",
        "Convert a layout 1 draft to layout 2 and save it as the draft (If-Match: the "
        "draft_etag; SCHEMA_INVALID with the issues when it cannot be converted); publish it "
        "as usual", "DashboardUpgrade", 200,
        errors=(*_NF, *_BODY, _E.DASHBOARD_SPEC_STALE, _E.PRECONDITION_FAILED, _E.CONFLICT),
        headers=(*_PH, _IF_MATCH),
    ),
    # inputs (clients too): scenario rows, batch scoring, downloads, pictures
    EndpointDecl(
        "POST", _DSH + "/predictions", "submit_dashboard_predictions",
        "Score scenario rows (values checked against the published revision): a private "
        "prediction readout (Prefer: wait=N -> 200 with the readout if done, else 202 with "
        "its header)", "Readout", 202, request="ScenarioRowsRequest",
        errors=(*_BODY, *_NF, *_V017_RUN_ERRORS, _UC),
        headers=(*_PH, IDEMPOTENCY_KEY_HEADER, PREFER_HEADER),
    ),
    EndpointDecl(
        "POST", _DSH + "/readouts/{seq}:keep", "keep_dashboard_readout",
        "Keep a tried case (a private prediction readout): it no longer expires and waits "
        "for an editor's review before it can enter the history (its owner or an editor)",
        "ReadoutHeader", 200, errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "GET", _DSH + "/batch/template", "get_dashboard_batch_template",
        "The columns of a batch file, an example CSV and the row cap", "BatchTemplate", 200,
        errors=(*_NF, _E.DASHBOARD_INPUT_DISABLED, _UC), headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + "/batch", "submit_dashboard_batch",
        "Score a file of new cases: a private batch readout with a summary and a "
        "predictions download (Prefer: wait=N -> 200 with the readout if done, else 202 "
        "with its header)", "Readout", 202, request="BatchSubmit",
        errors=(*_BODY, *_NF, *_V017_RUN_ERRORS, _E.DASHBOARD_BATCH_TOO_LARGE, _UC),
        headers=(*_PH, IDEMPOTENCY_KEY_HEADER, PREFER_HEADER),
    ),
    EndpointDecl(
        "GET", _DSH + "/readouts/{seq}/predictions.csv", "download_dashboard_predictions",
        "The predictions of a batch readout as CSV (its owner or an editor)", None, 200,
        errors=(*_NF, _E.DASHBOARD_DOWNLOAD_GONE), headers=_PH, streaming=True,
    ),
    EndpointDecl(
        "GET", _DSH + "/assets/{asset_id}", "get_dashboard_asset",
        "A picture of the dashboard (PNG): a client reads only those of the published "
        "revision, members those of any revision", None, 200, errors=(*_NF, _UC), headers=_PH,
    ),
    # share links (public; the session in X-Mapi-Share authorises)
    EndpointDecl(
        "POST", "/v1/shared/predictions", "submit_shared_predictions",
        "Public: score scenario rows as this link's private readout (Prefer: wait=N -> 200 "
        "with the readout if done, else 202 with its header)", "Readout", 202,
        request="ScenarioRowsRequest",
        errors=(*_BODY, *_SHARE_ERRORS, *_V017_RUN_ERRORS),
        headers=(*_SH, IDEMPOTENCY_KEY_HEADER, PREFER_HEADER),
    ),
    EndpointDecl(
        "GET", "/v1/shared/batch/template", "get_shared_batch_template",
        "Public: the batch file template (the link must allow batch scoring)",
        "BatchTemplate", 200, errors=(*_SHARE_ERRORS, _E.DASHBOARD_INPUT_DISABLED),
        headers=_SH,
    ),
    EndpointDecl(
        "POST", "/v1/shared/batch", "submit_shared_batch",
        "Public: score a file of new cases as this link's private readout (Prefer: wait=N "
        "-> 200 with the readout if done, else 202 with its header)", "Readout", 202,
        request="BatchSubmit",
        errors=(*_BODY, *_SHARE_ERRORS, *_V017_RUN_ERRORS, _E.DASHBOARD_BATCH_TOO_LARGE),
        headers=(*_SH, IDEMPOTENCY_KEY_HEADER, PREFER_HEADER),
    ),
    EndpointDecl(
        "GET", "/v1/shared/readouts/{seq}/predictions.csv", "download_shared_predictions",
        "Public: the predictions CSV of this link's own batch readout", None, 200,
        errors=(*_NF, *_SHARE_ERRORS, _E.DASHBOARD_DOWNLOAD_GONE), headers=_SH,
        streaming=True,
    ),
    EndpointDecl(
        "GET", "/v1/shared/assets/{asset_id}", "get_shared_asset",
        "Public: a picture of the shared dashboard (PNG)", None, 200,
        errors=(*_NF, *_SHARE_ERRORS), headers=_SH,
    ),
)  # fmt: skip
"""The v0.17 endpoint table (layout 2 presets, the source catalog, the upgrade, scenario rows,
batch scoring, predictions downloads and pictures; part of :data:`ENDPOINTS`)."""

# ===================================== v0.18: the library, catalog extensions, onboarding, samples
#
# DTOs: the library documents and their DTOs live in mapi_spec.library (LibraryItem, ...),
# onboarding and samples in mapi_spec.onboarding / mapi_spec.samples and CatalogDiagnostic in
# mapi_spec.catalog; all are re-exported above. The recipe preview DTOs stay in mapi_spec.jobs
# only (jobs imports this module, so a re-export here would be an import cycle).

_LIB = "/v1/library/{item_id}"
_LIB_ERRORS = (_E.LIBRARY_INVALID, _E.SCHEMA_UNSAFE, _E.PAYLOAD_TOO_LARGE)
_ONB = _TEN + "/me/onboarding"
_SMP = _TEN + "/samples/{sample_id}"
_PREVIEW_ERRORS = (_E.PREVIEW_DISABLED, _E.RATE_LIMITED, _E.QUOTA_EXCEEDED, _E.MODE_NOT_SUPPORTED)

V018_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    # the library: model recipes, prep presets, chart templates, workflow templates
    EndpointDecl(
        "GET", "/v1/library", "list_library_items",
        "Library items of the project and of the tenant (archived items only with "
        "include_archived)", "Page[LibraryItem]", 200, headers=_PH, paginated=True,
        query=("kind", "scope", "q", "include_archived", *_PAGE),
    ),
    EndpointDecl(
        "POST", "/v1/library", "create_library_item",
        "Create a library item and its revision 1 (scope tenant: tenant admins). An invalid "
        "document is stored with valid=false, except a workflow template, which is refused",
        "LibraryItem", 201, request="LibraryCreate",
        errors=(*_BODY, *_LIB_ERRORS, _E.CONFLICT, _E.FORBIDDEN, _E.SPEC_PARSE_ERROR),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _LIB, "get_library_item", "One library item (ETag: its latest revision)",
        "LibraryItem", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _LIB + "/revisions", "list_library_revisions",
        "The revisions of a library item, newest first", "Page[LibraryRevision]", 200,
        errors=_NF, headers=_PH, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", _LIB + "/revisions/{revision}", "get_library_revision",
        "One revision: the document, its issues and the compiled output",
        "LibraryRevision", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _LIB + "/revisions", "create_library_revision",
        "Add an immutable revision (If-Match: the item's ETag; 412 when stale)",
        "LibraryRevision", 201, request="LibraryRevisionCreate",
        errors=(*_NF, *_BODY, *_LIB_ERRORS, _E.PRECONDITION_FAILED, _E.CONFLICT,
                _E.SPEC_PARSE_ERROR),
        headers=(*_PH, _IF_MATCH),
    ),
    EndpointDecl(
        "POST", _LIB + ":archive", "archive_library_item",
        "Archive a library item (it is hidden from lists and pickers; nothing is deleted)",
        "LibraryItem", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _LIB + ":unarchive", "unarchive_library_item", "Unarchive a library item",
        "LibraryItem", 200, errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "POST", _LIB + ":promote", "promote_library_item",
        "Copy the latest revision of a project item into a tenant item (tenant admins)",
        "LibraryItem", 201, errors=(*_NF, _E.CONFLICT, _E.FORBIDDEN), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/library:validate", "validate_library_document",
        "Check a library document (and, with a dataset, its slots and variables) and return "
        "the issues with JSON pointers and the compiled output; nothing is saved",
        "LibraryValidation", 200, request="LibraryValidateRequest",
        errors=(*_BODY, *_LIB_ERRORS, _E.RATE_LIMITED, _E.SPEC_PARSE_ERROR), headers=_PH,
    ),
    EndpointDecl(
        "POST", _LIB + ":use", "use_library_item",
        "Compile a library item for use: a spec fragment, prep steps, a chart applied to a "
        "model version or a workflow document, with lineage labels; nothing is saved",
        "LibraryUseResult", 200, request="LibraryUseRequest",
        errors=(*_NF, *_BODY, _E.LIBRARY_INVALID, _E.LIBRARY_DATA_SHAPE,
                _E.EXTENSION_UNAVAILABLE, _E.PLOT_UNSAFE),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/library/charts:preview", "preview_library_chart",
        "Preview a chart template on its source recipe's example data (JSON only, no run)",
        "ChartPreview", 200, request="ChartPreviewRequest",
        errors=(*_BODY, _E.LIBRARY_INVALID, _E.EXTENSION_UNAVAILABLE, _E.PLOT_UNSAFE,
                _E.RATE_LIMITED, _E.PAYLOAD_TOO_LARGE),
        headers=_PH,
    ),
    # catalog extensions
    EndpointDecl(
        "GET", "/v1/catalog/diagnostics", "list_catalog_diagnostics",
        "Problems found while the current catalog was built: load errors, reserved "
        "namespaces, unsafe schemas, invalid plugin nodes and templates (tenant admins and "
        "operators)", "list[CatalogDiagnostic]", 200, errors=(_E.FORBIDDEN,),
    ),
    EndpointDecl(
        "POST", "/v1/admin/catalog:describe", "admin_describe_catalog",
        "Operators: queue a describe run that rebuilds the catalog of the current image "
        "digest (returns the pending run when one is already queued)", "Run", 202,
        errors=(_E.FORBIDDEN,),
    ),
    # live recipe previews (a render run on the recipe's example data)
    EndpointDecl(
        "POST", "/v1/catalog/plots/{plot_id}/{version}:preview", "preview_catalog_plot",
        "Render a plot recipe's example with these settings (Prefer: wait=N, at most 15: "
        "200 with the plot when done or cached, else 202 with the run id)",
        "RecipePreviewResult", 202, request="RecipePreviewRequest",
        errors=(*_NF, *_BODY, *_PREVIEW_ERRORS), headers=(*_PH, PREFER_HEADER),
    ),
    EndpointDecl(
        "GET", "/v1/catalog/plots/previews/{run_id}", "get_catalog_plot_preview",
        "The result of a recipe preview run", "RecipePreviewResult", 200, errors=_NF,
        headers=_PH,
    ),
    # onboarding progress (per user, per tenant; signed-in sessions only)
    EndpointDecl(
        "GET", _ONB, "get_onboarding", "Your tour and checklist progress in this tenant "
        "(ETag: its version)", "OnboardingState", 200, errors=(*_NF, _E.FORBIDDEN),
    ),
    EndpointDecl(
        "PATCH", _ONB, "update_onboarding",
        "Merge progress (completed steps never revert; If-Match: the ETag, 412 when stale)",
        "OnboardingState", 200, request="OnboardingPatch",
        errors=(*_NF, *_BODY, _E.FORBIDDEN, _E.PRECONDITION_FAILED, _E.PAYLOAD_TOO_LARGE),
        headers=(_IF_MATCH,),
    ),
    EndpointDecl(
        "POST", _ONB + ":reset", "reset_onboarding",
        "Start the tours and the checklist again", "OnboardingState", 200,
        errors=(*_NF, _E.FORBIDDEN),
    ),
    # sample projects
    EndpointDecl(
        "GET", _TEN + "/samples", "list_samples",
        "The sample projects of the tenant and their state (empty when samples are off)",
        "list[SampleInfo]", 200, errors=(*_NF, _E.FORBIDDEN),
    ),
    EndpointDecl(
        "POST", _SMP + ":install", "install_sample",
        "Install a sample project (an editor somewhere in the tenant: it spends compute), or "
        "join the one already installed (a viewer)", "SampleInfo", 202,
        errors=(*_NF, _E.FORBIDDEN, _E.SAMPLES_DISABLED, _E.QUOTA_EXCEEDED, _E.CONFLICT),
    ),
    EndpointDecl(
        "POST", _SMP + ":retry", "retry_sample",
        "Retry a failed sample (its installer or a tenant admin; at most 3 attempts)",
        "SampleInfo", 202,
        errors=(*_NF, _E.FORBIDDEN, _E.SAMPLES_DISABLED, _E.CONFLICT, _E.QUOTA_EXCEEDED),
    ),
    EndpointDecl(
        "POST", _SMP + ":retire", "retire_sample",
        "Retire a sample (tenant admins): it is hidden and its sample grants are removed; "
        "nothing is deleted", "SampleInfo", 200,
        errors=(*_NF, _E.FORBIDDEN, _E.SAMPLES_DISABLED),
    ),
)  # fmt: skip
"""The v0.18 endpoint table (the library, catalog diagnostics and refresh, recipe previews,
onboarding progress and sample projects; part of :data:`ENDPOINTS`)."""

# ==================================================================================== v0.19 table
# DTOs: mapi_spec.plugins (Plugin, PluginVersion, ...), re-exported here. Plugins are tenant
# resources reached from a project (X-Mapi-Project): reads from any project the caller can
# read, writes need an editor plus the handler's checks (D1/D2: tenant admin or an attested
# editor on an allowed tier; the public tier is refused on every route).

_PLG = "/v1/plugins/{plugin_id}"
_PLV = _PLG + "/versions/{version_id}"
_PLUGIN_GATE = (_E.FORBIDDEN, _E.IDENTITY_VERIFICATION_REQUIRED)
_DECIDE_ERRORS = (
    *_NF, *_BODY, _E.FORBIDDEN, _E.SELF_APPROVAL_FORBIDDEN, _E.PLUGIN_STATE_CONFLICT,
    _E.REAUTH_REQUIRED,
)  # fmt: skip

V019_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    EndpointDecl(
        "GET", "/v1/plugins", "list_plugins",
        "Uploaded plugins of the tenant (private versions of other people are hidden)",
        "Page[Plugin]", 200, headers=_PH, paginated=True, query=("state", "mine", *_PAGE),
    ),
    EndpointDecl(
        "POST", "/v1/plugins", "claim_plugin",
        "Claim a short name for uploaded code: the namespace is t_<tenant code>_<short name> "
        "(the tenant code is assigned on the first claim)", "Plugin", 201,
        request="PluginClaim",
        errors=(*_BODY, *_PLUGIN_GATE, _E.PLUGIN_NAMESPACE_TAKEN, _E.PAYLOAD_TOO_LARGE),
        headers=_PH,
    ),
    EndpointDecl(
        "GET", _PLG, "get_plugin", "One uploaded plugin and its latest version", "Plugin", 200,
        errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _PLG + "/versions", "list_plugin_versions",
        "The versions of an uploaded plugin, newest first (private versions only for the "
        "uploader and tenant admins)", "Page[PluginVersionSummary]", 200, errors=_NF,
        headers=_PH, paginated=True, query=_PAGE,
    ),
    EndpointDecl(
        "GET", _PLV, "get_plugin_version",
        "One version: inspect facts, SBOM, kit report, exports, decisions (ETag)",
        "PluginVersion", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "POST", _PLG + "/uploads", "create_plugin_upload",
        "Get an upload ticket: a POST policy for one wheel in the quarantine bucket "
        "(at most 20 per user per day)", "PluginUploadTicket", 201,
        request="PluginUploadTicketRequest",
        errors=(*_NF, *_BODY, *_PLUGIN_GATE, _E.PAYLOAD_TOO_LARGE, _E.RATE_LIMITED),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", _PLG + "/uploads/{upload_id}:complete", "complete_plugin_upload",
        "The wheel is uploaded: hash it and start the checks (202, state inspecting)",
        "PluginVersion", 202, request="PluginUploadComplete",
        errors=(*_NF, *_BODY, *_PLUGIN_GATE, _E.PLUGIN_REFUSED, _E.PLUGIN_VERSION_EXISTS,
                _E.PRECONDITION_FAILED, _E.UNTRUSTED_PLACEMENT_UNAVAILABLE, _E.PAYLOAD_TOO_LARGE),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", _PLV + ":request-approval", "request_plugin_approval",
        "Ask the tenant admins to review a version that passed its tests",
        "PluginVersion", 200, errors=(*_NF, _E.FORBIDDEN, _E.PLUGIN_STATE_CONFLICT),
        headers=_PH,
    ),
    EndpointDecl(
        "POST", _PLV + ":approve", "approve_plugin_version",
        "Approve a version for the whole tenant (a second tenant admin, signed in to the web "
        "app in the last 15 minutes; the body repeats the digests the page showed)",
        "PluginVersion", 200, request="PluginDecision", errors=_DECIDE_ERRORS, headers=_PH,
    ),
    EndpointDecl(
        "POST", _PLV + ":reject", "reject_plugin_version",
        "Reject a version (same rules as approve; a note is required)",
        "PluginVersion", 200, request="PluginDecision", errors=_DECIDE_ERRORS, headers=_PH,
    ),
    EndpointDecl(
        "POST", _PLV + ":yank", "yank_plugin_version",
        "Withdraw a version (its uploader or a tenant admin, web session only); 'security' "
        "also cancels the queued and running runs that use it", "PluginVersion", 200,
        request="PluginYank",
        errors=(*_NF, *_BODY, _E.FORBIDDEN, _E.PLUGIN_STATE_CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "GET", _PLV + "/usage", "get_plugin_usage",
        "What uses a version: runs in the last 30 days, model versions, endpoints and "
        "dashboards", "PluginUsage", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _PLV + "/examples/{plot_id}", "get_plugin_example",
        "The example of an uploaded plot recipe (a re-sanitized PlotSpec)", "PlotSpec", 200,
        errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _TEN + "/plugin-settings", "get_plugin_settings",
        "The tenant's uploaded-code settings and whether uploads are allowed (tenant admins)",
        "PluginSettings", 200, errors=(*_NF, _E.FORBIDDEN),
    ),
    EndpointDecl(
        "PATCH", _TEN + "/plugin-settings", "update_plugin_settings",
        "Turn private use of uploads that passed their tests on or off (tenant admins)",
        "PluginSettings", 200, request="PluginSettingsPatch",
        errors=(*_NF, *_BODY, _E.FORBIDDEN),
    ),
    EndpointDecl(
        "GET", _TEN + "/plugin-uploaders", "list_plugin_uploaders",
        "Editors a tenant admin attested for uploads (tenant admins)",
        "list[VerifiedUploader]", 200, errors=(*_NF, _E.FORBIDDEN),
    ),
    EndpointDecl(
        "PUT", _TEN + "/plugin-uploaders/{user_id}", "attest_plugin_uploader",
        "Attest that you know who this editor is: they may upload code (tenant admins, web "
        "session only; not yourself)", "VerifiedUploader", 200,
        errors=(*_NF, _E.FORBIDDEN, _E.CONFLICT),
    ),
    EndpointDecl(
        "DELETE", _TEN + "/plugin-uploaders/{user_id}", "revoke_plugin_uploader",
        "Revoke an attestation (tenant admins, web session only)", None, 204,
        errors=(*_NF, _E.FORBIDDEN),
    ),
)  # fmt: skip
"""The v0.19 endpoint table (uploaded code: claims, uploads, versions, review, yank, usage,
examples, tenant settings and attested uploaders; part of :data:`ENDPOINTS`). Every route is
limited to 8 KiB request bodies."""

# ==================================================================================== v0.20 table
# DTOs: mapi_spec.chat (ChatRequest, ChatResponse, ChatSettingsView, ReadToken, ...),
# re-exported here. Chat runs in the control plane over the read-only dashboard tools;
# /v1/shared/chat is a public route authorised by a share session (X-Mapi-Share) and is
# covered by the share CORS rules. POST /v1/mcp is public: it takes a dashboard read token
# (Authorization: Bearer) or a share session and checks it itself; its body is JSON-RPC 2.0.

_CHAT_ERRORS = (
    _E.CHAT_DISABLED, _E.CHAT_UNAVAILABLE, _E.CHAT_BUDGET_EXHAUSTED, _E.CHAT_HISTORY_INVALID,
    _E.RATE_LIMITED, _E.PAYLOAD_TOO_LARGE,
)  # fmt: skip
_CNV = _DSH + "/chat/transcripts/{conversation_id}"
_RTK = _DSH + "/read-tokens"
_MCP_VERSION = "MCP-Protocol-Version"
_AUTHZ = "Authorization"

V020_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    # chat: members and clients (session only for a turn)
    EndpointDecl(
        "GET", _DSH + "/chat", "get_dashboard_chat",
        "Whether you can chat about this dashboard, and the suggested questions",
        "ChatAvailability", 200, errors=(*_NF, _E.DASHBOARD_NOT_PUBLISHED, _UC), headers=_PH,
    ),
    EndpointDecl(
        "POST", _DSH + "/chat", "post_dashboard_chat",
        "Ask the assistant about this dashboard (web session only; one answer per request)",
        "ChatResponse", 200, request="ChatRequest",
        errors=(*_BODY, *_NF, *_FB, *_CHAT_ERRORS, _E.DASHBOARD_NOT_PUBLISHED, _UC),
        headers=_PH,
    ),
    # chat settings and kept conversations: editors
    EndpointDecl(
        "GET", _DSH + "/chat/settings", "get_dashboard_chat_settings",
        "Chat settings of the dashboard and the tokens used today (ETag)", "ChatSettingsView",
        200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "PUT", _DSH + "/chat/settings", "put_dashboard_chat_settings",
        "Change the chat settings (If-Match: the etag)", "ChatSettingsView", 200,
        request="ChatSettingsUpdate", errors=(*_BODY, *_NF, _E.PRECONDITION_FAILED),
        headers=(*_PH, _IF_MATCH),
    ),
    EndpointDecl(
        "GET", _DSH + "/chat/transcripts", "list_dashboard_chat_transcripts",
        "Kept conversations, newest first (web session only)",
        "Page[ChatTranscriptSummary]", 200, errors=(*_NF, *_FB), headers=_PH, paginated=True,
        query=_PAGE,
    ),
    EndpointDecl(
        "GET", _CNV, "get_dashboard_chat_transcript",
        "One kept conversation (web session only)", "ChatTranscript", 200,
        errors=(*_NF, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _CNV, "delete_dashboard_chat_transcript",
        "Delete a kept conversation (web session only)", None, 204, errors=(*_NF, *_FB),
        headers=_PH,
    ),
    # chat over a share link
    EndpointDecl(
        "GET", "/v1/shared/chat", "get_shared_chat",
        "Public: whether this link can chat, and the suggested questions", "ChatAvailability",
        200, errors=_SHARE_ERRORS, headers=_SH,
    ),
    EndpointDecl(
        "POST", "/v1/shared/chat", "post_shared_chat",
        "Public: ask the assistant about the shared dashboard", "ChatResponse", 200,
        request="ChatRequest", errors=(*_BODY, *_SHARE_ERRORS, *_CHAT_ERRORS), headers=_SH,
    ),
    # dashboard read tokens (to connect a chat tool over MCP): web session only
    EndpointDecl(
        "GET", _RTK, "list_dashboard_read_tokens",
        "Your read tokens for this dashboard (all=true: every owner's, editors)",
        "list[ReadToken]", 200, errors=(*_NF, *_FB), headers=_PH, query=("all",),
    ),
    EndpointDecl(
        "POST", _RTK, "create_dashboard_read_token",
        "Make a read token for this dashboard (its secret is shown once; at most 5 active)",
        "ReadTokenCreated", 201, request="ReadTokenCreate",
        errors=(*_BODY, *_NF, *_FB, _E.READ_TOKEN_LIMIT, _E.DASHBOARD_NOT_PUBLISHED),
        headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _RTK + "/{token_id}", "revoke_dashboard_read_token",
        "Revoke a read token (yours, or any of the dashboard's as an editor)", None, 204,
        errors=(*_NF, *_FB), headers=_PH,
    ),
    # MCP (streamable HTTP, stateless, JSON responses)
    EndpointDecl(
        "POST", "/v1/mcp", "mcp_endpoint",
        "Public: the MCP server of one dashboard (JSON-RPC 2.0; a dashboard read token or a "
        "share session; 202 for a notification)", None, 200,
        errors=(_E.UNAUTHENTICATED, *_FB, *_NF, _E.LINK_EXPIRED, _E.RATE_LIMITED,
                _E.PAYLOAD_TOO_LARGE, _E.SCHEMA_INVALID, _UC),
        headers=(_AUTHZ, SHARE_SESSION_HEADER, _MCP_VERSION),
    ),
)  # fmt: skip
"""The v0.20 endpoint table (dashboard chat, chat settings and kept conversations, dashboard
read tokens and the MCP endpoint; part of :data:`ENDPOINTS`)."""

# ==================================================================================== v0.23 table
# DTOs: mapi_spec.reports (ReportTemplate, ReportExportRequest, ReportExport, ...), re-exported
# here. Report templates are user-made things of a project, as library items are: a viewer
# reads them and an editor uploads and deletes them. Any project member may export the report
# of a model version that they can read. No route here is open to a client user, a share
# link or a dashboard read token.

_RTP = "/v1/report-templates"
_RPT = "/v1/reports/{report_id}"

V023_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    EndpointDecl(
        "POST", _RTP + "/uploads", "create_report_template_upload",
        "Get a signed PUT for one template file (.pptx or .pdf, at most 20 MiB; at most 20 "
        "templates in a project)", "ReportTemplateUploadTicket", 201,
        request="ReportTemplateUploadRequest",
        errors=(*_BODY, _E.PAYLOAD_TOO_LARGE, _E.QUOTA_EXCEEDED), headers=_PH,
    ),
    EndpointDecl(
        "POST", _RTP, "create_report_template",
        "The file is uploaded: start its check in the sandbox (202, state checking)",
        "ReportTemplate", 202, request="ReportTemplateCreate",
        errors=(*_BODY, *_NF, _E.CONFLICT, _E.PAYLOAD_TOO_LARGE, _E.QUOTA_EXCEEDED),
        headers=(*_PH, IDEMPOTENCY_KEY_HEADER),
    ),
    EndpointDecl(
        "GET", _RTP, "list_report_templates",
        "The built-in templates and the templates of the project, newest first",
        "list[ReportTemplate]", 200, headers=_PH,
    ),
    EndpointDecl(
        "GET", _RTP + "/{template_id}", "get_report_template",
        "One template with the result of its check (the problems of a refused file, in "
        "plain words)", "ReportTemplate", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "DELETE", _RTP + "/{template_id}", "delete_report_template",
        "Delete an uploaded template and its files (reports made with it stay)", None, 204,
        errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "GET", _RTP + "/{template_id}/preview", "preview_report_template",
        "The sample report made with a ready template, as a file (the layouts found are in "
        "the template's inspection)", None, 200, errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
    EndpointDecl(
        "POST", _MV + "/reports", "create_model_report",
        "Export the report of a model version as a PowerPoint or PDF file (Prefer: wait=N "
        "-> 200 if ready, else 202; an identical request returns the stored export)",
        "ReportExport", 200, request="ReportExportRequest",
        errors=(*_BODY, *_NF, _E.CONFLICT, _E.PAYLOAD_TOO_LARGE, _E.QUOTA_EXCEEDED),
        headers=(*_PH, PREFER_HEADER, IDEMPOTENCY_KEY_HEADER),
    ),
    EndpointDecl(
        "GET", _RPT, "get_report", "An export and, once it is ready, what is in the file",
        "ReportExport", 200, errors=_NF, headers=_PH,
    ),
    EndpointDecl(
        "GET", _RPT + "/download", "download_report",
        "The exported file (until it expires, 30 days after the export)", None, 200,
        errors=(*_NF, _E.CONFLICT), headers=_PH,
    ),
)  # fmt: skip
"""The v0.23 endpoint table (report templates and report export; part of :data:`ENDPOINTS`).
The two file routes answer with the file itself, never with a link to storage."""

# ================================================================== v0.24: the assistant
# DTOs: mapi_spec.assistant, re-exported here (the tool declarations are in
# mapi_spec.assistant_tools). Each person brings their own model API key; a key is accepted in
# one request body and never returned. Every route here needs a signed-in web session (API
# tokens answer 403), and none is open to a client user, a share link or a read token.

_AKEY = _TEN + "/assistant/key"
_ASSISTANT_PROBLEMS = (_E.ASSISTANT_UNAVAILABLE, _E.RATE_LIMITED)

V024_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    # your own key in this workspace (per user, per tenant)
    EndpointDecl(
        "GET", _AKEY, "get_assistant_key",
        "Whether you stored a model API key in this workspace: its last four characters, "
        "its status and when it was checked (never the key)", "AssistantKeyView", 200,
        errors=(*_NF, *_FB),
    ),
    EndpointDecl(
        "PUT", _AKEY, "put_assistant_key",
        "Store your own model API key, sealed (it replaces the one before; the provider "
        "checks it first, and a refused key is not stored)", "AssistantKeyView", 200,
        request="AssistantKeySet",
        errors=(*_BODY, *_NF, *_FB, _E.ASSISTANT_KEY_INVALID, *_ASSISTANT_PROBLEMS),
    ),
    EndpointDecl(
        "DELETE", _AKEY, "delete_assistant_key", "Delete your stored model API key", None, 204,
        errors=(*_NF, *_FB),
    ),
    # the assistant in a project
    EndpointDecl(
        "GET", "/v1/assistant", "get_assistant",
        "May you use the assistant in this project, and if not, why", "AssistantAvailability",
        200, errors=(*_NF, *_FB), headers=_PH,
    ),
    EndpointDecl(
        "POST", "/v1/assistant/turns", "post_assistant_turn",
        "One turn of one task (one answer per request; a task that cannot use the model "
        "answers 200 with a fallback)", "AssistantTurnResponse", 200,
        request="AssistantTurnRequest",
        errors=(*_BODY, *_NF, *_FB, _E.CHAT_HISTORY_INVALID, _E.RATE_LIMITED), headers=_PH,
    ),
    EndpointDecl(
        "POST", _MV + "/report-narrative", "create_report_narrative",
        "Plan the narrative of the report of a model version: the summary, a finding for "
        "each chart and recommendations (the template's narrative when the model path is "
        "not taken)", "ReportNarrativePlan", 200, request="ReportNarrativeRequest",
        errors=(*_BODY, *_NF, *_FB, _E.RATE_LIMITED), headers=_PH,
    ),
)  # fmt: skip
"""The v0.24 endpoint table (the assistant). A row joins :data:`ENDPOINTS` when the server
serves it: see :data:`V024_SERVED_OPERATIONS`."""

_V024_SERVED: Final[tuple[str, ...]] = (
    # Each server unit of v0.24 adds its own line here, in the commit that serves the routes
    # (as v0.23 added its rows with its routes). Nothing else has to change in this module.
    "get_assistant_key",
    "put_assistant_key",
    "delete_assistant_key",
    "get_assistant",  # the loop
    "post_assistant_turn",
    "create_report_narrative",  # reports: the plan of a report's narrative
)
V024_SERVED_OPERATIONS: Final[frozenset[str]] = frozenset(_V024_SERVED)
"""The v0.24 operations this version of the server serves. :data:`ENDPOINTS`,
:data:`ROUTE_ACCESS` and :data:`SESSION_ONLY_OPERATIONS` hold a v0.24 row only when it is
here, so every table that is tested against the served routes stays true while the routes
are built one unit at a time."""

V024_SERVED_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = tuple(
    e for e in V024_ENDPOINTS if e.operation_id in V024_SERVED_OPERATIONS
)
"""The rows of :data:`V024_ENDPOINTS` that are part of :data:`ENDPOINTS`, in table order."""

V024_SESSION_ONLY_OPERATIONS: Final[frozenset[str]] = frozenset(
    e.operation_id for e in V024_ENDPOINTS
)
"""Every v0.24 operation needs a signed-in web session. A key is a person's own credential
and a turn spends it: an API token is a credential for programs, it may be shared, and its
scopes are narrower than its owner's role, so no token reaches these routes."""

V04_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = V03_ENDPOINTS + M3_ENDPOINTS
"""Every endpoint of the v0.4 API (M1 + M2 + M3)."""

ENDPOINTS: Final[tuple[EndpointDecl, ...]] = (
    V04_ENDPOINTS
    + M35_ENDPOINTS
    + M4_ENDPOINTS
    + V011_ENDPOINTS
    + V014_ENDPOINTS
    + V015_ENDPOINTS
    + V016_ENDPOINTS
    + V017_ENDPOINTS
    + V018_ENDPOINTS
    + V019_ENDPOINTS
    + V020_ENDPOINTS
    + V023_ENDPOINTS
    + V024_SERVED_ENDPOINTS
)
"""Every endpoint of the API (M1 + M2 + M3 + M3.5 + M4 + v0.11 + v0.14 + v0.15 + v0.16 +
v0.17 + v0.18 + v0.19 + v0.20 + v0.23 + the served rows of v0.24); the server serves every
row."""

ALL_ENDPOINTS: Final[tuple[EndpointDecl, ...]] = ENDPOINTS
"""Every endpoint of the contract (an alias of :data:`ENDPOINTS`, kept for the components
that were written against it)."""

_RK, _AC = ResourceKind, Action


def _p(resource: ResourceKind, action: Action, *also: tuple[ResourceKind, Action]) -> RouteAccess:
    return RouteAccess(RouteScope.PROJECT, resource, action, tuple(also))


def _t(resource: ResourceKind | None = None, action: Action | None = None) -> RouteAccess:
    return RouteAccess(RouteScope.TENANT, resource, action)


def _op(resource: ResourceKind, action: Action) -> RouteAccess:
    return RouteAccess(RouteScope.PLATFORM, resource, action)


def _alias(action: Action, *also: tuple[ResourceKind, Action]) -> RouteAccess:
    """An endpoint operation; ``{alias}`` names the endpoint (``score:<alias>`` tokens)."""
    return RouteAccess(RouteScope.PROJECT, ResourceKind.ENDPOINT, action, tuple(also), "alias")


_PUBLIC = RouteAccess(RouteScope.PUBLIC)
_AUTH = RouteAccess(RouteScope.AUTHENTICATED)

_M35_ACCESS: Final[dict[str, RouteAccess]] = {
    # About cards, chooser, catalogs (static catalog data: any signed-in principal)
    "list_catalog_abouts": _AUTH,
    "get_chooser": _AUTH,
    "recommend_catalog_items": _AUTH,
    "list_workflow_nodes": _AUTH,
    "get_workflow_node": _AUTH,
    "list_governance_checks": _AUTH,
    "list_workflow_templates": _AUTH,
    "get_workflow_template": _AUTH,
    # datasets and the Data Explorer
    "get_dataset_about": _p(_RK.DATASET, _AC.READ),
    "update_dataset_about": _p(_RK.DATASET, _AC.UPDATE),
    "explore_dataset_version": _p(_RK.RUN, _AC.CREATE, (_RK.DATASET, _AC.READ)),
    "get_exploration": _p(_RK.RUN, _AC.READ),
    # models: the Model Explorer and optimisation
    "explore_model_version": _p(_RK.RUN, _AC.CREATE, (_RK.MODEL, _AC.READ)),
    "list_model_explorations": _p(_RK.RUN, _AC.READ, (_RK.MODEL, _AC.READ)),
    "compare_model_versions": _p(_RK.RUN, _AC.CREATE, (_RK.MODEL, _AC.READ)),
    "optimize_model_version": RouteAccess(
        RouteScope.PROJECT, _RK.MODEL, _AC.RUN, ((_RK.RUN, _AC.CREATE),), "model_id"
    ),
    "get_optimization": _p(_RK.RUN, _AC.READ),
    # workflows
    "list_workflows": _p(_RK.WORKFLOW, _AC.READ),
    "create_workflow": _p(_RK.WORKFLOW, _AC.CREATE),
    "validate_workflow": _p(_RK.WORKFLOW, _AC.READ),
    "get_workflow": _p(_RK.WORKFLOW, _AC.READ),
    "update_workflow": _p(_RK.WORKFLOW, _AC.UPDATE),
    "delete_workflow": _p(_RK.WORKFLOW, _AC.DELETE),
    "list_workflow_revisions": _p(_RK.WORKFLOW, _AC.READ),
    "create_workflow_revision": _p(_RK.WORKFLOW, _AC.UPDATE),
    "get_workflow_revision": _p(_RK.WORKFLOW, _AC.READ),
    "start_workflow_run": _p(_RK.WORKFLOW, _AC.RUN, (_RK.RUN, _AC.CREATE)),
    "list_workflow_runs": _p(_RK.WORKFLOW, _AC.READ),
    "get_workflow_run": _p(_RK.WORKFLOW, _AC.READ),
    "cancel_workflow_run": _p(_RK.WORKFLOW, _AC.CANCEL),
    "workflow_run_events": _p(_RK.WORKFLOW, _AC.READ),
    "list_workflow_node_runs": _p(_RK.WORKFLOW, _AC.READ),
    "get_workflow_node_run": _p(_RK.WORKFLOW, _AC.READ),
    "get_workflow_node_output": _p(_RK.WORKFLOW, _AC.READ, (_RK.RUN, _AC.READ)),
    "list_workflow_schedules": _p(_RK.WORKFLOW, _AC.READ),
    "create_workflow_schedule": _p(_RK.WORKFLOW, _AC.RUN, (_RK.WORKFLOW, _AC.UPDATE)),
    "update_workflow_schedule": _p(_RK.WORKFLOW, _AC.RUN, (_RK.WORKFLOW, _AC.UPDATE)),
    "delete_workflow_schedule": _p(_RK.WORKFLOW, _AC.UPDATE),
    "list_workflow_triggers": _p(_RK.WORKFLOW, _AC.READ),
    "create_workflow_trigger": _p(_RK.WORKFLOW, _AC.RUN, (_RK.WORKFLOW, _AC.UPDATE)),
    "delete_workflow_trigger": _p(_RK.WORKFLOW, _AC.UPDATE),
    # governance: policies
    "list_policies": _p(_RK.POLICY, _AC.READ),
    "create_policy": _p(_RK.POLICY, _AC.CREATE),
    "get_policy": _p(_RK.POLICY, _AC.READ),
    "update_policy": _p(_RK.POLICY, _AC.UPDATE),
    "delete_policy": _p(_RK.POLICY, _AC.DELETE),
    "list_policy_versions": _p(_RK.POLICY, _AC.READ),
    "list_tenant_policies": _t(_RK.TENANT_POLICY, _AC.READ),
    "create_tenant_policy": _t(_RK.TENANT_POLICY, _AC.CREATE),
    "get_tenant_policy": _t(_RK.TENANT_POLICY, _AC.READ),
    "update_tenant_policy": _t(_RK.TENANT_POLICY, _AC.UPDATE),
    "delete_tenant_policy": _t(_RK.TENANT_POLICY, _AC.DELETE),
    # governance: validations
    "request_model_validation": _p(_RK.MODEL, _AC.VALIDATE, (_RK.RUN, _AC.CREATE)),
    "list_model_validations": _p(_RK.MODEL, _AC.READ),
    "list_validations": _p(_RK.MODEL, _AC.READ),
    "get_validation": _p(_RK.MODEL, _AC.READ),
    "list_validation_evidence": _p(_RK.MODEL, _AC.READ),
    "cancel_validation": _p(_RK.MODEL, _AC.VALIDATE),
    "resubmit_validation": _p(_RK.MODEL, _AC.VALIDATE, (_RK.RUN, _AC.CREATE)),
    "decide_validation": _p(_RK.MODEL, _AC.APPROVE),
    "deprecate_validation": _p(_RK.MODEL, _AC.UPDATE),
    "export_evidence_pack": _p(_RK.MODEL, _AC.READ),
}
"""Access rules of :data:`M35_ENDPOINTS`. ``decide_validation`` needs the reviewer
capability (or project admin) and is refused to the submitter
(:func:`mapi_spec.governance.check_approver`); no API token can approve."""

_M4_ACCESS: Final[dict[str, RouteAccess]] = {
    # an inspect run belongs to the upload's dataset (like the ingest run of a new version)
    "inspect_upload": _p(_RK.DATASET, _AC.UPDATE),
    "get_upload_inspection": _p(_RK.DATASET, _AC.READ),
}
"""Access rules of :data:`M4_ENDPOINTS`."""

_V011_ACCESS: Final[dict[str, RouteAccess]] = {
    "update_run": _p(_RK.RUN, _AC.UPDATE),
    "list_run_metrics": _p(_RK.RUN, _AC.READ),
    "get_metric_history": _p(_RK.RUN, _AC.READ),
    "log_run_metrics": _p(_RK.RUN, _AC.UPDATE),
    "list_run_params": _p(_RK.RUN, _AC.READ),
    "log_run_params": _p(_RK.RUN, _AC.UPDATE),
}
"""Access rules of :data:`V011_ENDPOINTS` (writes need ``update`` on ``run``: the runner role,
or a token with the ``runs:write`` scope)."""

_V014_ACCESS: Final[dict[str, RouteAccess]] = {
    "list_run_media": _p(_RK.RUN, _AC.READ),
    "get_run_media": _p(_RK.RUN, _AC.READ),
    "log_run_media": _p(_RK.RUN, _AC.UPDATE),
    "list_run_media_keys": _p(_RK.RUN, _AC.READ),
    "compare_runs": _p(_RK.RUN, _AC.READ),
    "list_run_keys": _p(_RK.RUN, _AC.READ),
    "list_experiments": _p(_RK.RUN, _AC.READ),
    "create_experiment": _p(_RK.RUN, _AC.UPDATE),
    "get_experiment": _p(_RK.RUN, _AC.READ),
    "update_experiment": _p(_RK.RUN, _AC.UPDATE),
    "delete_experiment": _p(_RK.RUN, _AC.UPDATE),
    "update_experiment_runs": _p(_RK.RUN, _AC.UPDATE),
    "list_run_views": _p(_RK.RUN, _AC.READ),
    "create_run_view": _p(_RK.RUN, _AC.UPDATE),
    "update_run_view": _p(_RK.RUN, _AC.UPDATE),
    "delete_run_view": _p(_RK.RUN, _AC.UPDATE),
}
"""Access rules of :data:`V014_ENDPOINTS`: experiments, saved views and media use the run
permissions (reads: ``read`` on ``run``; writes: ``update`` on ``run``)."""

_V015_ACCESS: Final[dict[str, RouteAccess]] = {
    # an upload carries its signed PUT URL, which lets the holder write the file
    "get_upload": _p(_RK.DATASET, _AC.UPDATE),
    "renew_upload": _p(_RK.DATASET, _AC.UPDATE),
    "find_missing_images": _p(_RK.DATASET, _AC.READ),
}
"""Access rules of :data:`V015_ENDPOINTS`: ``find_missing_images`` as ``get_dataset``;
``get_upload`` and ``renew_upload`` as ``create_upload`` (both return a signed PUT URL)."""


def _dash(
    action: Action,
    *also: tuple[ResourceKind, Action],
    resource: ResourceKind = ResourceKind.DASHBOARD,
) -> RouteAccess:
    """A dashboard operation; ``{dashboard_id}`` names the dashboard."""
    return RouteAccess(RouteScope.PROJECT, resource, action, tuple(also), "dashboard_id")


_V016_ACCESS: Final[dict[str, RouteAccess]] = {
    "list_dashboards": _p(_RK.DASHBOARD, _AC.READ),
    "create_dashboard": _p(_RK.DASHBOARD, _AC.CREATE),
    "get_dashboard": _dash(_AC.READ),
    "update_dashboard_draft": _dash(_AC.UPDATE),
    "validate_dashboard": _dash(_AC.UPDATE),
    "publish_dashboard": _dash(_AC.UPDATE),
    "archive_dashboard": _dash(_AC.DELETE),
    "list_dashboard_revisions": _dash(_AC.READ),
    "list_dashboard_grants": _dash(_AC.READ, resource=_RK.DASHBOARD_GRANT),
    "put_dashboard_grant": _dash(_AC.CREATE, resource=_RK.DASHBOARD_GRANT),
    "delete_dashboard_grant": _dash(_AC.DELETE, resource=_RK.DASHBOARD_GRANT),
    "list_dashboard_shares": _dash(_AC.READ, resource=_RK.DASHBOARD_SHARE),
    "create_dashboard_share": _dash(_AC.CREATE, resource=_RK.DASHBOARD_SHARE),
    "revoke_dashboard_share": _dash(_AC.DELETE, resource=_RK.DASHBOARD_SHARE),
    "get_dashboard_grid": _dash(_AC.RUN),
    "evaluate_dashboard_whatif": _dash(_AC.RUN),
    "save_dashboard_scenario": _dash(_AC.RUN),
    "get_dashboard_actuals_template": _dash(_AC.RUN),
    "submit_dashboard_actuals": _dash(_AC.RUN),
    "list_dashboard_readouts": _dash(_AC.READ),
    "get_dashboard_readout": _dash(_AC.READ),
    "publish_dashboard_readout": _dash(_AC.UPDATE),
    "hide_dashboard_readout": _dash(_AC.UPDATE),
    "refresh_dashboard": _dash(_AC.UPDATE),
    "list_dashboard_refit_requests": _dash(_AC.UPDATE),
    # approving starts the refit workflow as the approver: the runner role
    "approve_dashboard_refit_request": _dash(
        _AC.UPDATE, (_RK.WORKFLOW, _AC.RUN), (_RK.RUN, _AC.CREATE)
    ),
    "reject_dashboard_refit_request": _dash(_AC.UPDATE),
    # share links: public routes; the share session (X-Mapi-Share) is checked by the handler
    "create_share_session": _PUBLIC,
    "refresh_share_session": _PUBLIC,
    "get_shared_dashboard": _PUBLIC,
    "list_shared_readouts": _PUBLIC,
    "get_shared_readout": _PUBLIC,
    "get_shared_grid": _PUBLIC,
    "evaluate_shared_whatif": _PUBLIC,
    "save_shared_scenario": _PUBLIC,
    "get_shared_actuals_template": _PUBLIC,
    "submit_shared_actuals": _PUBLIC,
}
"""Access rules of :data:`V016_ENDPOINTS`. Reads and inputs need ``read``/``run`` on
``dashboard`` (the ``client`` role and up); the handler also requires, for a client, a
published dashboard granted to them (else ``404``), and an input the published spec enables.
Drafts, publishing, review, refresh and refit requests need an editor; publishing, and share
links with inputs, also need the runner role (handler checks: they spend the publisher's
compute). Refit approval needs the runner role (``also``)."""

_V017_ACCESS: Final[dict[str, RouteAccess]] = {
    # the presets read a model version (or an endpoint) of the project: editors who create
    "list_dashboard_presets": _p(_RK.DASHBOARD, _AC.CREATE, (_RK.MODEL, _AC.READ)),
    "get_dashboard_sources": _dash(_AC.UPDATE),
    "upgrade_dashboard": _dash(_AC.UPDATE),
    "submit_dashboard_predictions": _dash(_AC.RUN),
    # the handler also requires the readout's own actor or an editor
    "keep_dashboard_readout": _dash(_AC.RUN),
    "get_dashboard_batch_template": _dash(_AC.RUN),
    "submit_dashboard_batch": _dash(_AC.RUN),
    # the handler also requires the readout's own actor (same client, same link) or an editor
    "download_dashboard_predictions": _dash(_AC.READ),
    "get_dashboard_asset": _dash(_AC.READ),
    "submit_shared_predictions": _PUBLIC,
    "get_shared_batch_template": _PUBLIC,
    "submit_shared_batch": _PUBLIC,
    "download_shared_predictions": _PUBLIC,
    "get_shared_asset": _PUBLIC,
}
"""Access rules of :data:`V017_ENDPOINTS`, as :data:`_V016_ACCESS`: inputs need ``run`` on
``dashboard`` (clients too: the handler checks the published spec and, for a client, the
grant); keeping a tried case needs ``run`` (the handler checks the readout's owner, or an
editor); downloads and pictures need ``read`` (the handler checks the readout's owner);
presets, sources and the upgrade need an editor."""

_V018_ACCESS: Final[dict[str, RouteAccess]] = {
    "list_library_items": _p(_RK.LIBRARY, _AC.READ),
    # scope "tenant" in the body: the handler also requires create on tenant_library
    "create_library_item": _p(_RK.LIBRARY, _AC.CREATE),
    "get_library_item": _p(_RK.LIBRARY, _AC.READ),
    "list_library_revisions": _p(_RK.LIBRARY, _AC.READ),
    "get_library_revision": _p(_RK.LIBRARY, _AC.READ),
    # a tenant item: the handler requires update on tenant_library instead
    "create_library_revision": _p(_RK.LIBRARY, _AC.UPDATE),
    "archive_library_item": _p(_RK.LIBRARY, _AC.DELETE),
    "unarchive_library_item": _p(_RK.LIBRARY, _AC.DELETE),
    # the handler also requires create on tenant_library (a tenant admin)
    "promote_library_item": _p(_RK.LIBRARY, _AC.CREATE),
    "validate_library_document": _p(_RK.LIBRARY, _AC.READ),
    # a model recipe compiled into a spec: the handler also requires create on spec
    "use_library_item": _p(_RK.LIBRARY, _AC.READ),
    "preview_library_chart": _p(_RK.LIBRARY, _AC.READ),
    # the handler requires a tenant admin membership (any tenant) or an operator
    "list_catalog_diagnostics": _AUTH,
    "admin_describe_catalog": _op(_RK.CATALOG, _AC.UPDATE),
    # a render run on catalog example data: viewers, with their own rate limits
    "preview_catalog_plot": _p(_RK.PLOT, _AC.READ),
    "get_catalog_plot_preview": _p(_RK.PLOT, _AC.READ),
    # membership of the tenant (any project) suffices; tokens are refused (tenant scope)
    "get_onboarding": _t(),
    "update_onboarding": _t(),
    "reset_onboarding": _t(),
    "list_samples": _t(),
    # install needs an editor in some project of the tenant (join: a viewer); retry needs
    # the installer or a tenant admin: the handler decides
    "install_sample": _t(),
    "retry_sample": _t(),
    "retire_sample": _t(_RK.TENANT, _AC.UPDATE),
}
"""Access rules of :data:`V018_ENDPOINTS`. Library reads need a project viewer (tenant items
are readable from every project of the tenant); writes need an editor, and tenant items a
tenant admin (the handler checks ``tenant_library`` when the item or the body is tenant
scoped). Onboarding and samples are tenant routes for signed-in members (API tokens are
refused); clients reach none of them (:data:`CLIENT_OPERATIONS` is unchanged)."""

_V019_ACCESS: Final[dict[str, RouteAccess]] = {
    "list_plugins": _p(_RK.PLUGIN, _AC.READ),
    # the handler adds D1/D2: an allowed tier (never public) and a tenant admin or an
    # editor with an active attestation
    "claim_plugin": _p(_RK.PLUGIN, _AC.CREATE),
    "get_plugin": _p(_RK.PLUGIN, _AC.READ),
    "list_plugin_versions": _p(_RK.PLUGIN, _AC.READ),
    "get_plugin_version": _p(_RK.PLUGIN, _AC.READ),
    "create_plugin_upload": _p(_RK.PLUGIN, _AC.CREATE),
    # the same caller as the ticket
    "complete_plugin_upload": _p(_RK.PLUGIN, _AC.CREATE),
    # the uploader or a tenant admin
    "request_plugin_approval": _p(_RK.PLUGIN, _AC.UPDATE),
    # approve is a tenant-level rule: the handler checks (plugin, approve), a web session
    # signed in at most 15 minutes ago, not the uploader, and the 7-day membership rule
    "approve_plugin_version": _p(_RK.PLUGIN, _AC.UPDATE, (_RK.PLUGIN, _AC.APPROVE)),
    "reject_plugin_version": _p(_RK.PLUGIN, _AC.UPDATE, (_RK.PLUGIN, _AC.APPROVE)),
    # the uploader for their own versions, else a tenant admin; web sessions only
    "yank_plugin_version": _p(_RK.PLUGIN, _AC.DELETE),
    "get_plugin_usage": _p(_RK.PLUGIN, _AC.READ),
    "get_plugin_example": _p(_RK.PLUGIN, _AC.READ),
    "get_plugin_settings": _t(_RK.PLUGIN_SETTINGS, _AC.READ),
    "update_plugin_settings": _t(_RK.PLUGIN_SETTINGS, _AC.UPDATE),
    "list_plugin_uploaders": _t(_RK.PLUGIN_SETTINGS, _AC.READ),
    "attest_plugin_uploader": _t(_RK.PLUGIN_SETTINGS, _AC.UPDATE),
    "revoke_plugin_uploader": _t(_RK.PLUGIN_SETTINGS, _AC.UPDATE),
}
"""Access rules of :data:`V019_ENDPOINTS`. Clients reach none of them
(:data:`CLIENT_OPERATIONS` is unchanged); tokens never approve, reject, yank or change the
settings (:data:`~mapi_spec.tokens.TOKEN_NEVER`)."""

_V023_ACCESS: Final[dict[str, RouteAccess]] = {
    "create_report_template_upload": _p(_RK.LIBRARY, _AC.CREATE),
    "create_report_template": _p(_RK.LIBRARY, _AC.CREATE),
    "list_report_templates": _p(_RK.LIBRARY, _AC.READ),
    "get_report_template": _p(_RK.LIBRARY, _AC.READ),
    "delete_report_template": _p(_RK.LIBRARY, _AC.DELETE),
    "preview_report_template": _p(_RK.LIBRARY, _AC.READ),
    # an export reads a model version the caller can read; a daily limit for each user and
    # the reuse of an identical export bound what a viewer can spend
    "create_model_report": _p(_RK.MODEL, _AC.READ),
    "get_report": _p(_RK.MODEL, _AC.READ),
    "download_report": _p(_RK.MODEL, _AC.READ),
}
"""Access rules of :data:`V023_ENDPOINTS` (decision D4). A template is a user-made thing of
a project, as a library item is: a viewer reads it, an editor uploads and deletes it. Any
project member (viewer and up) may export, read and download the report of a model version.
Clients reach none of them (:data:`CLIENT_OPERATIONS` is unchanged), and no share link or
dashboard read token does."""

_V024_ACCESS: Final[dict[str, RouteAccess]] = {
    # your own key: any member of the tenant (the handler takes the user from the session)
    "get_assistant_key": _t(),
    "put_assistant_key": _t(),
    "delete_assistant_key": _t(),
    # any member of the project, viewer and up. Each tool call then passes the access rule
    # of the operation it mirrors (mapi_spec.assistant_tools), as the signed-in person
    "get_assistant": _p(_RK.PROJECT, _AC.READ),
    "post_assistant_turn": _p(_RK.PROJECT, _AC.READ),
    # as the export itself: a model version the caller can read
    "create_report_narrative": _p(_RK.MODEL, _AC.READ),
}
"""Access rules of :data:`V024_ENDPOINTS` (part of :data:`ROUTE_ACCESS` for the served rows).
Clients reach none of them (:data:`CLIENT_OPERATIONS` is unchanged), no share link or read
token does, and no API token does (:data:`V024_SESSION_ONLY_OPERATIONS`)."""

_V020_ACCESS: Final[dict[str, RouteAccess]] = {
    # a chat turn reads what the caller could read by clicking: clients too (with a grant)
    "get_dashboard_chat": _dash(_AC.READ),
    "post_dashboard_chat": _dash(_AC.READ),
    "get_dashboard_chat_settings": _dash(_AC.UPDATE),
    "put_dashboard_chat_settings": _dash(_AC.UPDATE),
    "list_dashboard_chat_transcripts": _dash(_AC.UPDATE),
    "get_dashboard_chat_transcript": _dash(_AC.UPDATE),
    "delete_dashboard_chat_transcript": _dash(_AC.UPDATE),
    "get_shared_chat": _PUBLIC,
    "post_shared_chat": _PUBLIC,
    # own tokens with read; all=true and other owners' tokens need update (handler checks)
    "list_dashboard_read_tokens": _dash(_AC.READ),
    "create_dashboard_read_token": _dash(_AC.READ),
    "revoke_dashboard_read_token": _dash(_AC.READ),
    # the handler checks the read token or the share session itself (D14)
    "mcp_endpoint": _PUBLIC,
}
"""Access rules of :data:`V020_ENDPOINTS`. Chat and read tokens need ``read`` on
``dashboard`` (clients too, for a published dashboard granted to them); settings and kept
conversations need an editor. :data:`SESSION_ONLY_OPERATIONS` refuses API tokens on a chat
turn, on kept conversations and on read-token management; :data:`DASHBOARD_TOKEN_ROUTES`
limits read tokens to the MCP endpoint."""

ROUTE_ACCESS: Final[dict[str, RouteAccess]] = {
    # M1 (project-scoped from v0.3)
    "health": _PUBLIC,
    "ready": _PUBLIC,
    "get_schema": _PUBLIC,
    "list_projects": _AUTH,
    "get_project": _p(_RK.PROJECT, _AC.READ),
    "get_catalog": _AUTH,
    "list_catalog_models": _AUTH,
    "get_catalog_model": _AUTH,
    "list_catalog_steps": _AUTH,
    "list_catalog_plots": _AUTH,
    "get_catalog_plot_example": _AUTH,
    "create_dataset": _p(_RK.DATASET, _AC.CREATE),
    "list_datasets": _p(_RK.DATASET, _AC.READ),
    "get_dataset": _p(_RK.DATASET, _AC.READ),
    "create_upload": _p(_RK.DATASET, _AC.UPDATE),
    "create_dataset_version": _p(_RK.DATASET, _AC.UPDATE),
    "list_dataset_versions": _p(_RK.DATASET, _AC.READ),
    "get_dataset_version": _p(_RK.DATASET, _AC.READ),
    "get_dataset_artifact": _p(_RK.DATASET, _AC.READ),
    "validate_spec": _p(_RK.SPEC, _AC.READ),
    "create_spec": _p(_RK.SPEC, _AC.CREATE),
    "list_specs": _p(_RK.SPEC, _AC.READ),
    "get_spec": _p(_RK.SPEC, _AC.READ),
    "create_spec_revision": _p(_RK.SPEC, _AC.UPDATE),
    "list_spec_revisions": _p(_RK.SPEC, _AC.READ),
    "get_spec_revision": _p(_RK.SPEC, _AC.READ),
    "dry_run_spec": _p(_RK.RUN, _AC.CREATE, (_RK.SPEC, _AC.READ)),
    "create_run": _p(_RK.RUN, _AC.CREATE, (_RK.MODEL, _AC.RUN)),
    "list_runs": _p(_RK.RUN, _AC.READ),
    "get_run": _p(_RK.RUN, _AC.READ),
    "run_events": _p(_RK.RUN, _AC.READ),
    "run_logs": _p(_RK.RUN, _AC.READ),
    "list_run_plots": _p(_RK.RUN, _AC.READ),
    "cancel_run": _p(_RK.RUN, _AC.CANCEL),
    "resume_run": _p(_RK.RUN, _AC.CREATE),
    "retry_run": _p(_RK.RUN, _AC.CREATE),
    "list_models": _p(_RK.MODEL, _AC.READ),
    "get_model": _p(_RK.MODEL, _AC.READ),
    "list_model_versions": _p(_RK.MODEL, _AC.READ),
    "get_model_version": _p(_RK.MODEL, _AC.READ),
    "get_model_artifact": _p(_RK.MODEL, _AC.READ),
    "score_model": RouteAccess(RouteScope.PROJECT, _RK.MODEL, _AC.RUN, name_param="model_id"),
    "get_model_inputs": _p(_RK.MODEL, _AC.READ),
    "list_plots": _p(_RK.PLOT, _AC.READ),
    "get_plot": _p(_RK.PLOT, _AC.READ),
    "validate_plot": _p(_RK.PLOT, _AC.READ),
    # M2 identity
    "get_me": _AUTH,
    "list_tenants": _AUTH,
    "get_tenant": _t(_RK.TENANT, _AC.READ),
    "update_tenant": _t(_RK.TENANT, _AC.UPDATE),
    "list_tenant_projects": _t(),
    "create_project": _t(_RK.PROJECT, _AC.CREATE),
    "update_project": _p(_RK.PROJECT, _AC.UPDATE),
    "delete_project": _t(_RK.PROJECT, _AC.DELETE),
    "list_tenant_members": _t(_RK.TENANT_MEMBER, _AC.READ),
    "add_tenant_member": _t(_RK.TENANT_MEMBER, _AC.CREATE),
    "update_tenant_member": _t(_RK.TENANT_MEMBER, _AC.UPDATE),
    "remove_tenant_member": _t(_RK.TENANT_MEMBER, _AC.DELETE),
    "list_members": _p(_RK.MEMBER, _AC.READ),
    "add_member": _p(_RK.MEMBER, _AC.CREATE),
    "update_member": _p(_RK.MEMBER, _AC.UPDATE),
    "remove_member": _p(_RK.MEMBER, _AC.DELETE),
    "get_tenant_usage": _t(_RK.BILLING, _AC.READ),
    "list_tenant_audit": _t(_RK.AUDIT, _AC.READ),
    "list_tokens": _p(_RK.TOKEN, _AC.READ),
    "create_token": _p(_RK.TOKEN, _AC.CREATE),
    "get_token": _p(_RK.TOKEN, _AC.READ),
    "revoke_token": _p(_RK.TOKEN, _AC.DELETE),
    "get_usage": _p(_RK.USAGE, _AC.READ),
    # operators
    "admin_list_tenants": _op(_RK.TENANT, _AC.READ),
    "admin_create_tenant": _op(_RK.TENANT, _AC.CREATE),
    "admin_get_tenant": _op(_RK.TENANT, _AC.READ),
    "admin_update_tenant": _op(_RK.TENANT, _AC.MANAGE),
    "admin_list_quotas": _op(_RK.QUOTA, _AC.READ),
    "admin_put_quota": _op(_RK.QUOTA, _AC.UPDATE),
    "admin_delete_quota": _op(_RK.QUOTA, _AC.DELETE),
    "admin_get_kill_switches": _op(_RK.KILL_SWITCH, _AC.READ),
    "admin_put_kill_switches": _op(_RK.KILL_SWITCH, _AC.UPDATE),
    "admin_list_executors": _op(_RK.EXECUTOR, _AC.READ),
    "admin_get_executor": _op(_RK.EXECUTOR, _AC.READ),
    "admin_get_executor_evidence": _op(_RK.EXECUTOR, _AC.READ),
    "admin_put_executor_evidence": _op(_RK.EXECUTOR, _AC.UPDATE),
    "admin_put_executor": _op(_RK.EXECUTOR, _AC.UPDATE),
    "admin_list_audit": _op(_RK.AUDIT, _AC.READ),
    "admin_get_usage": _op(_RK.BILLING, _AC.READ),
    # session and internal
    "auth_login": _PUBLIC,
    "auth_callback": _PUBLIC,
    "auth_logout": _PUBLIC,
    "auth_session": _PUBLIC,
    "ingest_event": RouteAccess(RouteScope.INTERNAL, _RK.EVENT, _AC.CREATE),
    # M3 guided mode
    "list_guided_templates": _AUTH,
    "get_guided_template": _AUTH,
    "detect_roles": _p(_RK.DATASET, _AC.READ),
    "create_guided_draft": _p(_RK.SPEC, _AC.READ),
    "compile_guided_request": _p(_RK.MODEL, _AC.READ),
    "create_prior_translation": _p(_RK.RUN, _AC.CREATE, (_RK.SPEC, _AC.READ)),
    "get_prior_translation": _p(_RK.RUN, _AC.READ),
    # M3 endpoints ("alias" names the endpoint for score:<alias> tokens)
    "list_endpoints": _p(_RK.ENDPOINT, _AC.READ),
    "get_endpoint": _alias(_AC.READ),
    "promote_endpoint": _alias(_AC.PROMOTE, (_RK.MODEL, _AC.READ)),
    "delete_endpoint": _alias(_AC.DELETE),
    "list_endpoint_history": _alias(_AC.READ),
    "score_endpoint": _alias(_AC.RUN),
    "get_endpoint_schema": _alias(_AC.READ),
    "validate_endpoint_request": _alias(_AC.READ),
    "rollback_endpoint": _alias(_AC.PROMOTE),
    "list_endpoint_snippets": _alias(_AC.READ),
    # M3 webhooks
    "list_webhooks": _p(_RK.WEBHOOK, _AC.READ),
    "create_webhook": _p(_RK.WEBHOOK, _AC.CREATE),
    "get_webhook": _p(_RK.WEBHOOK, _AC.READ),
    "update_webhook": _p(_RK.WEBHOOK, _AC.UPDATE),
    "delete_webhook": _p(_RK.WEBHOOK, _AC.DELETE),
    "rotate_webhook_secret": _p(_RK.WEBHOOK, _AC.UPDATE),
    "list_webhook_deliveries": _p(_RK.WEBHOOK, _AC.READ),
    "replay_webhook_delivery": _p(_RK.WEBHOOK, _AC.UPDATE),
    # M3 plots
    "create_saved_plot": _p(_RK.PLOT, _AC.CREATE),
    "list_saved_plots": _p(_RK.PLOT, _AC.READ),
    "get_saved_plot": _p(_RK.PLOT, _AC.READ),
    "delete_saved_plot": _p(_RK.PLOT, _AC.DELETE),
    "render_plot": _p(_RK.PLOT, _AC.RUN),
    "get_plot_render": _p(_RK.PLOT, _AC.READ),
    "create_plot_embed": _p(_RK.EMBED, _AC.CREATE, (_RK.PLOT, _AC.READ)),
    "list_plot_embeds": _p(_RK.EMBED, _AC.READ),
    "revoke_plot_embed": _p(_RK.EMBED, _AC.DELETE),
    "get_embed": _PUBLIC,
    # M3 trust lifecycle
    "signup": _PUBLIC,
    "verify_email": _PUBLIC,
    "get_tenant_verification": _t(_RK.TENANT, _AC.READ),
    "admin_put_tenant_verification": _op(_RK.TENANT, _AC.MANAGE),
    "request_tenant_deletion": _t(_RK.TENANT_DELETION, _AC.CREATE),
    "get_tenant_deletion": _t(_RK.TENANT_DELETION, _AC.READ),
    "cancel_tenant_deletion": _t(_RK.TENANT_DELETION, _AC.CANCEL),
    "create_tenant_export": _t(_RK.TENANT_EXPORT, _AC.CREATE),
    "list_tenant_exports": _t(_RK.TENANT_EXPORT, _AC.READ),
    "get_tenant_export": _t(_RK.TENANT_EXPORT, _AC.READ),
    "admin_list_signups": _op(_RK.TENANT, _AC.READ),
    "admin_review_signup": _op(_RK.TENANT, _AC.MANAGE),
    "admin_retry_tenant_deletion": _op(_RK.TENANT_DELETION, _AC.MANAGE),
    # M3.5 workflows, governance, explorers, optimisation, About cards
    **_M35_ACCESS,
    # M4 tree datasets
    **_M4_ACCESS,
    # v0.11 run tracking
    **_V011_ACCESS,
    # v0.14 media, comparison, experiments, saved views
    **_V014_ACCESS,
    # v0.15 resumable uploads, image collections
    **_V015_ACCESS,
    # v0.16 client dashboards, readouts, refit requests, share links
    **_V016_ACCESS,
    # v0.17 dashboards for any model type
    **_V017_ACCESS,
    # v0.18 the library, catalog extensions, recipe previews, onboarding and samples
    **_V018_ACCESS,
    **_V019_ACCESS,
    # v0.20 dashboard chat, read tokens and MCP
    **_V020_ACCESS,
    # v0.23 report templates and report export
    **_V023_ACCESS,
    # v0.24 the assistant: the rows the server serves
    **{op: acc for op, acc in _V024_ACCESS.items() if op in V024_SERVED_OPERATIONS},
}
"""Tenant/project scoping and the permission checked for every operation in
:data:`ALL_ENDPOINTS` (keyed by ``operation_id``; M3.5 rows from :data:`_M35_ACCESS`).

Acting on *other principals'* tokens (``list_tokens?all=true``, revoking someone else's
token) additionally needs ``manage`` on ``token``. A ``create_run`` for a model version
(score, evaluate, derive, render) additionally needs ``run`` on ``model``. A
``promote_endpoint`` with ``override=true`` additionally needs ``manage`` on ``endpoint``,
which no token scope grants (a signed-in admin decides, audited with the reason).
"""


TOKEN_TENANT_ROUTES: Final[frozenset[str]] = frozenset({"get_tenant", "list_tenant_projects"})
"""The tenant-scoped operations an API token may call: read-only views of the token's own
tenant (projects narrowed to the token's project).

A token is bound to one project of one tenant, so tenant administration (members, project
create/delete, tenant audit and billing) needs a signed-in session, whatever the token's
scopes and its owner's tenant role.
"""


CLIENT_OPERATIONS: Final[frozenset[str]] = frozenset(
    {
        # dashboards granted to the client (published revisions only)
        "list_dashboards",
        "get_dashboard",
        "get_dashboard_grid",
        "evaluate_dashboard_whatif",
        "save_dashboard_scenario",
        "get_dashboard_actuals_template",
        "submit_dashboard_actuals",
        "list_dashboard_readouts",
        "get_dashboard_readout",
        # v0.17: scenario rows, batch scoring, their downloads and the revision's pictures
        "submit_dashboard_predictions",
        "keep_dashboard_readout",
        "get_dashboard_batch_template",
        "submit_dashboard_batch",
        "download_dashboard_predictions",
        "get_dashboard_asset",
        # v0.20: chat about a granted dashboard, and read tokens for it (own tokens only)
        "get_dashboard_chat",
        "post_dashboard_chat",
        "list_dashboard_read_tokens",
        "create_dashboard_read_token",
        "revoke_dashboard_read_token",
        # the caller and the browser session (the portal's project switcher reads /v1/me)
        "get_me",
        "auth_login",
        "auth_callback",
        "auth_logout",
        "auth_session",
    }
)
"""Every operation a ``client`` may reach (v0.16, and the v0.17 inputs and keeping a tried
case; fail closed). The server refuses any other project-scoped operation (``404``) when the
caller's effective role in the project is ``client``, and any other signed-in or tenant
operation when every membership of the caller is ``client``. Refit-request decisions,
drafts, grants and share-link management are not in the set; neither are the catalog,
guided, workflow, governance, project and tenant listings. v0.20 adds chat and the client's
own dashboard read tokens; chat settings and kept conversations stay with editors."""


DASHBOARD_TOKEN_ROUTES: Final[frozenset[str]] = frozenset({"mcp_endpoint"})
"""The only operations a dashboard read token (scope ``dashboard:<id>``) may call (v0.20).

The server refuses a read token with ``403 FORBIDDEN`` on every other route that resolves a
credential. ``mcp_endpoint`` is a public route, so the generic resolver never reads its
bearer: the MCP handler resolves the read token itself.
"""

SESSION_ONLY_OPERATIONS: Final[frozenset[str]] = frozenset(
    {
        "post_dashboard_chat",
        "create_dashboard_read_token",
        "list_dashboard_chat_transcripts",
        "get_dashboard_chat_transcript",
        "delete_dashboard_chat_transcript",
        "list_dashboard_read_tokens",
        "revoke_dashboard_read_token",
    }
) | (V024_SESSION_ONLY_OPERATIONS & V024_SERVED_OPERATIONS)
"""Operations that need a signed-in web session (v0.20): any API token, whatever its scopes,
gets ``403 FORBIDDEN``. A chat turn spends model tokens on behalf of a person, kept
conversations hold their words, and read tokens are credentials (a token must not mint or
manage another). v0.24 adds the served assistant routes
(:data:`V024_SESSION_ONLY_OPERATIONS`)."""


def route_access(operation_id: str) -> RouteAccess:
    """The :class:`RouteAccess` of an operation (``KeyError`` for unknown operations)."""
    return ROUTE_ACCESS[operation_id]
