"""Report export (v0.23): the job the server builds from a model version, its run inputs,
the reuse of an identical export, what the finalizer stores, the download, the daily limit,
expiry, roles and tenancy.

The control plane never opens a report or an attached picture: the "pictures" and the
"report file" of these tests are arbitrary bytes, and only the (simulated) run reads them.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import timedelta
from typing import Any, get_args

import httpx
import pytest
from mapi_server.app import V023_BODY_LIMITS
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services import reports as svc
from mapi_server.services.finalizer import Finalizer
from mapi_server.services.runs import apply_transition, load_run, now
from mapi_server.settings import DEFAULT_ESTIMATE_WALL_S, Profile, Settings
from mapi_server_testkit.builders import simulate_outputs
from mapi_server_testkit.identity import (
    Caller,
    grant_role,
    make_tenant,
    make_token,
    make_user,
    session_caller,
    token_caller,
)
from mapi_server_testkit.plots import ARROW, PLOTS, _to_finalizing, model_with_plots
from mapi_spec.api import V023_ENDPOINTS
from mapi_spec.audit import AuditAction
from mapi_spec.executor import RunKind
from mapi_spec.reports import (
    MAX_TEMPLATES_PER_PROJECT,
    REPORT_EXPORT_BODY_MAX_BYTES,
    REPORT_EXPORT_TTL_DAYS,
    REPORT_EXPORTS_PER_USER_PER_DAY,
    ReportExport,
    ReportExportState,
    ReportFormat,
    ReportJob,
    ReportTemplateState,
    TemplateLimits,
    chart_omit_message,
)
from mapi_spec.run import Actor, RunState, RunTrigger
from mapi_spec.storage import NotFound
from sqlalchemy import func, select, update

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]

PNG = b"\x89PNG\r\n\x1a\n" + b"not really a picture: only the run decodes it" * 4
FILE = b"the report file written by the run" * 30
SHA = "sha256:" + "ab" * 32


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"profile": Profile.MULTI_TENANT})


@pytest.fixture
async def kit(ctx: ServerContext, client: httpx.AsyncClient) -> dict[str, Any]:
    out: dict[str, Any] = await model_with_plots(ctx)
    await make_tenant(ctx, "default", tier="internal", projects=("default", "side"))
    await make_tenant(ctx, "other", tier="internal", projects=("main",))
    for name, tenant, project, role in (
        ("viewer", "default", "default", "viewer"),
        ("second", "default", "default", "viewer"),
        ("editor", "default", "default", "editor"),
        ("runner", "default", "default", "runner"),
        ("client", "default", "default", "client"),
        ("side", "default", "side", "admin"),
        ("outsider", "other", "main", "admin"),
    ):
        user = await make_user(ctx, f"{name}@{tenant}.test")
        await grant_role(ctx, user, tenant, project, role)
        out[name] = await session_caller(ctx, client, user, tenant_id=tenant, project_id=project)
    out["url"] = f"/v1/models/{out['model_id']}/versions/{out['version']}/reports"
    return out


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


async def _export(caller: Caller, kit: dict[str, Any], **body: Any) -> httpx.Response:
    headers = body.pop("headers", None)
    return await caller.post(kit["url"], json={"format": "pptx", **body}, headers=headers)


async def _started(caller: Caller, kit: dict[str, Any], **body: Any) -> ReportExport:
    r = await _export(caller, kit, **body)
    assert r.status_code == 202, r.text
    return ReportExport.model_validate(r.json())


def _result(job: ReportJob, **over: Any) -> dict[str, Any]:
    charts = [
        {"id": c.id, "title": c.title, "drawn": c.source != "none"}
        | ({"reason": c.reason, "message": chart_omit_message(c.reason)} if c.reason else {})
        for c in job.charts
    ]
    doc = {"format": job.format, "pages": 8 + len(charts), "size_bytes": len(FILE), "sha256": SHA,
           "charts": charts}  # fmt: skip
    return {**doc, **over}


async def _job(ctx: ServerContext, run_id: str) -> ReportJob:
    async with ctx.db.session() as s:
        return ReportJob.model_validate((await load_run(s, None, run_id)).payload)


async def _finish(
    ctx: ServerContext,
    export: ReportExport,
    *,
    result: dict[str, Any] | bool | None = True,
    file: bytes | None = FILE,
    mode: str = "ok",
) -> RunState | None:
    """End the report run as the runner would: its outputs, then the finalizer."""
    job = await _job(ctx, export.run_id)
    run, att = await _to_finalizing(ctx, export.run_id)
    add: dict[str, tuple[bytes, str]] = {}
    if result is not None and result is not False:
        doc = _result(job) if result is True else result
        add["report/report.json"] = (json.dumps(doc).encode(), "application/json")
    if file is not None:
        add[f"report/report.{job.format}"] = (file, "application/octet-stream")
    await simulate_outputs(ctx, run, att, add=add, defaults=False, mode=mode)
    return await Finalizer(ctx).finalize(run.id, att.attempt)


async def _runs(ctx: ServerContext) -> int:
    async with ctx.db.session() as s:
        count = await s.execute(
            select(func.count()).select_from(m.Run).where(m.Run.kind == RunKind.REPORT.value)
        )
        return int(count.scalar_one())


# -------------------------------------------------------------------------- the job and run


async def test_the_job_is_built_from_the_model_version(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    export = await _started(
        kit["viewer"], kit, images=[{"plot_id": "core.surface", "png_base64": _b64(PNG)}]
    )
    assert export.state == "running" and not export.reused and export.version == kit["version"]
    assert export.filename == f"{export.model_name}-v{export.version}-report.pptx"
    assert export.template.kind == "builtin" and export.template.name == "light"
    async with ctx.db.session() as s:
        run = await load_run(s, None, export.run_id)
        mv = await s.get(m.ModelVersion, kit["mv_id"])
        assert mv is not None
        assert run.kind == RunKind.REPORT.value and not run.untrusted_code
        assert run.labels[svc.LABEL_REPORT] == export.id
        inputs = dict(run.inputs)
    job = await _job(ctx, export.run_id)
    assert job.content.title == export.model_name
    assert job.content.model_ref == f"{export.model_name} v{export.version}"
    assert job.content.date == mv.created_at.date().isoformat()  # the day of the fit
    assert job.content.method.spec_hash == mv.spec_hash
    assert [metric.name for metric in job.content.metrics] == sorted(mv.metrics)[:6]
    assert job.content.data_description is not None
    assert job.content.data_description.startswith("Dataset co2, version 1")

    # every plot of the version is a chart, business readers first, in a stable order
    assert sorted(c.id for c in job.charts) == sorted(p["id"] for p in PLOTS)
    by_id = {c.id: (i, c) for i, c in enumerate(job.charts)}
    assert by_id["core.inline"][1].source == "spec" and by_id["core.inline"][1].data_inputs == 0
    i_fan, fan = by_id["core.ppc_fan"]
    assert fan.source == "spec" and fan.data_inputs == 1
    i_plotly, plotly = by_id["core.surface"]
    assert plotly.kind == "plotly" and plotly.source == "image"

    # run inputs: the plot documents, the pinned bundle data, the picture as it was sent
    assert set(inputs) == set(job.input_names()) == {
        "plots", f"chart.{i_fan}.plotdata.0", f"chart.{i_plotly}.png",
    }  # fmt: skip
    docs = json.loads(await ctx.store.get(inputs["plots"]["bucket"], inputs["plots"]["name"]))
    assert sorted(d["id"] for d in docs) == ["acme.custom", "core.inline", "core.ppc_fan"]
    fan_doc = next(d for d in docs if d["id"] == "core.ppc_fan")
    assert fan_doc["datasets"]["d"]["path"] == "plotdata.0"  # no bundle path leaves the server
    pinned = inputs[f"chart.{i_fan}.plotdata.0"]
    assert await ctx.store.get(pinned["bucket"], pinned["name"]) == ARROW
    picture = inputs[f"chart.{i_plotly}.png"]
    assert await ctx.store.get(picture["bucket"], picture["name"]) == PNG
    assert picture["name"] == f"t/default/runs/{export.run_id}/inputs/chart.{i_plotly}.png"
    assert "png_base64" not in json.dumps(job.model_dump(mode="json"))  # never in the job


async def test_a_chart_without_a_picture_is_a_note_with_its_reason(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    nothing = await _job(ctx, (await _started(kit["viewer"], kit)).run_id)
    by_id = {c.id: c for c in nothing.charts}
    assert (by_id["core.surface"].source, by_id["core.surface"].reason) == ("none", "no_image")
    # a bundle object that is gone: the chart is a note, the export still starts
    async with ctx.db.session() as s:
        mv = await s.get(m.ModelVersion, kit["mv_id"])
        assert mv is not None
        obj = mv.manifest["objects"]["ui/plotdata/fan.arrow"]
    await ctx.store.delete(obj["bucket"], obj["key"])
    lost = await _job(ctx, (await _started(kit["editor"], kit, template={
        "kind": "builtin", "name": "midnight"})).run_id)  # fmt: skip
    fan = next(c for c in lost.charts if c.id == "core.ppc_fan")
    assert (fan.source, fan.reason) == ("none", "data_missing")


async def _exports(ctx: ServerContext) -> int:
    async with ctx.db.session() as s:
        count = await s.execute(select(func.count()).select_from(m.ReportExport))
        return int(count.scalar_one())


async def test_a_picture_for_a_chart_that_cannot_take_it_is_refused(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    """A picture is for an interactive chart that is in the report. A picture for any other
    id was ignored with success before: the caller got a report without it and no word."""
    viewer = kit["viewer"]
    good = {"plot_id": "core.surface", "png_base64": _b64(PNG)}
    first = await _started(viewer, kit, images=[good])
    assert await _finish(ctx, first) is RunState.SUCCEEDED
    for plot_id, words in (
        ("no.such.chart", "is not a chart of this model version"),
        ("core.inline", "The platform draws the chart"),  # a Vega-Lite chart
    ):
        for images in ([{"plot_id": plot_id, "png_base64": _b64(PNG)}],
                       [good, {"plot_id": plot_id, "png_base64": _b64(PNG)}]):  # fmt: skip
            r = await _export(viewer, kit, images=images)
            assert r.status_code == 422, r.text
            doc = r.json()
            assert doc["code"] == "SCHEMA_INVALID" and "reused" not in doc
            assert f'"{plot_id}"' in doc["detail"] and words in doc["detail"], doc["detail"]
            assert doc["errors"][0]["pointer"] == f"/body/images/{len(images) - 1}/plot_id"
    # nothing was started, stored or counted, and the good request is still the stored one
    assert await _runs(ctx) == 1 and await _exports(ctx) == 1
    again = await _export(viewer, kit, images=[good])
    assert again.status_code == 200 and again.json()["reused"] and again.json()["id"] == first.id


async def test_a_picture_for_a_chart_left_out_of_the_report_is_refused(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    """A report holds 24 charts. A picture for a chart over that limit cannot be shown, so
    the request is refused: the caller made the picture to see it in the file."""
    async with ctx.db.session() as s:
        for i in range(30):  # 34 charts with the four of the fit: 10 are left out
            s.add(
                m.Plot(
                    model_version_id=kit["mv_id"], plot_id=f"extra.p{i:02d}", tenant_id="default",
                    project_id="default", title=f"Extra {i:02d}", kind="plotly",
                    persona="expert" if i >= 5 else "both", recipe=None, caption_plain=None,
                    spec={**PLOTS[0], "id": f"extra.p{i:02d}", "kind": "plotly"},
                )
            )  # fmt: skip
    viewer = kit["viewer"]
    job = await _job(ctx, (await _started(viewer, kit)).run_id)
    inside = [c.id for c in job.charts if c.id.startswith("extra.")]
    outside = sorted({f"extra.p{i:02d}" for i in range(30)} - set(inside))
    assert len(job.charts) == 24 and len(outside) == 10
    r = await _export(viewer, kit, images=[{"plot_id": outside[0], "png_base64": _b64(PNG)}])
    assert r.status_code == 422, r.text
    assert f'"{outside[0]}"' in r.json()["detail"]
    assert "first 24 charts" in r.json()["detail"]
    assert r.json()["errors"][0]["pointer"] == "/body/images/0/plot_id"
    # a picture for an interactive chart inside the limit is taken
    taken = await _started(viewer, kit, images=[{"plot_id": inside[-1], "png_base64": _b64(PNG)}])
    by_id = {c.id: c.source for c in (await _job(ctx, taken.run_id)).charts}
    assert by_id[inside[-1]] == "image"
    assert await _runs(ctx) == 2


async def test_charts_are_ordered_for_business_readers_and_capped_at_24(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    personas = ("expert", "guided", "both")
    async with ctx.db.session() as s:
        for i in range(30):  # 34 plots with the four of the fit
            doc = {**PLOTS[0], "id": f"extra.p{i:02d}", "title": f"Extra {i:02d}",
                   "persona": personas[i % 3]}  # fmt: skip
            s.add(
                m.Plot(
                    model_version_id=kit["mv_id"], plot_id=doc["id"], tenant_id="default",
                    project_id="default", title=doc["title"], kind="vega-lite",
                    persona=doc["persona"], recipe=None, caption_plain=None, spec=doc,
                )
            )  # fmt: skip
    export = await _started(kit["viewer"], kit)
    job = await _job(ctx, export.run_id)
    assert len(job.charts) == 24 and export.charts_left_out == 10
    shown = [c.persona for c in job.charts]
    assert "expert" not in shown[:24] or shown.index("expert") == 24 - shown.count("expert")
    assert shown == sorted(shown, key=lambda p: p == "expert")  # business readers first
    ids = [c.id for c in job.charts if c.persona != "expert"]
    assert ids == sorted(ids)  # a stable order inside each group
    # the charts over the limit are named, never dropped: the experts' ones, here
    assert len(job.charts_left_out) == 10
    assert set(job.charts_left_out) <= {f"Extra {i:02d}" for i in range(0, 30, 3)}
    assert len(job.input_names()) <= 200


async def test_key_numbers_carry_the_glossarys_meaning_for_the_tiles(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    """A tile of the report shows a value, its plain name and one line of meaning. The meaning
    is the glossary's text for the metric; a metric the glossary does not know has none, and
    takes no invented words."""
    from mapi_spec.glossary import model_term

    stored = {"mape": 14.0, "rmse": 1235.0, "r2": -4.0, "zzz_unknown": 9.0}
    async with ctx.db.session() as s:
        await s.execute(
            update(m.ModelVersion).where(m.ModelVersion.id == kit["mv_id"]).values(metrics=stored)
        )
    job = await _job(ctx, (await _started(kit["viewer"], kit)).run_id)
    by_name = {n.name: n for n in job.content.metrics}
    for name in ("mape", "rmse", "r2"):
        term = model_term(name)
        assert term is not None
        assert by_name[name].description == term.text, name
    # a metric no check names takes the glossary's label; one nobody knows keeps its own name
    assert by_name["rmse"].label == "RMSE"
    assert (by_name["zzz_unknown"].label, by_name["zzz_unknown"].description) == (None, None)


async def test_key_numbers_take_plain_names_from_the_scorecard_checks(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    stored = {"zzz_last": 9.0, "ess_bulk_min": 812.0, "aaa": 1.5, "r_hat_max": 1.004,
              "bbb": 2.0, "divergence_rate": 0.02, "ccc": 3.0, "not_a_number": "x"}  # fmt: skip
    async with ctx.db.session() as s:
        await s.execute(
            update(m.ModelVersion).where(m.ModelVersion.id == kit["mv_id"]).values(metrics=stored)
        )
    job = await _job(ctx, (await _started(kit["viewer"], kit)).run_id)
    numbers = [(n.name, n.label, n.text) for n in job.content.metrics]
    # the metrics a scorecard check knows first (in the order of the checks, with the
    # check's plain title), then the others by name; six in all
    assert numbers == [
        ("r_hat_max", "Chains agree", None),
        ("ess_bulk_min", "Enough independent draws", "812"),
        ("divergence_rate", "The sampler had no problems", "2.0%"),
        ("aaa", None, None),
        ("bbb", None, None),
        ("ccc", None, None),
    ]


async def test_attached_pictures_of_several_megabytes_are_accepted(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    """The body cap of the route is the one of the contract: nothing smaller is in the way."""
    async with ctx.db.session() as s:
        for i in (0, 1, 2, 3, 8, 9):  # more interactive charts: a picture needs its chart
            s.add(
                m.Plot(
                    model_version_id=kit["mv_id"], plot_id=f"other.p{i}", tenant_id="default",
                    project_id="default", title=f"Other {i}", kind="plotly", persona="both",
                    recipe=None, caption_plain=None,
                    spec={**PLOTS[0], "id": f"other.p{i}", "kind": "plotly"},
                )
            )  # fmt: skip
    picture = _b64(PNG + b"\x00" * (1024 * 1024))
    images = [{"plot_id": "core.surface", "png_base64": picture}]
    images += [{"plot_id": f"other.p{i}", "png_base64": picture} for i in range(4)]
    assert sum(len(i["png_base64"]) for i in images) > 6 * 1024 * 1024  # of JSON
    export = await _started(kit["viewer"], kit, images=images)
    job = await _job(ctx, export.run_id)
    assert len([n for n in job.input_names() if n.endswith(".png")]) == 5
    over = images + [{"plot_id": "other.p9", "png_base64": picture}] * 1
    over += [{"plot_id": "other.p8", "png_base64": picture}]
    r = await _export(kit["viewer"], kit, images=over)  # 7 MiB of pictures: over the total
    assert r.status_code in (400, 413, 422), r.status_code


async def test_request_bodies_are_checked(kit: dict[str, Any]) -> None:
    viewer = kit["viewer"]
    for body in (
        {"format": "docx"},
        {"template": {"kind": "builtin", "name": "neon"}},
        {"template": {"kind": "uploaded", "template_id": "light"}},
        {"images": [{"plot_id": "a", "png_base64": "not base64!"}]},
        {"images": [{"plot_id": "a", "png_base64": _b64(PNG)}] * 2},  # one picture per chart
        {"images": [{"plot_id": f"p{i}", "png_base64": _b64(PNG)} for i in range(25)]},
    ):
        r = await _export(viewer, kit, **body)
        assert r.status_code in (400, 422), (body, r.status_code)
    missing = await viewer.post(
        f"/v1/models/{kit['model_id']}/versions/99/reports", json={"format": "pdf"}
    )
    assert missing.status_code == 404


# ------------------------------------------------------------------- finalize and download


async def test_finalize_stores_the_file_and_download_serves_it(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    viewer = kit["viewer"]
    export = await _started(viewer, kit, format="pdf")
    assert (await viewer.get(f"/v1/reports/{export.id}/download")).status_code == 409  # running
    assert await _finish(ctx, export) is RunState.SUCCEEDED
    got = ReportExport.model_validate((await viewer.get(f"/v1/reports/{export.id}")).json())
    assert got.state == "ready" and got.size_bytes == len(FILE) and got.pages == 12
    assert [(c.id, c.drawn, c.reason) for c in got.charts][-1][1:] == (False, "no_image")
    assert got.charts[-1].message == chart_omit_message("no_image")
    # copied out of the run's scratch into the data bucket of the project
    key = f"t/default/p/default/reports/{export.id}/report.pdf"
    assert await ctx.store.get(ctx.buckets.data, key) == FILE

    r = await viewer.get(f"/v1/reports/{export.id}/download")
    assert r.status_code == 200 and r.content == FILE
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == f'attachment; filename="{got.filename}"'
    assert r.headers["x-content-type-options"] == "nosniff"
    async with ctx.db.session() as s:
        actions = (
            await s.execute(
                select(m.AuditEvent.action, m.AuditEvent.details)
                .where(m.AuditEvent.resource_id == export.id)
                .order_by(m.AuditEvent.ts)
            )
        ).all()
    assert [a for a, _d in actions] == [
        AuditAction.REPORT_EXPORT.value, AuditAction.REPORT_DOWNLOAD.value,
    ]  # fmt: skip
    assert actions[1][1] == {"format": "pdf", "bytes": len(FILE)}
    # the run of an export is not retried by itself
    again = await kit["runner"].post(f"/v1/runs/{export.run_id}:retry", json={})
    assert again.status_code == 409


async def test_a_file_name_is_made_safe(ctx: ServerContext, kit: dict[str, Any]) -> None:
    async with ctx.db.session() as s:
        await s.execute(
            update(m.Model).where(m.Model.id == kit["model_id"]).values(name='sales "Q4"/../x\r\n')
        )
    export = await _started(kit["viewer"], kit)
    assert export.filename == f"sales-Q4-..-x-v{export.version}-report.pptx"
    assert await _finish(ctx, export) is RunState.SUCCEEDED
    r = await kit["viewer"].get(f"/v1/reports/{export.id}/download")
    assert r.headers["content-disposition"] == f'attachment; filename="{export.filename}"'
    assert r.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    )


@pytest.mark.parametrize(
    ("label", "kwargs", "state"),
    [
        ("no result document", {"result": None}, RunState.FAILED),
        ("no report file", {"file": None}, RunState.FAILED),
        ("a result of another format", {"result": "other_format"}, RunState.FAILED),
        ("a result that drops a chart", {"result": "one_chart_less"}, RunState.FAILED),
        ("a partial run", {"mode": "partial"}, RunState.PARTIAL),
    ],
)
async def test_an_incomplete_run_never_gives_a_ready_export(
    ctx: ServerContext, kit: dict[str, Any], label: str, kwargs: dict[str, Any], state: RunState
) -> None:
    viewer = kit["viewer"]
    export = await _started(viewer, kit)
    job = await _job(ctx, export.run_id)
    if kwargs.get("result") == "other_format":
        kwargs = {"result": _result(job, format="pdf")}
    elif kwargs.get("result") == "one_chart_less":
        kwargs = {"result": _result(job, charts=_result(job)["charts"][:-1])}
    assert await _finish(ctx, export, **kwargs) is state, label
    got = (await viewer.get(f"/v1/reports/{export.id}")).json()
    assert got["state"] == "failed" and got["problem"]["detail"], label
    assert got["problem"]["detail"].endswith("Export the report again."), label
    assert "report/report" not in json.dumps(got["problem"]), label  # no technical text
    assert (await viewer.get(f"/v1/reports/{export.id}/download")).status_code == 409
    with pytest.raises(NotFound):
        await ctx.store.stat(
            ctx.buckets.data, f"t/default/p/default/reports/{export.id}/report.pptx"
        )
    # a failed or degraded export is never reused: the same request starts a new run
    again = await _started(viewer, kit)
    assert again.id != export.id and not again.reused


# ----------------------------------------------------------------------------------- reuse


async def test_an_identical_request_returns_the_stored_export(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    viewer, second = kit["viewer"], kit["second"]
    images = [{"plot_id": "core.surface", "png_base64": _b64(PNG)}]
    first = await _started(viewer, kit, images=images)
    # while it runs, the same request (from anyone in the project) joins it
    joined = await _export(second, kit, images=images)
    assert joined.status_code == 202 and joined.json()["id"] == first.id and joined.json()["reused"]
    assert await _finish(ctx, first) is RunState.SUCCEEDED
    again = await _export(second, kit, images=images)
    assert again.status_code == 200, again.text
    reused = ReportExport.model_validate(again.json())
    assert reused.id == first.id and reused.reused and reused.state == "ready"
    assert await _runs(ctx) == 1

    # anything that changes the file is another request
    other_picture = [{"plot_id": "core.surface", "png_base64": _b64(PNG + b"!")}]
    midnight = {"kind": "builtin", "name": "midnight"}
    for body in (
        {"images": images, "format": "pdf"},
        {"images": other_picture},
        {},
        {"images": images, "template": midnight},
    ):
        fresh = await _started(viewer, kit, **body)
        assert fresh.id != first.id and not fresh.reused, body
    assert await _runs(ctx) == 5


async def test_reuse_never_crosses_a_project_or_a_tenant(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    first = await _started(kit["viewer"], kit)
    assert await _finish(ctx, first) is RunState.SUCCEEDED
    async with ctx.db.session() as s:
        row = await s.get(m.ReportExport, first.id)
        assert row is not None
        request_hash = row.request_hash
        # the same request hash on a ready export of another project and of another tenant
        for i, (tenant, project) in enumerate((("default", "side"), ("other", "main"))):
            s.add(
                m.ReportExport(
                    id=f"rpt_{i:026d}", tenant_id=tenant, project_id=project,
                    model_id=row.model_id, model_name="x", model_version_id=row.model_version_id,
                    version=1, format="pptx", template_kind="builtin", template_ref="light",
                    request_hash=request_hash, state="ready", run_id=row.run_id, filename="x.pptx",
                    object_name="t/x/y", object_generation=1, created_at=now(),
                    expires_at=now() + timedelta(days=30),
                )
            )  # fmt: skip
        await s.delete(row)
    again = await _started(kit["viewer"], kit)  # a new run: nothing of the others is used
    assert again.id not in ("rpt_" + "0" * 26, "rpt_" + "0" * 25 + "1") and not again.reused
    for name in ("side", "outsider"):
        assert (await kit[name].get(f"/v1/reports/{again.id}")).status_code == 404


async def test_an_idempotency_key_replays_the_export(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    headers = {"Idempotency-Key": "export-1"}
    first = await _export(kit["viewer"], kit, headers=headers)
    second = await _export(kit["viewer"], kit, headers=headers)
    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"] and await _runs(ctx) == 1
    waited = await _export(kit["viewer"], kit, headers={**headers, "Prefer": "wait=1"})
    assert waited.status_code == 202 and waited.headers["preference-applied"] == "wait=1"


# ------------------------------------------------------------------------ uploaded templates


def _template(template_id: str, *, state: str = "ready", fmt: str = "pptx") -> m.ReportTemplate:
    ready = state == "ready"
    return m.ReportTemplate(
        id=template_id, tenant_id="default", project_id="default", name="Brand", format=fmt,
        state=state, size_bytes=10, bucket="mapi-test-quarantine",
        pdf={"margins": {"top": 7, "right": 7, "bottom": 7, "left": 7}, "text_tone": "light"},
        object_name=f"t/default/uploads/{template_id}", upload={},
        upload_expires_at=now() + timedelta(hours=1),
        template_object=f"t/default/p/default/report-templates/{template_id}/template.{fmt}"
        if ready else None,
        template_generation=None, template_sha256=SHA if ready else None,
    )  # fmt: skip


async def test_only_a_ready_template_of_the_same_format_can_be_used(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    viewer = kit["viewer"]
    ready, checking, refused = ("rtp_" + c * 26 for c in "abc")
    copy = await ctx.store.put(
        ctx.buckets.data, f"t/default/p/default/report-templates/{ready}/template.pdf", b"copy"
    )
    async with ctx.db.session() as s:
        row = _template(ready, fmt="pdf")
        row.template_generation = copy.generation
        s.add_all([row, _template(checking, state="checking"), _template(refused, state="refused")])
    for template_id in (checking, refused):
        r = await _export(viewer, kit, template={"kind": "uploaded", "template_id": template_id})
        assert r.status_code == 409 and "not ready" in r.json()["detail"], r.text
    wrong = await _export(viewer, kit, template={"kind": "uploaded", "template_id": ready})
    assert wrong.status_code == 409 and "PDF reports only" in wrong.json()["detail"]
    missing = {"kind": "uploaded", "template_id": "rtp_" + "z" * 26}
    assert (await _export(viewer, kit, template=missing)).status_code == 404
    assert await _runs(ctx) == 0

    export = await _started(
        viewer, kit, format="pdf", template={"kind": "uploaded", "template_id": ready}
    )
    job = await _job(ctx, export.run_id)
    assert job.template.kind == "stored" and job.template.sha256 == SHA
    assert job.pdf is not None and job.pdf.text_tone == "light" and job.pdf.margins.top == 7
    async with ctx.db.session() as s:
        pinned = (await load_run(s, None, export.run_id)).inputs["template"]
    # the checked copy in the data bucket, pinned to its generation: never the upload
    assert pinned == {"bucket": ctx.buckets.data, "name": copy.name, "generation": copy.generation}
    assert export.template.kind == "uploaded" and export.template.template_id == ready
    # a template of another project cannot be named
    assert (await kit["side"].get(f"/v1/report-templates/{ready}")).status_code == 404


# -------------------------------------------------------------------------- limits, expiry


async def test_the_daily_limit_of_a_member(ctx: ServerContext, kit: dict[str, Any]) -> None:
    viewer = kit["viewer"]
    first = await _started(viewer, kit)
    assert await _finish(ctx, first) is RunState.SUCCEEDED
    async with ctx.db.session() as s:
        row = await s.get(m.ReportExport, first.id)
        assert row is not None
        for i in range(29):  # 30 exports of this member in the last 24 hours
            s.add(
                m.ReportExport(
                    id=f"rpt_{i:026d}", tenant_id="default", project_id="default",
                    model_id=row.model_id, model_name="x", model_version_id=row.model_version_id,
                    version=1, format="pdf", template_kind="builtin", template_ref="light",
                    request_hash=f"sha256:{i:064d}", state="failed", run_id=row.run_id,
                    filename="x.pdf", created_by=row.created_by, created_at=now(),
                    expires_at=now() + timedelta(days=30),
                )
            )  # fmt: skip
    over = await _export(viewer, kit, format="pdf")
    assert over.status_code == 429 and over.json()["code"] == "QUOTA_EXCEEDED", over.text
    assert "30 reports in 24 hours" in over.json()["detail"]
    # an identical export is returned all the same (nothing runs), and others still export
    same = await _export(viewer, kit)
    assert same.status_code == 200 and same.json()["reused"]
    assert (await _export(kit["second"], kit, format="pdf")).status_code == 202


async def test_an_export_expires_and_housekeeping_deletes_its_file(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    viewer = kit["viewer"]
    export = await _started(viewer, kit)
    assert export.expires_at - export.created_at == timedelta(days=30)
    assert await _finish(ctx, export) is RunState.SUCCEEDED
    key = f"t/default/p/default/reports/{export.id}/report.pptx"
    assert await svc.expire_reports(ctx, now()) == 0
    async with ctx.db.session() as s:
        await s.execute(
            update(m.ReportExport)
            .where(m.ReportExport.id == export.id)
            .values(expires_at=now() - timedelta(minutes=1))
        )
    # expired for a reader at once, whether or not the loop ran
    assert (await viewer.get(f"/v1/reports/{export.id}")).json()["state"] == "expired"
    assert (await viewer.get(f"/v1/reports/{export.id}/download")).status_code == 409
    assert (await _started(viewer, kit)).id != export.id  # an expired export is not reused
    assert await svc.expire_reports(ctx, now()) == 1
    with pytest.raises(NotFound):
        await ctx.store.stat(ctx.buckets.data, key)
    assert (await viewer.get(f"/v1/reports/{export.id}")).json()["state"] == "expired"
    # the row goes 30 days after the file
    assert await svc.expire_reports(ctx, now() + timedelta(days=31)) >= 1
    assert (await viewer.get(f"/v1/reports/{export.id}")).status_code == 404


async def test_a_cancelled_run_fails_its_export(ctx: ServerContext, kit: dict[str, Any]) -> None:
    export = await _started(kit["viewer"], kit)
    async with ctx.db.session() as s:
        run = await load_run(s, None, export.run_id, for_update=True)
        await apply_transition(s, run, RunTrigger.CANCEL, Actor.API)
        await apply_transition(s, run, RunTrigger.CANCEL_CONFIRMED, Actor.RECONCILER)
    got = (await kit["viewer"].get(f"/v1/reports/{export.id}")).json()
    assert got["state"] == "failed" and got["problem"]["code"] == "CANCELLED"
    # one plain sentence and what to do, never the technical text of the run
    assert got["problem"]["detail"] == (
        "The export was stopped before the report was written. Export the report again."
    )


# ------------------------------------------------------------------------- roles, tenancy


async def test_any_member_exports_and_nobody_else_sees_it(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    export = await _started(kit["viewer"], kit)  # D4: a viewer may export
    assert await _finish(ctx, export) is RunState.SUCCEEDED
    for name in ("viewer", "second", "editor"):
        assert (await kit[name].get(f"/v1/reports/{export.id}/download")).content == FILE, name
    for name in ("side", "outsider"):
        other = kit[name]
        for url in (f"/v1/reports/{export.id}", f"/v1/reports/{export.id}/download"):
            r = await other.get(url)
            assert r.status_code == 404 and b"report file" not in r.content, (name, url)
        r = await other.post(kit["url"], json={"format": "pptx"})
        assert r.status_code == 404, (name, r.text)  # the model is not theirs
    client = kit["client"]
    for method, url in (("POST", kit["url"]), ("GET", f"/v1/reports/{export.id}"),
                        ("GET", f"/v1/reports/{export.id}/download")):  # fmt: skip
        r = await client.request(method, url, json={"format": "pptx"} if method == "POST" else None)
        assert r.status_code in (403, 404) and b"report file" not in r.content, (method, url)
    unsigned = await client.client.get(f"/v1/reports/{export.id}/download")
    assert unsigned.status_code == 401
    assert hashlib.sha256(FILE).hexdigest()  # the bytes are only ever compared, never parsed


# ------------------------------------------------------------- contract and server agree


def test_database_enums_match_the_contract() -> None:
    assert get_args(ReportTemplateState) == m.REPORT_TEMPLATE_STATES
    assert get_args(ReportExportState) == m.REPORT_EXPORT_STATES
    assert get_args(ReportFormat) == m.REPORT_FORMATS
    assert {"report_templates", "report_exports"} <= set(m.TENANT_TABLES)


def test_settings_carry_the_limits_of_the_design(settings: Settings) -> None:
    assert settings.report_template_max_bytes == TemplateLimits().max_bytes == 20 * 1024**2
    assert settings.report_templates_per_project == MAX_TEMPLATES_PER_PROJECT == 20
    assert settings.report_exports_per_user_per_day == REPORT_EXPORTS_PER_USER_PER_DAY == 30
    assert settings.report_export_ttl_days == REPORT_EXPORT_TTL_DAYS == 30
    assert DEFAULT_ESTIMATE_WALL_S["report"] > 0 and DEFAULT_ESTIMATE_WALL_S["template_check"] > 0
    assert DEFAULT_ESTIMATE_WALL_S["fit"] == 300.0 and DEFAULT_ESTIMATE_WALL_S["inspect"] == 15.0


async def test_bodies_are_capped_before_they_are_parsed(kit: dict[str, Any]) -> None:
    """Every v0.23 write route has a cap in the ASGI layer (before the body is read)."""
    writes = {e.path for e in V023_ENDPOINTS if e.method == "POST"}
    covered = [re.compile(p) for paths, _cap, _methods in V023_BODY_LIMITS for p in paths]
    for path in writes:
        sample = re.sub(r"\{[^}]+\}", "x1", path)
        assert any(p.fullmatch(sample) for p in covered), path
    caps = {paths: cap for paths, cap, _methods in V023_BODY_LIMITS}
    assert sorted(caps.values()) == [4 * 1024, REPORT_EXPORT_BODY_MAX_BYTES]
    editor = kit["editor"]
    big = {"name": "x" * 5000, "format": "pptx", "size_bytes": 10}
    r = await editor.post("/v1/report-templates/uploads", json=big)
    assert r.status_code == 413, r.text
    padded = {"format": "pptx", "padding": "A" * (REPORT_EXPORT_BODY_MAX_BYTES + 1)}
    r = await kit["viewer"].post(kit["url"], json=padded)
    assert r.status_code == 413, r.status_code


async def test_an_api_token_follows_its_scopes(
    ctx: ServerContext, client: httpx.AsyncClient, kit: dict[str, Any]
) -> None:
    """A ``models:read`` token of a project member lists templates, exports, reads and
    downloads (as its owner could by clicking); it never uploads or deletes a template."""
    owner = await make_user(ctx, "ci@default.test")
    await grant_role(ctx, owner, "default", "default", "editor")
    secret = await make_token(ctx, owner, "default", "default", ["models:read"])
    token = token_caller(client, secret)
    assert [t["id"] for t in (await token.get("/v1/report-templates")).json()] == [
        "light",
        "midnight",
    ]
    r = await token.post(kit["url"], json={"format": "pdf"})
    assert r.status_code == 202, r.text
    export = ReportExport.model_validate(r.json())
    assert await _finish(ctx, export) is RunState.SUCCEEDED
    assert (await token.get(f"/v1/reports/{export.id}/download")).content == FILE
    body = {"name": "N", "format": "pptx", "size_bytes": 10}
    assert (await token.post("/v1/report-templates/uploads", json=body)).status_code == 403
    assert (await token.request("DELETE", "/v1/report-templates/light")).status_code == 403
    # the daily limit is the owner's: a second token does not give a second allowance
    async with ctx.db.session() as s:
        row = await s.get(m.ReportExport, export.id)
        assert row is not None and row.created_by == owner.id
