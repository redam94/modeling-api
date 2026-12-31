"""Guided score runs are not computed again for an identical request (v0.23).

A score call that carries the ``guided`` label ("Run exact", a scenario or a forecast from a
Guided analysis) is answered from the earlier run of the same request for the same model
version in the caller's tenant and project. Every other score call starts a run each time, as
before."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services.submit import submit_model_run
from mapi_server.settings import Profile, Settings
from mapi_server_testkit.identity import (
    Caller,
    grant_role,
    make_tenant,
    make_token,
    make_user,
    session_caller,
    token_caller,
)
from mapi_server_testkit.integrations import fitted_version
from mapi_server_testkit.plots import complete_run
from mapi_spec.executor import RunKind
from mapi_spec.spec import ScoreRequest
from sqlalchemy import func, select, update

pytestmark = pytest.mark.integration

GUIDED = {"guided": "forecast"}


def _request(periods: int = 6) -> dict[str, Any]:
    return {
        "apiVersion": "mapi/v1",
        "kind": "ScoreRequest",
        "model": "model://default/trend@v1",
        "mode": "forecast",
        "horizon": {"dim": "t", "periods": periods},
        "future_covariates": "carry_last",
    }


async def _score(
    client: httpx.AsyncClient | Caller,
    mv: m.ModelVersion,
    *,
    labels: dict[str, str] | None = None,
    periods: int = 6,
    key: str | None = None,
    extra: dict[str, Any] | None = None,
) -> httpx.Response:
    r = await client.post(
        f"/v1/models/{mv.model_id}/versions/1:score",
        json={"request": _request(periods), "labels": labels or {}, **(extra or {})},
        headers={"Idempotency-Key": key} if key else {},
    )
    assert r.status_code in (200, 202), r.text
    return r


@pytest.fixture
def settings(settings: Settings, request: pytest.FixtureRequest) -> Settings:
    """The profile of the test: single-tenant, or the one a test asks for (``indirect``)."""
    profile = getattr(request, "param", None)
    return settings if profile is None else settings.model_copy(update={"profile": profile})


async def _score_runs(ctx: ServerContext) -> int:
    async with ctx.db.session() as s:
        return int(
            (
                await s.execute(
                    select(func.count()).select_from(m.Run).where(m.Run.kind == "score")
                )
            ).scalar_one()
        )


async def test_an_identical_guided_request_is_answered_from_the_earlier_run(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    mv = await fitted_version(ctx)
    first = await _score(client, mv, labels=GUIDED, key="k-1")
    run_id = first.json()["run"]["id"]
    # the same request again (a new click sends a new Idempotency-Key): the run in progress
    again = await _score(client, mv, labels=GUIDED, key="k-2")
    assert again.json()["run"]["id"] == run_id and await _score_runs(ctx) == 1
    await complete_run(ctx, run_id, {})
    # ... and the finished run with its outputs, at once
    done = await _score(client, mv, labels=GUIDED, key="k-3")
    assert done.status_code == 200 and done.json()["done"] and done.json()["run"]["id"] == run_id
    assert done.json()["outputs"], "the earlier run's outputs come back"
    assert await _score_runs(ctx) == 1
    # another request (a longer horizon) is a new run
    other = await _score(client, mv, labels=GUIDED, periods=7)
    assert other.json()["run"]["id"] != run_id and await _score_runs(ctx) == 2


async def test_a_score_call_without_the_guided_label_starts_a_run_each_time(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """Every other caller of ``:score`` is unchanged: no lookup, a run per call."""
    mv = await fitted_version(ctx)
    guided = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    plain = (await _score(client, mv)).json()["run"]["id"]
    labelled = (await _score(client, mv, labels={"team": "growth"})).json()["run"]["id"]
    again = (await _score(client, mv)).json()["run"]["id"]
    assert len({guided, plain, labelled, again}) == 4 and await _score_runs(ctx) == 4
    # and a Guided call reuses only a Guided run: the plain runs above are not its answer
    assert (await _score(client, mv, labels=GUIDED)).json()["run"]["id"] == guided


@pytest.mark.parametrize(
    "change",
    [
        {"state": "failed"},  # a run that did not work is computed again
        {"state": "cancelled"},
        {"state": "cancelling"},  # nobody is handed a run that is being cancelled
        {"state": "rejected"},
        {"state": "partial"},
        {"project_id": "other"},  # another project's run is never the answer
        {"tenant_id": "elsewhere"},
        {"model_version_id": "mv_other"},
        {"inputs": {"bundle": {"bucket": "b", "name": "another-object", "generation": 1}}},
    ],
    ids=lambda c: next(iter(c)) + ("" if "state" not in c else f"-{c['state']}"),
)
async def test_a_run_that_is_not_the_same_computation_is_not_reused(
    client: httpx.AsyncClient, ctx: ServerContext, change: dict[str, Any]
) -> None:
    mv = await fitted_version(ctx)
    first = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    async with ctx.db.session() as s:
        await s.execute(update(m.Run).where(m.Run.id == first).values(**change))
    second = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    assert second != first
    async with ctx.db.session() as s:
        row = await s.get(m.Run, second)
        assert row is not None
        assert (row.tenant_id, row.project_id, row.model_version_id) == (
            "default",
            "default",
            mv.id,
        )


async def test_an_endpoint_call_and_a_submitted_run_start_a_run_each_time(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """Only ``POST …/versions/{version}:score`` answers from an earlier run. An endpoint call
    and ``POST /v1/runs`` keep one run per call (their own records hang on it), also when they
    carry the ``guided`` label and a Guided run of the same request exists."""
    mv = await fitted_version(ctx)
    guided = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    r = await client.put("/v1/endpoints/trend-prod", json={"model": "model://default/trend@v1"})
    assert r.status_code in (200, 201), r.text
    body = {
        "mode": "forecast",
        "horizon": {"dim": "t", "periods": 6},
        "future_covariates": "carry_last",
        "labels": GUIDED,
    }
    through_alias = []
    for _ in range(2):
        r = await client.post("/v1/endpoints/trend-prod/score", json=body)
        assert r.status_code in (200, 202), r.text
        through_alias.append(r.json()["run"]["id"])
    submitted = []
    for _ in range(2):
        r = await client.post(
            "/v1/runs",
            json={
                "kind": "score",
                "model_version_id": mv.id,
                "request": _request(),
                "labels": GUIDED,
            },
        )
        assert r.status_code in (201, 202), r.text
        submitted.append(r.json()["id"])
    assert len({guided, *through_alias, *submitted}) == 5 and await _score_runs(ctx) == 5
    async with ctx.db.session() as s:
        linked = (await s.execute(select(m.EndpointRun.run_id))).scalars().all()
    assert sorted(linked) == sorted(through_alias)
    # the Guided card still starts nothing: an identical labelled run of the project answers it
    again = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    assert again in {guided, *through_alias, *submitted} and await _score_runs(ctx) == 5


@pytest.mark.parametrize(
    "state",
    ["created", "queued", "dispatching", "provisioning", "running", "stalled", "finalizing"],
)
async def test_an_identical_call_joins_a_run_that_is_still_going(
    client: httpx.AsyncClient, ctx: ServerContext, state: str
) -> None:
    mv = await fitted_version(ctx)
    first = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    async with ctx.db.session() as s:
        await s.execute(update(m.Run).where(m.Run.id == first).values(state=state))
    again = await _score(client, mv, labels=GUIDED)
    assert again.json()["run"]["id"] == first and not again.json()["done"]
    assert await _score_runs(ctx) == 1


async def test_a_run_cancelled_through_the_api_is_not_handed_out(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    mv = await fitted_version(ctx)
    first = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    cancel = await client.post(f"/v1/runs/{first}:cancel")
    assert cancel.status_code in (200, 202), cancel.text
    assert cancel.json()["state"] in ("cancelling", "cancelled")
    second = await _score(client, mv, labels=GUIDED)
    assert second.json()["run"]["id"] != first and await _score_runs(ctx) == 2
    assert second.json()["run"]["state"] not in ("cancelling", "cancelled")


@pytest.mark.parametrize("gone", ["every output", "one output"])
async def test_a_run_whose_outputs_are_gone_is_computed_again(
    client: httpx.AsyncClient, ctx: ServerContext, gone: str
) -> None:
    """B4: the runs bucket deletes objects after a time (30 days in production) while the run
    row stays ``succeeded``. Such a run has no answer to give: the same request starts a run,
    as it did before reuse existed, instead of failing with 404 for ever."""
    mv = await fitted_version(ctx)
    first = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    await complete_run(ctx, first, {})
    kept = await _score(client, mv, labels=GUIDED)
    assert kept.status_code == 200 and kept.json()["run"]["id"] == first and kept.json()["outputs"]
    async with ctx.db.session() as s:
        att = await s.get(m.RunAttempt, (first, 1))
        assert att is not None
        outputs = list(dict(att.outputs or {}).values())
    assert len(outputs) > 1
    for meta in outputs if gone == "every output" else outputs[-1:]:
        await ctx.store.delete(meta["bucket"], meta["name"], generation=int(meta["generation"]))
    again = await _score(client, mv, labels=GUIDED, key="after-1")
    second = again.json()["run"]["id"]
    assert again.status_code == 202 and second != first and await _score_runs(ctx) == 2
    # the new run is the answer from now on (joined while it runs, reused when it is done)
    assert (await _score(client, mv, labels=GUIDED, key="after-2")).json()["run"]["id"] == second
    await complete_run(ctx, second, {})
    done = await _score(client, mv, labels=GUIDED, key="after-3")
    assert done.status_code == 200 and done.json()["run"]["id"] == second and done.json()["outputs"]
    assert await _score_runs(ctx) == 2


@pytest.mark.parametrize(
    ("option", "recorded"),
    [
        ({"extra": {"resource_class": "M"}}, {"resource_class": "M"}),
        ({"extra": {"timeout": "5m"}}, {"timeout_s": 300}),
        ({"labels": {**GUIDED, "team": "growth"}}, {"labels": {**GUIDED, "team": "growth"}}),
        ({"labels": {"guided": "scenario"}}, {"labels": {"guided": "scenario"}}),
    ],
    ids=["resource_class", "timeout", "another_label", "another_label_value"],
)
async def test_a_call_with_other_options_gets_a_run_with_those_options(
    client: httpx.AsyncClient,
    ctx: ServerContext,
    option: dict[str, Any],
    recorded: dict[str, Any],
) -> None:
    """B6: no option of the call is accepted and then ignored. An earlier run answers only a
    call that asks for the same thing in every respect: the request, the resource class, the
    timeout and the labels."""
    mv = await fitted_version(ctx)
    first = (await _score(client, mv, labels=GUIDED)).json()["run"]["id"]
    call = {"labels": GUIDED, **option}
    other = (await _score(client, mv, **call)).json()["run"]["id"]
    assert other != first and await _score_runs(ctx) == 2
    async with ctx.db.session() as s:
        row = await s.get(m.Run, other)
        base = await s.get(m.Run, first)
        assert row is not None and base is not None
        for column, value in recorded.items():
            assert getattr(row, column) == value, column
        assert (base.resource_class, base.timeout_s, base.labels) == ("S", 1800, GUIDED)
    # each call is answered by the run that matches it, whichever is newer
    assert (await _score(client, mv, **call)).json()["run"]["id"] == other
    assert (await _score(client, mv, labels=GUIDED)).json()["run"]["id"] == first
    # the defaults written out are the same call as the defaults left out
    spelled = await _score(
        client, mv, labels=GUIDED, extra={"resource_class": "S", "timeout": "30m"}
    )
    assert spelled.json()["run"]["id"] == first and await _score_runs(ctx) == 2


@pytest.mark.parametrize("settings", [Profile.MULTI_TENANT], indirect=True)
async def test_only_a_caller_who_can_read_the_run_is_given_it(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """``GET /v1/runs/{run_id}`` needs ``read`` on runs in the project; any member with that
    can read every run of the project. Reuse hands out a run on the same terms: a caller who
    may score but may not read runs (a ``score:*`` token) gets a run of its own."""
    mv = await fitted_version(ctx)
    await make_tenant(ctx, "default", projects=("default",))
    callers: dict[str, Caller] = {}
    users: dict[str, m.User] = {}
    for name, role in (("eve", "runner"), ("ron", "runner"), ("ana", "admin")):
        users[name] = await make_user(ctx, f"{name}@default.test")
        await grant_role(ctx, users[name], "default", None if role == "admin" else "default", role)
        callers[name] = await session_caller(
            ctx, client, users[name], tenant_id="default", project_id="default"
        )
    for scope in ("score:*", "runs:create"):
        secret = await make_token(ctx, users["ana"], "default", "default", [scope])
        callers[scope] = token_caller(client, secret)
    first = (await _score(callers["eve"], mv, labels=GUIDED)).json()["run"]["id"]
    # another member and a token that may read runs: the same run
    for who in ("ron", "ana", "runs:create"):
        assert (await callers[who].get(f"/v1/runs/{first}")).status_code == 200, who
        assert (await _score(callers[who], mv, labels=GUIDED)).json()["run"]["id"] == first, who
    assert await _score_runs(ctx) == 1
    # a token that may only score cannot read the run, so it is not given it
    scorer = callers["score:*"]
    assert (await scorer.get(f"/v1/runs/{first}")).status_code == 403
    own = (await _score(scorer, mv, labels=GUIDED)).json()["run"]["id"]
    again = (await _score(scorer, mv, labels=GUIDED)).json()["run"]["id"]
    assert len({first, own, again}) == 3 and await _score_runs(ctx) == 3


async def test_a_score_run_started_outside_the_score_operation_is_always_new(
    ctx: ServerContext,
) -> None:
    """A dashboard readout submits its score run as the dashboard's owner, outside a
    ``…:score`` request (as the orchestrator does). Such a run is never taken from an earlier
    one, whatever labels it carries: the readout's row points at the run it started."""
    mv = await fitted_version(ctx)
    request = ScoreRequest.model_validate(_request())
    ids = []
    for _ in range(2):
        async with ctx.db.session() as s:
            run = await submit_model_run(
                s, ctx, kind=RunKind.SCORE, model_version_id=mv.id, request=request, labels=GUIDED
            )
            ids.append(run.id)
    assert len(set(ids)) == 2 and await _score_runs(ctx) == 2
