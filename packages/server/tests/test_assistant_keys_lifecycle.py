"""A person's model API key over its lifetime, and the switches of the assistant (v0.24 U1).

The key goes when the person's access to the workspace ends (their last membership, a change
to the client role, a deleted project), with the workspace and with the person; the GDPR
export shows the hint, the status and the dates and never the sealed key; the counters of the
assistant are swept and purged with the others. The operator's ``assistant_enabled`` switch
and a project's ``assistant_data`` level are stored and audited, and the dashboard chat is
what it was."""

from __future__ import annotations

import io
import json
import re
import secrets
import zipfile
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import psycopg
import pytest
from alembic.script import ScriptDirectory
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.db.migrate import alembic_config, downgrade, upgrade
from mapi_server.services import gdpr_export
from mapi_server.services.assistant import keys
from mapi_server.services.chat.fake import FakeChatModel
from mapi_server.services.chat.gemini import GeminiChatModel
from mapi_server.services.chat.model import build_chat_model
from mapi_server.services.deletion import TenantPurger, tenant_counter_subjects
from mapi_server.services.gdpr_export import ExportBuilder, export_object_name
from mapi_server.services.housekeeping import DAILY_COUNTER_PREFIXES, Housekeeper
from mapi_server.services.quotas import charge_daily, window_starts
from mapi_server.services.runs import now
from mapi_server.settings import Settings
from mapi_server_testkit.identity import grant_role, make_tenant, make_user, session_caller
from mapi_spec.api import new_id
from mapi_spec.assistant import AssistantKeyView
from pydantic import SecretStr
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError, ProgrammingError
from test_assistant_keys_api import (
    CANARY,
    HINT,
    SECOND,
    URL,
    Provider,
    assert_no_key,
    audit_rows,
    dump,
    key_rows,
    people,
    view,
)
from test_assistant_keys_api import app as app  # fixtures of the key routes
from test_assistant_keys_api import client as client
from test_assistant_keys_api import provider as provider
from test_assistant_keys_api import settings as settings

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]


async def counters(ctx: ServerContext) -> dict[str, int]:
    async with ctx.db.session() as s:
        rows = (await s.execute(select(m.RateCounter.subject, m.RateCounter.count))).all()
    return {str(subject): int(count) for subject, count in rows}


async def count(ctx: ServerContext, model: Any, tenant_id: str) -> int:
    async with ctx.db.session() as s:
        stmt = select(func.count()).select_from(model).where(model.tenant_id == tenant_id)
        return int((await s.execute(stmt)).scalar_one())


async def add_usage(ctx: ServerContext, tenant_id: str, user_id: str) -> None:
    async with ctx.db.tenant_session(tenant_id) as s:
        s.add(
            m.AssistantUsage(
                tenant_id=tenant_id, user_id=user_id, day=now().date(), turns=3, tool_calls=7,
                input_tokens=1200, output_tokens=340, fallbacks=1,
            )
        )  # fmt: skip


# =================================================================== the end of a membership


