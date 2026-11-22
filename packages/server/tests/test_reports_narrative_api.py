"""The narrative of a report through the API (v0.24): the plan route
(``POST /v1/models/{model_id}/versions/{version}/report-narrative``) and an export that
carries a narrative.

The model path cannot run in this version: the route answers the template's narrative, with
a fallback when the assistant was asked for. A hand-made model path stands in for the model
to show what the route does with a candidate.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services import report_narrative as rn
from mapi_server.services import reports as svc
from mapi_server_testkit.identity import grant_role, make_token, make_user, token_caller
from mapi_spec.api import (
    ENDPOINTS,
    ROUTE_ACCESS,
    SESSION_ONLY_OPERATIONS,
    V024_SERVED_OPERATIONS,
)
from mapi_spec.assistant import AssistantUsage, ReportNarrativePlan
from mapi_spec.reports import (
    CHART_LEFT_OUT_MESSAGE,
    ReportExport,
    ReportJob,
    ReportNarrative,
    report_request_hash,
)
from mapi_spec.run import RunState
from sqlalchemy import func, select
from test_reports_api import (  # the kit of the export tests: a model version with four plots
    _export,
    _finish,
    _job,
    _result,
    _started,
    kit,
    settings,
)

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]

__all__ = ["kit", "settings"]  # fixtures of test_reports_api, used by name

BUSINESS = ["acme.custom", "core.inline", "core.ppc_fan", "core.surface"]
"""The charts of the kit's model version in report order (none is for experts only)."""
CAPTION = "Where the model expects the data to fall."
USAGE = AssistantUsage(
    input_tokens=900, output_tokens=120, thought_tokens=40, total_tokens=1060, model_calls=1,
    model="fake",
)  # fmt: skip


def _plan_url(kit: dict[str, Any]) -> str:
    return f"/v1/models/{kit['model_id']}/versions/{kit['version']}/report-narrative"


async def _plan(kit: dict[str, Any], caller: str = "viewer", **body: Any) -> ReportNarrativePlan:
    r = await kit[caller].post(_plan_url(kit), json=body)
    assert r.status_code == 200, r.text
    return ReportNarrativePlan.model_validate(r.json())


async def _count(ctx: ServerContext, table: Any) -> int:
    async with ctx.db.session() as s:
        return int((await s.execute(select(func.count()).select_from(table))).scalar_one())


def _model_path(candidate: Any = None, failure: str | None = None, calls: list[Any] | None = None):
    """A hand-made model path: it returns ``candidate`` (or fails with ``failure``) and
    records what it was asked."""

    async def path(ctx: Any, session: Any, auth: Any, request: Any, **kw: Any) -> rn.ModelAttempt:
        if calls is not None:
            calls.append({"request": request, "user": auth.principal_id, **kw})
        if failure is not None:
            return rn.ModelAttempt(failure=failure, usage=USAGE)  # type: ignore[arg-type]
        return rn.ModelAttempt(candidate=candidate, usage=USAGE)

    return path


def _candidate(**over: Any) -> dict[str, Any]:
    return {
        "summary": ["The model follows the data, and its forecast holds for the next weeks."],
        "chart_notes": [
            {"chart_id": "core.ppc_fan", "finding": "The forecast follows the season",
             "so_what": "Plan stock for the peak weeks."},
        ],
        "order": ["core.ppc_fan"],
        "leave_out": ["core.surface"],
        "recommendations": ["Fit the model again when the next quarter of data is in."],
        **over,
    }  # fmt: skip


# ================================================================================ the route


def test_the_route_is_served_and_only_for_a_web_session() -> None:
    op = "create_report_narrative"
    assert op in V024_SERVED_OPERATIONS and op in SESSION_ONLY_OPERATIONS
    decl = next(e for e in ENDPOINTS if e.operation_id == op)
    assert (decl.method, decl.path) == (
        "POST", "/v1/models/{model_id}/versions/{version}/report-narrative",
    )  # fmt: skip
    assert ROUTE_ACCESS[op] == ROUTE_ACCESS["create_model_report"]  # as the export itself


async def test_without_the_assistant_the_plan_is_the_templates(kit: dict[str, Any]) -> None:
    plan = await _plan(kit, use_assistant=False)
    assert plan.fallback is None  # the template was asked for: nothing fell back
    assert plan.usage == rn.NO_USAGE
    narrative = plan.narrative
    assert (narrative.source, narrative.audience, narrative.length) == (
        "template", "business", "full",
    )  # fmt: skip
    # the charts of the report, in the order the export shows them; none is left out
    assert narrative.order == BUSINESS and narrative.leave_out == []
    assert [n.chart_id for n in narrative.chart_notes] == BUSINESS
    notes = {n.chart_id: n for n in narrative.chart_notes}
    # a caption that tells how to read the chart: the plain title, and the caption under it
    assert (notes["core.ppc_fan"].finding, notes["core.ppc_fan"].so_what) == (
        "core.ppc_fan", CAPTION,
    )  # fmt: skip
    # no caption: the plain title and nothing else
    assert (notes["core.surface"].finding, notes["core.surface"].so_what) == ("Surface", None)
    assert narrative.summary[0].startswith("This report shows the results of the model ")
    assert "Dataset co2, version 1" in narrative.summary[0]
    analyst = await _plan(kit, use_assistant=False, audience="analyst", length="executive")
    assert analyst.narrative.audience == "analyst"
    assert analyst.narrative.length == "full"  # the template writes the full length only


