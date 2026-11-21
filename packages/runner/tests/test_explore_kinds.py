"""The Model Explorer reads what each kind of fit provides (v0.22): feature importances of a
tree model, the training history of a model that trains in steps, the hidden states of a
regime model, the classes of a classifier, the effect of an intervention model, and the fit
and residuals of a model whose data has rows instead of periods. A fit that provides none of
them keeps the views it had."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from gov_fixtures import FakeCtx, fit, linear_data, linear_spec
from mapi_conformance.runner import load_fixture
from mapi_plots.explorer import explorer_plots
from mapi_plots.sanitize import sanitize_plot
from mapi_runner.worker import explore_model
from mapi_runner.worker.explore import write_sections
from mapi_runner.worker.explore_data import SectionSkipped
from mapi_runner.worker.explore_model import FIT_SECTIONS, MODEL_SECTION_FUNCS, ModelContext
from mapi_runner.worker.modelview import Prediction
from mapi_sdk.bundle import Bundle
from mapi_sdk.harness import fit_spec
from mapi_sdk.registry import default_registry

pytestmark = [pytest.mark.unit, pytest.mark.filterwarnings("ignore")]


@pytest.fixture(scope="module")
def linear() -> tuple[Bundle, xr.Dataset]:
    data = linear_data()
    return fit(linear_spec(), data, default_registry()), data


def _ctx(fitted: tuple[Bundle, xr.Dataset], **groups: xr.Dataset) -> ModelContext:
    """A fit with extra bundle groups, as a plugin that writes them would leave it."""
    bundle, data = fitted
    b = copy.copy(bundle)
    b.model = copy.copy(bundle.model)
    b.model.groups = {**bundle.model.groups, **groups}
    b.model.learned = dict(bundle.model.learned)
    b.metrics = bundle.metrics.model_copy(deep=True)
    return ModelContext(b, data, default_registry(), ref="model://p/lin@v1")


def _view(c: ModelContext, section: str) -> dict[str, Any]:
    view = MODEL_SECTION_FUNCS[section](c).model_dump(mode="json", exclude_none=True)
    json.dumps(view, allow_nan=False)
    for p in explorer_plots(view):
        sanitize_plot(p)
    return view


def _rows(view: dict[str, Any], table: str) -> dict[str, dict[str, Any]]:
    return {
        i["label"]: i["values"]
        for i in view["items"]
        if i.get("kind") == "summary_row" and i.get("table") == table
    }


@pytest.fixture(scope="module")
def trees() -> tuple[Bundle, xr.Dataset]:
    """A gradient-boosted regressor: no coefficients and no contributions."""
    c = _conformance("xgb_store_demand")
    return c.bundle, c.data


def _conformance(fixture_id: str) -> ModelContext:
    fx = load_fixture(fixture_id)
    data, tables = fx.generate(0, "tiny")
    reg = default_registry().copy()
    hook = fx.hook("registry")
    if callable(hook):
        reg = hook(reg)
    bundle = fit_spec(
        fx.spec("tiny"), data, registry=reg, raw_schema=fx.raw_schema(data), side_tables=tables
    )
    return ModelContext(bundle, data, reg, ref=f"model://c/{fixture_id}@v1", side_tables=tables)


def _statuses(c: ModelContext, tmp_path: Path) -> dict[str, str]:
    index = write_sections(
        FakeCtx(tmp_path, c.registry),  # type: ignore[arg-type]
        MODEL_SECTION_FUNCS,
        FIT_SECTIONS,
        c,
        target="model",
        ref=c.ref,
    )
    return {s.section: s.status for s in index.sections}


# ----------------------------------------------------------------------- feature importances


def test_a_tree_model_shows_its_feature_importances_as_parameters(
    trees: tuple[Bundle, xr.Dataset], tmp_path: Path
) -> None:
    c = _ctx(trees)
    importance = c.bundle.model.groups["feature_importance"]["importance"]
    view = _view(c, "params")
    rows = view["rows"]
    assert {r["name"] for r in rows} == {"importance"}
    assert len(rows) == importance.sizes["feature"]
    got = {r["coords"]["feature"]: r["mean"] for r in rows}
    want = dict(zip(map(str, importance["feature"].values), importance.values, strict=True))
    assert got == pytest.approx(want)
    # the most used feature first, and no interval is invented
    assert [r["mean"] for r in rows] == sorted((r["mean"] for r in rows), reverse=True)
    assert all("lower" not in r and "sd" not in r for r in rows)
    assert "importance" in view["caption_plain"] and "direction" in view["caption_plain"]
    assert _statuses(c, tmp_path)["params"] == "ok"


def test_a_model_without_estimates_or_importances_has_no_parameters(
    linear: tuple[Bundle, xr.Dataset],
) -> None:
    c = _ctx(linear)
    c.bundle.model.groups = {
        k: v for k, v in c.bundle.model.groups.items() if k not in ("params", "coefficients")
    }
    c.bundle.model.learned.pop("params", None)
    with pytest.raises(SectionSkipped, match="keeps no parameter estimates"):
        MODEL_SECTION_FUNCS["params"](c)


# -------------------------------------------------------------------------- training history


def _history(val_tail: float) -> xr.Dataset:
    steps = np.arange(1, 41)
    train = 2.0 * np.exp(-steps / 10) + 0.1
    val = 2.0 * np.exp(-steps / 10) + 0.3
    val[25:] = val[25] + np.linspace(0, val_tail, 15)
    acc = np.stack([1 - train / 3, 1 - val / 3], axis=1)
    return xr.Dataset(
        {
            "loss": (("step", "split"), np.stack([train, val], axis=1)),
            "accuracy": (("step", "split"), acc),
            # a sampler's own statistics are not a training history
            "step_size": (("step", "split"), np.full((40, 2), 0.3)),
        },
        coords={"step": steps, "split": ["train", "val"]},
    )


def test_diagnostics_summarise_the_training_history(linear: tuple[Bundle, xr.Dataset]) -> None:
    hist = _history(val_tail=0.5)
    view = _view(_ctx(linear, metrics_history=hist), "diagnostics")
    rows = _rows(view, "training")
    assert set(rows) == {
        "loss (split=train)",
        "loss (split=val)",
        "accuracy (split=train)",
        "accuracy (split=val)",
    }
    val = hist["loss"].sel(split="val").values
    assert rows["loss (split=val)"] == pytest.approx(
        {
            "steps": 40,
            "first": val[0],
            "last": val[-1],
            "best": val.min(),
            "best_step": int(np.argmin(val)) + 1,
        }
    )
    # accuracy is better when it is higher
    acc = hist["accuracy"].sel(split="train").values
    assert rows["accuracy (split=train)"]["best"] == pytest.approx(acc.max())
    assert rows["accuracy (split=train)"]["best_step"] == 40
    titles = {i["title_plain"] for i in view["items"] if i.get("table") == "training"}
    assert titles == {"Training history"}
    # the validation loss rose after its best step: the page says so in plain words
    warn = [w for w in view["warnings_plain"] if "validation" in w]
    assert len(warn) == 1 and f"step {int(np.argmin(val)) + 1}" in warn[0]


def test_a_validation_loss_that_keeps_falling_gives_no_warning(
    linear: tuple[Bundle, xr.Dataset],
) -> None:
    view = _view(_ctx(linear, metrics_history=_history(val_tail=0.0)), "diagnostics")
    assert _rows(view, "training") and not view.get("warnings_plain")


def test_a_history_with_named_steps_counts_them_from_one(
    linear: tuple[Bundle, xr.Dataset],
) -> None:
    """Steps that are labels (epoch names), not numbers: the best step is its position."""
    hist = xr.Dataset(
        {"loss": ("step", [3.0, 1.0, 2.0])}, coords={"step": ["warmup", "epoch-1", "epoch-2"]}
    )
    rows = _rows(_view(_ctx(linear, fit_history=hist), "diagnostics"), "training")
    assert rows == {"loss": {"steps": 3, "first": 3.0, "last": 2.0, "best": 1.0, "best_step": 2}}


def test_a_sampler_history_is_not_a_training_history(linear: tuple[Bundle, xr.Dataset]) -> None:
    """What every MCMC fit logs (step size, tree depth, divergences) adds nothing: the
    diagnostics of a Bayesian model stay as they were."""
    base = _view(_ctx(linear), "diagnostics")
    sampler = _history(0.0)[["step_size"]].assign(
        divergences=(("step", "split"), np.zeros((40, 2))),
        tree_depth=(("step", "split"), np.full((40, 2), 3.0)),
    )
    assert _view(_ctx(linear, metrics_history=sampler), "diagnostics") == base
    assert not [i for i in base["items"] if i.get("kind") == "summary_row"]


# ----------------------------------------------------------------------------- hidden states


def test_diagnostics_summarise_the_hidden_states(linear: tuple[Bundle, xr.Dataset]) -> None:
    n = 30
    calm = np.where(np.arange(n) < 20, 0.9, 0.2)  # 20 periods in "calm", 10 in "busy"
    prob = np.stack([calm, 1 - calm, np.zeros(n)], axis=1)  # "idle" is never the state
    draws = np.broadcast_to(prob, (2, 5, n, 3))
    states = xr.Dataset(
        {"state_prob": (("chain", "draw", "time", "state"), draws)},
        coords={"state": ["calm", "busy", "idle"]},
    )
    view = _view(_ctx(linear, hidden_states=states), "diagnostics")
    rows = _rows(view, "states")
    assert list(rows) == ["calm", "busy", "idle"]
    assert rows["calm"] == pytest.approx({"share": 20 / 30, "mean_probability": calm.mean()})
    assert rows["busy"]["share"] == pytest.approx(10 / 30)
    assert rows["idle"] == pytest.approx({"share": 0.0, "mean_probability": 0.0})
    assert view["stats"]["state_certainty_mean"] == pytest.approx((20 * 0.9 + 10 * 0.8) / 30)
    assert any("idle" in w and "never" in w for w in view["warnings_plain"])


def test_hidden_states_without_draws_are_read_as_they_are(
    linear: tuple[Bundle, xr.Dataset],
) -> None:
    """A point estimate of the state probabilities (no chain or draw dim)."""
    prob = np.array([[0.7, 0.3], [0.6, 0.4], [0.1, 0.9], [0.2, 0.8]])
    states = xr.Dataset({"state_prob": (("time", "state"), prob)})
    view = _view(_ctx(linear, hidden_states=states), "diagnostics")
    rows = _rows(view, "states")
    assert list(rows) == ["0", "1"]
    assert rows["0"] == pytest.approx({"share": 0.5, "mean_probability": 0.4})
    assert rows["1"] == pytest.approx({"share": 0.5, "mean_probability": 0.6})


# -------------------------------------------------------------------------------- classifier


def test_diagnostics_of_a_classifier_compare_it_with_the_naive_rule(
    linear: tuple[Bundle, xr.Dataset],
) -> None:
    c = _ctx(linear)
    c.bundle.model.learned["class_labels"] = ["high", "low", "mid"]
    c.bundle.metrics.values.update({"accuracy": 0.41, "accuracy_naive": 0.45})
    view = _view(c, "diagnostics")
    assert view["stats"]["n_classes"] == 3
    assert view["stats"]["holdout_accuracy"] == pytest.approx(0.41)
    warn = [w for w in view["warnings_plain"] if "most common class" in w]
    assert len(warn) == 1 and "41%" in warn[0] and "45%" in warn[0]
    # a classifier that beats the naive rule gets no warning
    c.bundle.metrics.values.update({"accuracy": 0.8})
    assert not _view(c, "diagnostics").get("warnings_plain")


# ------------------------------------------------------------------------ intervention effect


EFFECT = "intervention effect"


def _impact(times: np.ndarray, lift: float = 5.0, n_post: int = 10) -> xr.Dataset:
    """What a causal plugin writes: the group's own dim names (``time``, ``sample``)."""
    n = times.size
    rng = np.random.default_rng(3)
    actual = np.linspace(100.0, 120.0, n)
    post = np.arange(n) >= n - n_post
    effect = np.where(post, lift, 0.0) + rng.normal(scale=0.5, size=(200, n))
    return xr.Dataset(
        {
            "actual": ("time", actual),
            "counterfactual": (("sample", "time"), actual - effect),
            "effect": (("sample", "time"), effect),
            "post": ("time", post),
        },
        coords={"time": times, "sample": np.arange(200)},
    )


