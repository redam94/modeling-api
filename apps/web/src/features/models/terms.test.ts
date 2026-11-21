/**
 * v0.23 (S5): plain definitions for the metric and diagnostic names that the model and run
 * pages show as raw keys.
 */
import { describe, expect, it } from "vitest";

import { GLOSSARY } from "@/lib/glossary";

import { MODEL_TERM_KEYS, termFor } from "./terms";

/** Names that the platform writes into metrics, scorecards and diagnostics (grep of the plugins and the runner). */
const SHOWN = [
  "mape", "smape", "wape", "mase", "rmse", "mae", "r2", "bias", "crps",
  "coverage", "coverage_50", "coverage_80", "coverage_90", "coverage_95", "one_step_coverage_90", "n_holdout",
  "accuracy", "auc", "brier", "log_loss", "precision", "recall", "f1", "loss", "val_loss",
  "rhat", "r_hat_max", "rhat_max", "ess", "ess_bulk", "ess_bulk_min", "ess_tail", "divergences", "divergent", "divergence_rate",
  "max_treedepth_hits", "bfmi", "elpd_loo", "waic", "pareto_k", "roi", "mroi", "band_hit_rate",
];

describe("termFor", () => {
  it.each(SHOWN)("defines %s in one or two plain sentences", (key) => {
    const term = termFor(key);
    expect(term, key).not.toBeNull();
    expect(term!.label.trim()).not.toBe("");
    expect(term!.text.endsWith(".")).toBe(true);
    // short: at most three sentences with the "is better" note
    expect(term!.text.split(". ").length).toBeLessThanOrEqual(3);
    expect(term!.text.length).toBeLessThanOrEqual(260);
  });

  it("says which direction is better where one is", () => {
    for (const key of ["mape", "smape", "wape", "mase", "rmse", "mae", "crps", "brier", "log_loss", "loss", "val_loss", "divergences", "max_treedepth_hits", "pareto_k"]) {
      expect(termFor(key)!.text, key).toMatch(/Lower is better\.$/);
    }
    for (const key of ["r2", "accuracy", "auc", "precision", "recall", "f1", "ess_bulk", "bfmi", "elpd_loo"]) {
      expect(termFor(key)!.text, key).toMatch(/Higher is better\.$/);
    }
    // neither direction is better for these
    for (const key of ["bias", "coverage_90", "n_holdout", "rhat"]) expect(termFor(key)!.text, key).not.toMatch(/is better\.$/);
  });

  it("names the level of a coverage metric from its key", () => {
    expect(termFor("coverage_90")!.text).toContain("90% range");
    expect(termFor("coverage_50")!.text).toContain("50% range");
    expect(termFor("one_step_coverage_90")!.text).toContain("90% range");
    expect(termFor("coverage_90")!.label).toBe("Coverage of the 90% range");
  });

  it("reads a key without regard to case, and knows the other spellings of a name", () => {
    expect(termFor("MAPE")).toEqual(termFor("mape"));
    expect(termFor("r_hat_max")!.text).toBe(termFor("rhat")!.text);
    expect(termFor("ess_bulk_min")!.text).toBe(termFor("ess_bulk")!.text);
  });

  it("gives the model's meaning, not the dashboard's, where the same word means something else", () => {
    expect(termFor("accuracy")!.text).not.toBe(GLOSSARY.accuracy);
    expect(termFor("bias")!.text).not.toBe(GLOSSARY.bias);
    // dashboard words that are not model metrics have no model definition
    for (const key of ["map", "share", "range", "index", "batch", "zones"]) expect(termFor(key), key).toBeNull();
  });

  it("uses no numeric pass or fail limit that the product does not use", () => {
    for (const key of MODEL_TERM_KEYS) {
      const text = termFor(key)!.text;
      expect(text, key).not.toMatch(/1\.01|1\.05|1\.1\b|\b400\b|0\.7\b|0\.3\b/);
    }
  });

  it("explains the rows of the Capabilities card", () => {
    for (const key of ["capability.score_modes", "capability.representation", "capability.contributions", "capability.owns", "capability.deterministic"]) {
      expect(termFor(key), key).not.toBeNull();
    }
    expect(termFor("capability.owns")!.text).toContain("scaling");
  });

  it("has nothing for a name that it does not know", () => {
    expect(termFor("my_custom_metric")).toBeNull();
    expect(termFor("")).toBeNull();
    expect(termFor("coverage_x")).toBeNull();
    expect(termFor("constructor")).toBeNull();
  });
});
