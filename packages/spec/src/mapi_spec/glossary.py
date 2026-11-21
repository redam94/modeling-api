"""The plain definitions of the words on the model and run pages (v0.24).

The web app shows these words with a help button (``apps/web/src/features/models/terms.ts``):
the keys of a version's holdout metrics, the ``metric`` of a scorecard item or a diagnostic,
the metric series of a run and the rows of the Capabilities card. The assistant explains the
same words (its ``explain_term`` tool, and the ``terms`` of an explanation), so the server
needs the same definitions.

**One wording, in two files.** :data:`MODEL_TERMS`, :data:`MODEL_TERM_ALIASES` and
:func:`coverage_term` here hold the same keys, labels and texts as ``TERMS``, ``ALIASES``,
``ALIAS_LABEL`` and ``coverageTerm`` in the web file. A test reads the web file and compares
every key, label and text with this module (``packages/spec/tests/test_glossary.py``), so a
change on one side alone fails. Where a word means the same as a word on a dashboard, the text
is the dashboard glossary's (:data:`mapi_spec.dashboards.GLOSSARY`), as in the web file.

A raw key is never looked up in the dashboard glossary instead: ``accuracy``, ``bias``,
``share``, ``range``, ``index``, ``map`` and ``batch`` mean other things there
(:data:`AMBIGUOUS_WITH_DASHBOARD` lists the keys both glossaries have with different texts).

The texts state no pass or fail limit: the scorecard shows the limits next to the value.
"""

from __future__ import annotations

import re
from typing import Final, NamedTuple

from mapi_spec.dashboards import GLOSSARY

__all__ = [
    "AMBIGUOUS_WITH_DASHBOARD",
    "MODEL_TERMS",
    "MODEL_TERM_ALIASES",
    "MODEL_TERM_ALIAS_LABELS",
    "ModelTerm",
    "coverage_term",
    "model_term",
    "model_term_key",
]


class ModelTerm(NamedTuple):
    """``label``: the name in words ("What does R-hat mean?"). ``text``: one or two plain
    sentences, with "Higher is better." or "Lower is better." where that is true."""

    label: str
    text: str


_LOWER: Final = " Lower is better."
_HIGHER: Final = " Higher is better."


def _t(label: str, text: str) -> ModelTerm:
    return ModelTerm(label, text)


