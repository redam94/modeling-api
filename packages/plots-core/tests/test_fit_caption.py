"""The sentence of ``core.fit_vs_actual`` that says how good the predictions are.

A report takes its chart titles from this caption. With a negative R² the caption said "The
model explains -400% of the variation", which no reader can use (found on a real stack)."""

from __future__ import annotations

from mapi_plots.recipes.predictions import fit_quality_sentence


def test_a_usual_fit_says_how_much_of_the_variation_the_model_explains() -> None:
    assert fit_quality_sentence(0.84, 0.062) == (
        "The model explains 84% of the variation (R² = 0.84) with a typical error of 6% (MAPE)."
    )
    assert fit_quality_sentence(0.5, float("nan")) == (
        "The model explains 50% of the variation (R² = 0.50)."
    )


def test_a_negative_r2_is_not_a_share_of_the_variation() -> None:
    text = fit_quality_sentence(-4.0, 0.31)
    assert "explains" not in text and "-400" not in text and "%" in text
    assert text == (
        "The predictions are further from the actual values than their plain average is "
        "(R² = -4.00), with a typical error of 31% (MAPE)."
    )
    assert fit_quality_sentence(-0.2, float("nan")) == (
        "The predictions are further from the actual values than their plain average is "
        "(R² = -0.20)."
    )


def test_no_r2_gives_the_error_only_or_nothing() -> None:
    assert fit_quality_sentence(float("nan"), 0.1) == "The typical error is 10% (MAPE)."
    assert fit_quality_sentence(float("nan"), float("nan")) == ""