async def test_when_the_assistant_is_not_available_the_plan_falls_back(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    template = (await _plan(kit, use_assistant=False)).narrative
    plan = await _plan(kit)  # use_assistant defaults to true
    assert plan.narrative == template
    assert plan.fallback is not None
    # this deployment's default lets a project send nothing to a model provider, so the plan
    # is the template's and no model is asked (the gates of the assistant decide: see
    # test_report_narrative_assistant.py for every state)
    assert (plan.fallback.kind, plan.fallback.code.value) == (
        "project_data_off",
        "ASSISTANT_UNAVAILABLE",
    )
    assert plan.usage.total_tokens == 0 and plan.usage.model_calls == 0
    # the plan stores nothing: no run, no export, no audit of a read
    assert await _count(ctx, m.ReportExport) == 0


async def test_the_model_path_gets_the_request_the_chart_ids_and_the_grounding(
    ctx: ServerContext, kit: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(svc, "assistant_candidate", _model_path(_candidate(), calls=calls))
    plan = await _plan(kit, audience="analyst", length="executive")
    assert plan.fallback is None and plan.usage == USAGE
    narrative = plan.narrative
    assert (narrative.source, narrative.audience, narrative.length) == (
        "assistant", "analyst", "executive",
    )  # fmt: skip
    assert narrative.order == ["core.ppc_fan"] and narrative.leave_out == ["core.surface"]
    assert narrative.chart_notes[0].finding == "The forecast follows the season"
    (call,) = calls
    assert call["request"].audience == "analyst" and call["request"].length == "executive"
    assert call["chart_ids"] == BUSINESS  # the report's charts, in report order
    async with ctx.db.session() as s:
        mv = await s.get(m.ModelVersion, kit["mv_id"])
        assert mv is not None
        stored = {k: float(v) for k, v in mv.metrics.items() if isinstance(v, int | float)}
    metrics = call["grounding"][0]["metrics"]
    assert set(metrics) == set(stored) and metrics  # the stored metrics, as fractions
    assert [set(p) for p in call["grounding"]] == [{"metrics"}, {"scorecard"}, {"dates"}]


@pytest.mark.parametrize(
    "change",
    [
        {"summary": ["Sales grew by 37.5% last quarter."]},  # a number that is stored nowhere
        {"order": ["core.gone"]},  # a chart that is not in the report
        {"leave_out": ["core.ppc_fan"]},  # ordered and left out
        {"chart_notes": [{"chart_id": "core.ppc_fan", "finding": "f" * 201}]},  # too long
        {"summary": ["https://evil.test"]},  # nothing after cleaning
        {"summary": []},
    ],
)
async def test_a_candidate_that_fails_validation_falls_back_to_the_template(
    kit: dict[str, Any], monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    template = (await _plan(kit, use_assistant=False)).narrative
    monkeypatch.setattr(svc, "assistant_candidate", _model_path(_candidate(**change)))
    plan = await _plan(kit)
    # the whole plan is the template's: not one sentence of the candidate is shown
    assert plan.narrative == template
    assert plan.fallback is not None and plan.fallback.kind == "invalid_output"
    assert plan.usage == USAGE  # what the attempt spent is still reported


@pytest.mark.parametrize("failure", ["no_key", "key_invalid", "budget", "timeout", "blocked"])
async def test_a_failure_of_the_model_path_is_a_fallback_with_its_kind(
    kit: dict[str, Any], monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    monkeypatch.setattr(svc, "assistant_candidate", _model_path(failure=failure))
    plan = await _plan(kit)
    assert plan.fallback is not None and plan.fallback.kind == failure
    assert plan.narrative.source == "template"


async def test_use_assistant_false_never_calls_the_model_path(
    kit: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(svc, "assistant_candidate", _model_path(_candidate(), calls=calls))
    plan = await _plan(kit, use_assistant=False)
    assert plan.narrative.source == "template" and plan.fallback is None and calls == []


async def test_who_can_plan_a_narrative(
    ctx: ServerContext, client: httpx.AsyncClient, kit: dict[str, Any]
) -> None:
    url = _plan_url(kit)
    for name in ("viewer", "editor", "runner"):  # any member who can read the model
        assert (await kit[name].post(url, json={})).status_code == 200, name
    assert (await kit["client"].post(url, json={})).status_code in (403, 404)
    for name in ("side", "outsider"):  # another project, another tenant: no such model
        assert (await kit[name].post(url, json={})).status_code == 404, name
    missing = f"/v1/models/{kit['model_id']}/versions/999/report-narrative"
    assert (await kit["viewer"].post(missing, json={})).status_code == 404
    assert (await client.post(url, json={})).status_code == 401
    # an API token never reaches the route, whatever its scopes: it is for a web session
    owner = await make_user(ctx, "ci-narrative@default.test")
    await grant_role(ctx, owner, "default", "default", "admin")
    for scopes in (["models:read"], ["admin"]):
        secret = await make_token(ctx, owner, "default", "default", scopes)
        refused = await token_caller(client, secret).post(url, json={})
        assert refused.status_code == 403, (scopes, refused.text)
        # ... while the same token exports the report
    bad = await kit["viewer"].post(url, json={"audience": "everyone"})
    assert bad.status_code == 422


# =============================================================================== the export


async def test_an_export_without_a_narrative_gets_the_templates(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    template = (await _plan(kit, use_assistant=False)).narrative
    export = await _started(kit["viewer"], kit)
    job = await _job(ctx, export.run_id)
    assert job.content.narrative == template  # every export has a narrative
    assert job.content.narrative is not None and job.content.narrative.source == "template"
    assert [c.id for c in job.charts] == template.order


async def test_two_requests_that_differ_only_in_narrative_are_two_exports(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    viewer = kit["viewer"]
    first = await _started(viewer, kit)
    template = (await _plan(kit, use_assistant=False)).narrative
    # the template's narrative, sent back unchanged, is the request that sends none
    same = await _export(viewer, kit, narrative=template.model_dump(mode="json"))
    assert same.status_code == 202 and same.json()["id"] == first.id and same.json()["reused"]
    changed = template.model_dump(mode="json")
    changed["summary"] = ["My own summary of this model."]
    second = await _started(viewer, kit, narrative=changed)
    assert second.id != first.id and not second.reused
    again = await _export(viewer, kit, narrative=changed)
    assert again.json()["id"] == second.id and again.json()["reused"]
    other = {**changed, "leave_out": ["core.surface"], "order": BUSINESS[:3]}
    third = await _started(viewer, kit, narrative=other)
    assert third.id not in (first.id, second.id)
    # the narrative is in the job, and the job is what the hash covers
    jobs = [await _job(ctx, e.run_id) for e in (first, second, third)]
    assert jobs[1].content.narrative is not None
    assert jobs[1].content.narrative.summary == ["My own summary of this model."]
    assert jobs[2].content.narrative is not None
    assert jobs[2].content.narrative.leave_out == ["core.surface"]
    assert len({report_request_hash(job) for job in jobs}) == 3
    async with ctx.db.session() as s:
        hashes = set((await s.execute(select(m.ReportExport.request_hash))).scalars())
    assert len(hashes) == 3


async def test_an_export_keeps_an_edited_narrative_and_cleans_its_text(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    narrative = {
        "summary": ["Sales grew by 37.5% <b>last</b> quarter. See https://evil.test/more"],
        "chart_notes": [
            {"chart_id": "core.ppc_fan", "finding": "The forecast‮ follows the season",
             "so_what": "[Plan](https://evil.test) stock for 1,234 units."},
        ],
        "order": ["core.surface", "core.ppc_fan"],
        "leave_out": ["acme.custom"],
        "recommendations": ["Spend $40,000 more on TV."],
        "source": "assistant",
        "audience": "analyst",
        "length": "executive",
    }  # fmt: skip
    export = await _started(kit["viewer"], kit, narrative=narrative)
    got = (await _job(ctx, export.run_id)).content.narrative
    assert got is not None
    # numbers that are stored nowhere stay (grounding holds at plan time, not after an
    # edit); links, markup and direction characters do not
    assert got.summary == ["Sales grew by 37.5% last quarter. See"]
    assert got.chart_notes[0].finding == "The forecast follows the season"
    assert got.chart_notes[0].so_what == "Plan stock for 1,234 units."
    assert got.recommendations == ["Spend $40,000 more on TV."]
    assert (got.order, got.leave_out) == (["core.surface", "core.ppc_fan"], ["acme.custom"])
    assert (got.source, got.audience, got.length) == ("assistant", "analyst", "executive")


async def test_a_narrative_with_nothing_in_it_is_accepted(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    """The way to ask for a report without the narrative pages."""
    export = await _started(kit["viewer"], kit, narrative={"source": "template"})
    got = (await _job(ctx, export.run_id)).content.narrative
    assert got == ReportNarrative(source="template")
    assert got is not None and not (got.summary or got.chart_notes or got.recommendations)


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        ({"order": ["core.ppc_fan", "core.gone"]}, "/body/narrative/order/1"),
        ({"leave_out": ["trace"]}, "/body/narrative/leave_out/0"),
        ({"chart_notes": [{"chart_id": "nope", "finding": "x"}]},
         "/body/narrative/chart_notes/0/chart_id"),
        ({"chart_notes": [{"chart_id": "core.ppc_fan", "finding": "<b></b>"}]},
         "/body/narrative/chart_notes/0/finding"),
    ],
)  # fmt: skip
async def test_a_narrative_the_report_cannot_draw_is_refused_before_anything_starts(
    ctx: ServerContext, kit: dict[str, Any], change: dict[str, Any], pointer: str
) -> None:
    runs = await _count(ctx, m.Run)
    r = await _export(kit["viewer"], kit, narrative={"source": "template", **change})
    assert r.status_code == 422, r.text
    problem = r.json()
    assert problem["code"] == "SCHEMA_INVALID"
    assert problem["errors"][0]["pointer"] == pointer
    assert await _count(ctx, m.ReportExport) == 0 and await _count(ctx, m.Run) == runs


@pytest.mark.parametrize(
    "narrative",
    [
        {"summary": ["x"]},  # who wrote it is not said
        {"source": "template", "summary": ["x"] * 6},
        {"source": "template", "order": ["core.ppc_fan", "core.ppc_fan"]},
        {"source": "template", "order": ["core.surface"], "leave_out": ["core.surface"]},
        {"source": "someone", "summary": ["x"]},
        {"source": "template", "extra": 1},
    ],
)
async def test_the_shape_of_a_narrative_is_the_contracts(
    kit: dict[str, Any], narrative: dict[str, Any]
) -> None:
    r = await _export(kit["viewer"], kit, narrative=narrative)
    assert r.status_code == 422, r.text


async def test_a_chart_over_the_limit_of_the_report_cannot_be_named(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    """The narrative's charts are the export's: the same selection and the same cap."""
    async with ctx.db.session() as s:
        mv = await s.get(m.ModelVersion, kit["mv_id"])
        assert mv is not None
        for i in range(30):
            s.add(
                m.Plot(
                    tenant_id=mv.tenant_id, project_id=mv.project_id, model_version_id=mv.id,
                    plot_id=f"extra.{i:02d}", title=f"Extra {i:02d}", kind="plotly",
                    persona="expert" if i % 2 else "guided", spec={},
                )
            )  # fmt: skip
    plan = await _plan(kit, use_assistant=False)
    export = await _started(kit["viewer"], kit)
    job = await _job(ctx, export.run_id)
    assert len(job.charts) == 24 and plan.narrative.order == [c.id for c in job.charts]
    assert len(job.charts_left_out) == 10
    left = "extra.29"  # for experts, and after the first 24
    assert left not in plan.narrative.order
    r = await _export(kit["viewer"], kit, narrative={"source": "template", "leave_out": [left]})
    assert r.status_code == 422
    assert r.json()["errors"][0]["pointer"] == "/body/narrative/leave_out/0"


async def test_the_result_names_a_chart_that_was_left_out_by_choice(
    ctx: ServerContext, kit: dict[str, Any]
) -> None:
    narrative = {"source": "template", "summary": ["A summary."], "leave_out": ["core.surface"]}
    export = await _started(kit["viewer"], kit, narrative=narrative)
    job = await _job(ctx, export.run_id)
    doc = _result(job)
    for chart in doc["charts"]:
        if chart["id"] == "core.surface":  # as the run reports it
            chart |= {"drawn": False, "reason": "left_out", "message": CHART_LEFT_OUT_MESSAGE}
    assert await _finish(ctx, export, result=doc) is RunState.SUCCEEDED
    ready = ReportExport.model_validate(
        (await kit["viewer"].get(f"/v1/reports/{export.id}")).json()
    )
    assert ready.state == "ready"
    by_id = {c.id: c for c in ready.charts}
    assert (by_id["core.surface"].drawn, by_id["core.surface"].reason) == (False, "left_out")
    assert by_id["core.surface"].message == CHART_LEFT_OUT_MESSAGE


def test_a_job_from_before_the_narrative_still_parses() -> None:
    old = {
        "kind": "report", "format": "pptx", "template": {"kind": "builtin", "name": "light"},
        "content": {"title": "T", "model_ref": "m v1", "date": "2026-11-01"},
        "charts": [{"id": "a", "title": "A", "kind": "plotly", "source": "none",
                    "reason": "no_image"}],
    }  # fmt: skip
    job = ReportJob.model_validate(old)
    assert job.content.narrative is None and "narrative" not in job.model_dump()["content"]
