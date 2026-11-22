"""The "Key numbers" page of a report states a stored metric in the unit a reader expects.

``mapi_sdk.metrics`` stores the percentage errors (``mape``, ``smape``, ``wape``) in percent,
while the scorecard's checks and their ``pct`` format work on fractions. A report that
formatted the stored value as a fraction showed a holdout error of 2.8% as 278.5%."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from mapi_server.services import reports as svc
from mapi_spec.scorecard import PERCENT_METRICS, SCORECARD_CHECKS


def _numbers(metrics: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in svc._metrics(SimpleNamespace(metrics=metrics))}  # type: ignore[arg-type]


def test_a_percentage_error_is_shown_as_the_percent_it_is() -> None:
    got = _numbers({"mape": 2.785})
    assert got["mape"]["text"] == "2.8%"
    assert got["mape"]["label"] == "Holdout error"
    # the stored number goes to the report unchanged
    assert got["mape"]["value"] == 2.785


def test_every_metric_stored_in_percent_is_handled() -> None:
    assert {"mape", "smape", "wape"} <= PERCENT_METRICS
    known = {c.metric for c in SCORECARD_CHECKS.values() if c.value_format == "pct"}
    for name in sorted(PERCENT_METRICS & known):
        assert _numbers({name: 14.0})[name]["text"] == "14.0%", name


def test_a_fraction_keeps_its_percent_format() -> None:
    fractions = sorted(
        c.metric
        for c in SCORECARD_CHECKS.values()
        if c.value_format == "pct" and c.metric not in PERCENT_METRICS
    )
    assert fractions, "no check reads a fraction any more: review this test"
    for name in fractions:
        assert _numbers({name: 0.91})[name]["text"] == "91.0%", name


def test_a_metric_no_check_knows_has_no_text_of_its_own() -> None:
    # no "text": the runner formats the value. The name and the meaning are the glossary's.
    got = _numbers({"rmse": 12.5, "my_own_metric": 3.0})
    assert "text" not in got["rmse"]
    assert (got["rmse"]["name"], got["rmse"]["value"], got["rmse"]["label"]) == (
        "rmse",
        12.5,
        "RMSE",
    )
    assert got["rmse"]["description"].startswith("A typical size of the difference")
    # a metric the glossary does not know: nothing is made up for it
    assert got["my_own_metric"] == {"name": "my_own_metric", "value": 3.0}
