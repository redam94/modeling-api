"""the assistant: each person's own model API key, usage counts, the project data level

Revision ID: 0026_assistant
Revises: 0025_reports
Create Date: 2026-11-21 15:00:00

v0.24 the assistant (``mapi_spec.assistant``):

* ``assistant_keys``: one row per person and tenant, the person's own model API key.
  ``key_sealed`` is the key under AES-GCM with ``"<tenant_id>:<user_id>"`` as associated
  data, so a row copied to another person or tenant does not open; ``key_hint`` is its last
  four characters; ``status`` is ``ok``, ``invalid`` or ``unchecked``;
* ``assistant_usage``: one row per person, tenant and UTC day with counts only (turns, tool
  calls, input and output tokens, fallbacks). No prompt or answer text is stored anywhere;
* ``projects.assistant_data``: what the assistant may send to the model provider about the
  project (``off``, ``summaries`` or ``details``). ``NULL`` is the deployment's default.

Both tables have forced row-level security with the tenant and platform policies of
``0018``/``0021``/``0024``/``0025``. Row-level security isolates tenants, not people: the
server reads a key only for the signed-in person (``mapi_server.services.assistant.keys``).
The request path may select, insert, update and delete keys (a person replaces or deletes
their own) and may select, insert and update usage rows; the platform role selects and
deletes both (tenant and user deletion, the GDPR export); the gateway role gets nothing.

Downgrading refuses, with the counts, while a key or a usage row exists or a project has a
data level set (people would lose their keys and admins their choice without a word); then
it drops the column and the tables.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0026_assistant"
down_revision: str | None = "0025_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_POLICY = "mapi_tenant_isolation"
_PLATFORM_POLICY = "mapi_platform_access"
TABLES: tuple[str, ...] = ("assistant_keys", "assistant_usage")
APP_PRIVILEGES: dict[str, str] = {
    "assistant_keys": "SELECT, INSERT, UPDATE, DELETE",
    "assistant_usage": "SELECT, INSERT, UPDATE",
}
SYSTEM_PRIVILEGES = "SELECT, DELETE"

# mapi_spec.assistant (duplicated: migrations never import the contracts)
KEY_STATUSES = ("ok", "invalid", "unchecked")
DATA_LEVELS = ("off", "summaries", "details")


def _role(option: str, default: str) -> str:
    cfg = op.get_context().config
    name = (cfg.get_main_option(option) if cfg else None) or default
    if not name.replace("_", "").isalnum() or not name[0].isalpha():
        raise ValueError(f"invalid role name {name!r}")
    return name


def _in(values: Sequence[str]) -> str:
    return ",".join(f"'{v}'" for v in values)


def _ts(name: str, *, nullable: bool = False, now: bool = False) -> sa.Column[datetime]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.func.now() if now else None,
        nullable=nullable,
    )


def _tenant_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id"],
        ["tenants.id"],
        name=op.f(f"fk_{table}_tenant_id_tenants"),
        ondelete="CASCADE",
    )


def _count(name: str, kind: sa.types.TypeEngine[int]) -> sa.Column[int]:
    return sa.Column(name, kind, server_default="0", nullable=False)


def upgrade() -> None:
    _keys()
    _usage()
    _projects()
    _security()


def _keys() -> None:
    table = "assistant_keys"
    op.create_table(
        table,
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("key_sealed", sa.String(length=1024), nullable=False),
        sa.Column("key_hint", sa.String(length=4), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        _ts("checked_at", nullable=True),
        _ts("last_used_at", nullable=True),
        _ts("created_at", now=True),
        _ts("updated_at", now=True),
        _tenant_fk(table),
        sa.CheckConstraint(f"status in ({_in(KEY_STATUSES)})", name=op.f(f"ck_{table}_status")),
        sa.CheckConstraint("char_length(key_hint) = 4", name=op.f(f"ck_{table}_key_hint")),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", name=op.f(f"pk_{table}")),
    )


def _usage() -> None:
    table = "assistant_usage"
    op.create_table(
        table,
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        _count("turns", sa.Integer()),
        _count("tool_calls", sa.Integer()),
        _count("input_tokens", sa.BigInteger()),
        _count("output_tokens", sa.BigInteger()),
        _count("fallbacks", sa.Integer()),
        _ts("updated_at", now=True),
        _tenant_fk(table),
        sa.CheckConstraint(
            "turns >= 0 AND tool_calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0 "
            "AND fallbacks >= 0",
            name=op.f(f"ck_{table}_counts"),
        ),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", "day", name=op.f(f"pk_{table}")),
    )


def _projects() -> None:
    op.add_column("projects", sa.Column("assistant_data", sa.String(length=16), nullable=True))
    op.create_check_constraint(
        op.f("ck_projects_assistant_data"),
        "projects",
        f"assistant_data IS NULL OR assistant_data in ({_in(DATA_LEVELS)})",
    )


def _security() -> None:
    app = _role("mapi.app_role", "mapi_app")
    system = _role("mapi.system_role", "mapi_system")
    gateway = _role("mapi.gateway_role", "mapi_gateway")
    cond = "tenant_id = current_setting('app.tenant_id', false)"
    for table in TABLES:
        # the platform role has default privileges on new tables (0003); granted explicitly
        # too, so a database whose default privileges were changed still purges and exports
        op.execute(f"GRANT {SYSTEM_PRIVILEGES} ON {table} TO {system}")
        op.execute(f"GRANT {APP_PRIVILEGES[table]} ON {table} TO {app}")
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
  key_count bigint;
  usage_count bigint;
  project_count bigint;
BEGIN
  SELECT count(*) INTO key_count FROM assistant_keys;
  SELECT count(*) INTO usage_count FROM assistant_usage;
  SELECT count(*) INTO project_count FROM projects WHERE assistant_data IS NOT NULL;
  IF key_count + usage_count + project_count > 0 THEN
    RAISE EXCEPTION 'v0.24 assistant data exists (% stored keys, % usage rows, % projects '
      'with a data level): remove them before downgrading below 0026_assistant',
      key_count, usage_count, project_count;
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
    op.drop_constraint(op.f("ck_projects_assistant_data"), "projects", type_="check")
    op.drop_column("projects", "assistant_data")
    op.drop_table("assistant_usage")
    op.drop_table("assistant_keys")
