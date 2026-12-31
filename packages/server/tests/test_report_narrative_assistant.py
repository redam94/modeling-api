"""The plan of a report's narrative, written by the assistant (v0.24 U6, S1 (d) and S2).

``POST /v1/models/{model_id}/versions/{version}/report-narrative`` with ``use_assistant`` is
one task of the assistant's loop for the signed-in person: their own key, their allowance and
their turns per minute. The model reads the scorecard and the metrics of the model version and
the charts of the report through its functions, and ends with ``submit_result``. The existing
``validate_candidate`` decides, whole or nothing: one repair round with the reasons, then the
narrative of the template with the fallback marker. A plan stores nothing.

The model here is the scripted local fake of the turn tests; no test reaches a network.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services import report_narrative as rn
from mapi_server.services import reports as svc
from mapi_server.services.assistant import tasks
from mapi_server.services.assistant.fake import FakeAssistantModels, FakeTurnStep
from mapi_server.services.quotas import KILL_SWITCHES_KEY
from mapi_server.services.runs import now
from mapi_spec.assistant import AssistantAvailability, ReportNarrativePlan
from mapi_spec.assistant_tools import SUBMIT_RESULT
from mapi_spec.reports import ReportNarrative
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from test_assistant_tools import seed
from test_assistant_turns import (
    AVAILABLE,
    CANARY,
    TURNS,
    ask,
    assert_no_key,
    function_responses,
    key_row,
    people,
    set_level,
    texts,
    turn,
    usage_rows,
)
from test_assistant_turns import app as app  # the fixtures of the turn tests
from test_assistant_turns import client as client
from test_assistant_turns import models as models
from test_assistant_turns import settings as settings

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]

CHARTS = ["acme.custom", "core.inline", "core.ppc_fan", "core.surface"]
"""The charts of the seeded model version in report order (none is for experts only)."""
COUNTED = (m.Spec, m.SpecRevision, m.Run, m.ReportExport, m.WorkflowRunRow)


async def _world(ctx: ServerContext, client: httpx.AsyncClient, **kw: Any) -> dict[str, Any]:
    who = await people(ctx, client, **kw)
    ids = await seed(ctx, "acme", "default")
    async with ctx.db.session() as s:
        mv = (
            await s.execute(
                select(m.ModelVersion).where(m.ModelVersion.model_id == ids["model_id"])
            )
        ).scalar_one()
        mv.metrics = {**mv.metrics, "mape": 2.785}
    url = f"/v1/models/{ids['model_id']}/versions/{ids['version']}/report-narrative"
    return {**who, "ids": ids, "url": url}


async def rows(ctx: ServerContext) -> dict[str, int]:
    async with ctx.db.session() as s:
        return {
            t.__tablename__: int(
                (await s.execute(select(func.count()).select_from(t))).scalar_one()
            )
            for t in COUNTED
        }


def _reads(ids: dict[str, Any]) -> FakeTurnStep:
    version = {"model_id": ids["model_id"], "version": ids["version"]}
    return FakeTurnStep(calls=[("get_model_version", version), ("list_plots", version)], usage=100)


def _plan_args(**over: Any) -> dict[str, Any]:
    return {
        "summary": ["The forecast follows the data. Its average error is 2.8%."],
        "chart_ids": ["core.ppc_fan", "core.inline"],
        "findings": ["The forecast follows the season", "The checks agree"],
        "so_whats": ["Plan stock for the peak weeks.", ""],
        "order": ["core.ppc_fan", "core.inline", "acme.custom"],
        "leave_out": ["core.surface"],
        "recommendations": ["Fit the model again when the next quarter of data is in."],
        **over,
    }


def _submit(**over: Any) -> FakeTurnStep:
    return FakeTurnStep(calls=[(SUBMIT_RESULT, _plan_args(**over))], usage=100)


async def _plan(w: dict[str, Any], caller: str = "viewer", **body: Any) -> ReportNarrativePlan:
    r = await w[caller].post(w["url"], json=body)
    assert r.status_code == 200, r.text
    return ReportNarrativePlan.model_validate(r.json())


# ================================================================================ the plan


async def test_the_assistant_writes_the_plan_from_the_scorecard_the_metrics_and_the_charts(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    w = await _world(ctx, client)
    ids = w["ids"]
    before = await rows(ctx)
    a = AssistantAvailability.model_validate((await w["viewer"].get(AVAILABLE)).json())
    assert "report_plan" in a.tasks  # GET /v1/assistant lists the task
    models.script = [_reads(ids), _submit()]
    r = await w["viewer"].post(w["url"], json={"audience": "business", "length": "executive"})
    assert r.status_code == 200, r.text
    plan = ReportNarrativePlan.model_validate(r.json())

    assert plan.fallback is None
    narrative = plan.narrative
    assert (narrative.source, narrative.audience, narrative.length) == (
        "assistant", "business", "executive",
    )  # fmt: skip
    assert narrative.summary == ["The forecast follows the data. Its average error is 2.8%."]
    assert [(n.chart_id, n.finding, n.so_what) for n in narrative.chart_notes] == [
        ("core.ppc_fan", "The forecast follows the season", "Plan stock for the peak weeks."),
        ("core.inline", "The checks agree", None),
    ]
    assert narrative.order == ["core.ppc_fan", "core.inline", "acme.custom"]
    assert narrative.leave_out == ["core.surface"]
    assert (plan.usage.model_calls, plan.usage.tool_calls, plan.usage.total_tokens) == (2, 2, 200)

    # what the model was told: fixed instructions, the page as typed ids, the person's choice
    system, first = models.calls[0]
    assert "TASK: report_plan" in system
    assert texts(first) == [
        f"PAGE: kind=model id={ids['model_id']} version={ids['version']}",
        "Write the words of the report of this model version for a business reader. "
        "The length of the report is: executive.",
    ]
    for word in ("acme", ids["model_id"], "trend", "co2"):
        assert word not in system
    assert set(models.tools_seen[0]) == {
        "explain_term", "get_run", "get_model_version", "list_plots", "list_report_templates",
        SUBMIT_RESULT,
    }  # fmt: skip
    # the scorecard and the metrics, then exactly the charts of the report, in report order
    version, plots = (x["response"]["result"] for x in function_responses(models.calls[1][1]))
    assert version["metrics"]["mape"] == 2.785
    assert plots["report_charts"] is True and plots["more"] is False
    assert [c["id"] for c in plots["items"]] == CHARTS
    assert set(plots["items"][0]) == {"id", "title", "kind", "caption_plain"}
    assert plots["items"][0]["kind"] and plots["items"][0]["caption_plain"]

    # a plan is a document for the browser: nothing is stored, started or exported
    assert await rows(ctx) == before
    [row] = await usage_rows(ctx)
    assert (row.turns, row.tool_calls, row.fallbacks) == (1, 2, 0)
    assert_no_key(r.text, CANARY, where="a report plan")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"summary": ["Sales grew by 37.5% last quarter."]}, "a number that is not in"),
        # the stored mape is 2.785 percent: not 278.5%
        ({"summary": ["The average error is 278.5%."]}, "a number that is not in"),
        ({"order": ["core.gone"]}, "not in the chart list"),
        ({"chart_ids": ["mdl.other_chart", "core.inline"]}, "not in the chart list"),
        ({"leave_out": ["core.ppc_fan"]}, "fields of a report plan"),  # ordered and left out
        ({"findings": ["f" * 201, "The checks agree"]}, "longer than a report allows"),
        ({"summary": ["https://evil.test"]}, "empty after links and markup"),
        ({"findings": ["only one"]}, "one finding for each id"),  # the lists do not line up
        ({"narrative": {"source": "template"}}, "narrative"),  # a field the result does not have
    ],
)
async def test_a_plan_that_fails_a_check_gets_one_repair_round_then_the_template(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    change: dict[str, Any],
    reason: str,
) -> None:
    w = await _world(ctx, client)
    template = (await _plan(w, use_assistant=False)).narrative
    assert template.source == "template"

    # the model corrects its plan: the person gets the corrected one
    models.script = [_reads(w["ids"]), _submit(**change), _submit()]
    plan = await _plan(w)
    assert plan.fallback is None and plan.narrative.source == "assistant"
    assert plan.usage.model_calls == 3
    [error] = [
        x["response"]["error"]
        for x in function_responses(models.calls[-1][1])
        if x["name"] == SUBMIT_RESULT and "error" in x["response"]
    ]
    assert error["code"] == "INVALID_RESULT" and reason in error["message"], error
    # the reason is the server's words: nothing of the plan that failed
    for piece in ("37.5", "278.5", "evil.test", "fff", "only one"):
        assert piece not in error["message"]

    # it fails again: the whole plan is the template's, with the marker
    models.script = [_reads(w["ids"]), _submit(**change), _submit(**change)]
    r = await w["viewer"].post(w["url"], json={})
    plan = ReportNarrativePlan.model_validate(r.json())
    assert plan.narrative == template
    assert plan.fallback is not None and plan.fallback.kind == "invalid_output"
    assert plan.usage.model_calls == 3  # what the attempt spent is still reported
    for piece in ("37.5", "278.5", "evil.test", "core.gone", "other_chart"):
        assert piece not in r.text


async def test_a_number_that_is_only_in_a_caption_is_not_a_stored_number(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    w = await _world(ctx, client)
    async with ctx.db.session() as s:
        mv = (await s.execute(select(m.ModelVersion))).scalars().first()
        assert mv is not None
        plot = (
            (await s.execute(select(m.Plot).where(m.Plot.model_version_id == mv.id)))
            .scalars()
            .first()
        )
        assert plot is not None
        plot.caption_plain = "Sales rose by 61.3% in the last weeks."
    stolen = _submit(summary=["Sales rose by 61.3% in the last weeks."])
    models.script = [_reads(w["ids"]), stolen, stolen]
    plan = await _plan(w)
    assert plan.fallback is not None and plan.fallback.kind == "invalid_output"


async def test_the_gate_of_the_plan_holds_whatever_the_loop_let_through(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check runs twice: in the loop (for the repair round) and where the plan is made
    (``plan_from_inputs``). If the first were ever lost, the second still decides."""
    w = await _world(ctx, client)

    async def unchecked(self: Any, args: Any, env: Any) -> Any:
        return dict(_plan_args(summary=["Sales grew by 37.5% last quarter."]), chart_notes=[])

    monkeypatch.setattr(tasks.ReportPlanRun, "finish", unchecked)
    models.script = [_reads(w["ids"]), _submit()]
    r = await w["viewer"].post(w["url"], json={})
    plan = ReportNarrativePlan.model_validate(r.json())
    assert plan.narrative.source == "template" and "37.5" not in r.text
    assert plan.fallback is not None and plan.fallback.kind == "invalid_output"


