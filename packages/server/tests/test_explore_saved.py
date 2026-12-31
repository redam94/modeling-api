"""Saved explorations (v0.23): ``GET /v1/models/{model_id}/versions/{version}/explorations``
lists the finished explore runs of a model version, newest first, each with its index, so the
Model Explorer shows what was computed before without a new run. Only runs of the caller's
tenant and project, only runs of the current explorer version, and no comparison runs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services.explore import saved_explorations
from mapi_server.services.finalizer import Finalizer
from mapi_server_testkit.builders import simulate_outputs
from mapi_server_testkit.integrations import fitted_version, refit_version
from mapi_server_testkit.plots import _to_finalizing
from mapi_spec.run import RunState
from mapi_spec.views import EXPLORE_INDEX, ExplorerIndex
from sqlalchemy import select

pytestmark = pytest.mark.integration

REF = "model://default/trend@v1"
OK = "ok"


def _index(sections: dict[str, str]) -> bytes:
    """An explorer index: ``{section: status}``."""
    rows: list[dict[str, Any]] = []
    for name, status in sections.items():
        row: dict[str, Any] = {"section": name, "view": f"ui/explore/{name}.json"}
        if status != OK:
            row |= {"status": status, "message_plain": f"{name} was not computed."}
        rows.append(row)
    index = ExplorerIndex.model_validate({"target": "model", "ref": REF, "sections": rows})
    return index.model_dump_json().encode()


async def _explore(client: httpx.AsyncClient, model_id: str, body: dict[str, Any]) -> str:
    r = await client.post(f"/v1/models/{model_id}/versions/1/explore", json=body)
    assert r.status_code == 202, r.text
    return str(r.json()["run"]["id"])


async def _finish(ctx: ServerContext, run_id: str, sections: dict[str, str]) -> None:
    run, att = await _to_finalizing(ctx, run_id)
    add = {EXPLORE_INDEX: (_index(sections), "application/json")}
    for name, status in sections.items():
        if status == OK:
            add[f"ui/explore/{name}.json"] = (
                json.dumps({"section": name}).encode(),
                "application/json",
            )
    await simulate_outputs(ctx, run, att, add=add)
    assert await Finalizer(ctx).finalize(run.id, att.attempt) is RunState.SUCCEEDED


async def _computed(
    client: httpx.AsyncClient,
    ctx: ServerContext,
    model_id: str,
    body: dict[str, Any],
    sections: dict[str, str],
) -> str:
    run_id = await _explore(client, model_id, body)
    await _finish(ctx, run_id, sections)
    return run_id


async def _saved(
    client: httpx.AsyncClient, model_id: str, version: int = 1, *, limit: int | None = None
) -> list[dict[str, Any]]:
    r = await client.get(
        f"/v1/models/{model_id}/versions/{version}/explorations",
        params={} if limit is None else {"limit": limit},
    )
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["next_cursor"] is None
    items: list[dict[str, Any]] = page["items"]
    return items


async def test_every_finished_explore_run_of_the_version_is_listed_newest_first(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    mv = await fitted_version(ctx)
    assert await _saved(client, mv.model_id) == []
    first = await _computed(
        client, ctx, mv.model_id, {"sections": ["forecast"], "horizon": 6}, {"forecast": OK}
    )
    second = await _computed(
        client,
        ctx,
        mv.model_id,
        {
            "sections": ["forecast", "backtest"],
            "horizon": 12,
            "backtest": {"kind": "expanding_window", "horizons": [1], "n_folds": 2},
        },
        {"forecast": "error", "backtest": OK},
    )
    # a run that is still queued has nothing to show
    queued = await _explore(client, mv.model_id, {"sections": ["params"]})
    items = await _saved(client, mv.model_id)
    assert [i["run"]["id"] for i in items] == [second, first]
    assert queued not in {i["run"]["id"] for i in items}
    newest, oldest = items
    assert newest["done"] and newest["target"] == "model" and newest["ref"] == REF
    assert {s["section"]: s.get("status", OK) for s in newest["index"]["sections"]} == {
        "forecast": "error",
        "backtest": OK,
    }
    assert [s["section"] for s in oldest["index"]["sections"]] == ["forecast"]
    # the list carries no signed links: GET /v1/explorations/{run_id} mints them, as before
    assert newest["views"] == [] and oldest["views"] == []
    # one page of the newest runs: a limit asks for fewer
    assert [i["run"]["id"] for i in await _saved(client, mv.model_id, limit=1)] == [second]
    one = (await client.get(f"/v1/explorations/{first}")).json()
    assert {v["name"] for v in one["views"]} == {EXPLORE_INDEX, "ui/explore/forecast.json"}
    assert (
        await client.get(f"/v1/models/{mv.model_id}/versions/9/explorations")
    ).status_code == 404


async def test_a_run_that_a_newer_good_result_covers_is_left_out(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    mv = await fitted_version(ctx)
    covered = await _computed(
        client, ctx, mv.model_id, {"sections": ["forecast"], "horizon": 3}, {"forecast": OK}
    )
    backtest = await _computed(
        client,
        ctx,
        mv.model_id,
        {
            "sections": ["backtest"],
            "backtest": {"kind": "expanding_window", "horizons": [1], "n_folds": 2},
        },
        {"backtest": OK},
    )
    newest = await _computed(
        client, ctx, mv.model_id, {"sections": ["forecast"], "horizon": 6}, {"forecast": OK}
    )
    ids = [i["run"]["id"] for i in await _saved(client, mv.model_id)]
    assert ids == [newest, backtest] and covered not in ids


async def test_results_of_another_explorer_version_are_not_listed(
    client: httpx.AsyncClient, ctx: ServerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mapi_server.services.explore as explore_service

    mv = await fitted_version(ctx)
    old = await _computed(client, ctx, mv.model_id, {"sections": ["forecast"]}, {"forecast": OK})
    assert [i["run"]["id"] for i in await _saved(client, mv.model_id)] == [old]
    with monkeypatch.context() as mp:
        mp.setattr(explore_service, "EXPLORER_VERSION", "next")
        assert await _saved(client, mv.model_id) == []
        new = await _computed(
            client, ctx, mv.model_id, {"sections": ["forecast"]}, {"forecast": OK}
        )
        assert new != old
        assert [i["run"]["id"] for i in await _saved(client, mv.model_id)] == [new]
    # back on the first version, only its own run shows
    assert [i["run"]["id"] for i in await _saved(client, mv.model_id)] == [old]


async def _forge(ctx: ServerContext, run_id: str, **changes: str) -> str:
    """A copy of a finished run (and its attempt, so the index is readable) with ``changes``."""
    forged = f"{run_id}-{'-'.join(changes.values())}"
    async with ctx.db.session() as s:
        run = await s.get(m.Run, run_id)
        att = await s.get(m.RunAttempt, (run_id, 1))
        assert run is not None and att is not None
        cols = {c.name: getattr(run, c.name) for c in m.Run.__table__.columns}
        s.add(m.Run(**{**cols, "id": forged, **changes}))
        await s.flush()
        acols = {c.name: getattr(att, c.name) for c in m.RunAttempt.__table__.columns}
        nonce = hashlib.sha256(forged.encode()).hexdigest()
        s.add(m.RunAttempt(**{**acols, "run_id": forged, "nonce": nonce, **changes}))
    return forged


async def test_runs_of_another_project_tenant_or_version_are_never_listed(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    mv = await fitted_version(ctx)
    mv2 = await refit_version(ctx, mv)
    mine = await _computed(client, ctx, mv.model_id, {"sections": ["forecast"]}, {"forecast": OK})
    # the same model version id and a readable index, but another project / tenant
    other_project = await _forge(ctx, mine, project_id="other")
    other_tenant = await _forge(ctx, mine, tenant_id="elsewhere")
    async with ctx.db.session() as s:
        rows = (await s.execute(select(m.Run.id).where(m.Run.model_version_id == mv.id))).scalars()
        assert {other_project, other_tenant, mine} <= set(rows)
    assert [i["run"]["id"] for i in await _saved(client, mv.model_id)] == [mine]
    # control: the copies are complete (a caller in their own project and tenant does get
    # them), so it is the tenant and project scoping alone that keeps them out above
    for tenant, project, want in (
        ("default", "other", other_project),
        ("elsewhere", "default", other_tenant),
    ):
        settings = ctx.settings.model_copy(update={"tenant_id": tenant, "project_id": project})
        there = replace(ctx, settings=settings)
        async with ctx.db.session() as s:
            assert [run.id for run, *_ in await saved_explorations(s, there, mv)] == [want]
    # another version of the same model has its own list
    assert await _saved(client, mv2.model_id, 2) == []


async def test_comparison_runs_are_not_saved_explorer_results(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    mv = await fitted_version(ctx)
    await refit_version(ctx, mv)
    cmp = await client.post(
        "/v1/models:compare",
        json={"models": ["model://default/trend@v1", "model://default/trend@v2"]},
    )
    assert cmp.status_code == 202, cmp.text
    await _finish(ctx, cmp.json()["run"]["id"], {"comparison": OK})
    assert await _saved(client, mv.model_id) == []


async def test_an_identical_explore_request_is_still_answered_from_the_earlier_run(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """The reuse by request that the listing shares its scoping with is unchanged."""
    mv = await fitted_version(ctx)
    body = {"sections": ["forecast"], "horizon": 6}
    first = await _computed(client, ctx, mv.model_id, body, {"forecast": OK})
    again = await client.post(f"/v1/models/{mv.model_id}/versions/1/explore", json=body)
    assert again.status_code == 200 and again.json()["run"]["id"] == first
    # the answer of the explore route still carries the signed links
    assert {v["name"] for v in again.json()["views"]} == {EXPLORE_INDEX, "ui/explore/forecast.json"}
    other = await client.post(
        f"/v1/models/{mv.model_id}/versions/1/explore", json={**body, "horizon": 7}
    )
    assert other.status_code == 202 and other.json()["run"]["id"] != first


BACKTEST = {"kind": "expanding_window", "horizons": [1], "n_folds": 2}


def _shown(items: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """What the Explorer shows from the list, as the web's ``mergeSections`` reads it:
    ``{section: (run, status)}``, the first good result of a section in list order, and with
    no good result the first one."""
    out: dict[str, tuple[str, str]] = {}
    for item in items:
        for ref in item["index"]["sections"]:
            status = ref.get("status", OK)
            have = out.get(ref["section"])
            if have is None or (have[1] != OK and status == OK):
                out[ref["section"]] = (item["run"]["id"], status)
    return out


async def _newer_copies(ctx: ServerContext, run_id: str, n: int) -> list[str]:
    """``n`` later finished runs with the request, the index and the views of ``run_id``."""
    ids: list[str] = []
    async with ctx.db.session() as s:
        run = await s.get(m.Run, run_id)
        att = await s.get(m.RunAttempt, (run_id, 1))
        assert run is not None and att is not None
        cols = {c.name: getattr(run, c.name) for c in m.Run.__table__.columns}
        acols = {c.name: getattr(att, c.name) for c in m.RunAttempt.__table__.columns}
        for k in range(1, n + 1):
            forged = f"{run_id}-c{k:04d}"
            later = cols["created_at"] + timedelta(seconds=k)
            s.add(m.Run(**{**cols, "id": forged, "created_at": later}))
            await s.flush()
            nonce = hashlib.sha256(forged.encode()).hexdigest()
            s.add(m.RunAttempt(**{**acols, "run_id": forged, "nonce": nonce}))
            ids.append(forged)
    return ids


async def test_a_run_whose_index_is_gone_is_left_out_and_the_rest_is_listed(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """B5: the runs bucket deletes objects after a time while the run rows stay. One run with
    an expired index must not take the results of the other runs away."""
    mv = await fitted_version(ctx)
    old = await _computed(
        client, ctx, mv.model_id, {"sections": ["backtest"], "backtest": BACKTEST}, {"backtest": OK}
    )
    new = await _computed(
        client, ctx, mv.model_id, {"sections": ["forecast"], "horizon": 6}, {"forecast": OK}
    )
    assert [i["run"]["id"] for i in await _saved(client, mv.model_id)] == [new, old]
    async with ctx.db.session() as s:
        att = await s.get(m.RunAttempt, (old, 1))
        assert att is not None
        meta = att.outputs[EXPLORE_INDEX]
    await ctx.store.delete(meta["bucket"], meta["name"], generation=int(meta["generation"]))
    assert [i["run"]["id"] for i in await _saved(client, mv.model_id)] == [new]
    # with every index gone the list is empty, not an error
    async with ctx.db.session() as s:
        att = await s.get(m.RunAttempt, (new, 1))
        assert att is not None
        meta = att.outputs[EXPLORE_INDEX]
    await ctx.store.delete(meta["bucket"], meta["name"], generation=int(meta["generation"]))
    assert await _saved(client, mv.model_id) == []
    # a model version that does not exist is still not found
    r = await client.get(f"/v1/models/{mv.model_id}/versions/9/explorations")
    assert r.status_code == 404


@pytest.mark.parametrize("newer", [24, 30])
async def test_many_newer_results_that_are_not_good_do_not_hide_an_older_good_one(
    client: httpx.AsyncClient, ctx: ServerContext, newer: int
) -> None:
    """The newest good result of a section shows, however many newer runs asked for the
    section without a good result (here: a full page of them and more)."""
    mv = await fitted_version(ctx)
    only = await _computed(
        client, ctx, mv.model_id, {"sections": ["backtest"], "backtest": BACKTEST}, {"backtest": OK}
    )
    bad = await _computed(
        client,
        ctx,
        mv.model_id,
        {"sections": ["forecast", "backtest"], "horizon": 6, "backtest": BACKTEST},
        {"forecast": OK, "backtest": "error"},
    )
    newest = (await _newer_copies(ctx, bad, newer - 1))[-1]
    items = await _saved(client, mv.model_id)
    assert _shown(items) == {"forecast": (newest, OK), "backtest": (only, OK)}
    # only the runs that show are listed: the newest forecast and the one good backtest
    assert [i["run"]["id"] for i in items] == [newest, only]


@pytest.mark.parametrize("newer", [199, 250, 700])
async def test_many_newer_runs_of_other_sections_do_not_hide_an_older_result(
    client: httpx.AsyncClient, ctx: ServerContext, newer: int
) -> None:
    """A section keeps its result when hundreds of newer runs computed other sections."""
    mv = await fitted_version(ctx)
    only = await _computed(
        client, ctx, mv.model_id, {"sections": ["backtest"], "backtest": BACKTEST}, {"backtest": OK}
    )
    forecast = await _computed(
        client, ctx, mv.model_id, {"sections": ["forecast"], "horizon": 6}, {"forecast": OK}
    )
    newest = (await _newer_copies(ctx, forecast, newer))[-1]
    items = await _saved(client, mv.model_id)
    assert _shown(items) == {"forecast": (newest, OK), "backtest": (only, OK)}
    assert [i["run"]["id"] for i in items] == [newest, only]


async def test_with_no_good_result_the_newest_answer_says_why(
    client: httpx.AsyncClient, ctx: ServerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mapi_server.services.explore as explore_service

    mv = await fitted_version(ctx)
    skipped = await _computed(
        client,
        ctx,
        mv.model_id,
        {"sections": ["backtest"], "backtest": BACKTEST},
        {"backtest": "skipped"},
    )
    failed = await _computed(
        client,
        ctx,
        mv.model_id,
        {"sections": ["forecast", "backtest"], "horizon": 6, "backtest": BACKTEST},
        {"forecast": OK, "backtest": "error"},
    )
    items = await _saved(client, mv.model_id)
    assert _shown(items) == {"forecast": (failed, OK), "backtest": (failed, "error")}
    # the older answer that is not good either cannot show: it is not listed
    assert [i["run"]["id"] for i in items] == [failed] != [skipped]
    # the bound on the work of one request: the indexes it reads. Past it the list is what
    # was found so far (the newest results), never an error.
    newest = (await _newer_copies(ctx, failed, 5))[-1]
    monkeypatch.setattr(explore_service, "SAVED_READS", 3)
    items = await _saved(client, mv.model_id)
    assert _shown(items) == {"forecast": (newest, OK), "backtest": (newest, "error")}


async def test_an_expired_result_can_be_computed_again_and_then_shows(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """The user's path when the files of a run are gone: the list leaves the run out, so the
    Explorer shows the view as not computed; "Compute it now" sends the same request, which
    starts a new run (not "already computed" from the run with nothing to show); the list
    then has the new result."""
    mv = await fitted_version(ctx)
    url = f"/v1/models/{mv.model_id}/versions/1/explore"
    body = {"sections": ["forecast"], "horizon": 6}
    expired = await _computed(client, ctx, mv.model_id, body, {"forecast": OK})
    assert [i["run"]["id"] for i in await _saved(client, mv.model_id)] == [expired]
    async with ctx.db.session() as s:
        att = await s.get(m.RunAttempt, (expired, 1))
        assert att is not None
        meta = att.outputs[EXPLORE_INDEX]
    await ctx.store.delete(meta["bucket"], meta["name"], generation=int(meta["generation"]))
    assert await _saved(client, mv.model_id) == []
    again = await client.post(url, json=body)
    assert again.status_code == 202, again.text
    fresh = again.json()["run"]["id"]
    assert fresh != expired
    # while it runs: the page follows it (GET by its id), and the list has nothing yet
    following = await client.get(f"/v1/explorations/{fresh}")
    assert following.status_code == 200 and not following.json()["done"]
    assert await _saved(client, mv.model_id) == []
    await _finish(ctx, fresh, {"forecast": OK})
    items = await _saved(client, mv.model_id)
    assert [i["run"]["id"] for i in items] == [fresh]
    assert [s["section"] for s in items[0]["index"]["sections"]] == ["forecast"]
    one = await client.get(f"/v1/explorations/{fresh}")
    assert one.status_code == 200 and {v["name"] for v in one.json()["views"]} >= {
        "ui/explore/forecast.json"
    }
    # and the same request is answered from the new run
    cached = await client.post(url, json=body)
    assert cached.status_code == 200 and cached.json()["run"]["id"] == fresh
