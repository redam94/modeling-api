"""v0.18 chart templates (WP2): restyle a platform plot's data, never its data path."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from mapi_plots.chart_templates import (
    apply_chart_template,
    chart_id,
    check_chart_template,
    known_columns,
)
from mapi_plots.recipes import all_recipes, get_recipe
from mapi_plots.sanitize import sanitize_plot
from mapi_plots.templates import STARTERS
from mapi_spec.errors import ErrorCode, Issue, Severity
from mapi_spec.library import ChartTemplateDoc, parse_library_doc
from mapi_spec.plots import PlotSpec
from mapi_spec.schema import DataSchema
from mapi_spec.sharing import embeddable

pytestmark = pytest.mark.unit

AUTHOR = "lib_01jaf3q2x8m9v7k5h4g3f2e1d0-r3"
POINTS: dict[str, Any] = {
    "apiVersion": "mapi/v1",
    "kind": "ChartTemplate",
    "metadata": {"name": "fit-dots", "title": "Fit as dots"},
    "source_recipe": "core.fit_vs_actual@^1",
    "plot": {
        "data": {"name": "points"},
        "mark": "point",
        "encoding": {
            "x": {"field": "observed", "type": "quantitative"},
            "y": {"field": "point", "type": "quantitative"},
            "color": {"field": "group", "type": "nominal"},
        },
    },
    "caption_plain": "Dots near the diagonal are good predictions.",
}


def _doc(raw: dict[str, Any] | None = None, **plot: Any) -> ChartTemplateDoc:
    data = copy.deepcopy(raw or POINTS)
    if plot:
        data["plot"] = plot
    doc = parse_library_doc(data)
    assert isinstance(doc, ChartTemplateDoc)
    return doc


@pytest.fixture(scope="module")
def example() -> PlotSpec:
    ex = get_recipe("core.fit_vs_actual").example_spec()
    assert ex is not None
    return ex


@pytest.fixture(scope="module")
def stored(example: PlotSpec) -> PlotSpec:
    """A stored fit plot: the same datasets as data_ref files of a model version."""
    refs = {
        name: {
            "kind": "data_ref",
            "path": f"ui/plotdata/fit_vs_actual_{name}.arrow",
            "size": 1234,
            "crc32c": "AAAAAA==",
        }
        for name in example.datasets
    }
    return PlotSpec.model_validate(
        {**example.model_dump(mode="json", by_alias=True), "datasets": refs}
    )


def _errors(issues: list[Issue]) -> list[tuple[str, str]]:
    return [(i.pointer, i.message) for i in issues if i.severity is Severity.ERROR]


@pytest.mark.parametrize(
    ("recipe_id", "name"),
    [(rid, s["name"]) for rid, entry in STARTERS.items() for s in entry["starters"]],
)
def test_every_starter_checks_clean_and_applies(recipe_id: str, name: str) -> None:
    ex = get_recipe(recipe_id).example_spec()
    assert ex is not None
    starter = next(s for s in STARTERS[recipe_id]["starters"] if s["name"] == name)
    doc = _doc(
        {
            **POINTS,
            "metadata": {"name": name.replace("_", "-"), "title": starter["title"]},
            "source_recipe": f"{recipe_id}@^1",
            "plot": starter["spec"],
        }
    )
    assert _errors(check_chart_template(doc, ex)) == []
    plot, issues = apply_chart_template(doc, ex, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert plot.datasets == ex.datasets


def test_apply_swaps_the_spec_and_keeps_the_datasets(stored: PlotSpec) -> None:
    doc = _doc()
    plot, issues = apply_chart_template(doc, stored, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert plot.id == chart_id(doc) == "lib.fit-dots"
    assert plot.kind == "vega-lite"
    assert plot.spec["mark"] == "point"
    assert plot.spec["$schema"]  # pinned by the sanitizer
    assert json.dumps(plot.model_dump(mode="json")["datasets"], sort_keys=True) == json.dumps(
        stored.model_dump(mode="json")["datasets"], sort_keys=True
    )
    assert plot.provenance.author == AUTHOR
    assert plot.provenance.recipe is None
    assert plot.provenance.generated_at == stored.provenance.generated_at
    assert plot.title == "Fit as dots"
    assert plot.caption_plain == "Dots near the diagonal are good predictions."
    assert plot.bindings is None
    # what the sanitizer changed is reported in plain words, pointing into the template
    assert all(i.severity is Severity.INFO for i in issues)
    assert "/plot/$schema" in [i.pointer for i in issues]


def test_authored_charts_are_never_embeddable(stored: PlotSpec) -> None:
    plot, _ = apply_chart_template(_doc(), stored, author=AUTHOR)
    assert plot is not None
    assert not embeddable("model_plot", plot.provenance.source, plot.provenance.recipe)
    assert embeddable("model_plot", stored.provenance.source, stored.provenance.recipe)


def test_preview_on_the_catalog_example_stays_inline(example: PlotSpec) -> None:
    plot, _ = apply_chart_template(_doc(), example, author=AUTHOR)
    assert plot is not None
    assert {d.kind for d in plot.datasets.values()} == {"inline_arrow"}
    assert plot.datasets == example.datasets


@pytest.mark.parametrize(
    ("plot", "pointer", "message"),
    [
        (
            {"data": {"name": "fan"}, "mark": "point"},
            "/plot/data/name",
            "The source plot has no dataset 'fan'.",
        ),
        ({"mark": "point"}, "/plot/data", "The chart reads no dataset."),
        (
            {
                "data": {"name": "points"},
                "mark": "point",
                "encoding": {"x": {"field": "revenue", "type": "quantitative"}},
            },
            "/plot/encoding/x/field",
            "The dataset points has no column 'revenue'.",
        ),
        (
            {
                "data": {"name": "points"},
                "mark": "point",
                "encoding": {"x": {"field": "v", "type": "quantitative"}},
            },
            "/plot/encoding/x/field",
            "The dataset points has no column 'v'.",
        ),
        (
            {
                "data": {"name": "points"},
                "transform": [
                    {
                        "aggregate": [{"op": "sum", "field": "pt", "as": "total"}],
                        "groupby": ["group"],
                    }
                ],
                "mark": "bar",
            },
            "/plot/transform/0/aggregate/0/field",
            "The dataset points has no column 'pt'.",
        ),
        (
            {"data": {"values": [{"x": 1}]}, "mark": "point"},
            "/plot/data",
            'A chart template reads data only by dataset name: {"name": "<dataset>"}.',
        ),
        (
            {"data": {"url": "https://evil.example/x.csv"}, "mark": "point"},
            "/plot/data",
            'A chart template reads data only by dataset name: {"name": "<dataset>"}.',
        ),
        (
            {"data": {"name": "points"}, "datasets": {"points": [{"x": 1}]}, "mark": "point"},
            "/plot/datasets",
            "A chart template cannot carry its own data. It reads the datasets of the source plot.",
        ),
    ],
)
def test_structure_refusals(
    example: PlotSpec, plot: dict[str, Any], pointer: str, message: str
) -> None:
    doc = _doc(**plot)
    assert (pointer, message) in _errors(check_chart_template(doc, example))
    out, issues = apply_chart_template(doc, example, author=AUTHOR)
    assert out is None
    assert (pointer, message) in _errors(issues)
    assert all(i.code is ErrorCode.LIBRARY_INVALID for i in issues if i.is_error)


def test_known_columns_layers_and_transforms(example: PlotSpec) -> None:
    doc = _doc(
        layer=[
            {
                "data": {"name": "identity"},
                "mark": "rule",
                "encoding": {"x": {"field": "v", "type": "quantitative"}},
            },
            {
                "data": {"name": "points"},
                "transform": [
                    {"calculate": "datum.point - datum.observed", "as": "gap"},
                    {"fold": ["point", "observed"]},
                ],
                "mark": "point",
                "encoding": {
                    "x": {"field": "gap", "type": "quantitative"},
                    "y": {"field": "value", "type": "quantitative"},
                    "color": {"field": "key", "type": "nominal"},
                    "tooltip": [{"field": "x", "type": "temporal"}],
                },
            },
        ],
    )
    assert _errors(check_chart_template(doc, example)) == []
    assert known_columns("core.fit_vs_actual") == {
        "points": ["x", "group", "point", "observed"],
        "identity": ["v"],
    }
    assert known_columns("acme.weekly") is None


@pytest.mark.parametrize(
    ("plot", "pointer"),
    [
        (
            {
                "data": {"name": "points"},
                "mark": "point",
                "usermeta": {"embedOptions": {"actions": True}},
            },
            "/plot/usermeta",
        ),
        (
            {"data": {"name": "points"}, "mark": "point", "usermeta": {"note": "x"}},
            "/plot/usermeta",
        ),
        (
            {
                "data": {"name": "points"},
                "mark": "point",
                "encoding": {"href": {"field": "group", "type": "nominal"}},
            },
            "/plot/encoding/href",
        ),
        ({"data": {"name": "points"}, "mark": "image"}, "/plot/mark"),
        (
            {"data": {"name": "points"}, "mark": "point", "loader": {"baseURL": "https://x"}},
            "/plot",
        ),
    ],
)
def test_the_sanitizer_refuses_unsafe_specs(
    example: PlotSpec, plot: dict[str, Any], pointer: str
) -> None:
    doc = _doc(**plot)
    out, issues = apply_chart_template(doc, example, author=AUTHOR)
    assert out is None
    errors = [i for i in issues if i.is_error]
    assert errors and errors[0].pointer.startswith(pointer), _errors(issues)
    assert any(i.pointer.startswith(pointer) for i in check_chart_template(doc, example))


def test_the_base_must_come_from_the_source_recipe(example: PlotSpec) -> None:
    fan = get_recipe("core.ppc_fan").example_spec()
    assert fan is not None
    _, issues = apply_chart_template(_doc(), fan, author=AUTHOR)
    assert _errors(issues)[0] == (
        "/source_recipe",
        "The plot is made by 'core.ppc_fan', not by 'core.fit_vs_actual'.",
    )
    newer = _doc({**POINTS, "source_recipe": "core.fit_vs_actual@^2"})
    _, issues = apply_chart_template(newer, example, author=AUTHOR)
    assert _errors(issues)[0] == (
        "/source_recipe",
        "Version 1.0.0 of 'core.fit_vs_actual' is not in the range '^2'.",
    )
    authored, _ = apply_chart_template(_doc(), example, author=AUTHOR)
    assert authored is not None
    _, issues = apply_chart_template(_doc(), authored, author=AUTHOR)
    assert _errors(issues) == [("/source_recipe", "The plot is not made by a platform recipe.")]


BOUND: dict[str, Any] = {
    **POINTS,
    "metadata": {"name": "bound", "title": "{{y.title}} against the fit"},
    "plot": {
        "data": {"name": "points"},
        "mark": "point",
        "encoding": {
            "x": {"field": "observed", "type": "quantitative", "title": "{{y.title}}"},
            "y": {"field": "point", "type": "quantitative"},
            "facet": {"$bind": "facet"},
        },
    },
    "bindings": {"y": "role:target", "facet": "dim:geo"},
}
SCHEMA = DataSchema.model_validate(
    {
        "dims": {"week": {"kind": "time", "policy": "extend"}, "geo": {"kind": "categorical"}},
        "vars": {
            "revenue": {
                "dims": ["week", "geo"],
                "dtype": "float64",
                "role": "target",
                "units": "GBP",
            }
        },
    }
)


def test_bindings_apply_on_a_real_model(stored: PlotSpec) -> None:
    doc = _doc(BOUND)
    plot, issues = apply_chart_template(doc, stored, schema=SCHEMA, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert plot.title == "revenue (GBP) against the fit"
    enc = plot.spec["encoding"]
    assert isinstance(enc, dict)
    assert enc["x"] == {"field": "observed", "type": "quantitative", "title": "revenue (GBP)"}
    assert enc["facet"] == {"field": "geo", "type": "nominal", "title": "geo"}
    # without a facet dim the optional channel disappears
    flat = DataSchema.model_validate(
        {
            "dims": {"week": {"kind": "time", "policy": "extend"}},
            "vars": {"revenue": {"dims": ["week"], "dtype": "float64", "role": "target"}},
        }
    )
    plot, _ = apply_chart_template(doc, stored, schema=flat, author=AUTHOR)
    assert plot is not None
    enc = plot.spec["encoding"]
    assert isinstance(enc, dict) and "facet" not in enc
    # a required channel that does not resolve is refused
    no_target = DataSchema.model_validate(
        {
            "dims": {"week": {"kind": "time", "policy": "extend"}},
            "vars": {"revenue": {"dims": ["week"], "dtype": "float64"}},
        }
    )
    plot, issues = apply_chart_template(doc, stored, schema=no_target, author=AUTHOR)
    assert plot is None
    assert _errors(issues) == [
        ("/bindings/y", "binding y='role:target': no variable has role 'target'")
    ]


def test_bindings_are_left_empty_in_a_preview(example: PlotSpec) -> None:
    plot, issues = apply_chart_template(_doc(BOUND), example, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert (
        "/bindings",
        "Role bindings apply on a real model. The preview leaves them empty.",
    ) in [(i.pointer, i.message) for i in issues if i.severity is Severity.INFO]
    enc = plot.spec["encoding"]
    assert isinstance(enc, dict) and "facet" not in enc
    assert plot.title == " against the fit"


# ------------------------------------------------- v0.22: the chart's own picture, and Plotly

VECTOR = "sci.vector_field"
CARRIES_DATA = {"ml.misclassified": "/plot/data/0/z"}
"""Recipes whose own spec holds its data (pictures as pixel arrays), so the spec cannot be a
template: the rule "a chart template cannot carry its own data" refuses it, by design."""
CARRIED = "A chart template cannot carry its own data. It reads the datasets of the source plot."


def _own(recipe_id: str) -> tuple[ChartTemplateDoc, PlotSpec]:
    """A template that is the recipe's own picture, and the example it was drawn on."""
    recipe = get_recipe(recipe_id)
    ex = recipe.example_spec()
    assert ex is not None
    doc = _doc(
        {
            **POINTS,
            "metadata": {"name": "own-picture", "title": ex.title},
            "source_recipe": f"{recipe_id}@^{recipe.version.split('.')[0]}",
            "plot": copy.deepcopy(ex.spec),
            "plot_kind": ex.kind,
            "caption_plain": "",
        }
    )
    return doc, ex


