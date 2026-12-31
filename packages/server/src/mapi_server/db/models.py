"""SQLAlchemy 2 ORM models (the control plane's only state).

Every table carries ``tenant_id`` and ``project_id`` (M1 is single-tenant, so both are
``default``) so M2 can switch on row-level security without migration churn. JSON columns
hold Pydantic-validated documents from :mod:`mapi_spec`; they are never parsed for arrays.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSON, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

__all__ = [
    "GLOBAL_TABLES",
    "TENANT_TABLES",
    "ApiToken",
    "AssistantKey",
    "AssistantUsage",
    "AuditEvent",
    "Base",
    "Catalog",
    "CostLedgerEntry",
    "Dashboard",
    "DashboardAsset",
    "DashboardChatSettings",
    "DashboardChatTranscript",
    "DashboardChatUsage",
    "DashboardGrant",
    "DashboardReadout",
    "DashboardRefitRequest",
    "DashboardRevision",
    "DashboardShare",
    "Dataset",
    "DatasetVersion",
    "Endpoint",
    "EndpointRevision",
    "EndpointRun",
    "ExecutorReport",
    "Experiment",
    "GovernancePolicyRow",
    "IdempotencyKey",
    "LibraryItem",
    "LibraryItemRevision",
    "LoginTransactionRow",
    "Membership",
    "Model",
    "ModelValidation",
    "ModelVersion",
    "OnboardingProgress",
    "PlatformSetting",
    "Plot",
    "PlotEmbed",
    "Plugin",
    "PluginApproval",
    "PluginDescribe",
    "PluginUpload",
    "PluginVersion",
    "Project",
    "QuotaPolicy",
    "RateCounter",
    "Run",
    "RunAttempt",
    "RunEvent",
    "RunLog",
    "RunMedia",
    "RunMetric",
    "RunMetricSummary",
    "RunParam",
    "RunProgress",
    "RunTag",
    "RunView",
    "SavedPlot",
    "Signup",
    "Spec",
    "SpecRevision",
    "Tenant",
    "TenantDeletion",
    "TenantExport",
    "TenantPluginSettings",
    "TenantSample",
    "TenantVerification",
    "Upload",
    "User",
    "UserVerification",
    "ValidationApproval",
    "WebSession",
    "Webhook",
    "WebhookDelivery",
    "WebhookEvent",
    "Workflow",
    "WorkflowEventRow",
    "WorkflowNodeRunRow",
    "WorkflowRevisionRow",
    "WorkflowRunRow",
    "WorkflowScheduleRow",
    "WorkflowTriggerRow",
]

TENANT_TABLES: tuple[str, ...] = (
    "projects",
    "memberships",
    "api_tokens",
    "datasets",
    "uploads",
    "dataset_versions",
    "specs",
    "spec_revisions",
    "runs",
    "run_attempts",
    "run_progress",
    "run_events",
    "run_logs",
    "models",
    "model_versions",
    "plots",
    "idempotency_keys",
    "audit_events",
    "cost_ledger",
    "endpoints",
    "endpoint_revisions",
    "endpoint_runs",
    "webhooks",
    "webhook_events",
    "webhook_deliveries",
    "saved_plots",
    "plot_embeds",
    # M3 trust lifecycle (0010_trust_lifecycle)
    "tenant_verifications",
    "tenant_deletions",
    "tenant_exports",
    # M3.5 workflows (0011_workflows)
    "workflows",
    "workflow_revisions",
    "workflow_runs",
    "workflow_node_runs",
    "workflow_events",
    "workflow_schedules",
    "workflow_triggers",
    # M3.5 governance (0012_governance)
    "governance_policies",
    "model_validations",
    "validation_approvals",
    # v0.11 run tracking (0015_run_tracking)
    "run_metrics",
    "run_metric_summary",
    "run_params",
    "run_tags",
    # v0.14 experiments, saved views and media (0016_experiments_media)
    "experiments",
    "run_views",
    "run_media",
    # v0.16 client dashboards (0018_client_dashboards)
    "dashboards",
    "dashboard_revisions",
    "dashboard_grants",
    "dashboard_readouts",
    "dashboard_shares",
    "dashboard_refit_requests",
    # v0.17 layout 2 dashboards (0020_any_model_dashboards)
    "dashboard_assets",
    # v0.18 library, onboarding and samples (0021_v018_library_onboarding)
    "library_items",
    "library_item_revisions",
    "onboarding_progress",
    "tenant_samples",
    # v0.19 uploaded code (0022_plugins)
    "tenant_plugin_settings",
    "user_verifications",
    "plugins",
    "plugin_uploads",
    "plugin_versions",
    "plugin_describes",
    "plugin_approvals",
    # v0.20 dashboard chat (0024_dashboard_chat)
    "dashboard_chat_settings",
    "dashboard_chat_transcripts",
    "dashboard_chat_usage",
    # v0.23 report templates and report exports (0025_reports)
    "report_templates",
    "report_exports",
    # v0.24 the assistant: each person's own model API key, and usage counts (0026_assistant)
    "assistant_keys",
    "assistant_usage",
)
"""Tables with row-level security on ``tenant_id = current_setting('app.tenant_id')``
(``tenants`` itself is isolated on ``id``). New tenant tables must be added here and get
their policy in a migration (``test_rls`` checks every table with a ``tenant_id``)."""

GLOBAL_TABLES: tuple[str, ...] = (
    "users",
    "web_sessions",
    "login_transactions",
    "quota_policies",
    "platform_settings",
    "rate_counters",
    "executor_reports",
    "catalogs",
    "signups",
)
"""Platform tables without a tenant: only the platform role writes them; the request-path
role may read ``catalogs``, ``quota_policies`` and ``platform_settings``."""

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

Json = dict[str, Any]
TS = DateTime(timezone=True)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        datetime: TS,
    }


def _now() -> Any:
    return func.now()


def _in(values: tuple[str, ...]) -> str:
    return ",".join(f"'{v}'" for v in values)


PROJECT_KINDS: tuple[str, ...] = ("standard", "sample", "sample_retired")
"""``projects.kind`` (0021): a tenant's sample project (:mod:`mapi_spec.samples`) is
``sample`` while installed and ``sample_retired`` once a tenant admin retires it."""


ASSISTANT_DATA_LEVELS: tuple[str, ...] = ("off", "summaries", "details")
"""``mapi_spec.assistant.AssistantData``: ``projects.assistant_data`` (0026)."""
ASSISTANT_KEY_STATUSES: tuple[str, ...] = ("ok", "invalid", "unchecked")
"""``mapi_spec.assistant.AssistantKeyStatus`` of a stored key (``none`` is the absent row)."""


class _Scoped:
    """``tenant_id`` + ``project_id`` on every row (RLS keys in M2)."""

    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    project_id: Mapped[str] = mapped_column(String(64), nullable=False)


# ====================================================================== identity


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    trust_tier: Mapped[str] = mapped_column(String(32), default="internal")
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    status_reason: Mapped[str | None] = mapped_column(String(500))
    data_residency: Mapped[str] = mapped_column(String(32), default="us", server_default="us")
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "trust_tier in ('internal','verified','public','self-hosted-trusted')", name="tier"
        ),
        CheckConstraint("status in ('active','suspended','deleting')", name="status"),
    )


class Project(Base):
    __tablename__ = "projects"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # project_id duplicates id so every table exposes the same (tenant_id, project_id) pair
    project_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    # M3 persona lock (0007_guided): non-admins see and write Guided specs only
    guided_locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # v0.18 (0021): a tenant's sample project is ``sample`` until a tenant admin retires it
    kind: Mapped[str] = mapped_column(String(16), default="standard", server_default="standard")
    # v0.24 (0026): what the assistant may send to the model provider about this project;
    # NULL is the deployment's default (``Settings.assistant_data_default``)
    assistant_data: Mapped[str | None] = mapped_column(String(16))

    __table_args__ = (
        CheckConstraint("project_id = id", name="project_id_is_id"),
        CheckConstraint(f"kind in ({_in(PROJECT_KINDS)})", name="kind"),
        CheckConstraint(
            f"assistant_data IS NULL OR assistant_data in ({_in(ASSISTANT_DATA_LEVELS)})",
            name="assistant_data",
        ),
    )


class User(Base):
    """A person. ``(issuer, subject)`` is the identity once they signed in; an *invited*
    user has only an ``email`` until the first sign-in with that verified address claims it.
    Global (no tenant): only the platform role reads it."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    issuer: Mapped[str | None] = mapped_column(String(512))
    subject: Mapped[str | None] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(320))
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    name: Mapped[str | None] = mapped_column(String(200))
    operator: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    last_login_at: Mapped[datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint("status in ('active','invited','disabled')", name="status"),
        UniqueConstraint("issuer", "subject"),
        Index(
            "uq_users_invited_email",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("issuer IS NULL"),
        ),
    )


class Membership(Base):
    """A role grant; ``project_id`` NULL = tenant-wide. ``email``/``display_name`` are copied
    from the user so tenant-scoped reads never touch the global ``users`` table."""

    __tablename__ = "memberships"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"))
    project_id: Mapped[str | None] = mapped_column(String(64))
    principal_id: Mapped[str] = mapped_column(String(64))
    principal_kind: Mapped[str] = mapped_column(String(32), default="user")
    role: Mapped[str] = mapped_column(String(16))
    email: Mapped[str | None] = mapped_column(String(320))
    display_name: Mapped[str | None] = mapped_column(String(200))
    capabilities: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'"))
    """M3.5: grants on top of the role (``reviewer``), see :class:`mapi_spec.tenancy.Capability`."""
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    created_by: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint("role in ('client','viewer','editor','runner','admin')", name="role"),
        # v0.16: a client grant is always project-scoped (0018_client_dashboards)
        CheckConstraint("role <> 'client' OR project_id IS NOT NULL", name="client_project"),
        CheckConstraint("principal_kind in ('user','service_account')", name="principal_kind"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index(
            "uq_memberships_grant",
            "tenant_id",
            text("coalesce(project_id, '')"),
            "principal_id",
            unique=True,
        ),
        Index("ix_memberships_principal", "principal_id"),
    )


class ApiToken(Base):
    """An API token. Only ``secret_hash`` (HMAC-SHA256 under the server pepper) is stored.

    ``dashboard_id`` (0024) is set only on a dashboard read token (scope
    ``dashboard:<dashboard_id>``, the token's only scope): it counts the active tokens per
    owner and dashboard and the token goes with its dashboard."""

    __tablename__ = "api_tokens"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[str] = mapped_column(String(64))
    owner_id: Mapped[str] = mapped_column(String(64))
    owner_kind: Mapped[str] = mapped_column(String(32), default="user")
    name: Mapped[str] = mapped_column(String(100))
    prefix: Mapped[str] = mapped_column(String(8), unique=True)
    secret_hash: Mapped[str] = mapped_column(String(80))
    scopes: Mapped[list[Any]] = mapped_column()
    rate_limit_per_minute: Mapped[int | None] = mapped_column(Integer)
    vcpu_seconds_budget: Mapped[float | None] = mapped_column(Float)
    budget_period: Mapped[str] = mapped_column(String(8), default="month")
    created_at: Mapped[datetime] = mapped_column()
    expires_at: Mapped[datetime] = mapped_column()
    last_used_at: Mapped[datetime | None] = mapped_column()
    revoked_at: Mapped[datetime | None] = mapped_column()
    dashboard_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("dashboards.id", ondelete="CASCADE")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("budget_period in ('day','month')", name="budget_period"),
        Index("ix_api_tokens_owner", "tenant_id", "project_id", "owner_id"),
        Index("ix_api_tokens_dashboard", "tenant_id", "dashboard_id", "owner_id"),
    )


