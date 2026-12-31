"""``core.formula``: grammar, allow-list, evaluation and the step's schema behaviour."""

from __future__ import annotations

from typing import Any

import mapi_steps as ms
import numpy as np
import pytest
import xarray as xr
from mapi_sdk.schema import infer_schema
from mapi_sdk.steps import StepContext
from mapi_spec.errors import ErrorCode, MapiError
from mapi_steps.formula import FormulaError, compile_formula, evaluate

pytestmark = pytest.mark.unit


def ev(expr: str, ds: xr.Dataset) -> Any:
    return evaluate(compile_formula(expr), ds)


def test_arithmetic_precedence_and_functions(weekly: xr.Dataset) -> None:
    y, p = weekly["y"], weekly["price"]
    xr.testing.assert_allclose(ev("1 + 2 * y ** 2 / 4 - -y", weekly), 1 + 2 * y**2 / 4 + y)
    xr.testing.assert_allclose(ev("log1p(y) + exp(0) * abs(-y)", weekly), np.log1p(y) + abs(y))
    xr.testing.assert_allclose(ev("fillna(price, 0)", weekly), p.fillna(0))
    xr.testing.assert_allclose(ev("clip(y, 300, 400)", weekly), y.clip(300, 400))
    xr.testing.assert_allclose(ev("minimum(y, 350)", weekly), np.minimum(y, 350))
    xr.testing.assert_allclose(
        ev("where(y > 350 & ~isnull(price), 1, 0)", weekly), xr.where((y > 350) & p.notnull(), 1, 0)
    )
    xr.testing.assert_allclose(
        ev("mean(spend, 'channel', 'geo')", weekly), weekly["spend"].mean(["channel", "geo"])
    )
    xr.testing.assert_allclose(ev("expit(logit(share))", weekly), weekly["share"])
    assert ev("2 ** 3 + 1", weekly) == 9.0
    assert bool((ev("(y >= 0) | (y != y)", weekly)).all())


def test_var_function_reaches_odd_names(weekly: xr.Dataset) -> None:
    ds = weekly.rename({"price": "unit-price"})
    xr.testing.assert_allclose(ev("var('unit-price') * 2", ds), ds["unit-price"] * 2)


@pytest.mark.parametrize(
    ("expr", "message"),
    [
        ("__import__('os')", "unknown function"),
        ("y.__class__", "does not parse"),
        ("y[0]", "does not parse"),
        ("lambda: 1", "does not parse"),
        ("open('x')", "unknown function"),
        ("log(y, 2)", "takes 1"),
        ("where(y, 1)", "takes 3"),
        ("sum(y, channel)", "strings"),
        ("log('y')", "string"),
        ("'just text'", "bare string"),
        ("var(y)", "string"),
        ("1 +", "does not parse"),
        ("y" + " + y" * 600, "too large"),
        ("x" * 5000, "longer than"),
    ],
)
def test_rejections(expr: str, message: str) -> None:
    with pytest.raises(FormulaError, match=message):
        compile_formula(expr)


def test_settings_validation_rejects_bad_formulas() -> None:
    with pytest.raises(MapiError) as err:
        ms.FormulaStep().parse_settings({"out": "z", "expr": "eval('1')"})
    assert err.value.code is ErrorCode.SETTINGS_INVALID


def test_step_dims_broadcast_and_errors(weekly: xr.Dataset) -> None:
    inst = ms.FormulaStep()
    ctx = StepContext(step_id="t", schema=infer_schema(weekly, targets=["y"]))

    def go(settings: dict[str, Any], ds: xr.Dataset = weekly) -> xr.Dataset:
        s = inst.parse_settings(settings)
        return inst.transform(ds, s, inst.fit(ds, s, ctx), ctx)

    out = go(
        {"out": "ratio", "expr": "y / sum(spend, 'channel')", "dims": ["time", "geo"], "units": "1"}
    )
    assert out["ratio"].dims == ("time", "geo") and out["ratio"].attrs == {"units": "1"}
    out = go({"out": "k", "expr": "2", "dims": ["geo"]})
    assert out["k"].dims == ("geo",) and float(out["k"].sum()) == 6.0
    with pytest.raises(MapiError, match="declared"):
        go({"out": "bad", "expr": "spend", "dims": ["geo", "time"]})
    with pytest.raises(MapiError, match="unknown variables"):
        go({"out": "bad", "expr": "ghost + 1", "dims": []})
    with pytest.raises(MapiError, match="already exists"):
        go({"out": "y", "expr": "y + 1", "dims": ["geo", "time"]})
    with pytest.raises(MapiError, match="operand"):
        go({"out": "bad", "expr": "sum(y, 'channel')", "dims": []})
    # derived from the target: skipped when the target is absent at score time
    no_target = weekly.drop_vars("y")
    out = go({"out": "ly", "expr": "log(y)", "dims": ["geo", "time"]}, no_target)
    assert "ly" not in out