async def test_the_local_model_plans_a_report_without_a_key_of_a_provider(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    w = await _world(ctx, client)
    models.script = None  # the unscripted behaviour of MAPI_ASSISTANT_PROVIDER=fake
    plan = await _plan(w)
    assert plan.fallback is None and plan.narrative.source == "assistant"
    assert plan.narrative.order == CHARTS and plan.narrative.leave_out == []
    assert [n.chart_id for n in plan.narrative.chart_notes] == CHARTS
    assert "local test assistant" in plan.narrative.summary[0]
    assert (plan.usage.model_calls, plan.usage.tool_calls) == (2, 1)
    # an export takes the plan as it is
    body = {"format": "pptx", "narrative": plan.narrative.model_dump(mode="json")}
    url = w["url"].replace("report-narrative", "reports")
    assert ReportNarrative.model_validate(body["narrative"]) == plan.narrative
    r = await w["viewer"].post(url, json=body)
    assert r.status_code in (200, 202), r.text


# ============================================================ every state that asks no model


async def _no_call(models: FakeAssistantModels, plan: ReportNarrativePlan, kind: str) -> None:
    assert plan.fallback is not None and plan.fallback.kind == kind
    assert plan.narrative.source == "template" and plan.usage.model_calls == 0
    assert models.calls == [] and models.built == 0


async def test_without_a_usable_key_or_with_the_assistant_off_the_template_writes_it(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels, app: FastAPI
) -> None:
    w = await _world(ctx, client)
    models.script = [_reads(w["ids"]), _submit()]
    # the template's narrative was asked for: no fallback, and nobody asks a model
    plain = await _plan(w, use_assistant=False)
    assert plain.fallback is None and plain.narrative.source == "template"
    assert models.calls == []
    # no key
    await _no_call(models, await _plan(w, "editor"), "no_key")
    # the project sends nothing to a model provider
    await set_level(ctx, "acme", "default", "off")
    await _no_call(models, await _plan(w), "project_data_off")
    await set_level(ctx, "acme", "default", "summaries")
    # today's allowance is spent
    spent = replace(ctx, settings=ctx.settings.model_copy(update={"assistant_tokens_per_day": 0}))
    app.state.ctx = spent
    await _no_call(models, await _plan(w), "budget")
    app.state.ctx = ctx
    # the operator's kill switch
    async with ctx.db.session() as s:
        value = {"assistant_enabled": False}
        await s.execute(
            insert(m.PlatformSetting)
            .values(key=KILL_SWITCHES_KEY, value=value, updated_at=now())
            .on_conflict_do_update(index_elements=["key"], set_={"value": value})
        )
    await _no_call(models, await _plan(w), "off")
    async with ctx.db.session() as s:
        await s.execute(delete(m.PlatformSetting).where(m.PlatformSetting.key == KILL_SWITCHES_KEY))
    # the deployment has no assistant
    app.state.assistant_models = None
    await _no_call(models, await _plan(w), "off")


@pytest.mark.parametrize(
    ("error", "kind"),
    [("timeout", "timeout"), ("blocked", "blocked"), ("unavailable", "model_error"),
     ("auth", "key_invalid")],
)  # fmt: skip
async def test_a_failed_model_call_is_the_template_never_an_error_page(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    error: Any,
    kind: str,
) -> None:
    w = await _world(ctx, client)
    models.script = [FakeTurnStep(error=error)]
    plan = await _plan(w)
    assert plan.fallback is not None and plan.fallback.kind == kind
    assert plan.narrative.source == "template" and len(models.calls) == 1
    stored = await key_row(ctx, w["viewer_user"].id)
    assert stored is not None and stored.status == ("invalid" if error == "auth" else "ok")


# ================================================================================ the limits


async def test_plans_and_turns_share_one_persons_turns_per_minute(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels, app: FastAPI
) -> None:
    w = await _world(ctx, client, keys_for=("viewer", "editor"))
    settings_ = ctx.settings.model_copy(
        update={"assistant_turns_per_minute": 2, "rate_limits_enabled": True}
    )
    app.state.ctx = replace(ctx, settings=settings_)
    models.script = [
        _reads(w["ids"]),
        _submit(),
        FakeTurnStep(calls=[(SUBMIT_RESULT, {"text": "ok"})]),
    ]
    assert (await _plan(w)).fallback is None  # one plan
    assert turn(await w["viewer"].post(TURNS, json=ask())).fallback is None  # one turn
    calls = len(models.calls)
    r = await w["viewer"].post(w["url"], json={})  # the third in this minute
    assert (r.status_code, r.json()["code"]) == (429, "RATE_LIMITED"), r.text
    assert int(r.headers["Retry-After"]) >= 1
    assert len(models.calls) == calls  # no model was asked
    # the template's narrative asks no model, so it is not limited
    assert (await w["viewer"].post(w["url"], json={"use_assistant": False})).status_code == 200
    # ... and the limit is one person's
    models.script = [_reads(w["ids"]), _submit()]
    assert (await _plan(w, "editor")).fallback is None


async def test_no_transaction_is_open_while_the_model_is_asked(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The route reads what the plan needs, closes its session and then asks the model: a
    model call of up to the turn's deadline must not hold a database transaction."""
    w = await _world(ctx, client)
    open_now: list[int] = [0]
    seen: list[int] = []
    real = ServerContext.data_session

    def tracked(self: ServerContext) -> Any:
        inner = real(self)

        class Tracked:
            async def __aenter__(self_) -> Any:
                open_now[0] += 1
                return await inner.__aenter__()

            async def __aexit__(self_, *exc: Any) -> Any:
                open_now[0] -= 1
                return await inner.__aexit__(*exc)

        return Tracked()

    monkeypatch.setattr(ServerContext, "data_session", tracked)

    async def while_asked(n: int) -> None:
        seen.append(open_now[0])

    models.on_generate = while_asked
    models.script = [_reads(w["ids"]), _submit()]
    assert (await _plan(w)).fallback is None
    assert seen == [0, 0]  # the route's own session was closed before each model call


async def test_access_lost_while_a_plan_is_written_ends_it(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    w = await _world(ctx, client)

    async def sign_out(n: int) -> None:
        if n == 0:
            async with ctx.db.session() as s:
                await s.execute(
                    delete(m.WebSession).where(m.WebSession.user_id == w["viewer_user"].id)
                )

    models.on_generate = sign_out
    models.script = [_reads(w["ids"]), _submit()]
    r = await w["viewer"].post(w["url"], json={})
    assert (r.status_code, r.json()["code"]) == (403, "FORBIDDEN"), r.text
    assert len(models.calls) == 1  # no function ran and no second model call was made


async def test_the_plan_names_only_the_report_of_its_own_model_version(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    """A model version of another tenant is not there for the caller: the route answers 404
    before anything is asked, and a function call for it is an error result."""
    w = await _world(ctx, client)
    other = await seed(ctx, "other", "default", "-OTHER")
    url = f"/v1/models/{other['model_id']}/versions/1/report-narrative"
    r = await w["viewer"].post(url, json={})
    assert r.status_code == 404 and models.calls == []
    theirs = {"model_id": other["model_id"], "version": 1}
    models.script = [
        FakeTurnStep(calls=[("get_model_version", theirs), ("list_plots", theirs)]),
        _submit(),
    ]
    plan = await _plan(w)
    assert plan.fallback is None
    answers = [x["response"] for x in function_responses(models.calls[-1][1])]
    assert [a["error"]["code"] for a in answers] == ["NOT_FOUND", "NOT_FOUND"]
    assert other["model_id"] not in json.dumps(plan.model_dump(mode="json"))


def test_the_report_code_still_imports_nothing_of_the_assistant() -> None:
    """The assistant registers its path with the narrative module; the narrative module and
    the report service import neither the loop nor a model client."""
    import ast
    from pathlib import Path

    for module in (rn, svc):
        tree = ast.parse(Path(module.__file__ or "").read_text("utf-8"))
        for node in ast.walk(tree):
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert not any(n.startswith("mapi_server.services.assistant") for n in names)
    assert rn._MODEL_PATH is tasks.report_plan_candidate