class WebSession(Base):
    """A browser session (BFF). ``id`` is the SHA-256 of the cookie value, never the value."""

    __tablename__ = "web_sessions"

    id: Mapped[str] = mapped_column(String(71), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column()
    last_seen_at: Mapped[datetime] = mapped_column()
    expires_at: Mapped[datetime] = mapped_column()
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    user_agent_hash: Mapped[str | None] = mapped_column(String(64))
    auth_time: Mapped[datetime | None] = mapped_column()
    """v0.19: the ID token's ``auth_time`` (when the person last authenticated at the IdP);
    approving uploaded code needs it recent (``created_at`` is only when the row was made)."""

    __table_args__ = (Index("ix_web_sessions_user", "user_id"),)


class LoginTransactionRow(Base):
    """A pending OIDC sign-in between ``/auth/login`` and ``/auth/callback`` (single use).
    ``id`` is the SHA-256 of the login cookie value."""

    __tablename__ = "login_transactions"

    id: Mapped[str] = mapped_column(String(71), primary_key=True)
    state: Mapped[str] = mapped_column(String(128))
    nonce: Mapped[str] = mapped_column(String(128))
    code_verifier: Mapped[str] = mapped_column(String(128))
    return_to: Mapped[str] = mapped_column(String(2048))
    created_at: Mapped[datetime] = mapped_column()
    reauth: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    """v0.19: the IdP was asked to authenticate the person again (``max_age=0``)."""


# ====================================================================== datasets


class Dataset(_Scoped, Base):
    __tablename__ = "datasets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    labels: Mapped[dict[str, Any]] = mapped_column(default=dict)
    latest_version: Mapped[int | None] = mapped_column(Integer)
    next_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (UniqueConstraint("tenant_id", "project_id", "name"),)


class Upload(_Scoped, Base):
    """An upload session: a signed PUT into the quarantine bucket."""

    __tablename__ = "uploads"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    bucket: Mapped[str] = mapped_column(String(63))
    object_name: Mapped[str] = mapped_column(String(1024))
    upload: Mapped[dict[str, Any]] = mapped_column()  # SignedPut JSON
    expires_at: Mapped[datetime] = mapped_column()
    consumed_by_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    # M4 (0014): the UploadInspection of an inspect run, and the run computing it
    inspection: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    inspect_run_id: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint("status in ('pending','uploaded','consumed','expired')", name="status"),
    )


class DatasetVersion(_Scoped, Base):
    __tablename__ = "dataset_versions"

    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="ingesting")
    sha256: Mapped[str | None] = mapped_column(String(71))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    data_schema: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    preview: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    objects: Mapped[dict[str, Any]] = mapped_column(default=dict)  # name -> stored object
    ingest_run_id: Mapped[str | None] = mapped_column(String(64))
    upload_id: Mapped[str | None] = mapped_column(String(64))
    mapping: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    issues: Mapped[list[Any]] = mapped_column(default=list)
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    ready_at: Mapped[datetime | None] = mapped_column()
    # columns.json of the ingest run (0007_guided): ColumnProfile per uploaded column
    columns: Mapped[list[Any] | None] = mapped_column(JSONB)
    # M4 (0014): 'tree' versions hold an xr.DataTree (data.tree.zip + tree_schema);
    # v0.15 (0017): 'collection' versions are an image manifest + shared packs
    layout: Mapped[str] = mapped_column(
        String(16), default="dataset", server_default=text("'dataset'")
    )
    # json (not jsonb): it keeps the node declaration order TreeSchema.default_node() uses
    tree_schema: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    sources: Mapped[list[Any]] = mapped_column(
        default=list, server_default=text("'[]'::jsonb")
    )  # upload ids the version was built from
    # v0.15 (0017): the CollectionInfo of a collection version
    collection: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (
        CheckConstraint("status in ('ingesting','ready','failed')", name="status"),
        CheckConstraint("layout in ('dataset','tree','collection')", name="layout"),
        Index("ix_dataset_versions_sha", "tenant_id", "sha256"),
    )


# ========================================================================= specs


class Spec(_Scoped, Base):
    __tablename__ = "specs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32))
    latest_revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (UniqueConstraint("tenant_id", "project_id", "name"),)


class SpecRevision(_Scoped, Base):
    __tablename__ = "spec_revisions"

    spec_id: Mapped[str] = mapped_column(
        ForeignKey("specs.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    hash: Mapped[str] = mapped_column(String(71))
    yaml: Mapped[str] = mapped_column(Text)
    document: Mapped[dict[str, Any]] = mapped_column()
    valid: Mapped[bool] = mapped_column(Boolean)
    issues: Mapped[list[Any]] = mapped_column(default=list)
    resolved: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # ResolvedSpec JSON
    catalog_digest: Mapped[str | None] = mapped_column(String(71))
    dataset_id: Mapped[str | None] = mapped_column(String(64))
    dataset_version: Mapped[int | None] = mapped_column(Integer)
    parent_revision: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())


# ========================================================================== runs


class Run(_Scoped, Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    failure_class: Mapped[str | None] = mapped_column(String(32))
    problem: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    spec_id: Mapped[str | None] = mapped_column(String(64))
    spec_revision: Mapped[int | None] = mapped_column(Integer)
    spec_hash: Mapped[str | None] = mapped_column(String(71))
    model_version_id: Mapped[str | None] = mapped_column(String(64))
    dataset_id: Mapped[str | None] = mapped_column(String(64))
    dataset_version: Mapped[int | None] = mapped_column(Integer)
    output_model_version_id: Mapped[str | None] = mapped_column(String(64))
    parent_run_id: Mapped[str | None] = mapped_column(String(64))
    retry_of: Mapped[str | None] = mapped_column(String(64))
    resource_class: Mapped[str] = mapped_column(String(4))
    timeout_s: Mapped[int] = mapped_column(Integer)
    executor: Mapped[str | None] = mapped_column(String(64))
    labels: Mapped[dict[str, Any]] = mapped_column(default=dict)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)  # resolved RunSpec.spec
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)  # name -> stored object ref
    catalog_digest: Mapped[str | None] = mapped_column(String(71))
    checkpointable: Mapped[bool] = mapped_column(Boolean, default=False)
    infra_retries: Mapped[int] = mapped_column(Integer, default=0)
    finalize_attempts: Mapped[int] = mapped_column(Integer, default=0)
    finalize: Mapped[dict[str, Any]] = mapped_column(default=dict)  # finalizer reservations
    last_event_id: Mapped[int] = mapped_column(BigInteger, default=0)
    last_event_at: Mapped[datetime | None] = mapped_column()
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column()
    priority: Mapped[str] = mapped_column(String(16), default="batch", server_default="batch")
    task_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    token_id: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[str | None] = mapped_column(String(64))
    untrusted_code: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # v0.19 (0022): the overlay pins this run mounts (``mapi_spec.plugins.OverlayPin`` JSON),
    # the control plane's truth for lineage; a run with pins is always untrusted
    overlays: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'"))
    estimate: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # CostEstimate at submit
    name: Mapped[str | None] = mapped_column(String(200))  # v0.11: PATCH /v1/runs/{id}
    note: Mapped[str | None] = mapped_column(Text)
    experiment_id: Mapped[str | None] = mapped_column(  # v0.14
        ForeignKey("experiments.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    queued_at: Mapped[datetime | None] = mapped_column()
    started_at: Mapped[datetime | None] = mapped_column()
    finished_at: Mapped[datetime | None] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        Index("ix_runs_scope_id", "tenant_id", "project_id", "id"),
        Index("ix_runs_state", "state", "queued_at"),
        Index("ix_runs_spec", "spec_id"),
        Index("ix_runs_tenant_state", "tenant_id", "state"),
        Index("ix_runs_experiment", "tenant_id", "project_id", "experiment_id", "id"),
        # v0.18 (0021): the recipe playground's cached previews (one render run per key)
        Index(
            "ix_runs_preview_key",
            text("(labels ->> 'mapi.preview')"),
            postgresql_where=text("kind = 'render'"),
        ),
        # v0.19 (0022): usage counts and security yanks find the runs pinned to a version
        Index(
            "ix_runs_overlays",
            "overlays",
            postgresql_using="gin",
            postgresql_ops={"overlays": "jsonb_path_ops"},
        ),
        CheckConstraint("priority in ('interactive','batch')", name="priority"),
        CheckConstraint("task_count >= 1", name="task_count"),
        CheckConstraint("jsonb_typeof(overlays) = 'array'", name="overlays_array"),
        CheckConstraint("overlays = '[]'::jsonb OR untrusted_code", name="overlays_untrusted"),
    )


class RunAttempt(_Scoped, Base):
    """The intent row ``(run, attempt, nonce)`` written *before* the executor call."""

    __tablename__ = "run_attempts"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    attempt: Mapped[int] = mapped_column(Integer, primary_key=True)
    nonce: Mapped[str] = mapped_column(String(64), unique=True)
    hmac_key: Mapped[str] = mapped_column(String(128))
    executor: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="intent")
    handle: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    external_id: Mapped[str | None] = mapped_column(String(512))
    exit_code: Mapped[int | None] = mapped_column(Integer)
    exec_state: Mapped[str | None] = mapped_column(String(16))
    exec_message: Mapped[str | None] = mapped_column(Text)
    deadline: Mapped[datetime] = mapped_column()
    complete_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    outputs: Mapped[dict[str, Any]] = mapped_column(default=dict)  # verified ObjectMeta map
    violations: Mapped[int] = mapped_column(Integer, default=0)
    last_seq: Mapped[int] = mapped_column(BigInteger, default=-1)
    log_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    submitted_at: Mapped[datetime | None] = mapped_column()
    finished_at: Mapped[datetime | None] = mapped_column()

    __table_args__ = (
        CheckConstraint("status in ('intent','submitted','finished','abandoned')", name="status"),
    )


class RunProgress(_Scoped, Base):
    """The single coalesced progress row per run (upserted, never appended)."""

    __tablename__ = "run_progress"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    attempt: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(BigInteger)
    phase: Mapped[str] = mapped_column(String(32))
    fraction: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str | None] = mapped_column(Text)
    eta_seconds: Mapped[float | None] = mapped_column(Float)
    chains: Mapped[list[Any]] = mapped_column(default=list)
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())


class RunEvent(_Scoped, Base):
    """Persisted run events: state changes, warnings, diagnostics, checkpoints, metrics and
    terminal events. ``id`` increases per run and is the SSE event id."""

    __tablename__ = "run_events"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempt: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(16), default="runner")
    type: Mapped[str] = mapped_column(String(16))
    ts: Mapped[datetime] = mapped_column()
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint("source in ('runner','platform')", name="source"),
        Index(
            "uq_run_events_dedupe",
            "run_id",
            "attempt",
            "seq",
            unique=True,
            postgresql_where=text("source = 'runner'"),
        ),
    )


class RunLog(_Scoped, Base):
    __tablename__ = "run_logs"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    attempt: Mapped[int] = mapped_column(Integer, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ts: Mapped[datetime] = mapped_column()
    stream: Mapped[str] = mapped_column(String(8))
    line: Mapped[str] = mapped_column(Text)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    level: Mapped[str | None] = mapped_column(String(8))  # ``user`` lines only
    fields: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # ``user`` lines only


TRACKING_SEQ = "run_tracking_seq"
"""The sequence behind ``seq`` of summaries, params and tags (live-stream cursor)."""


def _tracking_seq() -> Any:
    return text(f"nextval('{TRACKING_SEQ}')")


class RunMetric(_Scoped, Base):
    """One metric point. ``step`` is ``-1`` (``SCALAR_STEP``) for a point without a step."""

    __tablename__ = "run_metrics"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    attempt: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    labels_key: Mapped[str] = mapped_column(String(1024), primary_key=True, server_default="")
    step: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ts: Mapped[datetime] = mapped_column()
    value: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(8))

    __table_args__ = (CheckConstraint("source in ('runner','api')", name="source"),)


class RunMetricSummary(_Scoped, Base):
    """One series of a run (key + labels) in the newest attempt that wrote it."""

    __tablename__ = "run_metric_summary"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    labels_key: Mapped[str] = mapped_column(String(1024), primary_key=True, server_default="")
    labels: Mapped[dict[str, Any]] = mapped_column(default=dict)
    attempt: Mapped[int] = mapped_column(Integer)
    count: Mapped[int] = mapped_column(BigInteger)
    first_ts: Mapped[datetime] = mapped_column()
    last_ts: Mapped[datetime] = mapped_column()
    last: Mapped[float] = mapped_column(Float)
    last_step: Mapped[int | None] = mapped_column(BigInteger)
    min: Mapped[float] = mapped_column(Float)
    max: Mapped[float] = mapped_column(Float)
    seq: Mapped[int] = mapped_column(BigInteger, server_default=_tracking_seq())

    __table_args__ = (
        Index("ix_run_metric_summary_seq", "run_id", "seq"),
        Index("ix_run_metric_summary_search", "tenant_id", "project_id", "key", "labels_key"),
    )


