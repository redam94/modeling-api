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
from mapi_server_testkit.integrations import fitted_version
from mapi_server_testkit.plots import complete_run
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
    client: httpx.AsyncClient,
    mv: m.ModelVersion,
    *,
    labels: dict[str, str] | None = None,
    periods: int = 6,
    key: str | None = None,
) -> httpx.Response:
    r = await client.post(
        f"/v1/models/{mv.model_id}/versions/1:score",
        json={"request": _request(periods), "labels": labels or {}},
        headers={"Idempotency-Key": key} if key else {},
    )
    assert r.status_code in (200, 202), r.text
    return r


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
    # ... and the finished run with its outputs, at once, whichever Guided card asks
    done = await _score(client, mv, labels={"guided": "scenario"}, key="k-3")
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
        {"state": "canceled"},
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
