/**
 * Plain definitions for the metric and diagnostic names on the model and run pages (v0.23,
 * S5): the keys of a version's holdout metrics, the `metric` of a scorecard item or a
 * diagnostic, the metric series of a run and the rows of the Capabilities card.
 *
 * Where a name means the same as a word on a dashboard, the text comes from the dashboard
 * glossary (`lib/glossary.ts`), so there is one source. A raw key is never looked up in the
 * dashboard glossary directly: `accuracy`, `bias`, `share`, `range`, `index`, `map` and
 * `batch` mean other things there. A name without a definition has no entry, and the page
 * shows it as before.
 *
 * The texts state no pass or fail limit: the scorecard shows the limits that the product
 * uses, next to the value.
 *
 * Signed-in pages only: share links and the client portal never load this module.
 */
import { GLOSSARY } from "@/lib/glossary";

export interface ModelTerm {
  /** The name in words, for the help button ("What does R-hat mean?"). */
  label: string;
  /** One or two plain sentences, with "Higher is better." or "Lower is better." where that is true. */
  text: string;
}

const LOWER = " Lower is better.";
const HIGHER = " Higher is better.";

const TERMS: Readonly<Record<string, ModelTerm>> = {
  // --- how near the predictions are to the actual numbers
  mape: { label: "MAPE", text: `The average size of the error, as a percentage of the actual number.${LOWER}` },
  smape: { label: "sMAPE", text: `The average size of the error as a percentage. Errors above and below the actual number count the same.${LOWER}` },
  wape: { label: "WAPE", text: `The total of the errors as a percentage of the total of the actual numbers. Large numbers count more.${LOWER}` },
  mase: { label: "MASE", text: `The error compared with a simple forecast that repeats the last number. A value below 1 means that the model is better than the simple forecast.${LOWER}` },
  rmse: { label: "RMSE", text: `A typical size of the difference between the prediction and the actual number, in the units of the result. Large errors count more.${LOWER}` },
  mae: { label: "MAE", text: `${GLOSSARY.typical_error}${LOWER}` },
  r2: { label: "R squared", text: `The part of the changes in the result that the model explains. A value of 1 means that it explains all of them.${HIGHER}` },
  bias: { label: "Bias", text: "The average difference between the prediction and the actual number. A value near 0 means that the model is not too high or too low on average." },
  crps: { label: "CRPS", text: `How well the forecast and its range agree with the actual numbers. It uses the full range, not only the middle value.${LOWER}` },
  coverage: { label: "Coverage", text: "The part of the actual numbers that were in the range that the model gave. A value near the level of the range shows that the ranges are correct." },
  band_hit_rate: { label: "Band hit rate", text: GLOSSARY.band_hit_rate },
  n_holdout: { label: "Holdout size", text: "The number of periods or cases that the model did not see while it learned. The test uses them." },
  // --- classes and probabilities
  accuracy: { label: "Accuracy", text: `${GLOSSARY.accuracy_rate}${HIGHER}` },
  auc: { label: "AUC", text: `How well the model puts the cases with the result above the cases without it. A value of 0.5 is a guess and 1 is perfect.${HIGHER}` },
  brier: { label: "Brier score", text: `The average squared difference between the probability that the model gave and what occurred.${LOWER}` },
  log_loss: { label: "Log loss", text: `A penalty for probabilities that are far from what occurred. A prediction that is sure and wrong gets the largest penalty.${LOWER}` },
  precision: { label: "Precision", text: `Of the cases that the model marked as positive, the part that were positive.${HIGHER}` },
  recall: { label: "Recall", text: `Of the cases that were positive, the part that the model found.${HIGHER}` },
  f1: { label: "F1 score", text: `One number that combines precision and recall.${HIGHER}` },
  // --- training
  loss: { label: "Loss", text: `The number that the training makes smaller. It measures how far the model is from the data that it learns from.${LOWER}` },
  val_loss: { label: "Validation loss", text: `The loss on data that the training does not learn from. It shows how well the model works on new data.${LOWER}` },
  // --- checks of a Bayesian fit
  rhat: { label: "R-hat", text: "A comparison of the chains of the fit with each other. A value near 1 means that the chains agree, so you can trust the result more." },
  ess: { label: "Effective sample size", text: `The number of independent draws that the fit is worth. More draws make the estimates more exact.${HIGHER}` },
  ess_tail: { label: "Effective sample size (tails)", text: `The number of independent draws that the fit is worth at the ends of the range. More draws make the ranges more exact.${HIGHER}` },
  divergences: { label: "Divergences", text: `The number of times that the sampler could not follow the shape of the model. With divergences, some results can be wrong.${LOWER}` },
  max_treedepth_hits: { label: "Tree depth limit hits", text: `The number of times that the sampler stopped a step at its limit. Many hits mean that the fit was slow or not efficient.${LOWER}` },
  bfmi: { label: "BFMI", text: `A check of how well the sampler moved through the model. A low value means that the sampler did not explore all of it.${HIGHER}` },
  elpd_loo: { label: "ELPD (leave-one-out)", text: `An estimate of how well the model predicts data that it did not see. Use it to compare models on the same data.${HIGHER}` },
  waic: { label: "WAIC", text: "A score for how well the model predicts new data. Use it only to compare models on the same data." },
  pareto_k: { label: "Pareto k", text: `A check of the leave-one-out estimate. A high value means that one data point changes the result a lot, so the estimate is less sure.${LOWER}` },
  // --- media
  roi: { label: "Return on media", text: GLOSSARY.return_on_media },
  mroi: { label: "Marginal return", text: GLOSSARY.marginal_return },
  // --- the Capabilities card of a model version
  "capability.score_modes": { label: "Score modes", text: "The kinds of result that this model can make, for example a prediction, a forecast or a what-if result." },
  "capability.representation": { label: "Representation", text: "The form in which the model gives its uncertainty: many sample draws, quantiles, an interval, a mean with a spread, or one value without a range." },
  "capability.contributions": { label: "Contributions", text: "If the model can divide the result into the part that each input caused, and if those parts add up or multiply." },
  "capability.owns": { label: "Owns", text: "The steps that the model does itself, so the data steps must not do them a second time: scaling, carry-over, the change back to the original units, or step-by-step forecasts." },
  "capability.deterministic": { label: "Deterministic", text: "If the model gives the same result each time that it starts from the same seed." },
};

