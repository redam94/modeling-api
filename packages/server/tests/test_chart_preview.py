"""Chart templates (v0.18 D5): previews on the source recipe's catalog example, and the
template applied to a model version's stored plot (spec swapped, datasets kept untouched,
``provenance.author``, never embeddable). JSON only: no data is decoded, nothing runs."""

from __future__ import annotations

import copy
import functools
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from mapi_plots.recipes import get_recipe
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.settings import Profile, Settings
from mapi_server_testkit.identity import grant_role, make_user, session_caller
from mapi_server_testkit.plots import model_with_plots
from mapi_spec.library import ChartPreview, LibraryItem, LibraryUseResult
from mapi_spec.plots import PlotExamples, PlotSpec
from mapi_spec.sharing import embeddable
from sqlalchemy import update

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]

URL = "/v1/library"
PREVIEW = f"{URL}/charts:preview"
SOURCE = "core.fit_vs_actual"
CHART: dict[str, Any] = {
    "apiVersion": "mapi/v1",
    "kind": "ChartTemplate",
    "metadata": {"name": "fit-dots", "title": "Fit as dots"},
    "source_recipe": f"{SOURCE}@^1",
    "plot": {
        "data": {"name": "points"},
        "mark": "point",
        "encoding": {
            "x": {"field": "observed", "type": "quantitative"},
            "y": {"field": "point", "type": "quantitative"},
            "color": {"field": "group", "type": "nominal"},
        },
    },
    "caption_plain": "Each dot is one period: on the diagonal, the prediction was right.",
}


@functools.cache
def _checkout_catalog() -> str:
    registry = pytest.importorskip("mapi_sdk.registry")
    text: str = registry.default_registry().catalog().model_dump_json()
    return text


@functools.cache
def _example(source: str = SOURCE) -> PlotSpec:
    spec: PlotSpec = get_recipe(source).example_spec()
    return spec


@pytest.fixture
def settings(settings: Settings, tmp_path: Path) -> Settings:
    path = tmp_path / "checkout_catalog.json"
    path.write_text(_checkout_catalog())
    return settings.model_copy(update={"profile": Profile.MULTI_TENANT, "catalog_path": path})


async def _with_examples(ctx: ServerContext, *sources: str) -> None:
    """Store the recipes' examples with the catalog (as a describe run does)."""
    found = [_example(source) for source in sources or (SOURCE,)]
    assert all(example.provenance.recipe is not None for example in found)
    examples = PlotExamples(plots={str(example.provenance.recipe): example for example in found})
    async with ctx.db.session() as s:
        await s.execute(
            update(m.Catalog)
            .where(m.Catalog.image_digest == ctx.catalogs.image_digest)
            .values(plot_examples=examples.model_dump(mode="json", exclude_none=True))
        )
    ctx.catalogs.invalidate()


async def _editor(ctx: ServerContext, client: httpx.AsyncClient) -> Any:
    u = await make_user(ctx, "editor@default.test")
    sc = ctx.scope
    await grant_role(ctx, u, sc.tenant_id, sc.project_id, "editor")
    return await session_caller(ctx, client, u, tenant_id=sc.tenant_id, project_id=sc.project_id)


def _chart(**plot: Any) -> dict[str, Any]:
    doc = copy.deepcopy(CHART)
    doc["plot"].update(plot)
    return doc


async def _preview(caller: Any, doc: dict[str, Any]) -> ChartPreview:
    r = await caller.post(PREVIEW, json={"document": doc})
    assert r.status_code == 200, r.text
    return ChartPreview.model_validate(r.json())


