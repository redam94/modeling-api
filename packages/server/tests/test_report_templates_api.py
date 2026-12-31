"""Report templates (v0.23): upload ticket, completion, the ``template_check`` run and what
the finalizer stores of it, the sample file, deletion, limits, roles and tenancy.

The control plane never opens a template: these tests use bytes that are not a real file,
and everything still works, because only the (simulated) run reads them.
"""

from __future__ import annotations

import hashlib
import json
import secrets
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
from mapi_server.services import reports as svc
from mapi_server.services.finalizer import Finalizer
from mapi_server.services.housekeeping import Housekeeper
from mapi_server.services.runs import apply_transition, load_run, now
from mapi_server.services.submit import _NO_OVERLAY_KINDS
from mapi_server.services.webhooks.outbox import _NO_RUN_EVENTS
from mapi_server.settings import Profile, Settings
from mapi_server_testkit.builders import simulate_outputs
from mapi_server_testkit.identity import Caller, grant_role, make_tenant, make_user, session_caller
from mapi_server_testkit.plots import _to_finalizing
from mapi_spec.api import CLIENT_OPERATIONS, SHARE_SESSION_HEADER, V023_ENDPOINTS
from mapi_spec.audit import AuditAction
from mapi_spec.executor import RunKind
from mapi_spec.reports import (
    ReportTemplate,
    ReportTemplateUploadTicket,
    TemplateCheckJob,
    template_refusal,
)
from mapi_spec.run import Actor, RunState, RunTrigger
from mapi_spec.storage import NotFound
from sqlalchemy import select

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]

URL = "/v1/report-templates"
FILE = b"these bytes are not a presentation; the control plane never looks" * 20
COPY = b"the checked copy written by the run"
SAMPLE = b"the sample report written by the run"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"profile": Profile.MULTI_TENANT})


@pytest.fixture
async def who(ctx: ServerContext, client: httpx.AsyncClient) -> dict[str, Caller]:
    await make_tenant(ctx, "acme", tier="internal", projects=("growth", "retail"))
    await make_tenant(ctx, "other", tier="internal", projects=("main",))
    out: dict[str, Caller] = {}
    for name, tenant, project, role in (
        ("editor", "acme", "growth", "editor"),
        ("viewer", "acme", "growth", "viewer"),
        ("runner", "acme", "growth", "runner"),
        ("client", "acme", "growth", "client"),
        ("retail", "acme", "retail", "editor"),
        ("outsider", "other", "main", "editor"),
    ):
        user = await make_user(ctx, f"{name}@{tenant}.test")
        await grant_role(ctx, user, tenant, project, role)
        out[name] = await session_caller(ctx, client, user, tenant_id=tenant, project_id=project)
    return out


def _sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


async def _ticket(caller: Caller, **body: Any) -> ReportTemplateUploadTicket:
    doc = {"name": "Brand deck", "format": "pptx", "size_bytes": len(FILE), **body}
    r = await caller.post(URL + "/uploads", json=doc)
    assert r.status_code == 201, r.text
    return ReportTemplateUploadTicket.model_validate(r.json())


async def _uploaded(
    ctx: ServerContext, caller: Caller, data: bytes = FILE, **body: Any
) -> ReportTemplate:
    ticket = await _ticket(caller, size_bytes=len(data), **body)
    await ctx.store.put(ctx.buckets.quarantine, ticket.upload.name, data)
    r = await caller.post(URL, json={"template_id": ticket.template_id})
    assert r.status_code == 202, r.text
    return ReportTemplate.model_validate(r.json())


def _inspection(fmt: str = "pptx", *, problems: list[str] | None = None) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "ok": not problems,
        "format": fmt,
        "sha256": _sha(FILE),
        "size_bytes": len(FILE),
        "pages": 0,
        "warnings": [{"code": "slides_removed", "message": "The file has 2 slide(s)."}],
    }
    if problems:
        doc["problems"] = [{"code": c, "message": template_refusal(c)} for c in problems]  # type: ignore[arg-type]
    else:
        doc |= {
            "width_pt": 960,
            "height_pt": 540,
            "normalized": f"template/template.{fmt}",
            "normalized_sha256": _sha(COPY),
            "sample": f"template/sample.{fmt}",
        }
    return doc