async def test_the_key_goes_with_the_persons_last_membership(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    viewer_id = who["viewer_user"].id
    view(await who["viewer"].put(URL, json={"key": CANARY}))
    view(await who["editor"].put(URL, json={"key": SECOND}))
    r = await who["admin"].delete(f"/v1/tenants/acme/projects/growth/members/{viewer_id}")
    assert r.status_code == 204, r.text
    # the removed person's key is gone; the other member's stays
    assert [row.user_id for row in await key_rows(ctx)] == [who["editor_user"].id]
    [event] = [e for e in await audit_rows(ctx) if e.action == "assistant.key_delete"]
    assert event.details == {"status": "ok"}
    assert (event.resource_id, event.actor_id) == (viewer_id, who["admin_user"].id)
    assert_no_key(dump(event), where="the audit row")


async def test_the_key_stays_while_another_membership_remains(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    await make_tenant(ctx, "acme", projects=("growth", "retail"))
    who = await people(ctx, client)
    viewer = who["viewer_user"]
    await grant_role(ctx, viewer, "acme", "retail", "editor")
    view(await who["viewer"].put(URL, json={"key": CANARY}))
    r = await who["admin"].delete(f"/v1/tenants/acme/projects/growth/members/{viewer.id}")
    assert r.status_code == 204, r.text
    assert [row.user_id for row in await key_rows(ctx)] == [viewer.id]
    assert view(await who["viewer"].get(URL)).hint == HINT
    assert [e.action for e in await audit_rows(ctx)] == ["assistant.key_set"]
    # the last one ends: now it goes
    r = await who["admin"].delete(f"/v1/tenants/acme/projects/retail/members/{viewer.id}")
    assert r.status_code == 204, r.text
    assert await key_rows(ctx) == []


async def test_the_key_goes_when_the_person_becomes_a_client(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    viewer_id = who["viewer_user"].id
    view(await who["viewer"].put(URL, json={"key": CANARY}))
    r = await who["admin"].patch(
        f"/v1/tenants/acme/projects/growth/members/{viewer_id}", json={"role": "editor"}
    )
    assert r.status_code == 200 and len(await key_rows(ctx)) == 1  # another member role: kept
    r = await who["admin"].patch(
        f"/v1/tenants/acme/projects/growth/members/{viewer_id}", json={"role": "client"}
    )
    assert r.status_code == 200, r.text
    assert await key_rows(ctx) == []  # a client cannot reach the key routes any more
    assert (await who["viewer"].get(URL)).status_code == 404
    assert [e.action for e in await audit_rows(ctx)] == [
        "assistant.key_set", "assistant.key_delete"
    ]  # fmt: skip


async def test_the_key_goes_with_a_tenant_wide_membership(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    second = await make_user(ctx, "second@acme.test")
    await grant_role(ctx, second, "acme", None, "admin")
    caller = await session_caller(ctx, client, second)
    view(await caller.put(URL, json={"key": CANARY}))
    r = await who["admin"].delete(f"/v1/tenants/acme/members/{second.id}")
    assert r.status_code == 204, r.text
    assert await key_rows(ctx) == []


async def test_the_keys_go_with_a_deleted_project_and_its_memberships(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    await make_tenant(ctx, "acme", projects=("growth", "retail"))
    who = await people(ctx, client)
    only_retail = await make_user(ctx, "retail@acme.test")
    await grant_role(ctx, only_retail, "acme", "retail", "viewer")
    caller = await session_caller(ctx, client, only_retail)
    view(await caller.put(URL, json={"key": CANARY}))
    view(await who["viewer"].put(URL, json={"key": SECOND}))  # a member of growth
    view(await who["admin"].put(URL, json={"key": SECOND}))  # tenant-wide
    r = await who["admin"].delete("/v1/tenants/acme/projects/retail")
    assert r.status_code == 204, r.text
    assert sorted(row.user_id for row in await key_rows(ctx)) == sorted(
        [who["viewer_user"].id, who["admin_user"].id]
    )
    [event] = [e for e in await audit_rows(ctx) if e.action == "assistant.key_delete"]
    assert (event.resource_id, event.details) == (only_retail.id, {"status": "ok"})


async def test_housekeeping_removes_a_key_no_membership_reaches(ctx: ServerContext) -> None:
    """The backstop for a membership that ended on a path that did not delete the key (a
    retired sample project, a row removed by an operator)."""
    await make_tenant(ctx, "acme", projects=("growth",))
    await make_tenant(ctx, "other", projects=("main",))
    stays = await make_user(ctx, "stays@acme.test")
    gone = await make_user(ctx, "gone@acme.test")
    client_only = await make_user(ctx, "client@acme.test")
    await grant_role(ctx, stays, "acme", "growth", "viewer")
    await grant_role(ctx, gone, "other", "main", "admin")  # a member elsewhere, not in acme
    await grant_role(ctx, client_only, "acme", "growth", "client")
    at = now()
    async with ctx.db.session() as s:
        for user in (stays, gone, client_only):
            s.add(
                m.AssistantKey(
                    tenant_id="acme",
                    user_id=user.id,
                    key_sealed="v1.x",
                    key_hint="abcd",
                    status="ok",
                    created_at=at,
                    updated_at=at,
                )
            )
    assert await Housekeeper(ctx).sweep_once(now=at) >= 2
    assert [row.user_id for row in await key_rows(ctx)] == [stays.id]


# ===================================================================== the end of a tenant


async def test_tenant_purge_removes_keys_usage_and_counters(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    viewer, admin = who["viewer_user"], who["admin_user"]  # the admin is also in "other"
    view(await who["viewer"].put(URL, json={"key": CANARY}))
    view(await who["admin"].put(URL, json={"key": SECOND}))
    view(await who["admin"].put("/v1/tenants/other/assistant/key", json={"key": SECOND}))
    for tenant, user in (("acme", viewer), ("acme", admin), ("other", admin)):
        await add_usage(ctx, tenant, user.id)
    at = now()
    async with ctx.db.session() as s:
        # a row left behind in another tenant for a person who is only a member of acme
        s.add(
            m.AssistantKey(
                tenant_id="other",
                user_id=viewer.id,
                key_sealed="v1.x",
                key_hint="abcd",
                status="ok",
                created_at=at,
                updated_at=at,
            )
        )
        s.add(m.AssistantUsage(tenant_id="other", user_id=viewer.id, day=at.date(), turns=1))
        for subject in (
            f"asstok:acme:{viewer.id}", f"asstok:acme:{admin.id}", f"asst:acme:{viewer.id}",
            f"asstok:other:{admin.id}", f"asst:other:{admin.id}", f"asstok:acme-eu:{admin.id}",
            keys.key_set_subject(viewer.id), keys.key_set_subject(admin.id),
        ):  # fmt: skip
            s.add(m.RateCounter(subject=subject, window_start=at, count=1))
        deletion = m.TenantDeletion(
            id=new_id("del"), tenant_id="acme", state="deleting", previous_status="active",
            requested_at=at, purge_after=at, started_at=at, stores=[],
        )  # fmt: skip
        s.add(deletion)

    assert await TenantPurger(ctx)._purge_database(deletion.id, "acme", at)

    for model in (m.AssistantKey, m.AssistantUsage):
        assert await count(ctx, model, "acme") == 0, model
    # the other tenant keeps the rows of its own member; the deleted person's rows are gone
    rows = await key_rows(ctx)
    assert [(r.tenant_id, r.user_id) for r in rows] == [("other", admin.id)]
    async with ctx.db.session() as s:
        usage = (
            await s.execute(select(m.AssistantUsage.tenant_id, m.AssistantUsage.user_id))
        ).all()
        assert [tuple(u) for u in usage] == [("other", admin.id)]
        assert await s.get(m.User, viewer.id) is None  # a member of acme only
        assert await s.get(m.User, admin.id) is not None
    left = await counters(ctx)
    assert set(left) & {
        f"asstok:acme:{viewer.id}", f"asstok:acme:{admin.id}", f"asst:acme:{viewer.id}",
        keys.key_set_subject(viewer.id),
    } == set()  # fmt: skip
    assert {
        f"asstok:other:{admin.id}", f"asst:other:{admin.id}", f"asstok:acme-eu:{admin.id}",
        keys.key_set_subject(admin.id),
    } <= set(left)  # fmt: skip


def test_tenant_counter_subjects_cover_the_assistant() -> None:
    exact, prefixes = tenant_counter_subjects("a_b", user_ids=["usr_1"])
    assert set(exact) == {"tenant:a_b", "egress:a_b", "asstkey:usr_1"}
    # LIKE wildcards in a tenant id are escaped; the colon ends the id
    assert prefixes == ["asstok:a\\_b:", "asst:a\\_b:"]


async def test_running_assistant_budgets_survive_the_counter_sweep(ctx: ServerContext) -> None:
    assert "asstok:" in DAILY_COUNTER_PREFIXES
    assert not any(p.startswith(("asst:", "asstkey:")) for p in DAILY_COUNTER_PREFIXES)
    # midday of today (UTC), so "30 minutes later" is the same day at any time that the test
    # runs (with the real time it failed in the last minutes before midnight UTC)
    at = now().replace(hour=12, minute=0, second=0, microsecond=0)
    day, _ = window_starts(at)
    async with ctx.db.session() as s:
        await charge_daily(s, "asstok:acme:usr_1", 900, at)
        for subject in ("asst:acme:usr_1", keys.key_set_subject("usr_1")):
            s.add(m.RateCounter(subject=subject, window_start=at - timedelta(minutes=5), count=2))
        s.add(m.RateCounter(subject="asstok:acme:usr_old", window_start=day - timedelta(days=1),
                            count=5))  # fmt: skip
    later = at + timedelta(minutes=30)
    assert window_starts(later)[0] == day
    await Housekeeper(ctx).sweep_once(now=later)
    left = await counters(ctx)
    assert left == {"asstok:acme:usr_1": 900}  # the day's budget stays; minutes are over
    await Housekeeper(ctx).sweep_once(now=day + timedelta(days=1, minutes=1))
    assert await counters(ctx) == {}


# ===================================================================================== export


async def test_the_gdpr_export_shows_the_hint_and_never_the_sealed_key(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    view(await who["viewer"].put(URL, json={"key": CANARY}))
    await add_usage(ctx, "acme", who["viewer_user"].id)
    [stored] = await key_rows(ctx)
    async with ctx.db.session() as s:
        export = m.TenantExport(
            id=new_id("exp"), tenant_id="acme", state="queued",
            include=["metadata", "audit", "usage"], requested_by=who["admin_user"].id,
            created_at=now(),
        )  # fmt: skip
        s.add(export)
    assert await ExportBuilder(ctx).run(export.id) == "ready"
    data = await ctx.store.get(ctx.buckets.data, export_object_name("acme", export.id))
    zf = zipfile.ZipFile(io.BytesIO(data))

    def rows(name: str) -> list[dict[str, Any]]:
        return [json.loads(line) for line in zf.read(name).decode().splitlines() if line]

    [key] = rows("metadata/assistant_keys.jsonl")
    assert key["key_sealed"] == gdpr_export.REDACTED
    assert (key["tenant_id"], key["user_id"]) == ("acme", who["viewer_user"].id)
    assert (key["key_hint"], key["status"]) == (HINT, "ok")
    assert key["checked_at"] and key["created_at"] and key["updated_at"]
    assert key["last_used_at"] is None
    [usage] = rows("metadata/assistant_usage.jsonl")
    assert (usage["turns"], usage["tool_calls"], usage["fallbacks"]) == (3, 7, 1)
    assert (usage["input_tokens"], usage["output_tokens"]) == (1200, 340)
    blob = b"".join(zf.read(n) for n in zf.namelist()).decode("utf-8", "replace")
    assert_no_key(blob, where="the export")
    assert stored.key_sealed not in blob and stored.key_sealed.split(".", 1)[1] not in blob
    audit = rows("audit/audit_events.jsonl")
    assert {"assistant.key_set"} <= {a["action"] for a in audit}


async def test_the_export_redacts_what_it_did_and_the_sealed_key(ctx: ServerContext) -> None:
    """The differential check of the redaction rule: over every column of the database, the
    rule of the baseline (v0.23) and the rule now pick the same columns, plus the one new
    sealed column."""
    baseline = re.compile(r"(secret|hmac|nonce|password|token_hash|^key$|_key$)")
    async with await psycopg.AsyncConnection.connect(ctx.db.url) as conn:
        found = await (
            await conn.execute(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema()"
            )
        ).fetchall()
    assert len(found) > 500
    before = {(t, c) for t, c in found if baseline.search(c)}
    after = {(t, c) for t, c in found if gdpr_export._SECRET_COLUMN.search(c)}
    assert before < after
    assert after - before == {("assistant_keys", "key_sealed")}
    row = {"key_sealed": "v1.abc", "key_hint": "abcd", "status": "ok", "secret_sealed": "v1.x"}
    assert gdpr_export._redact(row) == {
        "key_sealed": gdpr_export.REDACTED, "key_hint": "abcd", "status": "ok",
        "secret_sealed": gdpr_export.REDACTED,
    }  # fmt: skip


# ============================================================================ the kill switch


async def test_the_assistant_kill_switch_is_stored_and_audited(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    ops = who["operator"]
    assert (await ops.get("/v1/admin/kill-switches")).json()["assistant_enabled"] is True
    r = await ops.put(
        "/v1/admin/kill-switches", json={"assistant_enabled": False, "reason": "provider incident"}
    )
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["assistant_enabled"], got["chat_enabled"]) == (False, True)
    assert got["untrusted_execution_enabled"] is True
    assert (await ops.get("/v1/admin/kill-switches")).json()["assistant_enabled"] is False
    [event] = await audit_rows(ctx, "kill_switch.")
    assert event.details["assistant_enabled"] is False
    assert event.details["chat_enabled"] is True
    assert event.details["reason"] == "provider incident"
    # the chat's switch is its own: turning it off leaves the assistant's as it is
    r = await ops.put("/v1/admin/kill-switches", json={"chat_enabled": False, "reason": "drill"})
    assert (r.json()["assistant_enabled"], r.json()["chat_enabled"]) == (False, False)
    r = await ops.put("/v1/admin/kill-switches", json={"assistant_enabled": True, "reason": "over"})
    assert (r.json()["assistant_enabled"], r.json()["chat_enabled"]) == (True, False)
    details = [e.details for e in await audit_rows(ctx, "kill_switch.")]
    assert [(d["assistant_enabled"], d["chat_enabled"]) for d in details] == [
        (False, True), (False, False), (True, False)
    ]  # fmt: skip
    # only operators
    r = await who["admin"].put(
        "/v1/admin/kill-switches", json={"assistant_enabled": False, "reason": "no"}
    )
    assert r.status_code in (403, 404)


# ======================================================================= the project's level

PROJECT = "/v1/tenants/acme/projects/growth"
PROJECT_KEYS = {"id", "tenant_id", "name", "description", "created_at", "guided_locked"}
"""The fields of a project as v0.23 answered them."""


async def test_an_admin_sets_what_the_assistant_may_send_about_a_project(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    admin = who["admin"]

    async def shown() -> list[dict[str, Any]]:
        """The project as each read route answers it."""
        listed = (await admin.get("/v1/tenants/acme/projects")).json()["items"]
        mine = (await who["viewer"].get("/v1/projects")).json()["items"]
        one = (await who["viewer"].get("/v1/projects/growth")).json()
        return [*[p for p in listed + mine if p["id"] == "growth"], one]

    # until an admin chooses, a project answers exactly what it did (no new field)
    before = await shown()
    assert len(before) == 3 and all(set(p) <= PROJECT_KEYS for p in before)
    assert all("assistant_data" not in p for p in before)

    r = await admin.patch(PROJECT, json={"assistant_data": "details"})
    assert r.status_code == 200, r.text
    assert r.json()["assistant_data"] == "details"
    assert [p["assistant_data"] for p in await shown()] == ["details"] * 3
    async with ctx.db.session() as s:
        assert (await s.get(m.Project, ("acme", "growth"))).assistant_data == "details"  # type: ignore[union-attr]

    # another change does not touch it; an explicit null goes back to the server's default
    r = await admin.patch(PROJECT, json={"description": "EU"})
    assert r.json()["assistant_data"] == "details"
    r = await admin.patch(PROJECT, json={"assistant_data": "off"})
    assert r.json()["assistant_data"] == "off"
    r = await admin.patch(PROJECT, json={"assistant_data": None})
    assert r.status_code == 200 and "assistant_data" not in r.json()
    assert all("assistant_data" not in p for p in await shown())

    events = [e for e in await audit_rows(ctx, "project.") if e.action == "project.update"]
    assert [e.details.get("assistant_data") for e in events] == ["details", None, "off", "default"]
    assert "assistant_data" not in events[1].details  # the change that did not touch it

    # admins only, and only one of the three levels
    for name in ("viewer", "editor"):
        r = await who[name].patch(PROJECT, json={"assistant_data": "details"})
        assert r.status_code == 403, (name, r.text)
    r = await admin.patch(PROJECT, json={"assistant_data": "rows"})
    assert r.status_code == 422
    async with ctx.db.session() as s:
        assert (await s.get(m.Project, ("acme", "growth"))).assistant_data is None  # type: ignore[union-attr]


def test_a_project_without_a_level_serializes_as_it_did() -> None:
    from mapi_spec.tenancy import Project

    base = {"id": "growth", "tenant_id": "acme", "name": "Growth", "description": None,
            "created_at": "2026-10-15T09:30:00Z", "guided_locked": True}  # fmt: skip
    plain = Project.model_validate(base)
    assert plain.assistant_data is None
    assert json.loads(plain.model_dump_json()) == base
    assert set(plain.model_dump(mode="json")) == PROJECT_KEYS
    leveled = Project.model_validate({**base, "assistant_data": "summaries"})
    assert leveled.model_dump(mode="json")["assistant_data"] == "summaries"
    with pytest.raises(ValueError):
        Project.model_validate({**base, "assistant_data": "rows"})


# ======================================================================= row-level security

TABLES = ("assistant_keys", "assistant_usage")


async def _seed(ctx: ServerContext) -> None:
    at = now()
    for tenant in ("alpha", "beta"):
        await make_tenant(ctx, tenant, projects=("main",))
        async with ctx.db.tenant_session(tenant) as s:
            s.add(
                m.AssistantKey(
                    tenant_id=tenant,
                    user_id=f"usr_{tenant}",
                    key_sealed="v1.x",
                    key_hint="abcd",
                    status="ok",
                    created_at=at,
                    updated_at=at,
                )
            )
            s.add(m.AssistantUsage(tenant_id=tenant, user_id=f"usr_{tenant}", day=at.date()))


async def test_the_new_tables_force_row_level_security(ctx: ServerContext) -> None:
    await _seed(ctx)
    assert set(TABLES) <= set(m.TENANT_TABLES)
    async with await psycopg.AsyncConnection.connect(ctx.db.url) as conn:
        for table in TABLES:
            rls = await (
                await conn.execute(
                    "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class "
                    "WHERE relname = %s",
                    (table,),
                )
            ).fetchone()
            assert rls == (True,), table
            policies = {
                r[0]
                for r in await (
                    await conn.execute(
                        "SELECT policyname FROM pg_policies WHERE tablename = %s", (table,)
                    )
                ).fetchall()
            }
            assert policies == {"mapi_tenant_isolation", "mapi_platform_access"}, table
            grants = await (
                await conn.execute(
                    "SELECT grantee, privilege_type FROM information_schema.role_table_grants "
                    "WHERE table_name = %s",
                    (table,),
                )
            ).fetchall()
            app_grants = {p for g, p in grants if g == "mapi_app"}
            expected = {"SELECT", "INSERT", "UPDATE"} | (
                {"DELETE"} if table == "assistant_keys" else set()
            )
            assert app_grants == expected, table
            assert {"SELECT", "DELETE"} <= {p for g, p in grants if g == "mapi_system"}, table
            assert not {p for g, p in grants if g == "mapi_gateway"}, table
    for tenant, other in (("alpha", "beta"), ("beta", "alpha")):
        async with ctx.db.tenant_session(tenant) as s:
            for model in (m.AssistantKey, m.AssistantUsage):
                found = set((await s.execute(select(model.tenant_id))).scalars().all())
                assert found == {tenant}, model
            assert await s.get(m.AssistantKey, (other, f"usr_{other}")) is None
            for stmt in (
                update(m.AssistantKey)
                .where(m.AssistantKey.user_id == f"usr_{other}")
                .values(status="invalid"),
                delete(m.AssistantKey).where(m.AssistantKey.user_id == f"usr_{other}"),
                update(m.AssistantUsage)
                .where(m.AssistantUsage.user_id == f"usr_{other}")
                .values(turns=99),
            ):
                res = await s.execute(stmt)
                assert res.rowcount == 0  # type: ignore[attr-defined]
    at = now()
    for row in (
        m.AssistantKey(tenant_id="beta", user_id="usr_x", key_sealed="v1.x", key_hint="abcd",
                       status="ok", created_at=at, updated_at=at),
        m.AssistantUsage(tenant_id="beta", user_id="usr_x", day=at.date()),
    ):  # fmt: skip
        with pytest.raises(ProgrammingError, match="row-level security"):
            async with ctx.db.tenant_session("alpha") as s:
                s.add(row)
                await s.flush()
    async with ctx.db.session() as s:  # the platform role sees both tenants, untouched
        statuses = (await s.execute(select(m.AssistantKey.status))).scalars().all()
        assert statuses == ["ok", "ok"]
        turns = (await s.execute(select(m.AssistantUsage.turns))).scalars().all()
        assert turns == [0, 0]


async def test_the_checks_of_the_tables_back_the_contract(ctx: ServerContext) -> None:
    await _seed(ctx)
    at = now()
    bad: list[Any] = [
        update(m.AssistantKey).values(status="none"),
        update(m.AssistantKey).values(key_hint="abc"),
        update(m.AssistantUsage).values(turns=-1),
        update(m.Project).values(assistant_data="rows"),
    ]
    for stmt in bad:
        with pytest.raises(IntegrityError):
            async with ctx.db.tenant_session("alpha") as s:
                await s.execute(stmt)
    with pytest.raises(IntegrityError):  # one key per person and tenant
        async with ctx.db.tenant_session("alpha") as s:
            s.add(
                m.AssistantKey(
                    tenant_id="alpha",
                    user_id="usr_alpha",
                    key_sealed="v1.y",
                    key_hint="abcd",
                    status="ok",
                    created_at=at,
                    updated_at=at,
                )
            )
            await s.flush()


# ================================================================================== migration


@pytest.fixture
def scratch_db(pg_admin_url: str) -> Iterator[str]:
    name = f"mapi_mig_{secrets.token_hex(4)}"
    with psycopg.connect(pg_admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    parts = urlsplit(pg_admin_url)
    url = urlunsplit((parts.scheme, parts.netloc, f"/{name}", parts.query, parts.fragment))
    try:
        yield url
    finally:
        with psycopg.connect(pg_admin_url, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _tables(url: str) -> set[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        ).fetchall()
    return {r[0] for r in rows}


def _columns(url: str, table: str) -> set[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,)
        ).fetchall()
    return {r[0] for r in rows}


def test_0026_steps_down_and_up_and_refuses_while_assistant_data_exists(scratch_db: str) -> None:
    """0026 is the single head after 0025. Stepping below it refuses, naming the counts,
    while a key, a usage row or a project's data level exists; once they are gone it drops
    the tables and the column, and upgrading again restores them."""
    script = ScriptDirectory.from_config(alembic_config(scratch_db))
    assert script.get_heads() == ["0026_assistant"]
    before = script.get_revision("0026_assistant").down_revision
    assert before == "0025_reports"
    upgrade(scratch_db)
    assert set(TABLES) <= _tables(scratch_db)
    assert "assistant_data" in _columns(scratch_db, "projects")
    assert _columns(scratch_db, "assistant_keys") == {
        "tenant_id", "user_id", "key_sealed", "key_hint", "status", "checked_at",
        "last_used_at", "created_at", "updated_at",
    }  # fmt: skip
    assert _columns(scratch_db, "assistant_usage") == {
        "tenant_id", "user_id", "day", "turns", "tool_calls", "input_tokens", "output_tokens",
        "fallbacks", "updated_at",
    }  # fmt: skip
    with psycopg.connect(scratch_db, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO tenants (id, name, trust_tier, status) VALUES ('t1', 't1', "
            "'internal', 'active')"
        )
        conn.execute(
            "INSERT INTO projects (tenant_id, id, project_id, name) VALUES ('t1', 'p1', 'p1', 'p1')"
        )
    seeds = [
        (
            "INSERT INTO assistant_keys (tenant_id, user_id, key_sealed, key_hint, status) "
            "VALUES ('t1', 'usr_1', 'v1.x', 'abcd', 'unchecked')",
            "DELETE FROM assistant_keys",
            "1 stored keys",
        ),
        (
            "INSERT INTO assistant_usage (tenant_id, user_id, day) VALUES ('t1', 'usr_1', "
            "current_date)",
            "DELETE FROM assistant_usage",
            "1 usage rows",
        ),
        (
            "UPDATE projects SET assistant_data = 'summaries'",
            "UPDATE projects SET assistant_data = NULL",
            "1 projects with a data level",
        ),
    ]
    for insert, remove, message in seeds:
        with psycopg.connect(scratch_db, autocommit=True) as conn:
            conn.execute(insert)
        with pytest.raises(Exception, match=message):
            downgrade(scratch_db, before)
        assert set(TABLES) <= _tables(scratch_db)
        with psycopg.connect(scratch_db, autocommit=True) as conn:
            conn.execute(remove)
    downgrade(scratch_db, before)
    assert not set(TABLES) & _tables(scratch_db)
    assert "assistant_data" not in _columns(scratch_db, "projects")
    assert {"projects", "report_exports", "tenants"} <= _tables(scratch_db)  # 0025 is intact
    with psycopg.connect(scratch_db) as conn:  # the rows before 0026 are what they were
        assert conn.execute("SELECT id, name FROM projects").fetchall() == [("p1", "p1")]
    upgrade(scratch_db)
    assert set(TABLES) <= _tables(scratch_db)
    assert "assistant_data" in _columns(scratch_db, "projects")
    with psycopg.connect(scratch_db) as conn:
        assert conn.execute("SELECT assistant_data FROM projects").fetchall() == [(None,)]


# ============================================================ the dashboard chat is what it was

SERVER_KEY = "AIzaTEST-server-own-key-7f3c"


@pytest.mark.parametrize("assistant", ["off", "gemini", "fake"])
def test_the_dashboard_chat_model_does_not_depend_on_the_assistant(assistant: str) -> None:
    """The chat's one model is built from the chat settings and the server's key, whatever
    the assistant is set to; the assistant's check never gets the server's key."""
    off = Settings(assistant_provider=assistant)
    assert build_chat_model(off) is None
    fake = build_chat_model(Settings(assistant_provider=assistant, chat_provider="fake"))
    assert isinstance(fake, FakeChatModel)
    real = build_chat_model(
        Settings(
            assistant_provider=assistant, assistant_model="gemini-9-pro",
            assistant_max_output_tokens=2048, chat_provider="gemini", gemini_api_key=SERVER_KEY,
        )
    )  # fmt: skip
    assert isinstance(real, GeminiChatModel)
    assert real.model_id == "gemini-3.1-flash-lite"  # the chat's model, not the assistant's
    assert real._max_output_tokens == 1024
    assert real._key.get_secret_value() == SERVER_KEY


async def test_a_persons_key_never_reaches_the_dashboard_chat_and_the_servers_never_the_check(
    ctx: ServerContext, app: Any, client: httpx.AsyncClient, provider: Provider
) -> None:
    ctx.settings = ctx.settings.model_copy(update={"gemini_api_key": SecretStr(SERVER_KEY)})
    who = await people(ctx, client)
    view(await who["viewer"].put(URL, json={"key": CANARY}))
    [request] = provider.requests
    assert request.headers["x-goog-api-key"] == CANARY
    assert SERVER_KEY not in str(request.headers) + request.content.decode()
    # the chat model of this app (chat is off here) holds no person's key
    assert app.state.chat_model is None
    assert view(await who["viewer"].get(URL)) == AssistantKeyView(
        hint=HINT, status="ok", checked_at=(await key_rows(ctx))[0].checked_at
    )