/** Other spellings of a name that the plugins and the runner write. */
const ALIASES: Readonly<Record<string, string>> = {
  r_hat: "rhat",
  r_hat_max: "rhat",
  rhat_max: "rhat",
  ess_bulk: "ess",
  ess_bulk_min: "ess",
  ess_tail_min: "ess_tail",
  divergent: "divergences",
  divergence_rate: "divergences",
  holdout_mape: "mape",
  r_squared: "r2",
};

/** `ess_bulk` and `ess` share one text; the label keeps the kind. */
const ALIAS_LABEL: Readonly<Record<string, string>> = {
  ess_bulk: "Effective sample size (bulk)",
  ess_bulk_min: "Effective sample size (bulk)",
  divergence_rate: "Divergence rate",
};

const own = (table: object, key: string): boolean => Object.prototype.hasOwnProperty.call(table, key);

/** `coverage_90` and `one_step_coverage_90`: the level of the range is in the key. */
function coverageTerm(key: string): ModelTerm | null {
  const m = /^(?:one_step_)?coverage_(\d{2})$/.exec(key);
  if (!m) return null;
  const level = m[1]!;
  return {
    label: `Coverage of the ${level}% range`,
    text: `The part of the actual numbers that were in the ${level}% range of the model. A value near ${level}% shows that the ranges are correct.`,
  };
}

/** The keys with a definition of their own (aliases and coverage levels are extra). */
export const MODEL_TERM_KEYS: readonly string[] = Object.keys(TERMS);

/** The plain definition of a metric, diagnostic or capability name, or `null` when there is none. */
export function termFor(name: string | null | undefined): ModelTerm | null {
  const key = (name ?? "").trim().toLowerCase();
  if (!key) return null;
  if (own(TERMS, key)) return TERMS[key]!;
  if (own(ALIASES, key)) {
    const term = TERMS[ALIASES[key]!]!;
    return own(ALIAS_LABEL, key) ? { label: ALIAS_LABEL[key]!, text: term.text } : term;
  }
  return coverageTerm(key);
}