class RunParam(_Scoped, Base):
    """A write-once run parameter (text, plus the number when it is numeric)."""

    __tablename__ = "run_params"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(250), primary_key=True)
    value_text: Mapped[str] = mapped_column(Text)
    value_num: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(8))
    logged_at: Mapped[datetime] = mapped_column()
    seq: Mapped[int] = mapped_column(BigInteger, server_default=_tracking_seq())

    __table_args__ = (
        CheckConstraint("source in ('runner','api')", name="source"),
        Index("ix_run_params_seq", "run_id", "seq"),
        Index("ix_run_params_search", "tenant_id", "project_id", "key", "value_num"),
    )


class RunTag(_Scoped, Base):
    """A mutable run tag (the last value wins)."""

    __tablename__ = "run_tags"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(String(1000))
    updated_at: Mapped[datetime] = mapped_column()
    updated_by: Mapped[str | None] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(BigInteger, server_default=_tracking_seq())

    __table_args__ = (
        Index("ix_run_tags_seq", "run_id", "seq"),
        Index("ix_run_tags_search", "tenant_id", "project_id", "key", "value"),
    )


# ============================================================ experiments, views, media


class Experiment(_Scoped, Base):
    """A named group of runs of a project (v0.14). ``name_key`` is ``lower(btrim(name))``
    (names are unique per project case-insensitively); ``archived_at`` set = archived."""

    __tablename__ = "experiments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    name_key: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column()
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        UniqueConstraint("tenant_id", "project_id", "name_key"),
        Index("ix_experiments_scope_id", "tenant_id", "project_id", "id"),
    )


class RunView(_Scoped, Base):
    """A saved run-table query (``RunViewQuery`` JSON), optionally scoped to an experiment."""

    __tablename__ = "run_views"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    experiment_id: Mapped[str | None] = mapped_column(
        ForeignKey("experiments.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(200))
    name_key: Mapped[str] = mapped_column(String(200))
    query: Mapped[dict[str, Any]] = mapped_column()
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        Index(
            "uq_run_views_name",
            "tenant_id",
            "project_id",
            text("coalesce(experiment_id, '')"),
            "name_key",
            unique=True,
        ),
    )


class RunMedia(_Scoped, Base):
    """An image or a table a run logged; the verified bytes are in the bundles bucket.
    ``step`` is ``-1`` (``SCALAR_STEP``) for an item without a step."""

    __tablename__ = "run_media"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    attempt: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(64))
    labels_key: Mapped[str] = mapped_column(String(1024), server_default="")
    labels: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    step: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(8))
    content_type: Mapped[str] = mapped_column(String(32))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    crc32c: Mapped[str] = mapped_column(String(16))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    caption: Mapped[str | None] = mapped_column(String(500))
    bucket: Mapped[str] = mapped_column(String(128))
    object_name: Mapped[str] = mapped_column(String(1024))
    generation: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(8))
    seq: Mapped[int] = mapped_column(BigInteger, server_default=_tracking_seq())
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint("kind in ('image','table')", name="kind"),
        CheckConstraint("source in ('runner','api')", name="source"),
        UniqueConstraint("run_id", "attempt", "key", "labels_key", "step"),
        Index("ix_run_media_series", "run_id", "key", "labels_key", "step"),
        Index("ix_run_media_seq", "run_id", "seq"),
    )


# ======================================================================== models


class Model(_Scoped, Base):
    __tablename__ = "models"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    latest_version: Mapped[int | None] = mapped_column(Integer)
    next_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (UniqueConstraint("tenant_id", "project_id", "name"),)


class ModelVersion(_Scoped, Base):
    __tablename__ = "model_versions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    run_id: Mapped[str] = mapped_column(String(64), unique=True)
    attempt: Mapped[int] = mapped_column(Integer)
    spec_hash: Mapped[str] = mapped_column(String(71))
    manifest: Mapped[dict[str, Any]] = mapped_column()  # signed BundleManifest
    capabilities: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    diagnostics: Mapped[list[Any]] = mapped_column(default=list)
    scorecard: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    lineage: Mapped[dict[str, Any]] = mapped_column()
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    artifacts: Mapped[list[Any]] = mapped_column(default=list)
    score_meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # ScoreMetadata JSON
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        UniqueConstraint("model_id", "version"),
        CheckConstraint("status in ('ready','partial')", name="status"),
    )


class Plot(_Scoped, Base):
    __tablename__ = "plots"

    model_version_id: Mapped[str] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE"), primary_key=True
    )
    plot_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(16))
    persona: Mapped[str] = mapped_column(String(16))
    recipe: Mapped[str | None] = mapped_column(String(128))
    caption_plain: Mapped[str | None] = mapped_column(Text)
    spec: Mapped[dict[str, Any]] = mapped_column()  # sanitized PlotSpec
    created_at: Mapped[datetime] = mapped_column(server_default=_now())


class SavedPlot(_Scoped, Base):
    """A saved plot (``POST /v1/plots``, M3): a model version's plot or a user-authored spec.

    ``spec`` is the sanitized PlotSpec at save time (sanitized again on every read). A plot
    saved from a model version keeps ``model_version_id``: its ``data_ref`` datasets are
    bundle objects of that version, verified against the signed manifest when used.
    """

    __tablename__ = "saved_plots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))
    source_kind: Mapped[str] = mapped_column(String(16))
    model_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE")
    )
    source: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # ModelPlotRef JSON
    recipe: Mapped[str | None] = mapped_column(String(128))
    provenance: Mapped[str] = mapped_column(String(16))
    spec: Mapped[dict[str, Any]] = mapped_column()
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column()

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("source_kind in ('model_plot','spec')", name="source_kind"),
        CheckConstraint("provenance in ('recipe','plugin','author')", name="provenance"),
        CheckConstraint("kind in ('vega-lite','plotly')", name="kind"),
        Index("ix_saved_plots_project", "tenant_id", "project_id", "id"),
    )


class PlotEmbed(_Scoped, Base):
    """A tokenised read-only link to a saved plot. Only ``token_hash`` (HMAC-SHA256 under the
    server pepper) is stored; ``image`` is the static PNG fallback once copied out of the
    render run's scratch (``{bucket, name, generation}``)."""

    __tablename__ = "plot_embeds"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    plot_id: Mapped[str] = mapped_column(ForeignKey("saved_plots.id", ondelete="CASCADE"))
    label: Mapped[str | None] = mapped_column(String(200))
    token_hash: Mapped[str] = mapped_column(String(80), unique=True)
    display: Mapped[str] = mapped_column(String(16))
    allowed_origins: Mapped[list[Any]] = mapped_column(default=list)
    views: Mapped[int] = mapped_column(BigInteger, default=0)
    last_viewed_at: Mapped[datetime | None] = mapped_column()
    render_run_id: Mapped[str | None] = mapped_column(String(64))
    image: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column()
    expires_at: Mapped[datetime] = mapped_column()
    revoked_at: Mapped[datetime | None] = mapped_column()

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index("ix_plot_embeds_plot", "tenant_id", "project_id", "plot_id"),
    )


# ===================================================================== catalogs


class Catalog(_Scoped, Base):
    """Static catalog JSON (from a describe run or an image-build export) per image digest."""

    __tablename__ = "catalogs"

    image_digest: Mapped[str] = mapped_column(String(71), primary_key=True)
    catalog_digest: Mapped[str] = mapped_column(String(71))
    catalog: Mapped[dict[str, Any]] = mapped_column()
    source: Mapped[str] = mapped_column(String(16))
    describe_run_id: Mapped[str | None] = mapped_column(String(64))
    # PlotExamples JSON (0013); deferred: only the example endpoint reads it
    plot_examples: Mapped[dict[str, Any] | None] = mapped_column(JSONB, deferred=True)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (CheckConstraint("source in ('file','describe','api')", name="source"),)


# ================================================================== idempotency


class IdempotencyKey(Base):
    """``Idempotency-Key`` records (24 h). A replay re-renders the stored resource."""

    __tablename__ = "idempotency_keys"

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    operation: Mapped[str] = mapped_column(String(256))
    request_hash: Mapped[str] = mapped_column(String(71))
    resource_type: Mapped[str | None] = mapped_column(String(32))
    resource_id: Mapped[str | None] = mapped_column(String(128))
    response_status: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    expires_at: Mapped[datetime] = mapped_column()

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
    )


# ===================================================================== accounting (M2)


class AuditEvent(Base):
    """Append-only audit rows (:class:`mapi_spec.audit.AuditEvent`). ``tenant_id`` NULL =
    a platform-level action (visible to operators only)."""

    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ts: Mapped[datetime] = mapped_column()
    tenant_id: Mapped[str | None] = mapped_column(String(64))
    project_id: Mapped[str | None] = mapped_column(String(64))
    actor_kind: Mapped[str | None] = mapped_column(String(32))
    actor_id: Mapped[str | None] = mapped_column(String(128))
    token_id: Mapped[str | None] = mapped_column(String(64))
    operator: Mapped[bool] = mapped_column(Boolean, default=False)
    action: Mapped[str] = mapped_column(String(64))
    resource_kind: Mapped[str] = mapped_column(String(32))
    resource_id: Mapped[str | None] = mapped_column(String(256))
    outcome: Mapped[str] = mapped_column(String(16))
    code: Mapped[str | None] = mapped_column(String(64))
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    user_agent_hash: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(128))
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)

    __table_args__ = (
        Index("ix_audit_events_tenant_ts", "tenant_id", "ts"),
        Index("ix_audit_events_ts", "ts"),
    )


class CostLedgerEntry(Base):
    """Append-only cost ledger (:class:`mapi_spec.cost.CostLedgerEntry`): one ``actual`` row
    per metered attempt (unique), plus operator ``adjustment`` rows."""

    __tablename__ = "cost_ledger"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(64))
    attempt: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16), default="actual")
    resource_class: Mapped[str] = mapped_column(String(4))
    executor: Mapped[str | None] = mapped_column(String(64))
    token_id: Mapped[str | None] = mapped_column(String(64))
    task_count: Mapped[int] = mapped_column(Integer, default=1)
    wall_seconds: Mapped[float] = mapped_column(Float)
    vcpu_seconds: Mapped[float] = mapped_column(Float)
    gib_seconds: Mapped[float] = mapped_column(Float)
    price_version: Mapped[str] = mapped_column(String(64))
    amount_micros: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    recorded_at: Mapped[datetime] = mapped_column()
    note: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (
        CheckConstraint("kind in ('actual','adjustment')", name="kind"),
        Index(
            "uq_cost_ledger_actual",
            "run_id",
            "attempt",
            unique=True,
            postgresql_where=text("kind = 'actual'"),
        ),
        Index("ix_cost_ledger_tenant_time", "tenant_id", "recorded_at"),
        Index("ix_cost_ledger_project_time", "tenant_id", "project_id", "recorded_at"),
        Index("ix_cost_ledger_token_time", "token_id", "recorded_at"),
        Index("ix_cost_ledger_time", "recorded_at"),
    )


class QuotaPolicy(Base):
    """Operator-set quota policies (``scope``, ``subject_id``); tier defaults apply when no
    tenant row exists. Platform table: read-only for the request-path role."""

    __tablename__ = "quota_policies"

    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    subject_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    limits: Mapped[dict[str, Any]] = mapped_column()
    note: Mapped[str | None] = mapped_column(String(500))
    updated_at: Mapped[datetime] = mapped_column()
    updated_by: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (CheckConstraint("scope in ('token','tenant','global')", name="scope"),)


class PlatformSetting(Base):
    """Platform-wide documents (``kill_switches``). Read-only for the request-path role."""

    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column()