def _as_stored(ex: PlotSpec) -> PlotSpec:
    refs = {name: {"kind": "data_ref", "path": f"ui/plotdata/{name}.arrow"} for name in ex.datasets}
    return PlotSpec.model_validate({**ex.model_dump(mode="json", by_alias=True), "datasets": refs})


@pytest.mark.parametrize("recipe_id", sorted(r.id for r in all_recipes(installed=True)))
def test_a_recipes_own_picture_is_a_template_of_it(recipe_id: str) -> None:
    doc, ex = _own(recipe_id)
    plot, issues = apply_chart_template(doc, ex, author=AUTHOR)
    if recipe_id in CARRIES_DATA:
        assert plot is None
        assert (CARRIES_DATA[recipe_id], CARRIED) in _errors(issues)
        return
    assert plot is not None, _errors(issues)
    assert _errors(check_chart_template(doc, ex)) == []
    # the same picture: the kind and the spec the platform draws, on the same datasets
    assert plot.kind == ex.kind
    assert plot.spec == sanitize_plot(ex).plot.spec
    assert plot.datasets == ex.datasets
    assert plot.schema_version == ex.schema_version
    assert plot.provenance.author == AUTHOR and plot.provenance.recipe is None
    assert not embeddable("model_plot", plot.provenance.source, plot.provenance.recipe)
    # nothing to act on: the sanitizer only notes its own bookkeeping, if anything
    assert all(i.severity is Severity.INFO for i in issues), issues


