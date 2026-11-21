"""Guided mode on a dataset that is already stored (v0.23): detection answers in the
dataset's own dims and variables, the draft binds the template to them without an ingest
mapping and is validated against the stored schema, the spec saves and a fit starts; a
dataset that does not fit is refused in plain words; the upload path answers as before."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.settings import Settings
from mapi_server_testkit.builders import ready_dataset
from mapi_spec.api import Run, new_id
from mapi_spec.errors import PROBLEM_CONTENT_TYPE
from mapi_spec.guided import GuidedDraft, RoleSuggestions
from mapi_spec.run import RunState

GUIDED_CATALOG = Path(__file__).parent / "fixtures" / "catalog_guided.json"

# A dataset ingested in Expert mode: nothing is named as a Guided upload would name it.
GEO_SCHEMA: dict[str, Any] = {
    "dims": {
        "wk": {"kind": "time", "policy": "extend", "freq": "W-SUN"},
        "region": {"kind": "categorical", "policy": "new_levels", "new_level_strategy": "pooled"},
        "media_channel": {"kind": "categorical"},
    },
    "vars": {
        "net_sales": {"dims": ["wk", "region"], "dtype": "float64", "role": "target"},
        "media": {"dims": ["wk", "region", "media_channel"], "dtype": "float64", "role": "spend"},
        "avg_price": {"dims": ["wk", "region"], "dtype": "float64", "role": "control"},
    },
}
GEO_SUMMARY: dict[str, Any] = {
    "vars": ["net_sales", "media", "avg_price"],
    "coords": {
        "wk": {"kind": "time", "size": 104, "start": "2024-01-07", "end": "2025-12-28",
               "freq": "W-SUN", "contiguous": True},
        "region": {"kind": "categorical", "size": 2, "values": ["north", "south"]},
        "media_channel": {"kind": "categorical", "size": 2, "values": ["tv", "search"]},
    },
}  # fmt: skip
# what the file it was ingested from looked like (columns.json): other names again
GEO_UPLOAD_COLUMNS: list[dict[str, Any]] = [
    {"name": "Week", "dtype": "date", "n_rows": 208, "n_distinct": 104, "detected_freq": "W-SUN"},
    {"name": "Region", "dtype": "string", "n_rows": 208, "n_distinct": 2},
    {"name": "Revenue", "dtype": "number", "n_rows": 208, "min": 10.0},
    {"name": "TV_Spend", "dtype": "number", "n_rows": 208, "min": 0.0},
]
GEO_ANSWERS: dict[str, Any] = {
    "kpi": "net_sales", "date": "wk", "geo": "region", "spend": ["media"],
    "controls": ["avg_price"],
}  # fmt: skip


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"catalog_path": GUIDED_CATALOG})


async def stored_version(
    ctx: ServerContext,
    name: str,
    schema: dict[str, Any] | None,
    *,
    version: int = 1,
    columns: list[dict[str, Any]] | None = None,
    summary: dict[str, Any] | None = None,
    layout: str = "dataset",
    dataset_id: str | None = None,
) -> str:
    """A ready dataset version as the finalizer stores it (rows only: Guided never reads the
    data itself). Returns the dataset id."""
    async with ctx.db.session() as s:
        if dataset_id is None:
            ds = m.Dataset(
                id=new_id("ds"), tenant_id=ctx.scope.tenant_id, project_id=ctx.scope.project_id,
                name=name, labels={}, latest_version=version, next_version=version + 1,
            )  # fmt: skip
            s.add(ds)
            await s.flush()
            dataset_id = ds.id
        s.add(
            m.DatasetVersion(
                dataset_id=dataset_id, version=version, tenant_id=ctx.scope.tenant_id,
                project_id=ctx.scope.project_id, status="ready",
                sha256="sha256:" + f"{version:x}" * 64, size_bytes=10, data_schema=schema,
                summary=summary, objects={}, issues=[], columns=columns, layout=layout,
                ready_at=datetime.now(UTC),
            )
        )  # fmt: skip
    return dataset_id


def _problem(r: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status, r.text
    assert r.headers["content-type"].startswith(PROBLEM_CONTENT_TYPE)
    body: dict[str, Any] = r.json()
    assert body["code"] == code, body
    return body


def _stored(ref: str, answers: dict[str, Any], template: str = "geo_mmm") -> dict[str, Any]:
    return {"template_id": template, "name": "reuse", "stored_dataset": ref, "answers": answers}


# ================================================================================ detection


async def test_stored_detection_answers_in_the_datasets_own_names(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    await stored_version(ctx, "eu_media", GEO_SCHEMA, columns=GEO_UPLOAD_COLUMNS,
                         summary=GEO_SUMMARY)  # fmt: skip
    body = {"template_id": "geo_mmm", "dataset": "dataset://default/eu_media@latest"}
    r = await client.post("/v1/guided/detect-roles", json={**body, "stored": True})
    assert r.status_code == 200, r.text
    sug = RoleSuggestions.model_validate(r.json())
    by_q = {q.question_id: q for q in sug.questions}
    assert {q: by_q[q].answer for q in GEO_ANSWERS} == GEO_ANSWERS
    # (a stored schema is JSONB: its names come back in no particular order)
    assert sorted(by_q["geo"].options or []) == ["media_channel", "region"]
    assert sorted(by_q["kpi"].options or []) == ["avg_price", "media", "net_sales"]
    assert sug.columns is not None
    assert {c.name: c.origin for c in sug.columns} == {
        "wk": "dim", "region": "dim", "media_channel": "dim", "net_sales": "variable",
        "media": "variable", "avg_price": "variable",
    }  # fmt: skip
    assert sug.issues == []

    # unchanged: without 'stored' the same version answers in the columns of its upload,
    # and the response has none of the stored fields
    r = await client.post("/v1/guided/detect-roles", json=body)
    assert r.status_code == 200, r.text
    old = r.json()
    assert set(old) == {"template_id", "questions", "unassigned", "issues"}
    assert all(set(q) == {"question_id", "candidates", "answer"} for q in old["questions"])
    answers = {q["question_id"]: q["answer"] for q in old["questions"]}
    assert answers["kpi"] == "Revenue" and answers["spend"] == ["TV_Spend"]


async def test_stored_detection_needs_a_dataset(client: httpx.AsyncClient) -> None:
    columns = [{"name": "a", "dtype": "number", "n_rows": 1}]
    body = {"template_id": "geo_mmm", "columns": columns, "stored": True}
    _problem(await client.post("/v1/guided/detect-roles", json=body), 422, "SCHEMA_INVALID")
    nope = {"template_id": "geo_mmm", "dataset": "dataset://default/nope", "stored": True}
    _problem(await client.post("/v1/guided/detect-roles", json=nope), 404, "NOT_FOUND")


# =================================================================================== drafts


async def test_a_stored_draft_binds_validates_and_saves(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    await stored_version(ctx, "eu_media", GEO_SCHEMA, summary=GEO_SUMMARY)
    r = await client.post(
        "/v1/guided/drafts", json=_stored("dataset://default/eu_media@v1", GEO_ANSWERS)
    )
    assert r.status_code == 200, r.text
    assert r.json()["mapping"] is None  # nothing to ingest
    draft = GuidedDraft.model_validate(r.json())
    assert draft.dataset_ref == "dataset://default/eu_media@v1"
    data: Any = draft.spec["data"]
    assert data["dataset"] == "dataset://default/eu_media@v1"
    assert data["bind"] == {
        "dims": {"geo": "region", "channel": "media_channel", "time": "wk"},
        "vars": {"y": "net_sales", "spend": "media"},
    }
    # validated against the stored schema: the model gets every variable it needs
    assert not [i for i in draft.issues if i.severity.value == "error"], draft.issues
    saved = await client.post("/v1/specs", json={"yaml": draft.yaml})
    assert saved.status_code == 201, saved.text
    check = await client.post("/v1/specs:validate", json={"yaml": draft.yaml})
    assert check.status_code == 200 and check.json()["valid"], check.text


async def test_a_stored_draft_is_checked_against_the_version_it_names(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """v1 has no ``avg_price``; v2 has. An answer is checked against the named version, and
    no version means the newest."""
    old = {**GEO_SCHEMA, "vars": {k: v for k, v in GEO_SCHEMA["vars"].items() if k != "avg_price"}}
    ds = await stored_version(ctx, "eu_media", old)
    await stored_version(ctx, "eu_media", GEO_SCHEMA, version=2, dataset_id=ds)
    for ref, status in (
        ("dataset://default/eu_media@v2", 200),
        ("dataset://default/eu_media", 200),
        ("dataset://default/eu_media@v1", 422),
    ):
        r = await client.post("/v1/guided/drafts", json=_stored(ref, GEO_ANSWERS))
        assert r.status_code == status, (ref, r.text)
    problem = _problem(r, 422, "GUIDED_ANSWERS_INVALID")
    assert problem["errors"][0]["pointer"] == "/answers/controls"
    assert "no variable 'avg_price'" in problem["errors"][0]["message"]
    _problem(
        await client.post(
            "/v1/guided/drafts", json=_stored("dataset://default/eu_media@v9", GEO_ANSWERS)
        ),
        404,
        "NOT_FOUND",
    )


async def test_a_stored_dataset_is_fitted_from_its_draft(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """End to end on the server: a stored series, the weekly forecast's questions answered
    from its dim and variable, the spec saved, a fit queued on that dataset version."""
    await ready_dataset(ctx, "co2")
    ref = "dataset://default/co2@latest"
    detect = await client.post(
        "/v1/guided/detect-roles",
        json={"template_id": "weekly_forecast", "dataset": ref, "stored": True},
    )
    assert detect.status_code == 200, detect.text
    answers = {
        q["question_id"]: q["answer"]
        for q in detect.json()["questions"]
        if q["question_id"] in ("kpi", "date")
    }
    assert answers == {"kpi": "y", "date": "t"}
    r = await client.post("/v1/guided/drafts", json=_stored(ref, answers, "weekly_forecast"))
    assert r.status_code == 200, r.text
    draft = GuidedDraft.model_validate(r.json())
    assert draft.mapping is None
    assert not [i for i in draft.issues if i.severity.value == "error"], draft.issues
    saved = await client.post("/v1/specs", json={"yaml": draft.yaml})
    assert saved.status_code == 201, saved.text
    fit = await client.post(
        "/v1/runs", json={"kind": "fit", "spec_id": saved.json()["id"], "revision": 1}
    )
    assert fit.status_code == 201, fit.text
    run = Run.model_validate(fit.json())
    assert run.state is RunState.QUEUED and run.dataset_id
    async with ctx.db.session() as s:
        row = await s.get(m.Run, run.id)
        assert row is not None
        assert row.payload["data"]["dataset"].startswith("dataset://default/co2@sha256:")
        assert row.payload["data"]["bind"] == {"dims": {"t": "t"}, "vars": {"y": "y"}}


# ================================================================================== refusals


async def test_a_dataset_that_does_not_fit_is_refused_in_plain_words(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    await ready_dataset(ctx, "co2")  # one series: no market, no spend by channel
    ref = "dataset://default/co2@latest"
    r = await client.post(
        "/v1/guided/detect-roles", json={"template_id": "geo_mmm", "dataset": ref, "stored": True}
    )
    assert r.status_code == 200, r.text
    errors = [i for i in r.json()["issues"] if i["severity"] == "error"]
    assert [i["pointer"] for i in errors] == ["/answers/geo", "/answers/spend"]
    assert errors[0]["message"] == (
        "the dataset has no dimension with text or numbers. It is needed for the question "
        '"Which column names the market or region?"'
    )
    assert errors[0]["suggested_action"]
    by_q = {q["question_id"]: q for q in r.json()["questions"]}
    assert by_q["geo"]["options"] == [] and by_q["kpi"]["options"] == ["y"]
    # the draft refuses it too, whatever the answers
    problem = _problem(
        await client.post("/v1/guided/drafts", json=_stored(ref, {"kpi": "y", "date": "t"})),
        422,
        "GUIDED_ANSWERS_INVALID",
    )
    assert problem["errors"][0]["pointer"] == "/answers/geo"
    assert problem["errors"][0]["message"] == errors[0]["message"]


async def test_a_dataset_without_a_table_schema_is_refused(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    await stored_version(ctx, "scans", None, layout="tree")
    ref = "dataset://default/scans@latest"
    for path, body in (
        ("/v1/guided/detect-roles", {"template_id": "geo_mmm", "dataset": ref, "stored": True}),
        ("/v1/guided/drafts", _stored(ref, GEO_ANSWERS)),
    ):
        problem = _problem(await client.post(path, json=body), 422, "SCHEMA_INVALID")
        assert "not a table of dimensions and variables" in problem["detail"]


async def test_a_request_names_an_upload_or_a_stored_dataset(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    await stored_version(ctx, "eu_media", GEO_SCHEMA)
    stored = _stored("dataset://default/eu_media", GEO_ANSWERS)
    for extra in ({"dataset": "eu_media"}, {"format": "mff"}, {"columns": GEO_UPLOAD_COLUMNS}):
        _problem(
            await client.post("/v1/guided/drafts", json={**stored, **extra}),
            422,
            "SCHEMA_INVALID",
        )
    # a client that serialises every field sends the default format and a null: accepted
    full = {**stored, "format": "csv", "columns": None, "dataset": None}
    assert (await client.post("/v1/guided/drafts", json=full)).status_code == 200
    neither = {k: v for k, v in stored.items() if k != "stored_dataset"}
    _problem(await client.post("/v1/guided/drafts", json=neither), 422, "SCHEMA_INVALID")


# ============================================================================ the upload path


async def test_an_upload_draft_still_carries_its_mapping(client: httpx.AsyncClient) -> None:
    body = {
        "template_id": "geo_mmm",
        "name": "eu-geo-mmm",
        "dataset": "eu_media",
        "answers": {"kpi": "Revenue", "date": "Week", "geo": "Region", "spend": ["TV_Spend"]},
        "columns": GEO_UPLOAD_COLUMNS,
    }
    r = await client.post("/v1/guided/drafts", json=body)
    assert r.status_code == 200, r.text
    got = r.json()
    assert set(got) == {"template_id", "template_version", "dataset_ref", "mapping", "spec",
                        "yaml", "issues"}  # fmt: skip
    assert got["dataset_ref"] == "dataset://default/eu_media@latest"
    assert got["mapping"]["wide"]["spend"]["columns"] == {"tv": "TV_Spend"}
    assert got["spec"]["data"]["bind"]["vars"] == {"y": "revenue", "spend": "spend"}
    detect = await client.post(
        "/v1/guided/detect-roles", json={"template_id": "geo_mmm", "columns": GEO_UPLOAD_COLUMNS}
    )
    assert set(detect.json()) == {"template_id", "questions", "unassigned", "issues"}