class RateCounter(Base):
    """Fixed-window request counters (``subject`` = ``token:<id>``, ``tenant:<id>``, ``*``)."""

    __tablename__ = "rate_counters"

    subject: Mapped[str] = mapped_column(String(96), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class ExecutorReport(Base):
    """What each orchestrator last reported about its executor (admin console)."""

    __tablename__ = "executor_reports"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    caps: Mapped[dict[str, Any]] = mapped_column()
    submits_last_minute: Mapped[int] = mapped_column(Integer, default=0)
    submit_rate_limit_per_minute: Mapped[int | None] = mapped_column(Integer)
    throttled_last_hour: Mapped[int] = mapped_column(Integer, default=0)
    last_success_at: Mapped[datetime | None] = mapped_column()
    reported_by: Mapped[str | None] = mapped_column(String(128))
    checked_at: Mapped[datetime] = mapped_column()
    message: Mapped[str | None] = mapped_column(String(500))
    disabled_reason: Mapped[str | None] = mapped_column(String(500))
    """Why an operator disabled it (``enabled`` is the operator's, never the report's)."""


# ======================================================================= endpoints (M3)


class Endpoint(_Scoped, Base):
    """A stable alias (``endpoint://project/alias``) for the model version it serves now.

    ``revision`` increases with every promotion and rollback (:class:`EndpointRevision`);
    ``schema_snapshot`` is the promoted version's input contract (what callers send) and
    ``gate`` the promotion gate's decision for it (:mod:`mapi_spec.endpoints`)."""

    __tablename__ = "endpoints"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    alias: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    model_id: Mapped[str] = mapped_column(String(64))
    model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"))
    revision: Mapped[int] = mapped_column(Integer)
    evaluation_policy: Mapped[dict[str, Any]] = mapped_column()
    schema_snapshot: Mapped[dict[str, Any]] = mapped_column()
    gate: Mapped[dict[str, Any]] = mapped_column()
    overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    promoted_by: Mapped[str | None] = mapped_column(String(128))
    promoted_at: Mapped[datetime] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("tenant_id", "project_id", "alias"),
        CheckConstraint("revision >= 1", name="revision"),
    )


class EndpointRevision(_Scoped, Base):
    """One promotion or rollback of an endpoint (append-only for the request-path role)."""

    __tablename__ = "endpoint_revisions"

    endpoint_id: Mapped[str] = mapped_column(
        ForeignKey("endpoints.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(16))
    model_version_id: Mapped[str] = mapped_column(String(64))
    model_ref: Mapped[str] = mapped_column(String(300))
    previous_model_version_id: Mapped[str | None] = mapped_column(String(64))
    gate: Mapped[dict[str, Any]] = mapped_column()
    overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(String(1000))
    actor_id: Mapped[str | None] = mapped_column(String(128))
    token_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column()

    __table_args__ = (CheckConstraint("action in ('promote','rollback')", name="action"),)


class EndpointRun(_Scoped, Base):
    """Which endpoint (and revision) a score run was submitted through (webhooks, usage)."""

    __tablename__ = "endpoint_runs"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    endpoint_id: Mapped[str] = mapped_column(String(64))
    alias: Mapped[str] = mapped_column(String(128))
    revision: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (Index("ix_endpoint_runs_endpoint", "endpoint_id", "created_at"),)


# ======================================================================== webhooks (M3)


class Webhook(_Scoped, Base):
    """An outgoing webhook. The signing secret is stored sealed (AES-GCM under a key derived
    from the server secret, bound to the webhook id) and never returned after creation."""

    __tablename__ = "webhooks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    url: Mapped[str] = mapped_column(String(2048))
    events: Mapped[list[Any]] = mapped_column()
    description: Mapped[str | None] = mapped_column(String(500))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    secret_sealed: Mapped[str] = mapped_column(Text)
    secret_hint: Mapped[str] = mapped_column(String(16))
    previous_secret_sealed: Mapped[str | None] = mapped_column(Text)
    previous_secret_expires_at: Mapped[datetime | None] = mapped_column()
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    disabled_reason: Mapped[str | None] = mapped_column(String(500))
    last_delivery_at: Mapped[datetime | None] = mapped_column()
    last_success_at: Mapped[datetime | None] = mapped_column()
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index("ix_webhooks_scope", "tenant_id", "project_id", "active"),
        CheckConstraint("failure_count >= 0", name="failure_count"),
    )


class WebhookEvent(Base):
    """The transactional outbox: one event, written in the transaction that caused it.
    ``envelope`` is the :class:`mapi_spec.webhooks.WebhookEnvelope` JSON every delivery of it
    sends. ``project_id`` is NULL for tenant-wide events."""

    __tablename__ = "webhook_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"))
    project_id: Mapped[str | None] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(64))
    envelope: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column()

    __table_args__ = (Index("ix_webhook_events_tenant_time", "tenant_id", "created_at"),)


class WebhookDelivery(_Scoped, Base):
    """One event's delivery chain to one webhook (``attempt`` is the latest or next try).

    ``pending``/``retrying`` rows are due at ``next_attempt_at``; ``lease_until`` marks a try
    in flight (the relay skips it until the lease runs out)."""

    __tablename__ = "webhook_deliveries"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    webhook_id: Mapped[str] = mapped_column(ForeignKey("webhooks.id", ondelete="CASCADE"))
    event_id: Mapped[str] = mapped_column(ForeignKey("webhook_events.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    response_code: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(500))
    response_excerpt: Mapped[str | None] = mapped_column(String(1024))
    next_attempt_at: Mapped[datetime | None] = mapped_column()
    lease_until: Mapped[datetime | None] = mapped_column()
    replay_of: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column()

    __table_args__ = (
        CheckConstraint(
            "status in ('pending','succeeded','retrying','failed','blocked')", name="status"
        ),
        CheckConstraint("attempt >= 1", name="attempt"),
        Index("ix_webhook_deliveries_due", "status", "next_attempt_at"),
        Index("ix_webhook_deliveries_webhook", "webhook_id", "created_at"),
    )


# ================================================================= trust lifecycle (M3)


class Signup(Base):
    """A self-service sign-up (``POST /auth/signup``) and its e-mail verification.

    Global: the tenant does not exist until the address is verified. ``token_hash`` is the
    keyed digest of the single-use verification token (never the token); ``ip_hash`` and
    ``device_hash`` are keyed digests of the client address and of the browser's device
    cookie, used by the rate limits and the Sybil heuristics. The API reads and writes it
    as the gateway role; operators review it (``GET /v1/admin/signups``).
    """

    __tablename__ = "signups"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(320))
    email_domain: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(200))
    organisation: Mapped[str | None] = mapped_column(String(200))
    terms_version: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    state: Mapped[str] = mapped_column(String(16), default="pending")
    review: Mapped[str] = mapped_column(String(16), default="none", server_default="none")
    flags: Mapped[list[Any]] = mapped_column(default=list)
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    device_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column()
    expires_at: Mapped[datetime] = mapped_column()
    verified_at: Mapped[datetime | None] = mapped_column()
    user_id: Mapped[str | None] = mapped_column(String(64))
    created_tenant_id: Mapped[str | None] = mapped_column(String(64))
    reviewed_by: Mapped[str | None] = mapped_column(String(128))
    reviewed_at: Mapped[datetime | None] = mapped_column()
    review_reason: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (
        CheckConstraint("state in ('pending','verified','expired')", name="state"),
        CheckConstraint("review in ('none','flagged','approved','rejected')", name="review"),
        Index("ix_signups_ip", "ip_hash", "created_at"),
        Index("ix_signups_device", "device_hash", "created_at"),
        Index("ix_signups_domain", "email_domain", "created_at"),
        Index("ix_signups_email", text("lower(email)")),
        Index("ix_signups_review", "review", "created_at"),
        Index("ix_signups_tenant", "created_tenant_id"),
    )


class TenantVerification(Base):
    """E-mail and identity verification of a tenant (plan §9 "Compute abuse"). The
    request-path role may only read it; operators change it through the gateway role."""

    __tablename__ = "tenant_verifications"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    email_verified_at: Mapped[datetime | None] = mapped_column()
    identity_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    method: Mapped[str] = mapped_column(String(16), default="none")
    verified_at: Mapped[datetime | None] = mapped_column()
    verified_by: Mapped[str | None] = mapped_column(String(128))
    reason: Mapped[str | None] = mapped_column(String(500))
    provider_reference: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column()

    __table_args__ = (
        CheckConstraint("method in ('none','email','card','document','manual')", name="method"),
    )


class TenantDeletion(Base):
    """A tenant deletion: grace period, purge progress per store, objects a retention lock
    still holds. Kept after the purge (it is the deletion's own, content-free record)."""

    __tablename__ = "tenant_deletions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id"))
    state: Mapped[str] = mapped_column(String(16))
    previous_status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(1000))
    requested_by: Mapped[str | None] = mapped_column(String(128))
    requested_at: Mapped[datetime] = mapped_column()
    purge_after: Mapped[datetime] = mapped_column()
    started_at: Mapped[datetime | None] = mapped_column()
    completed_at: Mapped[datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime | None] = mapped_column()
    stores: Mapped[list[Any]] = mapped_column(default=list)
    retained_objects: Mapped[list[Any]] = mapped_column(default=list)
    notify: Mapped[list[Any]] = mapped_column(default=list)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column()
    last_error: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (
        CheckConstraint(
            "state in ('scheduled','cancelled','deleting','purged','failed')", name="state"
        ),
        Index(
            "uq_tenant_deletions_open",
            "tenant_id",
            unique=True,
            postgresql_where=text("state in ('scheduled','deleting','failed')"),
        ),
        Index("ix_tenant_deletions_due", "state", "next_attempt_at"),
    )


class TenantExport(Base):
    """A GDPR export job and the archive it produced (``t/{tenant}/exports/`` in the data
    bucket, deleted when it expires)."""

    __tablename__ = "tenant_exports"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"))
    state: Mapped[str] = mapped_column(String(16), default="queued")
    include: Mapped[list[Any]] = mapped_column(default=list)
    requested_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column()
    started_at: Mapped[datetime | None] = mapped_column()
    ready_at: Mapped[datetime | None] = mapped_column()
    expires_at: Mapped[datetime | None] = mapped_column()
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(71))
    bucket: Mapped[str | None] = mapped_column(String(63))
    object_name: Mapped[str | None] = mapped_column(String(1024))
    error: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (
        CheckConstraint("state in ('queued','running','ready','expired','failed')", name="state"),
        Index("ix_tenant_exports_tenant", "tenant_id", "created_at"),
        Index("ix_tenant_exports_state", "state"),
    )


# ============================================================================ workflows (M3.5)


def _scope_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"], ondelete="CASCADE"
    )


class Workflow(_Scoped, Base):
    """A saved workflow (``workflow://project/name``); documents are its revisions."""

    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    latest_revision: Mapped[int] = mapped_column(Integer, default=1)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    template: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        _scope_fk(),
        UniqueConstraint("tenant_id", "project_id", "name"),
        CheckConstraint("latest_revision >= 1", name="latest_revision"),
    )


class WorkflowRevisionRow(_Scoped, Base):
    """An immutable, hashed workflow document and its static validation at save time."""

    __tablename__ = "workflow_revisions"

    workflow_id: Mapped[str] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    document: Mapped[dict[str, Any]] = mapped_column()
    spec_hash: Mapped[str] = mapped_column(String(71))
    validation: Mapped[dict[str, Any]] = mapped_column()
    valid: Mapped[bool] = mapped_column(Boolean)
    message: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())


class WorkflowRunRow(_Scoped, Base):
    """The orchestration state of a ``workflow`` run (its ``runs`` row is the parent run)."""

    __tablename__ = "workflow_runs"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    trigger: Mapped[str] = mapped_column(String(32), default="manual")
    trigger_id: Mapped[str | None] = mapped_column(String(64))
    parent_run_id: Mapped[str | None] = mapped_column(String(64))
    parent_node_id: Mapped[str | None] = mapped_column(String(64))
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    input_refs: Mapped[dict[str, Any]] = mapped_column(default=dict)  # name -> NodeOutputRef
    input_identities: Mapped[dict[str, Any]] = mapped_column(default=dict)
    decisions: Mapped[list[Any]] = mapped_column(default=list)
    outputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    use_cache: Mapped[bool] = mapped_column(Boolean, default=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    resource_class: Mapped[str | None] = mapped_column(String(4))
    seed: Mapped[int] = mapped_column(BigInteger, default=0)
    last_event_id: Mapped[int] = mapped_column(BigInteger, default=0)
    deadline: Mapped[datetime | None] = mapped_column()
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    started_at: Mapped[datetime | None] = mapped_column()
    finished_at: Mapped[datetime | None] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint(
            "status in ('queued','running','succeeded','failed','cancelling','cancelled')",
            name="status",
        ),
        Index("ix_workflow_runs_workflow", "workflow_id", "created_at"),
        Index("ix_workflow_runs_active", "status"),
    )