def test_a_plotly_template_renders_as_plotly_on_a_stored_plot() -> None:
    doc, ex = _own(VECTOR)
    assert doc.plot_kind == "plotly"
    stored = _as_stored(ex)
    plot, issues = apply_chart_template(doc, stored, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert (plot.id, plot.kind, plot.title) == ("lib.own-picture", "plotly", ex.title)
    assert plot.schema_version == ex.schema_version
    assert plot.spec["data"] == sanitize_plot(ex).plot.spec["data"]
    # the stored plot's data_ref datasets pass through as they are
    assert plot.model_dump(mode="json")["datasets"] == stored.model_dump(mode="json")["datasets"]
    assert plot.provenance.author == AUTHOR and plot.provenance.recipe is None
    assert plot.provenance.source == "author"
    assert not embeddable("model_plot", plot.provenance.source, plot.provenance.recipe)


def test_a_change_to_a_plotly_template_modifies_that_picture() -> None:
    doc, ex = _own(VECTOR)
    raw = doc.model_dump(mode="json", by_alias=True)
    raw["plot"]["layout"]["xaxis"] = {
        **raw["plot"]["layout"].get("xaxis", {}),
        "title": {"text": "East"},
    }
    raw["plot"]["data"][0]["colorscale"] = "Viridis"
    plot, issues = apply_chart_template(_doc(raw), ex, author=AUTHOR)
    assert plot is not None, _errors(issues)
    layout, data = plot.spec["layout"], plot.spec["data"]
    assert isinstance(layout, dict) and isinstance(data, list)
    assert layout["xaxis"]["title"] == {"text": "East"}  # type: ignore[index,call-overload]
    assert data[0]["colorscale"] == "Viridis"  # type: ignore[index,call-overload]
    # everything else is still the platform's picture
    theirs = sanitize_plot(ex).plot.spec["data"]
    assert isinstance(theirs, list)
    assert data[1:] == theirs[1:]


def _trace(**attrs: Any) -> dict[str, Any]:
    return {"data": [{"type": "scatter", **attrs}], "layout": {}}


@pytest.mark.parametrize(
    ("plot", "pointer", "message"),
    [
        (
            _trace(x=[1, 2, 3], y={"$ref": "arrows.y__0"}),
            "/plot/data/0/x",
            CARRIED,
        ),
        (
            _trace(
                x={"$ref": "arrows.x__0"},
                y={"dtype": "f8", "bdata": "AAAAAAAA8D8=", "shape": "1"},
            ),
            "/plot/data/0/y",
            CARRIED,
        ),
        (
            _trace(x={"$ref": "arrows.x__0"}, y={"$ref": "arrows.y__0"}, text=["a", "b"]),
            "/plot/data/0/text",
            CARRIED,
        ),
        (
            _trace(
                x={"$ref": "arrows.x__0"},
                y={"$ref": "arrows.y__0"},
                marker={"color": ["#0072b2", "#c00f2c"]},
            ),
            "/plot/data/0/marker/color",
            CARRIED,
        ),
        (
            {
                "data": [
                    {"type": "scatter", "x": {"$ref": "arrows.x__0"}},
                    {"type": "image", "source": "data:image/png;base64,iVBORw0KGgo="},
                ]
            },
            "/plot/data/1/source",
            CARRIED,
        ),
        (
            {
                "data": [{"type": "scatter", "x": {"$ref": "arrows.x__0"}}],
                "frames": [{"data": [{"x": [1, 2]}]}],
            },
            "/plot/frames/0/data/0/x",
            CARRIED,
        ),
        (
            _trace(x={"$ref": "secrets.x"}, y={"$ref": "arrows.y__0"}),
            "/plot/data/0/x/$ref",
            "The source plot has no dataset 'secrets'.",
        ),
        (
            {"data": [{"type": "scatter", "mode": "lines"}], "layout": {}},
            "/plot/data",
            "The chart reads no dataset.",
        ),
        (
            {"datasets": {"arrows": [{"x__0": 1}]}, **_trace(x={"$ref": "arrows.x__0"})},
            "/plot/datasets",
            CARRIED,
        ),
    ],
)
def test_plotly_structure_refusals(plot: dict[str, Any], pointer: str, message: str) -> None:
    doc, ex = _own(VECTOR)
    raw = {**doc.model_dump(mode="json", by_alias=True), "plot": plot}
    doc = _doc(raw)
    assert (pointer, message) in _errors(check_chart_template(doc, ex))
    out, issues = apply_chart_template(doc, ex, author=AUTHOR)
    assert out is None
    assert (pointer, message) in _errors(issues)
    assert all(i.code is ErrorCode.LIBRARY_INVALID for i in issues if i.is_error)


def test_a_styling_array_is_not_data_in_a_plotly_template() -> None:
    """Colour scales, tick positions and one colour for a whole trace are styling."""
    doc, ex = _own(VECTOR)
    raw = doc.model_dump(mode="json", by_alias=True)
    raw["plot"] = {
        "data": [
            {
                "type": "scatter",
                "mode": "markers",
                "x": {"$ref": "arrows.x__0"},
                "y": {"$ref": "arrows.y__0"},
                "marker": {
                    "color": "#0072b2",
                    "size": 6,
                    "colorscale": [[0, "#ffffff"], [1, "#0072b2"]],
                },
            }
        ],
        "layout": {"xaxis": {"tickvals": [-1, 0, 1], "title": {"text": "East"}}},
    }
    plot, issues = apply_chart_template(_doc(raw), ex, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert plot.kind == "plotly"


def test_the_plotly_sanitizer_still_refuses_unsafe_figures() -> None:
    doc, ex = _own(VECTOR)
    raw = doc.model_dump(mode="json", by_alias=True)
    for plot, pointer in (
        ({"data": [{"type": "scattermap", "lat": {"$ref": "arrows.y__0"}}]}, "/plot/data/0/type"),
        (
            {
                "data": [{"type": "scatter", "x": {"$ref": "arrows.x__0"}}],
                "layout": {"images": [{"source": "https://evil.test/x.png"}]},
            },
            "/plot/layout/images/0/source",
        ),
        (
            {
                "data": [{"type": "scatter", "x": {"$ref": "arrows.x__0"}}],
                "config": {"plotlyServerURL": "https://evil.test"},
            },
            "/plot/config",
        ),
    ):
        out, issues = apply_chart_template(_doc({**raw, "plot": plot}), ex, author=AUTHOR)
        assert out is None, plot
        errors = [i for i in issues if i.is_error]
        assert errors and errors[0].pointer.startswith(pointer), _errors(issues)


def test_role_bindings_are_refused_on_a_plotly_template() -> None:
    doc, ex = _own(VECTOR)
    raw = {**doc.model_dump(mode="json", by_alias=True), "bindings": {"y": "role:target"}}
    out, issues = apply_chart_template(_doc(raw), ex, schema=SCHEMA, author=AUTHOR)
    assert out is None
    assert _errors(issues) == [
        (
            "/bindings",
            "Role bindings fill Vega-Lite fields. A Plotly chart template cannot use them.",
        )
    ]


SIMPLE_KINDS: dict[str, dict[str, Any]] = {
    # what `simpleSpec` (apps/web chart-starters.ts) builds over sci.vector_field's data
    "histogram": {
        "data": {"name": "cells"},
        "width": 560,
        "height": 260,
        "mark": {"type": "bar", "color": "#0072b2"},
        "encoding": {
            "x": {
                "field": "mean__0",
                "type": "quantitative",
                "title": None,
                "bin": {"maxbins": 30},
            },
            "y": {"aggregate": "count", "type": "quantitative", "title": "Count"},
        },
    },
    "boxplot": {
        "data": {"name": "cells"},
        "width": 560,
        "height": 260,
        "mark": {"type": "boxplot", "color": "#0072b2"},
        "encoding": {"y": {"field": "mean__0", "type": "quantitative", "title": None}},
    },
    "heatmap": {
        "data": {"name": "cells"},
        "width": 560,
        "height": 260,
        "mark": {"type": "rect"},
        "encoding": {
            "x": {"field": "x", "type": "ordinal", "title": None},
            "y": {"field": "y", "type": "ordinal", "title": None},
            "color": {
                "field": "mean__0",
                "type": "quantitative",
                "title": None,
                "aggregate": "mean",
            },
        },
    },
    "scatter": {
        "data": {"name": "arrows"},
        "width": 560,
        "height": 260,
        "mark": {"type": "point", "filled": True, "color": "#0072b2"},
        "encoding": {
            "x": {"field": "x__0", "type": "quantitative", "title": "x"},
            "y": {"field": "y__0", "type": "quantitative", "title": "y"},
        },
    },
    "stacked": {
        "data": {"name": "cells"},
        "width": 560,
        "height": 260,
        "mark": {"type": "bar"},
        "encoding": {
            "x": {"field": "x", "type": "ordinal", "title": None},
            "y": {
                "field": "mean__0",
                "type": "quantitative",
                "title": None,
                "aggregate": "sum",
                "stack": "zero",
            },
            "color": {"field": "y", "type": "quantitative", "title": None},
        },
    },
}


@pytest.mark.parametrize("kind", sorted(SIMPLE_KINDS))
def test_other_kinds_of_chart_from_a_plotly_charts_data(kind: str) -> None:
    doc, ex = _own(VECTOR)
    raw = doc.model_dump(mode="json", by_alias=True)
    raw.pop("plot_kind")  # a Vega-Lite chart: the default
    raw["plot"] = SIMPLE_KINDS[kind]
    plot, issues = apply_chart_template(_doc(raw), ex, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert plot.kind == "vega-lite" and plot.schema_version == "v5"
    assert plot.spec["mark"] == SIMPLE_KINDS[kind]["mark"]
    assert plot.datasets == ex.datasets
    assert plot.provenance.author == AUTHOR


def test_a_template_saved_before_plot_kind_is_vega_lite(stored: PlotSpec) -> None:
    """``plot_kind`` is optional: a v0.18 document has none and applies as before."""
    assert "plot_kind" not in POINTS
    doc = _doc()
    assert doc.plot_kind == "vega-lite"
    plot, issues = apply_chart_template(doc, stored, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert (plot.kind, plot.schema_version) == ("vega-lite", stored.schema_version)
    assert [(i.pointer, i.message) for i in issues] == [("/plot/$schema", "added $schema")]


def test_the_builders_style_choices_pass_the_sanitizer() -> None:
    """What "Change how it looks" writes (apps/web chart-starters.ts `restyle`,
    chart-plotly.ts `restylePlotly`): titles, a named colour scale, weights, no legend."""
    doc, ex = _own(VECTOR)
    raw = doc.model_dump(mode="json", by_alias=True)
    vega = copy.deepcopy(SIMPLE_KINDS["heatmap"])
    vega["title"] = "Mean of each cell"
    vega["encoding"]["color"]["scale"] = {"scheme": "viridis"}
    vega["encoding"]["x"]["title"] = "East"
    vega["config"] = {"legend": {"disable": True}}
    lines = copy.deepcopy(SIMPLE_KINDS["scatter"])
    lines["layer"] = [
        {"mark": {"type": "line", "color": "#00704e", "strokeWidth": 3.2}},
        {"mark": {"type": "point", "filled": True, "size": 76.8}},
    ]
    del lines["mark"]
    for spec in (vega, lines):
        plot, issues = apply_chart_template(
            _doc({**raw, "plot": spec, "plot_kind": "vega-lite"}), ex, author=AUTHOR
        )
        assert plot is not None, _errors(issues)
    for scale in ("Blues", "Viridis", "Magma", "Cividis", "RdBu"):
        figure = copy.deepcopy(raw["plot"])
        figure["data"][0]["colorscale"] = scale
        figure["data"][2]["line"] = {"color": "#00704e", "width": 4.8}
        figure["data"][3]["mode"] = "lines+markers"
        figure["data"][3]["marker"] = {"size": 9.6}
        figure["layout"]["title"] = {"text": "Traction"}
        figure["layout"]["xaxis2"]["title"] = {"text": "East"}
        figure["layout"]["showlegend"] = False
        plot, issues = apply_chart_template(_doc({**raw, "plot": figure}), ex, author=AUTHOR)
        assert plot is not None, (scale, _errors(issues))
        assert plot.spec["data"][0]["colorscale"] == scale  # type: ignore[index,call-overload]


def test_the_chart_builder_offers_palette_colours() -> None:
    """The colours the builder swaps to are the recipe palette's legible swatches (light
    values), so the plot sandbox gives each its dark variant: the web table mirrors
    :data:`mapi_plots.palette.PALETTE`."""
    from mapi_plots.palette import PALETTE

    ts = Path(__file__).parents[3] / "apps/web/src/features/library/chart-starters.ts"
    if not ts.is_file():
        pytest.skip("the web sources are not in this checkout")
    rows = re.findall(
        r'\{ name: "(\w+)", label: "[^"]+", value: "(#[0-9a-f]{6})" \}', ts.read_text()
    )
    assert len(rows) >= 5
    for name, value in rows:
        assert PALETTE[name].light == value, name
        assert PALETTE[name].legible, name


# --------------------------------------- v0.22: a template tied to no chart reads tables

FIT, FAN = "core.fit_vs_actual", "core.ppc_fan"
READS: dict[str, Any] = {
    "apiVersion": "mapi/v1",
    "kind": "ChartTemplate",
    "metadata": {"name": "fit-over-fan", "title": "Actual values over the fan"},
    "reads": {"fit": f"{FIT}@^1/points", "fan": f"{FAN}/fan"},
    "plot": {
        "layer": [
            {
                "data": {"name": "fan"},
                "mark": {"type": "area", "opacity": 0.3},
                "encoding": {
                    "x": {"field": "x", "type": "temporal"},
                    "y": {"field": "lo_90", "type": "quantitative"},
                    "y2": {"field": "hi_90"},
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
    "caption_plain": "Dots are the actual values. The band is the model's range.",
}


@pytest.fixture(scope="module")
def examples() -> dict[str, PlotSpec]:
    """The catalog example of each recipe ``READS`` reads, by recipe id."""
    out = {rid: get_recipe(rid).example_spec() for rid in (FIT, FAN)}
    assert all(v is not None for v in out.values())
    return out


@pytest.fixture(scope="module")
def stored_plots(examples: dict[str, PlotSpec]) -> dict[str, PlotSpec]:
    """A model version's stored plots of those recipes (data_ref datasets)."""
    return {rid: _as_stored(ex) for rid, ex in examples.items()}


def _reads(**patch: Any) -> ChartTemplateDoc:
    return _doc({**copy.deepcopy(READS), **patch})


def test_a_template_reads_tables_of_several_plots(stored_plots: dict[str, PlotSpec]) -> None:
    doc = _reads()
    plot, issues = apply_chart_template(doc, stored_plots, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert (plot.id, plot.kind, plot.title) == (
        "lib.fit-over-fan",
        "vega-lite",
        "Actual values over the fan",
    )
    # each table is the named dataset reference of its plot, under the alias: no other
    # dataset of those plots comes along, and no data is copied
    assert plot.datasets == {
        "fit": stored_plots[FIT].datasets["points"],
        "fan": stored_plots[FAN].datasets["fan"],
    }
    assert {d.kind for d in plot.datasets.values()} == {"data_ref"}
    layers = plot.spec["layer"]
    assert isinstance(layers, list)
    assert [layer["data"] for layer in layers] == [{"name": "fan"}, {"name": "fit"}]  # type: ignore[index,call-overload]
    assert plot.schema_version == stored_plots[FIT].schema_version
    assert plot.caption_plain == READS["caption_plain"]
    # an authored chart, as every chart template: never embeddable
    assert plot.provenance.author == AUTHOR and plot.provenance.recipe is None
    assert plot.provenance.source == "author"
    assert not embeddable("model_plot", plot.provenance.source, plot.provenance.recipe)
    assert plot.provenance.generated_at == max(
        p.provenance.generated_at for p in stored_plots.values()
    )
    assert all(i.severity is Severity.INFO for i in issues)


def test_a_tables_template_previews_on_the_examples(examples: dict[str, PlotSpec]) -> None:
    doc = _reads()
    assert _errors(check_chart_template(doc, examples)) == []
    plot, issues = apply_chart_template(doc, examples, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert plot.datasets == {
        "fit": examples[FIT].datasets["points"],
        "fan": examples[FAN].datasets["fan"],
    }
    assert {d.kind for d in plot.datasets.values()} == {"inline_arrow"}


@pytest.mark.parametrize(
    ("reads", "drop", "pointer", "message"),
    [
        (
            READS["reads"],
            FAN,
            "/reads/fan",
            "This model version has no chart made by 'core.ppc_fan', "
            "so the table 'fan' cannot be read.",
        ),
        (
            {"fit": f"{FIT}/points", "fan": f"{FAN}/bands"},
            None,
            "/reads/fan",
            "The chart made by 'core.ppc_fan' has no table 'bands'. It has: fan.",
        ),
        (
            {"fit": f"{FIT}/points", "fan": f"{FAN}@^2/fan"},
            None,
            "/reads/fan",
            "Version 1.0.0 of 'core.ppc_fan' is not in the range '^2'.",
        ),
    ],
)
def test_a_version_without_a_table_is_refused_at_the_entry(
    stored_plots: dict[str, PlotSpec],
    reads: dict[str, str],
    drop: str | None,
    pointer: str,
    message: str,
) -> None:
    doc = _reads(reads=reads)
    plots = {k: v for k, v in stored_plots.items() if k != drop}
    plot, issues = apply_chart_template(doc, plots, author=AUTHOR)
    assert plot is None
    assert _errors(issues) == [(pointer, message)]
    assert all(i.code is ErrorCode.LIBRARY_INVALID for i in issues)
    assert (pointer, message) in _errors(check_chart_template(doc, plots))


def test_tables_come_only_from_recipe_plots(stored_plots: dict[str, PlotSpec]) -> None:
    # a plot filed under another recipe's id, and a chart someone authored, are not sources
    swapped = {FIT: stored_plots[FAN], FAN: stored_plots[FAN]}
    _, issues = apply_chart_template(_reads(), swapped, author=AUTHOR)
    assert _errors(issues) == [
        ("/reads/fit", "The plot is made by 'core.ppc_fan', not by 'core.fit_vs_actual'.")
    ]
    authored, _ = apply_chart_template(_reads(), stored_plots, author=AUTHOR)
    assert authored is not None
    _, issues = apply_chart_template(_reads(), {**stored_plots, FAN: authored}, author=AUTHOR)
    assert _errors(issues) == [("/reads/fan", "The plot is not made by a platform recipe.")]


@pytest.mark.parametrize(
    ("layer", "pointer", "message"),
    [
        (
            {"data": {"name": "points"}, "mark": "point"},
            "/plot/layer/1/data/name",
            "The template reads no table named 'points'.",
        ),
        (
            {"data": {"values": [{"x": 1}]}, "mark": "point"},
            "/plot/layer/1/data",
            'A chart template reads data only by dataset name: {"name": "<dataset>"}.',
        ),
        (
            {
                "data": {"name": "fit"},
                "mark": "point",
                "encoding": {"y": {"field": "lo_90", "type": "quantitative"}},
            },
            "/plot/layer/1/encoding/y/field",
            "The dataset fit has no column 'lo_90'.",
        ),
    ],
)
def test_a_tables_template_keeps_the_structure_rules(
    stored_plots: dict[str, PlotSpec], layer: dict[str, Any], pointer: str, message: str
) -> None:
    raw = copy.deepcopy(READS)
    raw["plot"]["layer"][1] = layer
    plot, issues = apply_chart_template(_doc(raw), stored_plots, author=AUTHOR)
    assert plot is None
    assert (pointer, message) in _errors(issues)
    carried = copy.deepcopy(READS)
    carried["plot"]["datasets"] = {"fit": [{"x": 1}]}
    plot, issues = apply_chart_template(_doc(carried), stored_plots, author=AUTHOR)
    assert plot is None and ("/plot/datasets", CARRIED) in _errors(issues)


def test_a_plotly_template_reads_tables_by_reference() -> None:
    ex = get_recipe(VECTOR).example_spec()
    fan = get_recipe(FAN).example_spec()
    assert ex is not None and fan is not None
    plots = {VECTOR: _as_stored(ex), FAN: _as_stored(fan)}
    raw = {
        **copy.deepcopy(READS),
        "reads": {"flow": f"{VECTOR}/arrows", "fan": f"{FAN}/fan"},
        "plot_kind": "plotly",
        "plot": {
            "data": [
                {"type": "scatter", "x": {"$ref": "flow.x__0"}, "y": {"$ref": "flow.y__0"}},
                {"type": "scatter", "x": {"$ref": "fan.x"}, "y": {"$ref": "fan.point"}},
            ],
            "layout": {"showlegend": False},
        },
    }
    plot, issues = apply_chart_template(_doc(raw), plots, author=AUTHOR)
    assert plot is not None, _errors(issues)
    assert plot.kind == "plotly" and plot.schema_version == ex.schema_version
    assert plot.datasets == {
        "flow": plots[VECTOR].datasets["arrows"],
        "fan": plots[FAN].datasets["fan"],
    }
    # the figure reads by alias: the plot's own dataset name is not one
    raw["plot"]["data"][0]["x"] = {"$ref": "arrows.x__0"}
    plot, issues = apply_chart_template(_doc(raw), plots, author=AUTHOR)
    assert plot is None
    assert _errors(issues) == [
        ("/plot/data/0/x/$ref", "The template reads no table named 'arrows'.")
    ]


def test_the_columns_of_tables_are_checked_when_all_are_known(
    examples: dict[str, PlotSpec],
) -> None:
    # every recipe READS reads publishes its columns: nothing to warn about
    assert check_chart_template(_reads(), examples) == [
        i for i in check_chart_template(_reads(), examples) if i.severity is Severity.INFO
    ]
    ex = get_recipe(VECTOR).example_spec()
    assert ex is not None
    doc = _reads(
        reads={"fit": f"{FIT}/points", "flow": f"{VECTOR}/arrows"},
        plot={
            "layer": [
                {"data": {"name": "fit"}, "mark": "point"},
                {
                    "data": {"name": "flow"},
                    "mark": "point",
                    "encoding": {"x": {"field": "anything", "type": "quantitative"}},
                },
            ]
        },
    )
    issues = check_chart_template(doc, {FIT: examples[FIT], VECTOR: ex})
    warnings = [i for i in issues if i.severity is Severity.WARNING]
    assert [(i.pointer, i.severity, i.message) for i in warnings] == [
        (
            "/reads",
            Severity.WARNING,
            "The columns of these tables are not known. Only the table names are checked.",
        )
    ]


def test_a_source_template_takes_its_plot_by_recipe_id_too(stored: PlotSpec) -> None:
    """The server hands plots by recipe id; a ``source_recipe`` template reads its one."""
    direct = apply_chart_template(_doc(), stored, author=AUTHOR)
    by_id = apply_chart_template(_doc(), {FIT: stored}, author=AUTHOR)
    assert by_id == direct and direct[0] is not None
    plot, issues = apply_chart_template(_doc(), {}, author=AUTHOR)
    assert plot is None
    assert _errors(issues) == [
        ("/source_recipe", "This model version has no chart made by 'core.fit_vs_actual'.")
    ]