async def _finish(
    ctx: ServerContext,
    run_id: str,
    inspection: dict[str, Any] | bytes | None,
    files: dict[str, bytes] | None = None,
) -> RunState | None:
    """End the check run as the runner would: its outputs, then the finalizer."""
    run, att = await _to_finalizing(ctx, run_id)
    add: dict[str, tuple[bytes, str]] = {
        name: (data, "application/octet-stream") for name, data in (files or {}).items()
    }
    if inspection is not None:
        raw = inspection if isinstance(inspection, bytes) else json.dumps(inspection).encode()
        add["template/inspection.json"] = (raw, "application/json")
    await simulate_outputs(ctx, run, att, add=add, defaults=False)
    return await Finalizer(ctx).finalize(run.id, att.attempt)


async def _ready(
    ctx: ServerContext, caller: Caller, fmt: str = "pptx", **body: Any
) -> ReportTemplate:
    template = await _uploaded(ctx, caller, format=fmt, **body)
    assert template.check_run_id is not None
    files = {f"template/template.{fmt}": COPY, f"template/sample.{fmt}": SAMPLE}
    assert await _finish(ctx, template.check_run_id, _inspection(fmt), files) is RunState.SUCCEEDED
    return ReportTemplate.model_validate((await caller.get(f"{URL}/{template.id}")).json())


async def _audit_actions(ctx: ServerContext, resource_id: str) -> list[str]:
    async with ctx.db.session() as s:
        rows = await s.execute(
            select(m.AuditEvent.action)
            .where(m.AuditEvent.resource_id == resource_id)
            .order_by(m.AuditEvent.ts)
        )
        return [str(a) for a in rows.scalars()]


# ------------------------------------------------------------------------------- the flow


async def test_upload_then_check_then_ready(ctx: ServerContext, who: dict[str, Caller]) -> None:
    editor = who["editor"]
    ticket = await _ticket(editor)
    assert ticket.upload.method == "PUT" and ticket.upload.max_bytes == len(FILE)
    assert ticket.upload.name == f"t/acme/uploads/{ticket.template_id}"  # quarantine
    listed = (await editor.get(URL)).json()
    assert [t["id"] for t in listed] == ["light", "midnight", ticket.template_id]
    assert listed[0]["builtin"] and listed[0]["formats"] == ["pptx", "pdf"]
    assert listed[2]["state"] == "uploading" and not listed[2]["builtin"]

    # nothing uploaded yet: the completion is refused and can be tried again
    r = await editor.post(URL, json={"template_id": ticket.template_id})
    assert r.status_code == 409, r.text
    await ctx.store.put(ctx.buckets.quarantine, ticket.upload.name, FILE)
    r = await editor.post(URL, json={"template_id": ticket.template_id})
    assert r.status_code == 202, r.text
    template = ReportTemplate.model_validate(r.json())
    assert template.state == "checking" and template.check_run_id is not None
    assert template.formats == ["pptx"] and template.size_bytes == len(FILE)

    async with ctx.db.session() as s:
        run = await load_run(s, None, template.check_run_id)
        assert run.kind == RunKind.TEMPLATE_CHECK.value and run.project_id == "growth"
        job = TemplateCheckJob.model_validate(run.payload)
        # the server hashed the object itself; the runner compares it with what it reads
        assert job.expected_sha256 == _sha(FILE) and job.template_id == template.id
        assert job.limits.max_bytes == ctx.settings.report_template_max_bytes
        assert set(run.inputs) == {"template"}
        assert run.inputs["template"]["bucket"] == ctx.buckets.quarantine
        assert run.labels[svc.LABEL_TEMPLATE] == template.id
        assert not run.untrusted_code  # D5: an ordinary sandboxed run

    # a second completion starts no second check
    again = await editor.post(URL, json={"template_id": ticket.template_id})
    assert again.status_code == 202 and again.json()["check_run_id"] == template.check_run_id

    files = {"template/template.pptx": COPY, "template/sample.pptx": SAMPLE}
    assert await _finish(ctx, template.check_run_id, _inspection(), files) is RunState.SUCCEEDED
    ready = ReportTemplate.model_validate((await editor.get(f"{URL}/{template.id}")).json())
    assert ready.state == "ready" and ready.has_sample
    assert ready.inspection is not None and ready.inspection.ok
    assert [w.code for w in ready.inspection.warnings] == ["slides_removed"]

    # the files were copied out of the run's scratch into the data bucket of the project
    base = f"t/acme/p/growth/report-templates/{template.id}"
    assert await ctx.store.get(ctx.buckets.data, f"{base}/template.pptx") == COPY
    assert await ctx.store.get(ctx.buckets.data, f"{base}/sample.pptx") == SAMPLE

    preview = await editor.get(f"{URL}/{template.id}/preview")
    assert preview.status_code == 200 and preview.content == SAMPLE
    assert preview.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    )
    assert preview.headers["content-disposition"] == 'attachment; filename="Brand-deck-sample.pptx"'
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert await _audit_actions(ctx, template.id) == [AuditAction.REPORT_TEMPLATE_UPLOAD.value]