MODEL_TERMS: Final[dict[str, ModelTerm]] = {
    # --- how near the predictions are to the actual numbers
    "mape": _t(
        "MAPE", f"The average size of the error, as a percentage of the actual number.{_LOWER}"
    ),
    "smape": _t(
        "sMAPE",
        "The average size of the error as a percentage. Errors above and below the actual "
        f"number count the same.{_LOWER}",
    ),
    "wape": _t(
        "WAPE",
        "The total of the errors as a percentage of the total of the actual numbers. Large "
        f"numbers count more.{_LOWER}",
    ),
    "mase": _t(
        "MASE",
        "The error compared with a simple forecast that repeats the last number. A value "
        f"below 1 means that the model is better than the simple forecast.{_LOWER}",
    ),
    "rmse": _t(
        "RMSE",
        "A typical size of the difference between the prediction and the actual number, in "
        f"the units of the result. Large errors count more.{_LOWER}",
    ),
    "mae": _t("MAE", f"{GLOSSARY['typical_error']}{_LOWER}"),
    "r2": _t(
        "R squared",
        "The part of the changes in the result that the model explains. A value of 1 means "
        f"that it explains all of them.{_HIGHER}",
    ),
    "bias": _t(
        "Bias",
        "The average difference between the prediction and the actual number. A value near 0 "
        "means that the model is not too high or too low on average.",
    ),
    "crps": _t(
        "CRPS",
        "How well the forecast and its range agree with the actual numbers. It uses the full "
        f"range, not only the middle value.{_LOWER}",
    ),
    "coverage": _t(
        "Coverage",
        "The part of the actual numbers that were in the range that the model gave. A value "
        "near the level of the range shows that the ranges are correct.",
    ),
    "band_hit_rate": _t("Band hit rate", GLOSSARY["band_hit_rate"]),
    "n_holdout": _t(
        "Holdout size",
        "The number of periods or cases that the model did not see while it learned. The "
        "test uses them.",
    ),
    # --- classes and probabilities
    "accuracy": _t("Accuracy", f"{GLOSSARY['accuracy_rate']}{_HIGHER}"),
    "auc": _t(
        "AUC",
        "How well the model puts the cases with the result above the cases without it. A "
        f"value of 0.5 is a guess and 1 is perfect.{_HIGHER}",
    ),
    "brier": _t(
        "Brier score",
        "The average squared difference between the probability that the model gave and "
        f"what occurred.{_LOWER}",
    ),
    "log_loss": _t(
        "Log loss",
        "A penalty for probabilities that are far from what occurred. A prediction that is "
        f"sure and wrong gets the largest penalty.{_LOWER}",
    ),
    "precision": _t(
        "Precision",
        f"Of the cases that the model marked as positive, the part that were positive.{_HIGHER}",
    ),
    "recall": _t(
        "Recall", f"Of the cases that were positive, the part that the model found.{_HIGHER}"
    ),
    "f1": _t("F1 score", f"One number that combines precision and recall.{_HIGHER}"),
    # --- training
    "loss": _t(
        "Loss",
        "The number that the training makes smaller. It measures how far the model is from "
        f"the data that it learns from.{_LOWER}",
    ),
    "val_loss": _t(
        "Validation loss",
        "The loss on data that the training does not learn from. It shows how well the model "
        f"works on new data.{_LOWER}",
    ),
    # --- checks of a Bayesian fit
    "rhat": _t(
        "R-hat",
        "A comparison of the chains of the fit with each other. A value near 1 means that "
        "the chains agree, so you can trust the result more.",
    ),
    "ess": _t(
        "Effective sample size",
        "The number of independent draws that the fit is worth. More draws make the "
        f"estimates more exact.{_HIGHER}",
    ),
    "ess_tail": _t(
        "Effective sample size (tails)",
        "The number of independent draws that the fit is worth at the ends of the range. "
        f"More draws make the ranges more exact.{_HIGHER}",
    ),
    "divergences": _t(
        "Divergences",
        "The number of times that the sampler could not follow the shape of the model. With "
        f"divergences, some results can be wrong.{_LOWER}",
    ),
    "max_treedepth_hits": _t(
        "Tree depth limit hits",
        "The number of times that the sampler stopped a step at its limit. Many hits mean "
        f"that the fit was slow or not efficient.{_LOWER}",
    ),
    "bfmi": _t(
        "BFMI",
        "A check of how well the sampler moved through the model. A low value means that the "
        f"sampler did not explore all of it.{_HIGHER}",
    ),
    "elpd_loo": _t(
        "ELPD (leave-one-out)",
        "An estimate of how well the model predicts data that it did not see. Use it to "
        f"compare models on the same data.{_HIGHER}",
    ),
    "waic": _t(
        "WAIC",
        "A score for how well the model predicts new data. Use it only to compare models on "
        "the same data.",
    ),
    "pareto_k": _t(
        "Pareto k",
        "A check of the leave-one-out estimate. A high value means that one data point "
        f"changes the result a lot, so the estimate is less sure.{_LOWER}",
    ),
    # --- media
    "roi": _t("Return on media", GLOSSARY["return_on_media"]),
    "mroi": _t("Marginal return", GLOSSARY["marginal_return"]),
    # --- the Capabilities card of a model version
    "capability.score_modes": _t(
        "Score modes",
        "The kinds of result that this model can make, for example a prediction, a forecast "
        "or a what-if result.",
    ),
    "capability.representation": _t(
        "Representation",
        "The form in which the model gives its uncertainty: many sample draws, quantiles, an "
        "interval, a mean with a spread, or one value without a range.",
    ),
    "capability.contributions": _t(
        "Contributions",
        "If the model can divide the result into the part that each input caused, and if "
        "those parts add up or multiply.",
    ),
    "capability.owns": _t(
        "Owns",
        "The steps that the model does itself, so the data steps must not do them a second "
        "time: scaling, carry-over, the change back to the original units, or step-by-step "
        "forecasts.",
    ),
    "capability.deterministic": _t(
        "Deterministic",
        "If the model gives the same result each time that it starts from the same seed.",
    ),
}
"""``TERMS`` of the web file: the names with a definition of their own."""