class WorkflowNodeRunRow(_Scoped, Base):
    """One node of a workflow run (a :class:`mapi_spec.workflow.NodeRun`)."""

    __tablename__ = "workflow_node_runs"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    use: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    child_run_id: Mapped[str | None] = mapped_column(String(64))
    child_runs: Mapped[list[Any]] = mapped_column(default=list)
    phase: Mapped[str | None] = mapped_column(String(32))
    cache_key: Mapped[str | None] = mapped_column(String(71))
    cached_from: Mapped[str | None] = mapped_column(String(64))
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    outputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    skipped_reason: Mapped[str | None] = mapped_column(String(500))
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    started_at: Mapped[datetime | None] = mapped_column()
    finished_at: Mapped[datetime | None] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        Index("ix_workflow_node_runs_cache", "tenant_id", "project_id", "cache_key"),
        Index("ix_workflow_node_runs_child", "child_run_id"),
    )


class WorkflowEventRow(_Scoped, Base):
    """A workflow run event (``id`` increases per run: the SSE event id)."""

    __tablename__ = "workflow_events"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    type: Mapped[str] = mapped_column(String(48))
    node_id: Mapped[str | None] = mapped_column(String(64))
    ts: Mapped[datetime] = mapped_column()
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)


class WorkflowScheduleRow(_Scoped, Base):
    """A cron schedule of a workflow (fired by the orchestrator's workflow loop)."""

    __tablename__ = "workflow_schedules"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    cron: Mapped[str] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int | None] = mapped_column(Integer)
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    description: Mapped[str | None] = mapped_column(String(500))
    next_run_at: Mapped[datetime | None] = mapped_column()
    last_run_id: Mapped[str | None] = mapped_column(String(64))
    last_run_at: Mapped[datetime | None] = mapped_column()
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (Index("ix_workflow_schedules_due", "active", "next_run_at"),)


class WorkflowTriggerRow(_Scoped, Base):
    """Run a workflow when a dataset gets a new version (debounced)."""

    __tablename__ = "workflow_triggers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(48))
    dataset: Mapped[str] = mapped_column(String(300))
    dataset_name: Mapped[str] = mapped_column(String(128))
    input: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int | None] = mapped_column(Integer)
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    debounce_seconds: Mapped[int] = mapped_column(Integer, default=300)
    pending_version: Mapped[int | None] = mapped_column(Integer)
    pending_since: Mapped[datetime | None] = mapped_column()
    last_fired_at: Mapped[datetime | None] = mapped_column()
    last_run_id: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        Index("ix_workflow_triggers_dataset", "tenant_id", "project_id", "dataset_name"),
        Index("ix_workflow_triggers_pending", "pending_since"),
    )


# ============================================================================ governance (M3.5)


class GovernancePolicyRow(Base):
    """One version of a governance policy (:class:`mapi_spec.governance.GovernancePolicy`).

    ``(id, version)`` is the key: an update inserts the next version and the old ones stay
    for audit; ``retired_at`` on the latest version retires the policy. ``project_id`` is
    NULL for tenant-wide policies (every project's floor)."""

    __tablename__ = "governance_policies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"))
    project_id: Mapped[str | None] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    applies_to: Mapped[dict[str, Any]] = mapped_column(default=dict)
    checks: Mapped[list[Any]] = mapped_column(default=list)
    require_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    approvals_required: Mapped[int] = mapped_column(Integer, default=1)
    require_validated_for_promotion: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    retired_at: Mapped[datetime | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    created_by: Mapped[str | None] = mapped_column(String(128))

    __table_args__ = (
        CheckConstraint("scope in ('tenant','project')", name="scope"),
        CheckConstraint("(scope = 'tenant') = (project_id IS NULL)", name="scope_project"),
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint("approvals_required between 1 and 3", name="approvals_required"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index("ix_governance_policies_scope", "tenant_id", "project_id"),
    )


class ModelValidation(_Scoped, Base):
    """A validation of one model version (:class:`mapi_spec.governance.ModelValidation`):
    status, the policies and checks it was held to, results, history. ``round`` counts
    submissions (approvals belong to the current round)."""

    __tablename__ = "model_validations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(64))
    model_version_id: Mapped[str] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32))
    round: Mapped[int] = mapped_column(Integer, default=1)
    policies: Mapped[list[Any]] = mapped_column(default=list)
    required_checks: Mapped[list[Any]] = mapped_column(default=list)
    results: Mapped[list[Any]] = mapped_column(default=list)
    failing_checks: Mapped[list[Any]] = mapped_column(default=list)
    require_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    approvals_required: Mapped[int] = mapped_column(Integer, default=1)
    history: Mapped[list[Any]] = mapped_column(default=list)
    run_id: Mapped[str | None] = mapped_column(String(64))
    dataset: Mapped[str | None] = mapped_column(String(512))
    note: Mapped[str | None] = mapped_column(Text)
    submitted_by: Mapped[str | None] = mapped_column(String(128))
    submitted_at: Mapped[datetime | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint(
            "status in ('draft','checks_running','checks_passed','checks_failed',"
            "'awaiting_approval','validated','rejected','deprecated')",
            name="status",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index("ix_model_validations_version", "model_version_id", "created_at"),
        Index("ix_model_validations_status", "tenant_id", "project_id", "status"),
        Index("ix_model_validations_run", "run_id"),
    )


class ValidationApproval(_Scoped, Base):
    """A reviewer's decision on one round of a validation (append-only for requests)."""

    __tablename__ = "validation_approvals"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    validation_id: Mapped[str] = mapped_column(
        ForeignKey("model_validations.id", ondelete="CASCADE")
    )
    round: Mapped[int] = mapped_column(Integer)
    approver_id: Mapped[str] = mapped_column(String(128))
    decision: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column()

    __table_args__ = (
        CheckConstraint("decision in ('approve','reject')", name="decision"),
        UniqueConstraint("validation_id", "round", "approver_id"),
        Index("ix_validation_approvals_validation", "validation_id", "round"),
    )


# ==================================================================== client dashboards (v0.16)

DASHBOARD_SPEC_MAX_BYTES = 65_536
"""``mapi_spec.dashboards.MAX_SPEC_BYTES``: the cap on ``draft_spec`` / ``spec`` as text."""
DASHBOARD_SNAPSHOT_MAX_BYTES = 400_000
"""The database's cap on a readout snapshot as text (0020; was 300 000 in 0018). The
contract's own caps are lower: 262 144 bytes for layout 1, 393 216 for layout 2."""
DASHBOARD_ASSET_MAX_BYTES = 524_288
"""The cap on a dashboard asset (a picture PNG) in object storage."""


class Dashboard(_Scoped, Base):
    """An analyst-authored client dashboard (:class:`mapi_spec.dashboards.Dashboard`).

    ``draft_spec`` is the editable :class:`~mapi_spec.dashboards.DashboardSpec` (``draft_etag``
    guards concurrent edits); clients and share links only ever see ``published_revision_id``
    (a :class:`DashboardRevision`, not a foreign key: the two tables would reference each
    other). ``run_as`` is the publisher whose rights the dashboard's sandboxed runs use;
    ``live_inputs = 'paused'`` once those rights are gone."""

    __tablename__ = "dashboards"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="draft", server_default="draft")
    draft_spec: Mapped[dict[str, Any]] = mapped_column()
    draft_etag: Mapped[str] = mapped_column(String(128))
    published_revision_id: Mapped[str | None] = mapped_column(String(64))
    run_as: Mapped[str | None] = mapped_column(String(64))
    live_inputs: Mapped[str] = mapped_column(String(8), default="ok", server_default="ok")
    problem: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())
    archived_at: Mapped[datetime | None] = mapped_column()
    # the next readout ``seq`` (0019): never lowered, so a pruned readout's seq is not reused
    next_readout_seq: Mapped[int] = mapped_column(Integer, default=1, server_default="1")

    __table_args__ = (
        _scope_fk(),
        UniqueConstraint("tenant_id", "project_id", "name"),
        CheckConstraint("status in ('draft','published','archived')", name="status"),
        CheckConstraint("live_inputs in ('ok','paused')", name="live_inputs"),
        CheckConstraint(
            f"octet_length(draft_spec::text) <= {DASHBOARD_SPEC_MAX_BYTES}", name="draft_spec_size"
        ),
        Index("ix_dashboards_status", "tenant_id", "project_id", "status"),
    )


class DashboardRevision(_Scoped, Base):
    """An immutable published spec of a dashboard (``seq`` per dashboard), with the model
    version it pinned (and the endpoint alias + revision it was resolved from). The request
    path may insert and read revisions, never change or delete them."""

    __tablename__ = "dashboard_revisions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dashboard_id: Mapped[str] = mapped_column(ForeignKey("dashboards.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict[str, Any]] = mapped_column()
    spec_hash: Mapped[str] = mapped_column(String(71))
    model_version_id: Mapped[str] = mapped_column(String(64))
    model_ref: Mapped[str] = mapped_column(String(512))
    endpoint_alias: Mapped[str | None] = mapped_column(String(128))
    endpoint_revision: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        _scope_fk(),
        UniqueConstraint("dashboard_id", "seq"),
        CheckConstraint("seq >= 1", name="seq"),
        CheckConstraint(
            f"octet_length(spec::text) <= {DASHBOARD_SPEC_MAX_BYTES}", name="spec_size"
        ),
    )


class DashboardGrant(_Scoped, Base):
    """A client user who may see a published dashboard."""

    __tablename__ = "dashboard_grants"

    dashboard_id: Mapped[str] = mapped_column(
        ForeignKey("dashboards.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    granted_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        _scope_fk(),
        Index("ix_dashboard_grants_user", "tenant_id", "project_id", "user_id"),
    )


class DashboardReadout(_Scoped, Base):
    """One readout of a dashboard (``seq`` per dashboard): a capped JSON snapshot
    (:class:`mapi_spec.dashboards.ReadoutSnapshot`) built after its runs finish, immutable
    once ``ready``. ``actor_kind``/``actor_id`` say who asked (a member, a client user, a
    share link or the system); ``input_ref`` points at an uploaded input in object storage
    (rows never hold the input itself). ``cache_key`` finds a ready readout of the same
    revision and input; private readouts carry ``expires_at``."""

    __tablename__ = "dashboard_readouts"

    dashboard_id: Mapped[str] = mapped_column(
        ForeignKey("dashboards.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("dashboard_revisions.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(16))
    trigger: Mapped[str] = mapped_column(String(16))
    visibility: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    actor_kind: Mapped[str] = mapped_column(String(8))
    actor_id: Mapped[str | None] = mapped_column(String(128))
    share_id: Mapped[str | None] = mapped_column(String(64))
    model_version_id: Mapped[str] = mapped_column(String(64))
    model_ref: Mapped[str] = mapped_column(String(512))
    endpoint_revision: Mapped[int | None] = mapped_column(Integer)
    spec_hash: Mapped[str] = mapped_column(String(71))
    run_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), default=list, server_default=text("'{}'::text[]")
    )
    workflow_run_id: Mapped[str | None] = mapped_column(String(64))
    input_ref: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    input_fingerprint: Mapped[str | None] = mapped_column(String(71))
    scenario: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    cache_key: Mapped[str | None] = mapped_column(String(71))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    problem: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    expires_at: Mapped[datetime | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    ready_at: Mapped[datetime | None] = mapped_column()
    # materialisation passes that failed with a transient error (0019; capped, then failed)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    __table_args__ = (
        _scope_fk(),
        CheckConstraint("seq >= 1", name="seq"),
        CheckConstraint(
            "kind in ('baseline','refresh','scenario','actuals','prediction','batch')",
            name="kind",
        ),
        CheckConstraint(
            "trigger in ('publish','manual','whatif','actuals','workflow','endpoint',"
            "'scenario_rows','batch')",
            name="trigger",
        ),
        CheckConstraint(
            "visibility in ('published','private','pending_review','hidden')", name="visibility"
        ),
        CheckConstraint(
            "status in ('queued','running','materialising','ready','failed')", name="status"
        ),
        CheckConstraint("actor_kind in ('member','client','share','system')", name="actor_kind"),
        CheckConstraint(
            f"octet_length(snapshot::text) <= {DASHBOARD_SNAPSHOT_MAX_BYTES}", name="snapshot_size"
        ),
        Index("ix_dashboard_readouts_history", "dashboard_id", "visibility", text("seq DESC")),
        Index(
            "ix_dashboard_readouts_pending",
            "status",
            postgresql_where=text("status in ('queued','materialising')"),
        ),
        Index(
            "ix_dashboard_readouts_cache",
            "dashboard_id",
            "cache_key",
            postgresql_where=text("status = 'ready'"),
        ),
        Index(
            "ix_dashboard_readouts_expiry",
            "expires_at",
            postgresql_where=text("expires_at IS NOT NULL"),
        ),
    )