def test_an_intervention_model_shows_its_effect(
    trees: tuple[Bundle, xr.Dataset], tmp_path: Path
) -> None:
    weeks = np.asarray(trees[1]["week"].values)
    impact = _impact(weeks)
    c = _ctx(trees, impact=impact)

    params = _view(c, "params")
    effect = {r["coords"]["summary"]: r for r in params["rows"] if r["name"] == EFFECT}
    assert list(effect) == ["average per period", "total"]
    assert [r["name"] for r in params["rows"][:2]] == [EFFECT, EFFECT]  # the answer comes first
    post = impact["effect"].where(impact["post"])
    assert effect["average per period"]["mean"] == pytest.approx(float(post.mean()))
    assert effect["total"]["mean"] == pytest.approx(float(post.sum("time").mean()))
    lo, hi = np.quantile(post.sum("time").values, [0.05, 0.95])
    assert effect["total"]["lower"] == pytest.approx(lo)
    assert effect["total"]["upper"] == pytest.approx(hi)
    assert effect["average per period"]["lower"] > 0  # a clear lift of 5 per period
    assert "intervention" in params["caption_plain"]

    dec = _view(c, "decomposition")
    assert list(dec["components"]) == ["without the intervention", "effect of the intervention"]
    assert dec["dim"] == "week" and len(dec["coords"]) == weeks.size
    assert pd.Timestamp(dec["coords"][-1]) == pd.Timestamp(weeks[-1])
    eff = np.asarray(dec["components"]["effect of the intervention"])
    assert np.all(eff[:-10] == 0.0)  # no effect before the intervention starts
    assert eff[-10:] == pytest.approx(impact["effect"].mean("sample").values[-10:])
    total = np.asarray(dec["components"]["without the intervention"]) + eff
    assert total[-10:] == pytest.approx(impact["actual"].values[-10:])
    assert dec["shares"]["effect of the intervention"] > 0
    assert "intervention" in dec["caption_plain"]
    status = _statuses(c, tmp_path)
    assert status["params"] == "ok" and status["decomposition"] == "ok"
    # without the group, the tree model divides nothing: the section does not apply
    assert _statuses(_ctx(trees), tmp_path / "plain")["decomposition"] == "skipped"