async def test_a_refused_template_keeps_its_problems_and_cannot_be_used(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    editor = who["editor"]
    template = await _uploaded(ctx, editor)
    assert template.check_run_id is not None
    refused = _inspection(problems=["macro_enabled", "external_link"])
    # a refused template is a successful run: the run did what it was asked to
    assert await _finish(ctx, template.check_run_id, refused) is RunState.SUCCEEDED
    got = ReportTemplate.model_validate((await editor.get(f"{URL}/{template.id}")).json())
    assert got.state == "refused" and not got.has_sample
    assert got.inspection is not None
    assert [p.message for p in got.inspection.problems] == [
        template_refusal("macro_enabled"),
        template_refusal("external_link"),
    ]
    assert (await editor.get(f"{URL}/{template.id}/preview")).status_code == 409
    with pytest.raises(NotFound):
        await ctx.store.stat(
            ctx.buckets.data, f"t/acme/p/growth/report-templates/{template.id}/template.pptx"
        )
    actions = await _audit_actions(ctx, template.id)
    assert actions == [
        AuditAction.REPORT_TEMPLATE_UPLOAD.value,
        AuditAction.REPORT_TEMPLATE_REFUSE.value,
    ]
    # a refused template does not count against the limit of the project
    async with ctx.db.session() as s:
        row = await s.get(m.ReportTemplate, template.id)
        assert row is not None and row.state not in svc._OPEN_STATES


async def test_a_check_that_ends_without_a_result_fails_the_template(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    editor = who["editor"]
    cancelled = await _uploaded(ctx, editor)
    async with ctx.db.session() as s:
        run = await load_run(s, None, cancelled.check_run_id or "", for_update=True)
        await apply_transition(s, run, RunTrigger.CANCEL, Actor.API)
        await apply_transition(s, run, RunTrigger.CANCEL_CONFIRMED, Actor.RECONCILER)
    assert (await editor.get(f"{URL}/{cancelled.id}")).json()["state"] == "failed"

    # an inspection that is not the contract fails the run, and with it the template
    bad = await _uploaded(ctx, editor, name="Second")
    assert await _finish(ctx, bad.check_run_id or "", b'{"ok": true}') is RunState.FAILED
    assert (await editor.get(f"{URL}/{bad.id}")).json()["state"] == "failed"

    # "ok" without the checked copy is not accepted either
    lying = await _uploaded(ctx, editor, name="Third")
    assert await _finish(ctx, lying.check_run_id or "", _inspection()) is RunState.FAILED
    assert (await editor.get(f"{URL}/{lying.id}")).json()["state"] == "failed"

    # the run of a template is not retried by itself
    r = await who["runner"].post(f"/v1/runs/{bad.check_run_id}:retry", json={})
    assert r.status_code == 409 and "report-templates/uploads" in r.json()["detail"], r.text


async def test_a_pdf_template_keeps_its_margins_and_text_tone(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    pdf = {"margins": {"top": 5, "right": 12, "bottom": 5, "left": 12}, "text_tone": "light"}
    ready = await _ready(ctx, who["editor"], "pdf", name="Night pages", pdf=pdf)
    assert ready.formats == ["pdf"] and ready.pdf is not None
    assert ready.pdf.text_tone == "light" and ready.pdf.margins.left == 12
    async with ctx.db.session() as s:
        run = await load_run(s, None, ready.check_run_id or "")
        job = TemplateCheckJob.model_validate(run.payload)
        assert job.format == "pdf" and job.pdf.text_tone == "light" and job.pdf.margins.top == 5
    preview = await who["editor"].get(f"{URL}/{ready.id}/preview")
    assert preview.headers["content-type"] == "application/pdf"
    assert preview.headers["content-disposition"].endswith('Night-pages-sample.pdf"')


# ---------------------------------------------------------------------------------- limits


async def test_limits_are_enforced_by_the_server(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    editor = who["editor"]
    too_big = {"name": "Big", "format": "pptx", "size_bytes": 20 * 1024 * 1024 + 1}
    r = await editor.post(URL + "/uploads", json=too_big)
    assert r.status_code == 413 and r.json()["code"] == "PAYLOAD_TOO_LARGE", r.text
    for bad in (
        {"format": "potx"},
        {"size_bytes": 0},
        {"name": ""},
        {"pdf": {"margins": {"top": 80}}},
    ):
        doc = {"name": "X", "format": "pptx", "size_bytes": 10, **bad}
        assert (await editor.post(URL + "/uploads", json=doc)).status_code in (400, 422)

    # the object must have the declared size
    ticket = await _ticket(editor)
    await ctx.store.put(ctx.buckets.quarantine, ticket.upload.name, FILE + b"more")
    r = await editor.post(URL, json={"template_id": ticket.template_id})
    assert r.status_code == 413, r.text
    assert (await editor.get(f"{URL}/{ticket.template_id}")).json()["state"] == "uploading"

    # at most 20 templates in a project (refused and failed ones do not count)
    async with ctx.db.session() as s:
        for i in range(19):
            s.add(_row(f"rtp_{i:026d}", "growth", state="ready" if i % 2 else "checking"))
        s.add(_row("rtp_" + "9" * 26, "growth", state="refused"))
        s.add(_row("rtp_" + "8" * 26, "retail", state="ready"))  # another project
    r = await editor.post(URL + "/uploads", json={"name": "N", "format": "pdf", "size_bytes": 9})
    assert r.status_code == 429 and r.json()["code"] == "QUOTA_EXCEEDED", r.text
    assert "20 report templates" in r.json()["detail"]
    assert (await who["retail"].post(
        URL + "/uploads", json={"name": "N", "format": "pdf", "size_bytes": 9}
    )).status_code == 201  # fmt: skip


def _row(template_id: str, project: str, *, state: str, tenant: str = "acme") -> m.ReportTemplate:
    ready = state == "ready"
    return m.ReportTemplate(
        id=template_id,
        tenant_id=tenant,
        project_id=project,
        name="Seeded",
        format="pptx",
        state=state,
        size_bytes=10,
        pdf={},
        bucket="mapi-test-quarantine",
        object_name=f"t/{tenant}/uploads/{template_id}",
        upload={},
        upload_expires_at=now() + timedelta(hours=1),
        template_object=f"t/{tenant}/p/{project}/report-templates/{template_id}/template.pptx"
        if ready
        else None,
        template_generation=1 if ready else None,
        template_sha256=_sha(COPY) if ready else None,
    )


# ------------------------------------------------------------------------- delete, cleanup


async def test_delete_removes_the_row_and_every_file(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    editor = who["editor"]
    ready = await _ready(ctx, editor)
    base = f"t/acme/p/growth/report-templates/{ready.id}"
    r = await editor.request("DELETE", f"{URL}/{ready.id}")
    assert r.status_code == 204, r.text
    assert (await editor.get(f"{URL}/{ready.id}")).status_code == 404
    for bucket, name in (
        (ctx.buckets.data, f"{base}/template.pptx"),
        (ctx.buckets.data, f"{base}/sample.pptx"),
        (ctx.buckets.quarantine, f"t/acme/uploads/{ready.id}"),
    ):
        with pytest.raises(NotFound):
            await ctx.store.stat(bucket, name)
    assert (await _audit_actions(ctx, ready.id))[-1] == AuditAction.REPORT_TEMPLATE_DELETE.value
    # a built-in template is not a row: it cannot be deleted and has no sample file
    assert (await editor.request("DELETE", f"{URL}/light")).status_code == 409
    assert (await editor.get(f"{URL}/light/preview")).status_code == 409
    assert (await editor.get(f"{URL}/midnight")).json()["pdf"]["text_tone"] == "light"


async def test_a_template_deleted_during_its_check_stores_nothing(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    editor = who["editor"]
    template = await _uploaded(ctx, editor)
    run, att = await _to_finalizing(ctx, template.check_run_id or "")  # the run works
    assert (await editor.request("DELETE", f"{URL}/{template.id}")).status_code == 204
    # the run ends with a good result for a template that is gone: nothing is copied
    add = {
        "template/inspection.json": (json.dumps(_inspection()).encode(), "application/json"),
        "template/template.pptx": (COPY, "application/octet-stream"),
        "template/sample.pptx": (SAMPLE, "application/octet-stream"),
    }
    await simulate_outputs(ctx, run, att, add=add, defaults=False)
    assert await Finalizer(ctx).finalize(run.id, att.attempt) is RunState.SUCCEEDED
    async with ctx.db.session() as s:
        assert await s.get(m.ReportTemplate, template.id) is None
    base = f"t/acme/p/growth/report-templates/{template.id}"
    for name in (f"{base}/template.pptx", f"{base}/sample.pptx"):
        with pytest.raises(NotFound):
            await ctx.store.stat(ctx.buckets.data, name)


async def test_the_upload_is_deleted_when_its_check_is_over(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    """The file as it was uploaded (with its slides and author details) is kept only until
    the check ends, whatever the result: ready, refused or failed."""
    editor = who["editor"]

    async def in_quarantine(template_id: str) -> bool:
        try:
            await ctx.store.stat(ctx.buckets.quarantine, f"t/acme/uploads/{template_id}")
        except NotFound:
            return False
        return True

    ready = await _uploaded(ctx, editor)
    assert await in_quarantine(ready.id)  # needed while the check runs
    files = {"template/template.pptx": COPY, "template/sample.pptx": SAMPLE}
    assert await _finish(ctx, ready.check_run_id or "", _inspection(), files) is RunState.SUCCEEDED
    assert not await in_quarantine(ready.id)

    refused = await _uploaded(ctx, editor, name="Refused")
    problems = _inspection(problems=["macro_enabled"])
    assert await _finish(ctx, refused.check_run_id or "", problems) is RunState.SUCCEEDED
    assert not await in_quarantine(refused.id)

    failed = await _uploaded(ctx, editor, name="Failed")
    assert await _finish(ctx, failed.check_run_id or "", b"{}") is RunState.FAILED
    assert await in_quarantine(failed.id)  # the run failed: nothing told the template yet
    assert (await editor.get(f"{URL}/{failed.id}")).json()["state"] == "failed"
    assert not await in_quarantine(failed.id)

    # housekeeping is the fallback for a delete that did not happen
    await ctx.store.put(ctx.buckets.quarantine, f"t/acme/uploads/{ready.id}", FILE)
    assert await svc.expire_reports(ctx, now()) == 0  # too recent
    later = now() + timedelta(hours=3)
    await svc.expire_reports(ctx, later)
    assert not await in_quarantine(ready.id)
    async with ctx.db.session() as s:
        row = await s.get(m.ReportTemplate, ready.id)
        assert row is not None and row.upload == {} and row.state == "ready"
    await ctx.store.put(ctx.buckets.quarantine, f"t/acme/uploads/{ready.id}", FILE)
    await svc.expire_reports(ctx, later)  # marked as done: not looked at again
    assert await in_quarantine(ready.id)


async def test_an_idempotency_key_replays_the_completion(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    editor = who["editor"]
    ticket = await _ticket(editor)
    await ctx.store.put(ctx.buckets.quarantine, ticket.upload.name, FILE)
    headers = {"Idempotency-Key": "complete-1"}
    body = {"template_id": ticket.template_id}
    first = await editor.post(URL, json=body, headers=headers)
    second = await editor.post(URL, json=body, headers=headers)
    assert first.status_code == second.status_code == 202, second.text
    assert first.json()["check_run_id"] == second.json()["check_run_id"]
    async with ctx.db.session() as s:
        runs = await s.execute(select(m.Run.id).where(m.Run.kind == RunKind.TEMPLATE_CHECK.value))
        assert len(runs.all()) == 1


async def test_housekeeping_removes_abandoned_uploads(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    editor = who["editor"]
    abandoned = await _ticket(editor)
    await ctx.store.put(ctx.buckets.quarantine, abandoned.upload.name, FILE)
    kept = await _ready(ctx, editor, name="Kept")
    assert await svc.expire_reports(ctx, now()) == 0  # the ticket is still valid
    assert await svc.expire_reports(ctx, now() + timedelta(hours=3)) == 1
    async with ctx.db.session() as s:
        assert await s.get(m.ReportTemplate, abandoned.template_id) is None
        assert await s.get(m.ReportTemplate, kept.id) is not None
    with pytest.raises(NotFound):
        await ctx.store.stat(ctx.buckets.quarantine, abandoned.upload.name)


async def test_the_housekeeping_loop_runs_the_report_pass(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    abandoned = await _ticket(who["editor"])
    keeper = Housekeeper(ctx)
    assert await keeper.expire_reports(now=now() + timedelta(hours=3)) == 1
    async with ctx.db.session() as s:
        assert await s.get(m.ReportTemplate, abandoned.template_id) is None
    other = await _ticket(who["editor"])
    await keeper.sweep_once(now=now() + timedelta(hours=3))  # the whole pass includes it
    async with ctx.db.session() as s:
        assert await s.get(m.ReportTemplate, other.template_id) is None


# ------------------------------------------------------------------------ roles, tenancy


async def test_viewers_read_and_editors_write(ctx: ServerContext, who: dict[str, Caller]) -> None:
    ready = await _ready(ctx, who["editor"])
    viewer = who["viewer"]
    assert [t["id"] for t in (await viewer.get(URL)).json()] == ["light", "midnight", ready.id]
    assert (await viewer.get(f"{URL}/{ready.id}")).status_code == 200
    assert (await viewer.get(f"{URL}/{ready.id}/preview")).content == SAMPLE
    body = {"name": "N", "format": "pptx", "size_bytes": 10}
    assert (await viewer.post(URL + "/uploads", json=body)).status_code == 403
    assert (await viewer.post(URL, json={"template_id": ready.id})).status_code == 403
    assert (await viewer.request("DELETE", f"{URL}/{ready.id}")).status_code == 403
    assert (await viewer.get(f"{URL}/{ready.id}")).json()["state"] == "ready"  # still there


async def test_another_project_or_tenant_sees_nothing(
    ctx: ServerContext, who: dict[str, Caller]
) -> None:
    ready = await _ready(ctx, who["editor"])
    pending = await _ticket(who["editor"])
    for name in ("retail", "outsider"):
        other = who[name]
        assert [t["id"] for t in (await other.get(URL)).json()] == ["light", "midnight"], name
        assert (await other.get(f"{URL}/{ready.id}")).status_code == 404
        assert (await other.get(f"{URL}/{ready.id}/preview")).status_code == 404
        assert (await other.request("DELETE", f"{URL}/{ready.id}")).status_code == 404
        r = await other.post(URL, json={"template_id": pending.template_id})
        assert r.status_code == 404, r.text
        assert ready.id not in r.text and "growth" not in r.text  # nothing leaked
    assert (await who["editor"].get(f"{URL}/{ready.id}")).status_code == 200


async def test_clients_reach_no_report_route(ctx: ServerContext, who: dict[str, Caller]) -> None:
    ready = await _ready(ctx, who["editor"])
    client = who["client"]
    assert not {e.operation_id for e in V023_ENDPOINTS} & CLIENT_OPERATIONS
    for method, url, body in (
        ("GET", URL, None),
        ("GET", f"{URL}/{ready.id}", None),
        ("GET", f"{URL}/{ready.id}/preview", None),
        ("POST", URL + "/uploads", {"name": "N", "format": "pptx", "size_bytes": 10}),
        ("POST", URL, {"template_id": ready.id}),
        ("DELETE", f"{URL}/{ready.id}", None),
    ):
        r = await client.request(method, url, json=body)
        assert r.status_code in (403, 404), (method, url, r.status_code)
        assert b"the sample report" not in r.content


@pytest.mark.parametrize("decl", V023_ENDPOINTS, ids=lambda e: e.operation_id)
async def test_no_route_answers_without_a_member_session(
    ctx: ServerContext, client: httpx.AsyncClient, decl: Any
) -> None:
    """No credentials, a share-link session header or a made-up bearer token: ``401`` on
    every one of the nine routes (a dashboard read token is refused on every resolved route
    by ``test_dashboard_token_routes``, which is driven by the route table)."""
    values = {"template_id": "rtp_" + "0" * 26, "report_id": "rpt_" + "0" * 26,
              "model_id": "mdl_" + "0" * 26, "version": "1"}  # fmt: skip
    path = decl.path
    for key, value in values.items():
        path = path.replace("{" + key + "}", value)
    for headers in (
        {},
        {SHARE_SESSION_HEADER: "shs_" + "a" * 40},
        {"Authorization": "Bearer mpd_not_a_token"},
    ):
        r = await client.request(decl.method, path, json={}, headers=headers)
        assert r.status_code == 401, (decl.operation_id, headers, r.status_code, r.text)


# ---------------------------------------------------------------------- migration 0025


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


def test_downgrade_below_0025_refuses_while_report_rows_exist(scratch_db: str) -> None:
    """0025 is the single head. Stepping below it refuses, naming the counts, while a report
    template or a report export exists (their files would be left with nothing that names
    them); once the rows are gone it drops both tables, and upgrading restores them."""
    script = ScriptDirectory.from_config(alembic_config(scratch_db))
    assert script.get_heads() == ["0026_assistant"]  # v0.24 follows 0025
    before = script.get_revision("0025_reports").down_revision
    assert before == "0024_dashboard_chat"
    upgrade(scratch_db)
    tables = {"report_templates", "report_exports"}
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
            "INSERT INTO report_templates (id, tenant_id, project_id, name, format, state, "
            "size_bytes, pdf, bucket, object_name, upload, upload_expires_at) VALUES ('rtp_1', "
            "'t1', 'p1', 'n', 'pptx', 'refused', 10, '{}', 'b', 'o', '{}', now())",
            "DELETE FROM report_templates",
            "1 report templates",
        ),
        (
            "INSERT INTO report_exports (id, tenant_id, project_id, model_id, model_name, "
            "model_version_id, version, format, template_kind, template_ref, request_hash, "
            "state, run_id, filename, expires_at) VALUES ('rpt_1', 't1', 'p1', 'mdl_1', 'm', "
            "'mv_1', 1, 'pdf', 'builtin', 'light', 'sha256:x', 'failed', 'run_1', 'f.pdf', now())",
            "DELETE FROM report_exports",
            "1 report exports",
        ),
    ]
    for insert, remove, message in seeds:
        with psycopg.connect(scratch_db, autocommit=True) as conn:
            conn.execute(insert)
        with pytest.raises(Exception, match=message):
            downgrade(scratch_db, before)
        assert tables <= _tables(scratch_db)
        with psycopg.connect(scratch_db, autocommit=True) as conn:
            conn.execute(remove)
    # the checks of the tables back the contract
    with psycopg.connect(scratch_db, autocommit=True) as conn:
        for bad in (
            seeds[0][0].replace("'refused'", "'ready'"),  # ready without a checked copy
            seeds[0][0].replace("'pptx'", "'docx'"),
            seeds[1][0].replace("'failed'", "'ready'"),  # ready without a file
            seeds[1][0].replace("'builtin'", "'other'"),
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(bad)
    downgrade(scratch_db, before)
    assert not tables & _tables(scratch_db)
    upgrade(scratch_db)
    assert tables <= _tables(scratch_db)


# ----------------------------------------------------------------- existing behaviour kept


def test_earlier_run_kinds_keep_their_rules() -> None:
    assert {RunKind.INGEST, RunKind.INSPECT, RunKind.DESCRIBE} <= _NO_OVERLAY_KINDS
    assert RunKind.FIT not in _NO_OVERLAY_KINDS and RunKind.SCORE not in _NO_OVERLAY_KINDS
    assert {"describe", "plugin_inspect", "plugin_describe"} <= _NO_RUN_EVENTS
    assert not {"fit", "score", "ingest", "render", "inspect"} & _NO_RUN_EVENTS
    assert {RunKind.TEMPLATE_CHECK, RunKind.REPORT} <= _NO_OVERLAY_KINDS
    assert {"template_check", "report"} <= _NO_RUN_EVENTS