class DashboardShare(_Scoped, Base):
    """A tokenised share link to a published dashboard. Only ``token_hash`` (HMAC-SHA256
    under the server pepper) is stored, as for embeds; ``passcode_hash`` is
    ``scrypt$14$8$1$<salt>$<hash>``. Bumping ``session_version`` ends every session of the
    link. The gateway role reads only the lookup columns (0018)."""

    __tablename__ = "dashboard_shares"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dashboard_id: Mapped[str] = mapped_column(ForeignKey("dashboards.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(80), unique=True)
    label: Mapped[str | None] = mapped_column(String(80))
    display: Mapped[str] = mapped_column(String(16))
    passcode_hash: Mapped[str | None] = mapped_column(String(200))
    session_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    allowed_inputs: Mapped[list[str]] = mapped_column(
        ARRAY(Text), default=list, server_default=text("'{}'::text[]")
    )
    views: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    last_viewed_at: Mapped[datetime | None] = mapped_column()
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column()
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    expires_at: Mapped[datetime] = mapped_column()
    revoked_at: Mapped[datetime | None] = mapped_column()

    __table_args__ = (
        _scope_fk(),
        CheckConstraint("session_version >= 1", name="session_version"),
        CheckConstraint(
            "allowed_inputs <@ ARRAY['whatif','actuals','scenario_rows','batch']::text[]",
            name="allowed_inputs",
        ),
        Index("ix_dashboard_shares_dashboard", "tenant_id", "project_id", "dashboard_id"),
    )


class DashboardRefitRequest(_Scoped, Base):
    """An actuals upload's request that the analyst refits the model with those numbers
    (:class:`mapi_spec.dashboards.DashboardRefitRequest`). At most one ``open`` request per
    dashboard (a newer one supersedes it); approval records the dataset version it ingested
    and the workflow run it started. Decided, never deleted by the request path."""

    __tablename__ = "dashboard_refit_requests"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dashboard_id: Mapped[str] = mapped_column(ForeignKey("dashboards.id", ondelete="CASCADE"))
    readout_seq: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="open", server_default="open")
    requested_by_kind: Mapped[str] = mapped_column(String(8))
    requested_by: Mapped[str] = mapped_column(String(128))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    decided_by: Mapped[str | None] = mapped_column(String(128))
    decided_at: Mapped[datetime | None] = mapped_column()
    workflow_run_id: Mapped[str | None] = mapped_column(String(64))
    dataset_version_id: Mapped[str | None] = mapped_column(String(256))
    problem: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (
        _scope_fk(),
        ForeignKeyConstraint(
            ["dashboard_id", "readout_seq"],
            ["dashboard_readouts.dashboard_id", "dashboard_readouts.seq"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "status in ('open','approved','rejected','superseded','failed')", name="status"
        ),
        CheckConstraint(
            "requested_by_kind in ('member','client','share')", name="requested_by_kind"
        ),
        Index("ix_dashboard_refit_requests_dashboard", "dashboard_id", "created_at"),
        Index(
            "uq_dashboard_refit_requests_open",
            "dashboard_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )


class DashboardAsset(_Scoped, Base):
    """A picture of a published revision (0020): a model-version plot (``plot_id``, its
    platform ``recipe``) that a render run (``run_id``) turned into a PNG of at most
    :data:`DASHBOARD_ASSET_MAX_BYTES`. ``queued`` until the run finishes, then ``ready``
    (``bucket``/``name``/``generation`` point at the object; rows never hold the bytes) or
    ``failed`` (``problem``). One asset per revision and plot. The request path may insert,
    read and update assets, never delete them; they go with their dashboard or revision."""

    __tablename__ = "dashboard_assets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dashboard_id: Mapped[str] = mapped_column(ForeignKey("dashboards.id", ondelete="CASCADE"))
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("dashboard_revisions.id", ondelete="CASCADE")
    )
    plot_id: Mapped[str] = mapped_column(String(128))
    recipe: Mapped[str | None] = mapped_column(String(128))
    content_type: Mapped[str] = mapped_column(
        String(32), default="image/png", server_default="image/png"
    )
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    run_id: Mapped[str | None] = mapped_column(String(64))
    bucket: Mapped[str | None] = mapped_column(String(128))
    name: Mapped[str | None] = mapped_column(String(1024))
    generation: Mapped[int | None] = mapped_column(BigInteger)
    bytes: Mapped[int | None] = mapped_column(Integer)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    problem: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    ready_at: Mapped[datetime | None] = mapped_column()

    __table_args__ = (
        _scope_fk(),
        UniqueConstraint("revision_id", "plot_id"),
        CheckConstraint("content_type = 'image/png'", name="content_type"),
        CheckConstraint("status in ('queued','ready','failed')", name="status"),
        CheckConstraint(
            f"bytes IS NULL OR (bytes >= 1 AND bytes <= {DASHBOARD_ASSET_MAX_BYTES})",
            name="bytes",
        ),
        CheckConstraint(
            "status <> 'ready' OR (bucket IS NOT NULL AND name IS NOT NULL "
            "AND generation IS NOT NULL AND bytes IS NOT NULL)",
            name="ready_object",
        ),
        Index("ix_dashboard_assets_dashboard", "tenant_id", "dashboard_id"),
        Index("ix_dashboard_assets_queued", "run_id", postgresql_where=text("status = 'queued'")),
    )


# ============================================================ library, onboarding, samples (v0.18)

LIBRARY_KINDS: tuple[str, ...] = (
    "model_recipe",
    "prep_preset",
    "chart_template",
    "workflow_template",
)
"""``mapi_spec.library.LibraryKind``."""
LIBRARY_REVISION_MAX_BYTES = 300_000
"""The database's cap on a revision's ``document`` as text. The contract's own cap
(``mapi_spec.library.LIBRARY_DOC_MAX_BYTES``, 262 144 bytes of compact JSON) is lower."""
ONBOARDING_STATE_MAX_BYTES = 8192
"""``mapi_spec.onboarding.MAX_ONBOARDING_BYTES``: the cap on ``onboarding_progress.state``."""
SAMPLE_STATES: tuple[str, ...] = (
    "provisioning", "ingesting", "fitting", "ready", "failed", "retired"
)  # fmt: skip
"""``mapi_spec.samples.SampleState``."""


class LibraryItem(Base):
    """A library item (:class:`mapi_spec.library.LibraryItem`): an analyst-authored model
    recipe, prep preset, chart template or workflow template, as JSON documents in immutable
    :class:`LibraryItemRevision` rows. ``project_id`` is NULL exactly for ``tenant`` scope
    (every project of the tenant may read it). Names are unique per tenant, project scope
    and kind. Items are archived, never deleted by the request path."""

    __tablename__ = "library_items"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"))
    project_id: Mapped[str | None] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(120))
    summary: Mapped[str] = mapped_column(String(300), default="", server_default="")
    tags: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'"))
    latest_revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint("scope in ('project','tenant')", name="scope"),
        CheckConstraint("(scope = 'tenant') = (project_id IS NULL)", name="scope_project"),
        CheckConstraint(f"kind in ({_in(LIBRARY_KINDS)})", name="kind"),
        CheckConstraint("latest_revision >= 1", name="latest_revision"),
        CheckConstraint("jsonb_typeof(tags) = 'array'", name="tags_array"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        # the target of the revisions' tenant-pinned foreign key
        UniqueConstraint("tenant_id", "id"),
        Index(
            "uq_library_items_name",
            "tenant_id",
            text("coalesce(project_id, '')"),
            "kind",
            "name",
            unique=True,
        ),
        Index("ix_library_items_scope", "tenant_id", "project_id", "kind"),
    )


class LibraryItemRevision(Base):
    """One immutable revision of a library item (:class:`mapi_spec.library.LibraryRevision`):
    the document as written, its hash, whether it compiled against the catalog of the time
    (``catalog_digest``), the issues and the compiled output. The foreign key carries the
    tenant, so a revision can only belong to an item of its own tenant."""

    __tablename__ = "library_item_revisions"

    item_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[str | None] = mapped_column(String(64))
    document: Mapped[dict[str, Any]] = mapped_column()
    compiled: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    doc_hash: Mapped[str] = mapped_column(String(71))
    valid: Mapped[bool] = mapped_column(Boolean)
    issues: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'"))
    catalog_digest: Mapped[str | None] = mapped_column(String(71))
    message: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "item_id"],
            ["library_items.tenant_id", "library_items.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("revision >= 1", name="revision"),
        CheckConstraint(
            f"octet_length(document::text) <= {LIBRARY_REVISION_MAX_BYTES}", name="document_size"
        ),
    )


class OnboardingProgress(Base):
    """One member's onboarding progress in one tenant (:class:`mapi_spec.onboarding
    .OnboardingState` as ``state``; ``version`` backs the ETag). UX state, not a security
    control; a reset rewrites the row rather than deleting it."""

    __tablename__ = "onboarding_progress"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    principal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    state: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'"))
    version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint("jsonb_typeof(state) = 'object'", name="state_object"),
        CheckConstraint(
            f"pg_column_size(state) <= {ONBOARDING_STATE_MAX_BYTES}", name="state_size"
        ),
        CheckConstraint("version >= 0", name="version"),
    )


class TenantSample(Base):
    """A sample project installed in a tenant (:mod:`mapi_spec.samples`): one row per tenant
    and sample, advanced by the sample loop from ``provisioning`` through ``ingesting`` and
    ``fitting`` to ``ready`` (or ``failed``, retried at most a few times). ``project_id`` is
    set once the sample's project exists. Retired by a tenant admin, never deleted by the
    request path."""

    __tablename__ = "tenant_samples"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    sample_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(
        String(16), default="provisioning", server_default="provisioning"
    )
    dataset_id: Mapped[str | None] = mapped_column(String(64))
    dataset_version: Mapped[int | None] = mapped_column(Integer)
    spec_id: Mapped[str | None] = mapped_column(String(64))
    run_id: Mapped[str | None] = mapped_column(String(64))
    model_id: Mapped[str | None] = mapped_column(String(64))
    model_version: Mapped[int | None] = mapped_column(Integer)
    problem: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(f"state in ({_in(SAMPLE_STATES)})", name="state"),
        CheckConstraint("attempts >= 0", name="attempts"),
        Index(
            "ix_tenant_samples_pending",
            "state",
            postgresql_where=text("state in ('provisioning','ingesting','fitting')"),
        ),
    )


# ================================================================== uploaded code (v0.19)