@pytest.mark.parametrize(
    ("expr", "negate"),
    [
        ("where(~(2 > 1), y, -y)", True),
        ("where(~(1 > 2), y, -y)", False),
        ("where(~~(2 > 1), y, -y)", False),
        ("where(~0, y, -y)", False),
        ("where(~3, y, -y)", True),
    ],
)
def test_not_on_scalars_is_logical(weekly: xr.Dataset, expr: str, negate: bool) -> None:
    y = weekly["y"]
    xr.testing.assert_allclose(ev(expr, weekly), -y if negate else y)


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("y + 10 ** 400", np.inf),
        ("y + 1 / 0", np.inf),
        ("y * 0 ** -1", np.inf),
        ("y - 1 / 0", -np.inf),
        ("y * (0 / 0)", np.nan),
        ("y + 1e400", np.inf),
    ],
)
def test_scalar_overflow_and_division_by_zero_follow_numpy(
    weekly: xr.Dataset, expr: str, expected: float
) -> None:
    out = ev(expr, weekly)
    np.testing.assert_array_equal(out.values, np.full(out.shape, expected))


def test_scalar_arithmetic_errors_do_not_escape_the_step(weekly: xr.Dataset) -> None:
    inst = ms.FormulaStep()
    ctx = StepContext(step_id="t", schema=infer_schema(weekly, targets=["y"]))
    s = inst.parse_settings({"out": "z", "expr": "y + 1 / 0", "dims": ["geo", "time"]})
    out = inst.transform(weekly, s, inst.fit(weekly, s, ctx), ctx)
    assert bool(np.isinf(out["z"]).all())
    assert ev("1 / 0", weekly) == np.inf
    assert ev("-(2 > 1) + (1 > 2)", weekly) == -1.0
    # numpy refuses arithmetic negation of a boolean array: a schema error, not a crash
    bad = inst.parse_settings({"out": "z", "expr": "-(y > 1)", "dims": ["geo", "time"]})
    with pytest.raises(MapiError, match="cannot be evaluated") as err:
        inst.transform(weekly, bad, inst.fit(weekly, bad, ctx), ctx)
    assert err.value.code is ErrorCode.SCHEMA_INVALID


def test_coordinates_and_a_lagged_target_become_plain_columns(weekly: xr.Dataset) -> None:
    """What the model recipe compiler builds its drivers from (``mapi_spec.model_recipes``):
    a time coordinate read as a number and spread over a grid, an integer coordinate read
    as the row number, the one lag of ``core.lag`` without its lag dim (its first period
    filled with the mean of its group) and the periods of a series counted by ``core.trend``."""
    inst = ms.FormulaStep()
    ctx = StepContext(step_id="t", schema=infer_schema(weekly, targets=["y"]))

    def go(settings: dict[str, Any], ds: xr.Dataset) -> xr.Dataset:
        s = inst.parse_settings(settings)
        return inst.transform(ds, s, inst.fit(ds, s, ctx), ctx)

    out = go({"out": "t", "expr": "time", "dims": ["time", "geo"]}, weekly)
    assert out["t"].dims == ("time", "geo") and out["t"].dtype == np.float64
    week_ns = 7 * 86_400 * 10**9
    np.testing.assert_allclose(np.diff(out["t"].isel(geo=0).values), week_ns)
    assert bool((out["t"].isel(geo=0) == out["t"].isel(geo=2)).all())

    rows = xr.Dataset({"y": (("obs",), [5.0, 6.0, 7.0])}, coords={"obs": [10, 11, 12]})
    out = go({"out": "n", "expr": "obs", "dims": ["obs"]}, rows)
    assert out["n"].dtype == np.float64 and out["n"].values.tolist() == [10.0, 11.0, 12.0]

    # the lagged target: no fill, then the mean over time of each group (learned at fit)
    lag = ms.LagStep()
    lag_settings = lag.parse_settings({"vars": ["y"], "along": "time", "lags": [1]})
    lagged = lag.transform(weekly, lag_settings, lag.fit(weekly, lag_settings, ctx), ctx)
    assert bool(lagged["y_lagged"].isel(time=0).isnull().all())  # no week before the first
    impute = ms.ImputeStep()
    mean = impute.parse_settings(
        {"vars": ["y_lagged"], "method": "mean", "over": ["time"], "unseen_levels": "pooled"}
    )
    filled = impute.transform(lagged, mean, impute.fit(lagged, mean, ctx), ctx)
    out = go({"out": "prev", "expr": "sum(y_lagged, 'lag')", "dims": ["geo", "time"]}, filled)
    assert out["prev"].dims == ("geo", "time")
    earlier = weekly["y"].isel(time=slice(0, -1))
    np.testing.assert_allclose(out["prev"].isel(time=0).values, earlier.mean("time").values)
    np.testing.assert_allclose(out["prev"].isel(time=slice(1, None)).values, earlier.values)
    # a series' row order: the number of each period, also when the fit starts later
    trend = ms.TrendStep()
    count = trend.parse_settings({"along": "time", "out": "obs_step", "scale_to_fit": False})
    state = trend.fit(weekly.isel(time=slice(0, 10)), count, ctx)
    steps = trend.transform(weekly, count, state, ctx)["obs_step"]
    assert steps.values.tolist() == [float(i) for i in range(weekly.sizes["time"])]