MODEL_TERM_ALIASES: Final[dict[str, str]] = {
    "r_hat": "rhat",
    "r_hat_max": "rhat",
    "rhat_max": "rhat",
    "ess_bulk": "ess",
    "ess_bulk_min": "ess",
    "ess_tail_min": "ess_tail",
    "divergent": "divergences",
    "divergence_rate": "divergences",
    "holdout_mape": "mape",
    "r_squared": "r2",
}
"""``ALIASES`` of the web file: other spellings that the plugins and the runner write."""

MODEL_TERM_ALIAS_LABELS: Final[dict[str, str]] = {
    "ess_bulk": "Effective sample size (bulk)",
    "ess_bulk_min": "Effective sample size (bulk)",
    "divergence_rate": "Divergence rate",
}
"""``ALIAS_LABEL`` of the web file: an alias that shares a text and keeps its own label."""

_COVERAGE: Final = re.compile(r"^(?:one_step_)?coverage_(\d{2})$")
_CAPABILITY: Final = "capability"

AMBIGUOUS_WITH_DASHBOARD: Final[frozenset[str]] = frozenset(
    key for key, term in MODEL_TERMS.items() if key in GLOSSARY and GLOSSARY[key] != term.text
)
"""The names that are also a word of a dashboard, with another meaning there."""


def coverage_term(key: str) -> ModelTerm | None:
    """``coverage_90`` and ``one_step_coverage_90``: the level of the range is in the key."""
    found = _COVERAGE.match(key)
    if found is None:
        return None
    level = found.group(1)
    return ModelTerm(
        f"Coverage of the {level}% range",
        f"The part of the actual numbers that were in the {level}% range of the model. A "
        f"value near {level}% shows that the ranges are correct.",
    )


def _normal(name: str | None) -> str:
    key = (name or "").strip().lower()
    # the Capabilities rows have a dot in their key; a slug cannot hold one, so
    # ``capability_owns`` and ``capability-owns`` name the same row
    for sep in ("_", "-"):
        if key.startswith(_CAPABILITY + sep):
            dotted = f"{_CAPABILITY}.{key[len(_CAPABILITY) + 1 :]}"
            if dotted in MODEL_TERMS:
                return dotted
    return key


def model_term_key(name: str | None) -> str | None:
    """The key of :data:`MODEL_TERMS` that ``name`` stands for (an alias gives the key it
    points to; a coverage name gives itself), or ``None`` when the name has no definition."""
    key = _normal(name)
    if not key:
        return None
    if key in MODEL_TERMS:
        return key
    if key in MODEL_TERM_ALIASES:
        return MODEL_TERM_ALIASES[key]
    return key if coverage_term(key) is not None else None


def model_term(name: str | None) -> ModelTerm | None:
    """The plain definition of a metric, diagnostic or capability name (``termFor`` of the
    web file), or ``None`` when there is none."""
    key = _normal(name)
    if not key:
        return None
    if key in MODEL_TERMS:
        return MODEL_TERMS[key]
    if key in MODEL_TERM_ALIASES:
        term = MODEL_TERMS[MODEL_TERM_ALIASES[key]]
        label = MODEL_TERM_ALIAS_LABELS.get(key)
        return ModelTerm(label, term.text) if label is not None else term
    return coverage_term(key)