TENANT_CODE_RE = "^[a-z2-7]{6}$"
"""``mapi_spec.plugins.TENANT_CODE_RE``."""
PLUGIN_SHORT_RE = "^[a-z][a-z0-9]{1,15}$"
"""``mapi_spec.plugins.PLUGIN_SHORT_RE``."""
UPLOAD_NAMESPACE_RE = "^t_[a-z2-7]{6}_[a-z][a-z0-9]{1,15}$"
"""``mapi_spec.plugins.UPLOAD_NAMESPACE_RE`` (without its capture groups)."""
SHA256_RE = "^sha256:[0-9a-f]{64}$"
"""``mapi_spec._dto.Sha256``."""
WHEEL_FILENAME_RE = r"^[A-Za-z0-9._-]+\.whl$"
"""``mapi_spec.plugins.PluginUploadTicketRequest.filename``."""
USER_VERIFICATION_METHODS: tuple[str, ...] = ("admin_attested", "provider")
"""``mapi_spec.plugins.VerifiedUploader.method``."""
PLUGIN_UPLOAD_STATES: tuple[str, ...] = ("pending", "completed", "expired")
"""The states of an upload ticket (``plugin_uploads.state``)."""
PLUGIN_VERSION_STATES: tuple[str, ...] = (
    "uploaded",
    "inspecting",
    "inspect_failed",
    "describing",
    "kit_failed",
    "kit_passed",
    "awaiting_approval",
    "approved",
    "rejected",
    "yanked",
    "purged",
)
"""``mapi_spec.plugins.PluginVersionState``."""
PLUGIN_VERSION_SCOPES: tuple[str, ...] = ("private", "tenant", "none")
"""``mapi_spec.plugins.PluginVersionSummary.scope``."""
PLUGIN_YANK_REASONS: tuple[str, ...] = ("withdrawn", "security", "superseded", "rekit_failed")
"""``mapi_spec.plugins.YankReason``."""
PLUGIN_DECISIONS: tuple[str, ...] = ("approve", "reject")
"""``mapi_spec.plugins.PluginDecisionRecord.decision``."""
PLUGIN_UPLOAD_MAX_BYTES = 20_971_520
"""``mapi_spec.plugins.ArchiveLimits.max_bytes``: the cap on one uploaded wheel."""
PLUGIN_INSPECTION_MAX_BYTES = 1_100_000
"""The database's cap on ``plugin_versions.inspection`` as text. The contract's own cap
(``mapi_spec.plugins.INSPECTION_MAX_BYTES``, 1 MiB) is lower."""
PLUGIN_EXPORTS_MAX_BYTES = 2_200_000
"""The database's cap on ``plugin_describes.exports`` as text. The contract's own cap on the
whole describe result (``mapi_spec.plugins.DESCRIBE_MAX_BYTES``, 2 MiB) is lower."""


class TenantPluginSettings(Base):
    """A tenant's uploaded-code settings (:class:`mapi_spec.plugins.PluginSettings`), created
    on the tenant's first plugin claim. ``tenant_code`` is the platform-assigned code in every
    uploaded namespace of the tenant (``t_<code>_<short>``), unique across tenants (a
    collision on insert is retried with a new code). ``private_use`` lets an uploader use
    their own kit-passed version before approval."""

    __tablename__ = "tenant_plugin_settings"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    tenant_code: Mapped[str] = mapped_column(String(6), unique=True)
    private_use: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (CheckConstraint(f"tenant_code ~ '{TENANT_CODE_RE}'", name="tenant_code"),)


class UserVerification(Base):
    """A tenant admin's attestation that a member may upload code
    (:class:`mapi_spec.plugins.VerifiedUploader`). Nobody attests themselves. A revocation
    sets ``revoked_at``/``revoked_by`` and keeps the row; attesting again clears them."""

    __tablename__ = "user_verifications"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    method: Mapped[str] = mapped_column(String(16))
    verified_by: Mapped[str] = mapped_column(String(64))
    verified_at: Mapped[datetime] = mapped_column(server_default=_now())
    revoked_at: Mapped[datetime | None] = mapped_column()
    revoked_by: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint(f"method in ({_in(USER_VERIFICATION_METHODS)})", name="method"),
        CheckConstraint("verified_by <> user_id", name="not_self"),
        CheckConstraint("(revoked_at IS NULL) = (revoked_by IS NULL)", name="revoked"),
    )


class Plugin(Base):
    """A claimed plugin (:class:`mapi_spec.plugins.Plugin`): its uploaded namespace
    ``t_<code>_<short>`` (unique on the platform; the namespace ends with the short name) and
    its short name (unique per tenant). Plugins are tenant-wide, not project-scoped."""

    __tablename__ = "plugins"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"))
    namespace: Mapped[str] = mapped_column(String(40), unique=True)
    short_name: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(120))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint(f"namespace ~ '{UPLOAD_NAMESPACE_RE}'", name="namespace"),
        CheckConstraint(f"short_name ~ '{PLUGIN_SHORT_RE}'", name="short_name"),
        CheckConstraint("split_part(namespace, '_', 3) = short_name", name="namespace_short"),
        UniqueConstraint("tenant_id", "short_name"),
        # the target of the uploads' and versions' tenant-pinned foreign keys
        UniqueConstraint("tenant_id", "id"),
    )


class PluginUpload(Base):
    """An upload ticket (:class:`mapi_spec.plugins.PluginUploadTicket`): one wheel posted to
    the quarantine bucket at exactly ``object_key``. ``pending`` until ``:complete``
    (``completed``) or the ticket sweep (``expired``)."""

    __tablename__ = "plugin_uploads"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    plugin_id: Mapped[str] = mapped_column(String(32))
    project_id: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(255))
    declared_size: Mapped[int] = mapped_column(BigInteger)
    object_key: Mapped[str] = mapped_column(String(512))
    state: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    expires_at: Mapped[datetime] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "plugin_id"], ["plugins.tenant_id", "plugins.id"], ondelete="CASCADE"
        ),
        CheckConstraint(f"state in ({_in(PLUGIN_UPLOAD_STATES)})", name="state"),
        CheckConstraint(f"filename ~ '{WHEEL_FILENAME_RE}'", name="filename"),
        CheckConstraint(
            f"declared_size >= 1 AND declared_size <= {PLUGIN_UPLOAD_MAX_BYTES}",
            name="declared_size",
        ),
        Index("ix_plugin_uploads_expiry", "state", "expires_at"),
    )


class PluginVersion(Base):
    """One uploaded wheel of a plugin (:class:`mapi_spec.plugins.PluginVersion`).

    ``state`` follows ``mapi_spec.plugins.PLUGIN_TRANSITIONS`` and is written only by
    ``services.plugins.store.set_state``; ``scope`` is who may mount it (``tenant`` only
    while ``approved``). ``upload_sha256`` is the hash of the bytes as uploaded; the overlay
    copy in the ``plugins`` bucket (``overlay_key``/``overlay_generation``, set together)
    has the same hash. ``yanked_at`` and ``yank_reason`` are set together, and
    ``purged_at`` is set exactly when the state is ``purged`` (the row stays; only the
    object goes). ``(id, upload_sha256)`` is unique so an approval pins the bytes it saw."""

    __tablename__ = "plugin_versions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    plugin_id: Mapped[str] = mapped_column(String(32))
    version: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(24), default="uploaded", server_default="uploaded")
    scope: Mapped[str] = mapped_column(String(8), default="none", server_default="none")
    project_id: Mapped[str] = mapped_column(String(64))  # billing project of pipeline runs
    uploaded_by: Mapped[str] = mapped_column(String(64))
    uploaded_at: Mapped[datetime] = mapped_column(server_default=_now())
    upload_sha256: Mapped[str] = mapped_column(String(71))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    quarantine_key: Mapped[str] = mapped_column(String(512))
    quarantine_generation: Mapped[int] = mapped_column(BigInteger)
    overlay_key: Mapped[str | None] = mapped_column(String(512))
    overlay_generation: Mapped[int | None] = mapped_column(BigInteger)
    inspect_run_id: Mapped[str | None] = mapped_column(String(64))
    inspection: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # PluginInspection
    sbom: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # PluginSbom
    problem: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # Problem
    requested_by: Mapped[str | None] = mapped_column(String(64))
    requested_at: Mapped[datetime | None] = mapped_column()
    decided_at: Mapped[datetime | None] = mapped_column()
    yanked_at: Mapped[datetime | None] = mapped_column()
    yanked_by: Mapped[str | None] = mapped_column(String(64))
    yank_reason: Mapped[str | None] = mapped_column(String(16))
    yank_note: Mapped[str | None] = mapped_column(Text)
    purge_after: Mapped[datetime | None] = mapped_column()
    purged_at: Mapped[datetime | None] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "plugin_id"], ["plugins.tenant_id", "plugins.id"], ondelete="CASCADE"
        ),
        CheckConstraint(f"state in ({_in(PLUGIN_VERSION_STATES)})", name="state"),
        CheckConstraint(f"scope in ({_in(PLUGIN_VERSION_SCOPES)})", name="scope"),
        CheckConstraint("scope <> 'tenant' OR state = 'approved'", name="tenant_scope"),
        CheckConstraint(f"upload_sha256 ~ '{SHA256_RE}'", name="upload_sha256"),
        CheckConstraint(
            f"size_bytes >= 1 AND size_bytes <= {PLUGIN_UPLOAD_MAX_BYTES}", name="size_bytes"
        ),
        CheckConstraint(
            "(overlay_key IS NULL) = (overlay_generation IS NULL)", name="overlay_object"
        ),
        CheckConstraint(
            f"octet_length(inspection::text) <= {PLUGIN_INSPECTION_MAX_BYTES}",
            name="inspection_size",
        ),
        CheckConstraint(
            f"yank_reason IS NULL OR yank_reason in ({_in(PLUGIN_YANK_REASONS)})",
            name="yank_reason",
        ),
        CheckConstraint("(yanked_at IS NULL) = (yank_reason IS NULL)", name="yanked"),
        CheckConstraint("(state = 'purged') = (purged_at IS NOT NULL)", name="purged"),
        UniqueConstraint("plugin_id", "version"),
        # the targets of the approvals' sha-pinned and the describes' tenant-pinned keys
        UniqueConstraint("id", "upload_sha256"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_plugin_versions_state", "tenant_id", "state"),
        Index(
            "ix_plugin_versions_purge",
            "purge_after",
            postgresql_where=text("purged_at IS NULL"),
        ),
    )


class PluginDescribe(Base):
    """The control-plane-checked describe result of a version for one base image digest
    (:class:`mapi_spec.plugins.PluginDescribe`): its exports (``PluginExports``), their
    ``describe_digest``, the sanitized recipe examples, the kit report and the issues of
    ``check_describe``. The tenant catalog view reads these rows; describe output never
    reaches the platform-wide ``catalogs`` table."""

    __tablename__ = "plugin_describes"

    version_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    base_image_digest: Mapped[str] = mapped_column(String(71), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(64))
    describe_digest: Mapped[str] = mapped_column(String(71))
    exports: Mapped[dict[str, Any]] = mapped_column()
    plot_examples: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'"))
    kit: Mapped[dict[str, Any]] = mapped_column()
    issues: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'"))
    ok: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "version_id"],
            ["plugin_versions.tenant_id", "plugin_versions.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            f"octet_length(exports::text) <= {PLUGIN_EXPORTS_MAX_BYTES}", name="exports_size"
        ),
        CheckConstraint(f"base_image_digest ~ '{SHA256_RE}'", name="base_image_digest"),
        CheckConstraint(f"describe_digest ~ '{SHA256_RE}'", name="describe_digest"),
    )


class PluginApproval(Base):
    """One approve/reject decision on a version (:class:`mapi_spec.plugins
    .PluginDecisionRecord`), append-only. It names the bytes (``overlay_sha256``, a composite
    foreign key into the version), the exports (``describe_digest``) and the base image it
    saw. The approver is never the uploader; a rejection always has a note."""

    __tablename__ = "plugin_approvals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"))
    version_id: Mapped[str] = mapped_column(String(32))
    overlay_sha256: Mapped[str] = mapped_column(String(71))
    describe_digest: Mapped[str] = mapped_column(String(71))
    base_image_digest: Mapped[str] = mapped_column(String(71))
    decision: Mapped[str] = mapped_column(String(8))
    approver_id: Mapped[str] = mapped_column(String(64))
    uploader_id: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["version_id", "overlay_sha256"],
            ["plugin_versions.id", "plugin_versions.upload_sha256"],
            ondelete="CASCADE",
        ),
        CheckConstraint(f"decision in ({_in(PLUGIN_DECISIONS)})", name="decision"),
        CheckConstraint("approver_id <> uploader_id", name="not_self"),
        CheckConstraint("decision <> 'reject' OR note IS NOT NULL", name="reject_note"),
        Index("ix_plugin_approvals_version", "version_id", "created_at"),
    )


# ====================================================================== dashboard chat (v0.20)

