"""report templates and report exports

Revision ID: 0025_reports
Revises: 0024_dashboard_chat
Create Date: 2026-11-21 09:00:00

v0.23 report export (``mapi_spec.reports``):

* ``report_templates``: one row per uploaded report template of a project. The upload
  (a signed PUT into the quarantine bucket), its state (``uploading``, ``checking``,
  ``ready``, ``refused``, ``failed``), the ``template_check`` run that decides, the
  inspection that run wrote and, for a ready template, the checked copy and the sample
  report in the data bucket. The control plane never opens the file;
* ``report_exports``: one row per export of the report of a model version: the request
  hash an identical request is reused by, the ``report`` run, and, once it is ready, the
  file in the data bucket, what became of each chart, and ``expires_at`` (30 days), which
  the housekeeping loop reads.

Both tables have forced row-level security with the tenant and platform policies of
``0018``/``0021``/``0024``. The request path may select, insert, update and delete (an
editor deletes a template; rows change state); the platform role selects, updates and
deletes (the finalizer stores a result, housekeeping expires exports, tenant deletion and
the GDPR export read and purge); the gateway role gets nothing.

Downgrading refuses, with the counts, while a row exists in one of the two tables (their
files in the data bucket would be left with nothing that names them); then it drops the
tables and their indexes.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0025_reports"
down_revision: str | None = "0024_dashboard_chat"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_POLICY = "mapi_tenant_isolation"
_PLATFORM_POLICY = "mapi_platform_access"
TABLES: tuple[str, ...] = ("report_templates", "report_exports")
APP_PRIVILEGES = "SELECT, INSERT, UPDATE, DELETE"
SYSTEM_PRIVILEGES = "SELECT, UPDATE, DELETE"

# mapi_spec.reports (duplicated: migrations never import the contracts)
FORMATS = ("pptx", "pdf")
TEMPLATE_STATES = ("uploading", "checking", "ready", "refused", "failed")
EXPORT_STATES = ("running", "ready", "failed", "expired")
TEMPLATE_KINDS = ("builtin", "uploaded")


def _role(option: str, default: str) -> str:
    cfg = op.get_context().config
    name = (cfg.get_main_option(option) if cfg else None) or default
    if not name.replace("_", "").isalnum() or not name[0].isalpha():
        raise ValueError(f"invalid role name {name!r}")
    return name


def _in(values: Sequence[str]) -> str:
    return ",".join(f"'{v}'" for v in values)


def _jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, *, nullable: bool = False, now: bool = False) -> sa.Column[datetime]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.func.now() if now else None,
        nullable=nullable,
    )


def _project_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "project_id"],
        ["projects.tenant_id", "projects.id"],
        name=op.f(f"fk_{table}_tenant_id_projects"),
        ondelete="CASCADE",
    )


def upgrade() -> None:
    _templates()
    _exports()
    _security()


def _templates() -> None:
    table = "report_templates"
    op.create_table(
        table,
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("format", sa.String(length=4), nullable=False),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=71), nullable=True),
        sa.Column("pdf", _jsonb(), nullable=False),
        sa.Column("bucket", sa.String(length=63), nullable=False),
        sa.Column("object_name", sa.String(length=1024), nullable=False),
        sa.Column("upload", _jsonb(), nullable=False),
        _ts("upload_expires_at"),
        sa.Column("check_run_id", sa.String(length=64), nullable=True),
        sa.Column("inspection", _jsonb(), nullable=True),
        sa.Column("template_object", sa.String(length=1024), nullable=True),
        sa.Column("template_generation", sa.BigInteger(), nullable=True),
        sa.Column("template_sha256", sa.String(length=71), nullable=True),
        sa.Column("sample_object", sa.String(length=1024), nullable=True),
        sa.Column("sample_generation", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        _ts("created_at", now=True),
        _ts("updated_at", now=True),
        _project_fk(table),
        sa.CheckConstraint(f"format in ({_in(FORMATS)})", name=op.f(f"ck_{table}_format")),
        sa.CheckConstraint(f"state in ({_in(TEMPLATE_STATES)})", name=op.f(f"ck_{table}_state")),
        sa.CheckConstraint("size_bytes > 0", name=op.f(f"ck_{table}_size_bytes")),
        sa.CheckConstraint(
            "(state = 'ready') = (template_object IS NOT NULL)",
            name=op.f(f"ck_{table}_ready_has_copy"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    )
    op.create_index("ix_report_templates_project", table, ["tenant_id", "project_id", "created_at"])


def _exports() -> None:
    table = "report_exports"
    op.create_table(
        table,
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("model_version_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("format", sa.String(length=4), nullable=False),
        sa.Column("template_kind", sa.String(length=8), nullable=False),
        sa.Column("template_ref", sa.String(length=64), nullable=False),
        sa.Column("request_hash", sa.String(length=71), nullable=False),
        sa.Column("state", sa.String(length=8), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("filename", sa.String(length=160), nullable=False),
        sa.Column("pages", sa.Integer(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("charts", _jsonb(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("charts_left_out", sa.Integer(), server_default="0", nullable=False),
        sa.Column("problem", _jsonb(), nullable=True),
        sa.Column("object_name", sa.String(length=1024), nullable=True),
        sa.Column("object_generation", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        _ts("created_at", now=True),
        _ts("expires_at"),
        _project_fk(table),
        sa.CheckConstraint(f"format in ({_in(FORMATS)})", name=op.f(f"ck_{table}_format")),
        sa.CheckConstraint(f"state in ({_in(EXPORT_STATES)})", name=op.f(f"ck_{table}_state")),
        sa.CheckConstraint(
            f"template_kind in ({_in(TEMPLATE_KINDS)})", name=op.f(f"ck_{table}_template_kind")
        ),
        sa.CheckConstraint(
            "(state = 'ready') = (object_name IS NOT NULL)",
            name=op.f(f"ck_{table}_ready_has_file"),
        ),
        sa.CheckConstraint("jsonb_typeof(charts) = 'array'", name=op.f(f"ck_{table}_charts_array")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    )
    op.create_index("ix_report_exports_hash", table, ["tenant_id", "project_id", "request_hash"])
    op.create_index("ix_report_exports_user", table, ["tenant_id", "created_by", "created_at"])
    op.create_index("ix_report_exports_expiry", table, ["expires_at"])


def _security() -> None:
    app = _role("mapi.app_role", "mapi_app")
    system = _role("mapi.system_role", "mapi_system")
    gateway = _role("mapi.gateway_role", "mapi_gateway")
    cond = "tenant_id = current_setting('app.tenant_id', false)"
    for table in TABLES:
        # the platform role has default privileges on new tables (0003); granted explicitly
        # too, so a database whose default privileges were changed still finalizes and purges
        op.execute(f"GRANT {SYSTEM_PRIVILEGES} ON {table} TO {system}")
        op.execute(f"GRANT {APP_PRIVILEGES} ON {table} TO {app}")
        op.execute(f"REVOKE ALL ON {table} FROM {gateway}")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {_POLICY} ON {table} AS PERMISSIVE FOR ALL TO PUBLIC "
            f"USING ({cond}) WITH CHECK ({cond})"
        )
        op.execute(
            f"CREATE POLICY {_PLATFORM_POLICY} ON {table} AS PERMISSIVE FOR ALL TO {system} "
            "USING (true) WITH CHECK (true)"
        )


_REFUSE = """
DO $$
DECLARE
  template_count bigint;
  export_count bigint;
BEGIN
  SELECT count(*) INTO template_count FROM report_templates;
  SELECT count(*) INTO export_count FROM report_exports;
  IF template_count + export_count > 0 THEN
    RAISE EXCEPTION 'v0.23 report data exists (% report templates, % report exports): '
      'remove them before downgrading below 0025_reports', template_count, export_count;
  END IF;
END $$
"""


def downgrade() -> None:
    op.execute(_REFUSE)
    app = _role("mapi.app_role", "mapi_app")
    system = _role("mapi.system_role", "mapi_system")
    gateway = _role("mapi.gateway_role", "mapi_gateway")
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS {_POLICY} ON {table}")
        op.execute(f"DROP POLICY IF EXISTS {_PLATFORM_POLICY} ON {table}")
        op.execute(f"REVOKE ALL ON {table} FROM {app}, {system}, {gateway}")
    op.drop_index("ix_report_exports_expiry", table_name="report_exports")
    op.drop_index("ix_report_exports_user", table_name="report_exports")
    op.drop_index("ix_report_exports_hash", table_name="report_exports")
    op.drop_table("report_exports")
    op.drop_index("ix_report_templates_project", table_name="report_templates")
    op.drop_table("report_templates")