def test_the_contributions_of_a_model_win_over_an_impact_group(
    linear: tuple[Bundle, xr.Dataset],
) -> None:
    c = _ctx(linear, impact=_impact(np.asarray(linear[1]["time"].values)))
    assert set(_view(c, "decomposition")["components"]) == {"intercept", "spend", "price"}


def test_an_intervention_without_periods_after_it_adds_no_effect_rows(
    linear: tuple[Bundle, xr.Dataset],
) -> None:
    c = _ctx(linear, impact=_impact(np.asarray(linear[1]["time"].values), n_post=0))
    assert not [r for r in _view(c, "params")["rows"] if r["name"] == EFFECT]


# ------------------------------------------------------------------- rows instead of periods


def _by_site(linear: tuple[Bundle, xr.Dataset], monkeypatch: pytest.MonkeyPatch) -> ModelContext:
    """A model whose data has one value for each site (no time): its predictions pair the
    observed target with the fitted value of each site."""
    rng = np.random.default_rng(5)
    sites = [f"s{i:02d}" for i in range(40)]
    fitted = xr.DataArray(np.linspace(10.0, 30.0, 40), dims="site", coords={"site": sites})
    observed = fitted + rng.normal(scale=1.0, size=40)
    data = xr.Dataset({"y": observed})
    pred = Prediction("y", "y", observed, fitted, lower=fitted - 2.0, upper=fitted + 2.0)
    monkeypatch.setattr(explore_model, "predict", lambda *_a, **_k: [pred])
    return ModelContext(linear[0], data, default_registry(), ref="model://p/sites@v1")