CHAT_PRINCIPAL_KINDS: tuple[str, ...] = ("member", "client", "share")
"""``mapi_spec.chat.ChatTranscriptSummary.principal_kind``: who asked."""
CHAT_ROLES: tuple[str, ...] = ("user", "assistant")
"""``mapi_spec.chat.ChatRole``."""
CHAT_USAGE_OUTCOMES: tuple[str, ...] = ("ok", "budget", "error", "refused")
"""How a chat turn ended, for ``dashboard_chat_usage.outcome``."""
CHAT_TEXT_MAX_CHARS = 4000
"""``mapi_spec.chat.CHAT_MAX_REPLY_CHARS``: the cap on one stored turn's text."""
CHAT_MAX_TURN_INDEX = 63
"""The highest ``turn_index`` of a kept conversation (``ChatTranscriptTurn.index``)."""
CHAT_MAX_TOOL_CALLS = 6
"""``mapi_spec.chat.CHAT_MAX_TOOL_CALLS``: function calls in one turn."""
CHAT_MAX_TOKENS_PER_DAY = 5_000_000
"""``mapi_spec.chat.CHAT_MAX_TOKENS_PER_DAY``."""
CHAT_MAX_SHARE_TOKENS_PER_DAY = 1_000_000
"""``mapi_spec.chat.CHAT_MAX_SHARE_TOKENS_PER_DAY``."""
CHAT_TOOL_CALLS_MAX_BYTES = 4096
"""The cap on a stored turn's ``tool_calls`` (names and ok flags only) as text."""
CONVERSATION_ID_RE = "^cnv_[0-9a-z]{26}$"
"""``mapi_spec.chat.CONVERSATION_ID_RE``."""


class DashboardChatSettings(_Scoped, Base):
    """Whether a dashboard's chat is on, for which audiences, whether it keeps transcripts
    and its daily token budgets (:class:`mapi_spec.chat.ChatSettingsView`). No row means the
    defaults (chat off). Kept apart from the spec, so a toggle never makes a revision or
    changes a ``spec_hash``; ``version`` backs the ETag. The row goes with its dashboard."""

    __tablename__ = "dashboard_chat_settings"

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dashboard_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("dashboards.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    aud_members: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    aud_clients: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    aud_share: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    keep_transcripts: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    tokens_per_day: Mapped[int] = mapped_column(Integer, default=200_000, server_default="200000")
    share_tokens_per_day: Mapped[int] = mapped_column(
        Integer, default=50_000, server_default="50000"
    )
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        _scope_fk(),
        CheckConstraint(
            f"tokens_per_day >= 0 AND tokens_per_day <= {CHAT_MAX_TOKENS_PER_DAY}",
            name="tokens_per_day",
        ),
        CheckConstraint(
            "share_tokens_per_day >= 0 AND share_tokens_per_day <= "
            f"{CHAT_MAX_SHARE_TOKENS_PER_DAY}",
            name="share_tokens_per_day",
        ),
        CheckConstraint("version >= 1", name="version"),
    )


class DashboardChatTranscript(_Scoped, Base):
    """One turn of a kept chat conversation (only when the dashboard's settings keep
    transcripts): the user's or the assistant's text and, for an assistant turn, the names
    and outcomes of the tools it called (never their arguments or results). Rows expire
    (``expires_at``, 30 days) and the housekeeping loop purges them; they go with their
    dashboard. Never copied to logs, spans, webhooks or audit."""

    __tablename__ = "dashboard_chat_transcripts"

    id: Mapped[str] = mapped_column(String(30), primary_key=True)
    dashboard_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("dashboards.id", ondelete="CASCADE")
    )
    conversation_id: Mapped[str] = mapped_column(String(30))
    principal_kind: Mapped[str] = mapped_column(String(8))
    principal_id: Mapped[str] = mapped_column(String(64))
    turn_index: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(9))
    tool_calls: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'"))
    ok: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # declared after the columns above: the attribute shadows ``sqlalchemy.text`` in this body
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    expires_at: Mapped[datetime] = mapped_column()

    __table_args__ = (
        _scope_fk(),
        UniqueConstraint(
            "tenant_id", "conversation_id", "turn_index", name="uq_dashboard_chat_transcripts_turn"
        ),
        CheckConstraint(f"conversation_id ~ '{CONVERSATION_ID_RE}'", name="conversation_id"),
        CheckConstraint(f"principal_kind in ({_in(CHAT_PRINCIPAL_KINDS)})", name="principal_kind"),
        CheckConstraint(
            f"turn_index >= 0 AND turn_index <= {CHAT_MAX_TURN_INDEX}", name="turn_index"
        ),
        CheckConstraint(f"role in ({_in(CHAT_ROLES)})", name="role"),
        CheckConstraint(f"char_length(text) <= {CHAT_TEXT_MAX_CHARS}", name="text_length"),
        CheckConstraint("jsonb_typeof(tool_calls) = 'array'", name="tool_calls_array"),
        CheckConstraint(
            f"octet_length(tool_calls::text) <= {CHAT_TOOL_CALLS_MAX_BYTES}",
            name="tool_calls_size",
        ),
        Index("ix_dashboard_chat_transcripts_dashboard", "tenant_id", "dashboard_id", "created_at"),
        Index("ix_dashboard_chat_transcripts_expiry", "expires_at"),
    )


class DashboardChatUsage(_Scoped, Base):
    """One row per chat turn: the model, the tokens it used (thoughts included in the
    budgets), the tool calls, the estimated cost under ``price_version`` and how the turn
    ended. Never holds prompt or answer text. Chat cost is kept here, not in ``cost_ledger``
    (which is per run attempt); the daily budgets are rate counters."""

    __tablename__ = "dashboard_chat_usage"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    dashboard_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("dashboards.id", ondelete="CASCADE")
    )
    principal_kind: Mapped[str] = mapped_column(String(8))
    principal_id: Mapped[str] = mapped_column(String(64))
    share_id: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    thought_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    tool_calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    est_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    price_version: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16))
    at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        _scope_fk(),
        CheckConstraint(f"principal_kind in ({_in(CHAT_PRINCIPAL_KINDS)})", name="principal_kind"),
        CheckConstraint("(principal_kind = 'share') = (share_id IS NOT NULL)", name="share_id"),
        CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND thought_tokens >= 0", name="tokens"
        ),
        CheckConstraint(
            f"tool_calls >= 0 AND tool_calls <= {CHAT_MAX_TOOL_CALLS}", name="tool_calls"
        ),
        CheckConstraint("est_micros >= 0", name="est_micros"),
        CheckConstraint(f"outcome in ({_in(CHAT_USAGE_OUTCOMES)})", name="outcome"),
        Index("ix_dashboard_chat_usage_dashboard", "tenant_id", "dashboard_id", "at"),
    )


# ================================================================== v0.23 report export

REPORT_FORMATS: tuple[str, ...] = ("pptx", "pdf")
REPORT_TEMPLATE_STATES: tuple[str, ...] = ("uploading", "checking", "ready", "refused", "failed")
"""``mapi_spec.reports.ReportTemplateState`` (a test compares them)."""
REPORT_EXPORT_STATES: tuple[str, ...] = ("running", "ready", "failed", "expired")
"""``mapi_spec.reports.ReportExportState``."""
REPORT_TEMPLATE_KINDS: tuple[str, ...] = ("builtin", "uploaded")


class ReportTemplate(_Scoped, Base):
    """A report template that a project member uploaded (v0.23). The upload lands in the
    quarantine bucket (``bucket``/``object_name``); the control plane never opens it. A
    ``template_check`` run (``check_run_id``) decides: ``inspection`` is its result, and for
    a ``ready`` template ``template_object`` is the checked copy in the data bucket (the
    only copy an export reads) and ``sample_object`` the sample report."""

    __tablename__ = "report_templates"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    format: Mapped[str] = mapped_column(String(4))
    state: Mapped[str] = mapped_column(String(10))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(71))
    pdf: Mapped[dict[str, Any]] = mapped_column()  # PdfOptions JSON
    bucket: Mapped[str] = mapped_column(String(63))
    object_name: Mapped[str] = mapped_column(String(1024))
    upload: Mapped[dict[str, Any]] = mapped_column()  # SignedPut JSON
    upload_expires_at: Mapped[datetime] = mapped_column()
    check_run_id: Mapped[str | None] = mapped_column(String(64))
    inspection: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    template_object: Mapped[str | None] = mapped_column(String(1024))
    template_generation: Mapped[int | None] = mapped_column(BigInteger)
    template_sha256: Mapped[str | None] = mapped_column(String(71))
    sample_object: Mapped[str | None] = mapped_column(String(1024))
    sample_generation: Mapped[int | None] = mapped_column(BigInteger)
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        _scope_fk(),
        CheckConstraint(f"format in ({_in(REPORT_FORMATS)})", name="format"),
        CheckConstraint(f"state in ({_in(REPORT_TEMPLATE_STATES)})", name="state"),
        CheckConstraint("size_bytes > 0", name="size_bytes"),
        CheckConstraint("(state = 'ready') = (template_object IS NOT NULL)", name="ready_has_copy"),
        Index("ix_report_templates_project", "tenant_id", "project_id", "created_at"),
    )


class ReportExport(_Scoped, Base):
    """One export of the report of a model version (v0.23). ``request_hash`` is
    ``mapi_spec.reports.report_request_hash``: an identical request of the same project
    returns the stored ``ready`` export. The file is copied out of the run's scratch into
    the data bucket (``object_name``) when the ``report`` run (``run_id``) is finalized;
    ``expires_at`` (30 days) is what the housekeeping loop reads."""

    __tablename__ = "report_exports"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(64))
    model_name: Mapped[str] = mapped_column(String(128))
    model_version_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    format: Mapped[str] = mapped_column(String(4))
    template_kind: Mapped[str] = mapped_column(String(8))
    template_ref: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(71))
    state: Mapped[str] = mapped_column(String(8))
    run_id: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(160))
    pages: Mapped[int | None] = mapped_column(Integer)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    charts: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'"))
    charts_left_out: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    problem: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    object_name: Mapped[str | None] = mapped_column(String(1024))
    object_generation: Mapped[int | None] = mapped_column(BigInteger)
    created_by: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    expires_at: Mapped[datetime] = mapped_column()

    __table_args__ = (
        _scope_fk(),
        CheckConstraint(f"format in ({_in(REPORT_FORMATS)})", name="format"),
        CheckConstraint(f"state in ({_in(REPORT_EXPORT_STATES)})", name="state"),
        CheckConstraint(f"template_kind in ({_in(REPORT_TEMPLATE_KINDS)})", name="template_kind"),
        CheckConstraint("(state = 'ready') = (object_name IS NOT NULL)", name="ready_has_file"),
        CheckConstraint("jsonb_typeof(charts) = 'array'", name="charts_array"),
        Index("ix_report_exports_hash", "tenant_id", "project_id", "request_hash"),
        Index("ix_report_exports_user", "tenant_id", "created_by", "created_at"),
        Index("ix_report_exports_expiry", "expires_at"),
    )


# ====================================================================== the assistant (v0.24)


class AssistantKey(Base):
    """One person's own model API key in one tenant (v0.24, 0026). ``key_sealed`` is the key
    under AES-GCM with ``"<tenant_id>:<user_id>"`` as associated data
    (:mod:`mapi_server.services.assistant.keys` is the only reader); ``key_hint`` is its last
    four characters, the only part kept in the clear. Row-level security isolates tenants,
    not people: the accessor takes the person from the authenticated request."""

    __tablename__ = "assistant_keys"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    key_sealed: Mapped[str] = mapped_column(String(1024))
    key_hint: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(16))
    checked_at: Mapped[datetime | None] = mapped_column()
    last_used_at: Mapped[datetime | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(server_default=_now())
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint(f"status in ({_in(ASSISTANT_KEY_STATUSES)})", name="status"),
        CheckConstraint("char_length(key_hint) = 4", name="key_hint"),
    )


class AssistantUsage(Base):
    """What one person used of the assistant in one tenant on one UTC day (v0.24, 0026):
    counts only, never prompt or answer text."""

    __tablename__ = "assistant_usage"

    tenant_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    turns: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    tool_calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    fallbacks: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(server_default=_now())

    __table_args__ = (
        CheckConstraint(
            "turns >= 0 AND tool_calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0 "
            "AND fallbacks >= 0",
            name="counts",
        ),
    )