async def test_preview_on_the_catalog_example(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    ed = await _editor(ctx, client)
    await _with_examples(ctx)
    out = await _preview(ed, CHART)
    assert out.plot is not None, out.issues
    plot = out.plot
    assert (plot.id, plot.title, plot.kind) == ("lib.fit-dots", "Fit as dots", "vega-lite")
    assert plot.provenance.author == "library-preview" and plot.provenance.recipe is None
    assert plot.spec["mark"] == "point"
    # the example's inline datasets pass through byte for byte (never decoded)
    example = _example()
    assert {k: v.model_dump() for k, v in plot.datasets.items()} == {
        k: v.model_dump() for k, v in example.datasets.items()
    }
    # an authored chart is never embeddable (share links, client portals, pictures)
    assert not embeddable("model_plot", "author", plot.provenance.recipe or "")


async def test_preview_answers_template_problems_as_issues(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    ed = await _editor(ctx, client)
    await _with_examples(ctx)
    unknown_col = _chart(encoding={"x": {"field": "spend", "type": "quantitative"}})
    out = await _preview(ed, unknown_col)
    assert out.plot is None
    assert [(i.pointer, i.severity) for i in out.issues] == [("/plot/encoding/x/field", "error")]
    unknown_ds = _chart(data={"name": "secrets"})
    out = await _preview(ed, unknown_ds)
    assert out.plot is None and out.issues[0].pointer == "/plot/data/name"
    # the sanitizer refuses what could leave the sandbox
    for hostile in (
        _chart(usermeta={"embedOptions": {"loader": {"baseURL": "https://evil.test"}}}),
        _chart(data={"url": "https://evil.test/data.csv"}),
        _chart(encoding={"href": {"field": "group", "type": "nominal"},
                         "x": {"field": "observed", "type": "quantitative"},
                         "y": {"field": "point", "type": "quantitative"}}),
    ):  # fmt: skip
        out = await _preview(ed, hostile)
        assert out.plot is None, json.dumps(hostile["plot"])
        assert any(i.severity == "error" for i in out.issues)
    # not a chart template, or a recipe the catalog lacks
    r = await ed.post(PREVIEW, json={"document": {**CHART, "kind": "PrepPreset"}})
    assert r.status_code == 422 and r.json()["code"] == "LIBRARY_INVALID"
    r = await ed.post(PREVIEW, json={"document": {**CHART, "source_recipe": "acme.chart@^1"}})
    assert r.status_code == 409 and r.json()["code"] == "EXTENSION_UNAVAILABLE"


async def test_preview_without_an_example_is_409(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    ed = await _editor(ctx, client)
    r = await ed.post(PREVIEW, json={"document": CHART})
    assert r.status_code == 409 and r.json()["code"] == "EXTENSION_UNAVAILABLE"
    # saving still works: the template is checked when it is applied (a warning)
    r = await ed.post(URL, json={"document": CHART})
    assert r.status_code == 201
    rev = (await ed.get(f"{URL}/{r.json()['id']}/revisions/1")).json()
    assert rev["valid"] is True
    assert [i["severity"] for i in rev["issues"]] == ["warning"]


def _pin_the_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limiter counts in fixed one-minute windows: keep every request of the test in
    one window, so a test that crosses a minute boundary does not flake."""
    from mapi_server.services.library import compile as library_compile

    at = library_compile.now()
    monkeypatch.setattr(library_compile, "now", lambda: at)


async def test_preview_is_rate_limited(
    ctx: ServerContext, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pin_the_minute(monkeypatch)
    ed = await _editor(ctx, client)
    await _with_examples(ctx)
    ctx.settings.library_chart_preview_per_minute = 1
    await _preview(ed, CHART)
    r = await ed.post(PREVIEW, json={"document": CHART})
    assert r.status_code == 429 and "Retry-After" in r.headers


async def test_apply_restyles_a_stored_plot(ctx: ServerContext, client: httpx.AsyncClient) -> None:
    ed = await _editor(ctx, client)
    await _with_examples(ctx)
    model = await model_with_plots(ctx)
    stored = _example().model_dump(mode="json", by_alias=True)
    stored["datasets"] = {
        "points": {"kind": "data_ref", "path": "ui/plotdata/points.arrow"},
        "identity": {"kind": "data_ref", "path": "ui/plotdata/identity.arrow"},
    }
    sc = ctx.scope
    async with ctx.db.session() as s:
        s.add(
            m.Plot(
                model_version_id=model["mv_id"], plot_id=SOURCE, tenant_id=sc.tenant_id,
                project_id=sc.project_id, title="Fit", kind="vega-lite", persona="both",
                recipe=f"{SOURCE}@1.0.0", caption_plain=None, spec=stored,
            )
        )  # fmt: skip

    r = await ed.post(URL, json={"document": CHART})
    assert r.status_code == 201, r.text
    item = LibraryItem.model_validate(r.json())
    assert (await ed.get(f"{URL}/{item.id}/revisions/1")).json()["valid"] is True
    body = {"model_id": model["model_id"], "model_version": model["version"]}
    r = await ed.post(f"{URL}/{item.id}:use", json=body)
    assert r.status_code == 200, r.text
    used = LibraryUseResult.model_validate(r.json())
    plot = used.plot
    assert plot is not None and used.kind == "chart_template"
    assert plot.id == "lib.fit-dots" and plot.spec["mark"] == "point"
    assert plot.provenance.author == f"{item.id}-r1"
    assert plot.caption_plain == CHART["caption_plain"]
    # the stored plot's data_ref datasets are kept as they are
    kept = PlotSpec.model_validate(stored).datasets
    assert {k: v.model_dump(mode="json") for k, v in plot.datasets.items()} == {
        k: v.model_dump(mode="json") for k, v in kept.items()
    }
    assert {v.path for v in plot.datasets.values()} == {  # type: ignore[union-attr]
        "ui/plotdata/points.arrow",
        "ui/plotdata/identity.arrow",
    }
    assert not embeddable("model_plot", "author", "")

    # a revision that reads a column the source plot does not have: refused with 422
    bad = _chart(encoding={"x": {"field": "spend", "type": "quantitative"}})
    r = await ed.post(
        f"{URL}/{item.id}/revisions", json={"document": bad}, headers={"If-Match": item.etag}
    )
    assert r.status_code == 201 and r.json()["valid"] is False
    r = await ed.post(f"{URL}/{item.id}:use", json=body)
    assert r.status_code == 422 and r.json()["code"] == "LIBRARY_INVALID"
    assert r.json()["errors"][0]["pointer"] == "/plot/encoding/x/field"
    # the first revision still applies
    r = await ed.post(f"{URL}/{item.id}:use", json={**body, "revision": 1})
    assert r.status_code == 200

    # a version without a plot of the source recipe
    other = {**copy.deepcopy(CHART), "source_recipe": "core.residuals_over_time@^1"}
    other["metadata"]["name"] = "residual-dots"
    other["plot"]["data"] = {"name": "residuals"}
    other["plot"]["encoding"] = {
        "x": {"field": "x", "type": "temporal"},
        "y": {"field": "residual", "type": "quantitative"},
    }
    r = await ed.post(URL, json={"document": other})
    assert r.status_code == 201
    r = await ed.post(f"{URL}/{r.json()['id']}:use", json=body)
    assert r.status_code == 422 and r.json()["errors"][0]["pointer"] == "/source_recipe"


# ------------------------------------------------------------ v0.22: Plotly chart templates

VECTOR = "sci.vector_field"


def _own_picture(source: str = VECTOR) -> dict[str, Any]:
    """A template that is the chart type's own picture (what the builder starts from)."""
    example = _example(source)
    return {
        "apiVersion": "mapi/v1",
        "kind": "ChartTemplate",
        "metadata": {"name": "my-field", "title": "My field"},
        "source_recipe": f"{source}@^1",
        "plot": copy.deepcopy(example.spec),
        "plot_kind": example.kind,
    }


async def test_preview_draws_a_plotly_charts_own_picture(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    ed = await _editor(ctx, client)
    await _with_examples(ctx, VECTOR)
    example = _example(VECTOR)
    out = await _preview(ed, _own_picture())
    assert out.plot is not None, out.issues
    plot = out.plot
    assert (plot.id, plot.title, plot.kind) == ("lib.my-field", "My field", "plotly")
    assert plot.schema_version == example.schema_version
    assert plot.spec["data"] == example.spec["data"]  # the picture the platform draws
    assert plot.provenance.author == "library-preview" and plot.provenance.recipe is None
    assert not embeddable("model_plot", plot.provenance.source, plot.provenance.recipe or "")
    assert {k: v.model_dump() for k, v in plot.datasets.items()} == {
        k: v.model_dump() for k, v in example.datasets.items()
    }
    assert out.issues == []  # nothing the reader has to act on

    # a change modifies that picture
    restyled = _own_picture()
    restyled["plot"]["layout"].setdefault("yaxis", {})["title"] = {"text": "North"}
    out = await _preview(ed, restyled)
    assert out.plot is not None, out.issues
    assert out.plot.spec["layout"]["yaxis"]["title"] == {"text": "North"}  # type: ignore[index,call-overload]
    assert out.plot.spec["data"] == example.spec["data"]

    # data carried in the template, or a dataset the chart type does not have: issues, no plot
    carried = _own_picture()
    carried["plot"]["data"][0]["x"] = [1, 2, 3]
    out = await _preview(ed, carried)
    assert out.plot is None
    assert [(i.pointer, i.severity) for i in out.issues] == [("/plot/data/0/x", "error")]
    unknown = _own_picture()
    unknown["plot"]["data"][0]["x"] = {"$ref": "secrets.x"}
    out = await _preview(ed, unknown)
    assert out.plot is None and out.issues[0].pointer == "/plot/data/0/x/$ref"

    # another kind of chart from the same data is a Vega-Lite template of the Plotly chart
    histogram = {
        **_own_picture(),
        "plot_kind": "vega-lite",
        "plot": {
            "data": {"name": "cells"},
            "mark": {"type": "bar"},
            "encoding": {
                "x": {"field": "mean__0", "type": "quantitative", "bin": {"maxbins": 30}},
                "y": {"aggregate": "count", "type": "quantitative"},
            },
        },
    }
    out = await _preview(ed, histogram)
    assert out.plot is not None, out.issues
    assert out.plot.kind == "vega-lite" and out.plot.datasets.keys() == example.datasets.keys()


async def test_apply_draws_a_plotly_template_on_a_stored_plot(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    ed = await _editor(ctx, client)
    await _with_examples(ctx, VECTOR)
    model = await model_with_plots(ctx)
    stored = _example(VECTOR).model_dump(mode="json", by_alias=True)
    stored["datasets"] = {
        name: {"kind": "data_ref", "path": f"ui/plotdata/{name}.arrow"}
        for name in stored["datasets"]
    }
    sc = ctx.scope
    async with ctx.db.session() as s:
        s.add(
            m.Plot(
                model_version_id=model["mv_id"], plot_id=VECTOR, tenant_id=sc.tenant_id,
                project_id=sc.project_id, title="Field", kind="plotly", persona="both",
                recipe=f"{VECTOR}@1.0.0", caption_plain=None, spec=stored,
            )
        )  # fmt: skip

    doc = _own_picture()
    doc["plot"]["data"][0]["colorscale"] = "Viridis"
    r = await ed.post(URL, json={"document": doc})
    assert r.status_code == 201, r.text
    item = LibraryItem.model_validate(r.json())
    revision = (await ed.get(f"{URL}/{item.id}/revisions/1")).json()
    assert revision["valid"] is True and revision["document"]["plot_kind"] == "plotly"
    body = {"model_id": model["model_id"], "model_version": model["version"]}
    r = await ed.post(f"{URL}/{item.id}:use", json=body)
    assert r.status_code == 200, r.text
    plot = LibraryUseResult.model_validate(r.json()).plot
    assert plot is not None
    assert (plot.id, plot.kind) == ("lib.my-field", "plotly")
    assert plot.spec["data"][0]["colorscale"] == "Viridis"  # type: ignore[index,call-overload]
    assert plot.provenance.author == f"{item.id}-r1" and plot.provenance.recipe is None
    assert not embeddable("model_plot", plot.provenance.source, "")
    # the stored plot's data_ref datasets are kept as they are
    assert {k: v.model_dump(mode="json") for k, v in plot.datasets.items()} == {
        k: v.model_dump(mode="json") for k, v in PlotSpec.model_validate(stored).datasets.items()
    }

    # a revision that carries its own data is saved as not valid and refused when used
    carried = copy.deepcopy(doc)
    carried["plot"]["data"][0]["z"] = [[1, 2], [3, 4]]
    r = await ed.post(
        f"{URL}/{item.id}/revisions", json={"document": carried}, headers={"If-Match": item.etag}
    )
    assert r.status_code == 201 and r.json()["valid"] is False
    r = await ed.post(f"{URL}/{item.id}:use", json=body)
    assert r.status_code == 422 and r.json()["code"] == "LIBRARY_INVALID"
    assert r.json()["errors"][0]["pointer"] == "/plot/data/0/z"


# ------------------------------------------- v0.22: templates that read a model's tables

RESIDUALS = "core.residuals_over_time"
TABLES: dict[str, Any] = {
    "apiVersion": "mapi/v1",
    "kind": "ChartTemplate",
    "metadata": {"name": "actuals-over-residuals", "title": "Actual values over the residuals"},
    "reads": {"fit": f"{SOURCE}@^1/points", "res": f"{RESIDUALS}/residuals"},
    "plot": {
        "layer": [
            {
                "data": {"name": "res"},
                "mark": {"type": "bar", "opacity": 0.3},
                "encoding": {
                    "x": {"field": "x", "type": "temporal"},
                    "y": {"field": "residual", "type": "quantitative"},
                },
            },
            {
                "data": {"name": "fit"},
                "mark": "point",
                "encoding": {
                    "x": {"field": "x", "type": "temporal"},
                    "y": {"field": "observed", "type": "quantitative"},
                },
            },
        ]
    },
}


async def test_preview_draws_a_tables_template_on_the_examples_it_reads(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    ed = await _editor(ctx, client)
    await _with_examples(ctx, SOURCE, RESIDUALS)
    out = await _preview(ed, TABLES)
    assert out.plot is not None, out.issues
    plot = out.plot
    assert (plot.id, plot.kind) == ("lib.actuals-over-residuals", "vega-lite")
    assert plot.provenance.author == "library-preview" and plot.provenance.recipe is None
    assert not embeddable("model_plot", plot.provenance.source, plot.provenance.recipe or "")
    # each alias is that one inline dataset of its recipe's example, byte for byte
    assert {k: v.model_dump() for k, v in plot.datasets.items()} == {
        "fit": _example(SOURCE).datasets["points"].model_dump(),
        "res": _example(RESIDUALS).datasets["residuals"].model_dump(),
    }
    assert [i for i in out.issues if i.severity != "info"] == []

    # the same checks as for every template: problems are issues, with no plot
    wrong = copy.deepcopy(TABLES)
    wrong["plot"]["layer"][1]["data"] = {"name": "points"}  # the plot's name, not the alias
    out = await _preview(ed, wrong)
    assert out.plot is None
    assert [(i.pointer, i.severity) for i in out.issues] == [("/plot/layer/1/data/name", "error")]
    no_table = {**TABLES, "reads": {**TABLES["reads"], "res": f"{RESIDUALS}/bands"}}
    out = await _preview(ed, no_table)
    assert out.plot is None and [i.pointer for i in out.issues] == ["/reads/res"]

    # a recipe the catalog lacks, at the entry that names it
    gone = {**TABLES, "reads": {**TABLES["reads"], "res": "acme.fan@^1/fan"}}
    r = await ed.post(PREVIEW, json={"document": gone})
    assert r.status_code == 409 and r.json()["code"] == "EXTENSION_UNAVAILABLE"
    assert r.json()["errors"][0]["pointer"] == "/reads/res"
    # a document with both ways to start is not a chart template
    r = await ed.post(PREVIEW, json={"document": {**TABLES, "source_recipe": f"{SOURCE}@^1"}})
    assert r.status_code == 422 and r.json()["errors"][0]["pointer"] == "/reads"


async def test_preview_of_a_tables_template_needs_every_example(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    ed = await _editor(ctx, client)
    await _with_examples(ctx, SOURCE)  # no example of the residuals
    r = await ed.post(PREVIEW, json={"document": TABLES})
    assert r.status_code == 409 and r.json()["code"] == "EXTENSION_UNAVAILABLE"
    assert r.json()["errors"][0]["pointer"] == "/reads/res"
    # saving still works: the template is checked when it is applied (a warning)
    r = await ed.post(URL, json={"document": TABLES})
    assert r.status_code == 201, r.text
    rev = (await ed.get(f"{URL}/{r.json()['id']}/revisions/1")).json()
    assert rev["valid"] is True
    assert [(i["severity"], i["pointer"]) for i in rev["issues"]] == [("warning", "/reads/res")]


def _stored_row(model: dict[str, Any], sc: Any, recipe: str) -> m.Plot:
    stored = _example(recipe).model_dump(mode="json", by_alias=True)
    stored["datasets"] = {
        name: {"kind": "data_ref", "path": f"ui/plotdata/{recipe}/{name}.arrow"}
        for name in stored["datasets"]
    }
    return m.Plot(
        model_version_id=model["mv_id"], plot_id=recipe, tenant_id=sc.tenant_id,
        project_id=sc.project_id, title=recipe, kind="vega-lite", persona="both",
        recipe=f"{recipe}@1.0.0", caption_plain=None, spec=stored,
    )  # fmt: skip


async def test_apply_reads_the_tables_of_a_versions_stored_plots(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    ed = await _editor(ctx, client)
    await _with_examples(ctx, SOURCE, RESIDUALS)
    model = await model_with_plots(ctx)
    async with ctx.db.session() as s:
        s.add(_stored_row(model, ctx.scope, SOURCE))

    r = await ed.post(URL, json={"document": TABLES})
    assert r.status_code == 201, r.text
    item = LibraryItem.model_validate(r.json())
    revision = (await ed.get(f"{URL}/{item.id}/revisions/1")).json()
    assert revision["valid"] is True and "source_recipe" not in revision["document"]
    assert revision["document"]["reads"] == TABLES["reads"]
    body = {"model_id": model["model_id"], "model_version": model["version"]}

    # the version has the fit plot but no residuals plot: refused at the table that cannot be read
    r = await ed.post(f"{URL}/{item.id}:use", json=body)
    assert r.status_code == 422 and r.json()["code"] == "LIBRARY_INVALID"
    errors = r.json()["errors"]
    assert [(e["pointer"], e["code"]) for e in errors] == [("/reads/res", "LIBRARY_INVALID")]
    assert errors[0]["message"] == (
        "This model version has no chart made by 'core.residuals_over_time', "
        "so the table 'residuals' cannot be read."
    )

    async with ctx.db.session() as s:
        s.add(_stored_row(model, ctx.scope, RESIDUALS))
    r = await ed.post(f"{URL}/{item.id}:use", json=body)
    assert r.status_code == 200, r.text
    plot = LibraryUseResult.model_validate(r.json()).plot
    assert plot is not None
    assert (plot.id, plot.kind) == ("lib.actuals-over-residuals", "vega-lite")
    assert plot.provenance.author == f"{item.id}-r1" and plot.provenance.recipe is None
    assert not embeddable("model_plot", plot.provenance.source, "")
    # one dataset reference of each stored plot, under its alias; the fit's other dataset
    # (identity) does not come along, and nothing is decoded
    assert {k: (v.kind, getattr(v, "path", None)) for k, v in plot.datasets.items()} == {
        "fit": ("data_ref", f"ui/plotdata/{SOURCE}/points.arrow"),
        "res": ("data_ref", f"ui/plotdata/{RESIDUALS}/residuals.arrow"),
    }

    # a table the stored plot does not have
    other = copy.deepcopy(TABLES)
    other["metadata"]["name"] = "no-such-table"
    other["reads"]["res"] = f"{RESIDUALS}/bands"
    other["plot"]["layer"] = other["plot"]["layer"][1:]
    r = await ed.post(URL, json={"document": other})
    assert r.status_code == 201, r.text
    bad = r.json()["id"]
    rev = (await ed.get(f"{URL}/{bad}/revisions/1")).json()
    assert rev["valid"] is False and rev["issues"][0]["pointer"] == "/reads/res"
    r = await ed.post(f"{URL}/{bad}:use", json=body)
    assert r.status_code == 422 and r.json()["errors"][0]["pointer"] == "/reads/res"
    assert "has no table 'bands'" in r.json()["errors"][0]["message"]