def test_a_model_over_rows_shows_its_fit_and_residuals(
    linear: tuple[Bundle, xr.Dataset], monkeypatch: pytest.MonkeyPatch
) -> None:
    c = _by_site(linear, monkeypatch)
    assert c.time_dim is None
    fit_view = _view(c, "fit")
    assert fit_view["dim"] == "site" and "split_at" not in fit_view
    assert fit_view["series"][0]["coords"][:2] == ["s00", "s01"]
    assert len(fit_view["series"][0]["values"]) == 40
    assert fit_view["fitted"][0]["quantiles"] == [0.05, 0.5, 0.95]
    assert "site" in fit_view["caption_plain"] and "periods" not in fit_view["caption_plain"]

    res = _view(c, "residuals")
    assert len(res["series"][0]["values"]) == 40 and res["histogram"] and res["qq"]
    # rows have no order: no autocorrelation and no test for it
    assert "acf" not in res or res["acf"] == []
    assert {t["test"] for t in res["tests"]} == {"test.jarque_bera", "test.breusch_pagan"}
    assert "over time" not in res["caption_plain"] and "site" in res["caption_plain"]


def test_a_model_over_a_grid_without_time_still_has_no_fit_view(
    linear: tuple[Bundle, xr.Dataset], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An image or a matrix of pairs has no single row order: the view does not apply (the
    fields view shows such outputs)."""
    grid = xr.DataArray(np.ones((4, 5)), dims=("row", "col"))
    pred = Prediction("y", "y", grid, grid)
    monkeypatch.setattr(explore_model, "predict", lambda *_a, **_k: [pred])
    c = ModelContext(linear[0], xr.Dataset({"y": grid}), default_registry())
    for section in ("fit", "residuals"):
        with pytest.raises(SectionSkipped, match="time dimension"):
            MODEL_SECTION_FUNCS[section](c)


def test_a_target_of_labels_or_on_a_grid_is_not_scored_for_a_fit_view(
    linear: tuple[Bundle, xr.Dataset], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A classifier's text labels and an image have no fit-vs-actual view: the explorer says
    so without an in-sample score (a fit run does not pay for a view it cannot make)."""
    calls: list[int] = []
    monkeypatch.setattr(explore_model, "predict", lambda *_a, **_k: calls.append(1) or [])
    labels = xr.Dataset({"y": ("site", np.array(["a", "b", "a"]))})
    image = xr.Dataset({"y": (("row", "col"), np.ones((3, 3)))})
    for data in (labels, image):
        c = ModelContext(linear[0], data, default_registry())
        for section in ("fit", "residuals"):
            with pytest.raises(SectionSkipped, match="time dimension"):
                MODEL_SECTION_FUNCS[section](c)
    assert calls == []


def test_a_model_that_cannot_predict_its_rows_is_asked_once(
    linear: tuple[Bundle, xr.Dataset], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def refuse(*_a: Any, **_k: Any) -> list[Prediction]:
        calls.append(1)
        raise RuntimeError("no score path for this data")

    monkeypatch.setattr(explore_model, "predict", refuse)
    c = ModelContext(linear[0], xr.Dataset({"y": ("site", np.ones(5))}), default_registry())
    for section in ("fit", "residuals"):
        with pytest.raises(SectionSkipped, match="time dimension"):
            MODEL_SECTION_FUNCS[section](c)
    assert calls == [1]  # the residuals view does not score again


def test_a_model_that_cannot_predict_its_rows_has_no_fit_view(
    linear: tuple[Bundle, xr.Dataset], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_a: Any, **_k: Any) -> list[Prediction]:
        raise RuntimeError("no score path for this data")

    monkeypatch.setattr(explore_model, "predict", refuse)
    c = ModelContext(linear[0], xr.Dataset({"y": ("site", np.ones(5))}), default_registry())
    with pytest.raises(SectionSkipped, match="time dimension"):
        MODEL_SECTION_FUNCS["fit"](c)


# ---------------------------------------------------- existing behaviour of the other families

_SM = {"params", "diagnostics", "fit", "residuals"}
UNCHANGED: dict[str, set[str]] = {
    # fixture: the fit-time sections with a view (the others are skipped), as before v0.22
    "sm_arimax": _SM,
    "sm_vecm_macro": _SM | {"irf", "fevd"},
    "mmm_frequentist": _SM | {"decomposition"},
}


@pytest.mark.parametrize("fixture_id", sorted(UNCHANGED))
def test_mmm_and_statsmodels_sections_are_unchanged(fixture_id: str, tmp_path: Path) -> None:
    c = _conformance(fixture_id)
    status = _statuses(c, tmp_path)
    assert list(status) == list(FIT_SECTIONS)
    assert {s for s, st in status.items() if st == "ok"} == UNCHANGED[fixture_id]
    assert {s for s, st in status.items() if st == "skipped"} == set(FIT_SECTIONS) - UNCHANGED[
        fixture_id
    ]
    diag = _view(c, "diagnostics")
    assert not [i for i in diag["items"] if i.get("kind") == "summary_row"]
    assert "n_classes" not in diag["stats"] and "state_certainty_mean" not in diag["stats"]
    assert not {EFFECT, "importance"} & {r["name"] for r in _view(c, "params")["rows"]}
    # the residuals over time keep their autocorrelation and its test
    res = _view(c, "residuals")
    assert res["acf"] and "test.ljung_box" in {t["test"] for t in res["tests"]}


def test_a_plain_regression_keeps_its_views(linear: tuple[Bundle, xr.Dataset]) -> None:
    c = _ctx(linear)
    diag = _view(c, "diagnostics")
    assert set(diag["stats"]) == {"holdout_rmse", "holdout_mae", "holdout_mape"}
    assert diag["items"] == [] and not diag.get("warnings_plain")
    params = _view(c, "params")
    assert {r["name"] for r in params["rows"]} == {"coefficient", "intercept"}
    assert set(_view(c, "decomposition")["components"]) == {"intercept", "spend", "price"}
    # the views over time keep their time-series reading
    res = _view(c, "residuals")
    assert res["acf"] and len(res["tests"]) == 4
    assert res["caption_plain"].startswith("Shows the errors of the model over time.")
    fit_view = _view(c, "fit")
    assert fit_view["dim"] == "time" and fit_view["split_at"] == "2023-10-08"
    assert fit_view["caption_plain"].endswith("at the right of the line.")


# ----------------------------------------------------------- real fits of the other families


@pytest.mark.slow
def test_a_causal_impact_fit_shows_the_effect_and_its_parts() -> None:
    c = _conformance("causal_impact")
    params = _view(c, "params")
    assert [r["name"] for r in params["rows"][:2]] == [EFFECT, EFFECT]
    learned = c.bundle.model.learned["effect"]
    total = next(r for r in params["rows"] if r["coords"].get("summary") == "total")
    assert total["mean"] == pytest.approx(learned["total"]["mean"], rel=1e-6)  # type: ignore[index, call-overload]
    dec = _view(c, "decomposition")
    assert list(dec["components"]) == ["without the intervention", "effect of the intervention"]
    assert pd.Timestamp(dec["coords"][0]) == pd.Timestamp(c.data["week"].values[0])


@pytest.mark.slow
def test_a_hidden_markov_fit_shows_the_time_in_each_state() -> None:
    c = _conformance("e24")
    view = _view(c, "diagnostics")
    rows = _rows(view, "states")
    assert len(rows) == c.bundle.model.learned["n_states"]
    assert sum(r["share"] for r in rows.values()) == pytest.approx(1.0)
    assert 0.5 <= view["stats"]["state_certainty_mean"] <= 1.0


@pytest.mark.slow
@pytest.mark.parametrize(
    ("fixture_id", "dim"), [("e18_areal", "district"), ("e23_phylo", "species")]
)
def test_a_science_model_over_rows_shows_its_fit_and_residuals(
    fixture_id: str, dim: str, tmp_path: Path
) -> None:
    c = _conformance(fixture_id)
    status = _statuses(c, tmp_path)
    assert status["fit"] == "ok" and status["residuals"] == "ok", status
    assert _view(c, "fit")["dim"] == dim
