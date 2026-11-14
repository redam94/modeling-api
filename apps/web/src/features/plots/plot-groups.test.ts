import { describe, expect, it } from "vitest";

import type { PlotListItem } from "@/api/types";

import { groupPlots, OTHER_PLOTS, PLOT_GROUPS, plotGroup, recipeId, sectionPlots } from "./plot-groups";

const item = (id: string, recipe: string | null = `${id}@1.0.0`): PlotListItem => ({ id, title: id, kind: "vega-lite", recipe, href: `/plots/${id}` });

describe("where a stored model plot belongs in the Model Explorer", () => {
  it("reads the recipe id from the versioned recipe, else from the plot id", () => {
    expect(recipeId(item("core.ppc_fan"))).toBe("core.ppc_fan");
    expect(recipeId(item("my-plot", "core.energy@2.1.0"))).toBe("core.energy");
    expect(recipeId(item("plugin.own", null))).toBe("plugin.own");
  });

  it("puts each diagnostic plot in the group a reader looks for", () => {
    const groups = (ids: string[]) => ids.map((id) => plotGroup(item(id)).id);
    expect(groups(["core.convergence", "core.energy", "core.pair", "core.rank_matrix"])).toEqual(["sampling", "sampling", "sampling", "sampling"]);
    expect(groups(["core.ppc", "core.loo_pit", "core.prior_posterior", "core.prior_predictive", "core.calibration"])).toEqual(["checks", "checks", "checks", "checks", "checks"]);
    expect(groups(["core.confusion", "core.roc_pr"])).toEqual(["classification", "classification"]);
    expect(groups(["core.loss_curve", "ml.training_curves"])).toEqual(["training", "training"]);
    expect(plotGroup(item("core.state_sequence")).id).toBe("states");
    for (const id of ["core.convergence", "core.ppc", "core.confusion", "core.loss_curve", "core.state_sequence"]) expect(plotGroup(item(id)).section).toBe("diagnostics");
  });

  it("sends the plots of another section to that section", () => {
    expect(plotGroup(item("mmm.response_curves")).section).toBe("response_curves");
    expect(plotGroup(item("core.fit_vs_actual")).section).toBe("fit");
    expect(plotGroup(item("core.ppc_fan")).section).toBe("fit");
    expect(plotGroup(item("core.residuals_over_time")).section).toBe("residuals");
    expect(plotGroup(item("core.decomposition")).section).toBe("decomposition");
    expect(plotGroup(item("core.posterior_forest")).section).toBe("params");
  });

  it("keeps an unknown or user-authored recipe under Model plots", () => {
    expect(plotGroup(item("acme.custom_chart"))).toBe(OTHER_PLOTS);
    expect(plotGroup(item("chart-1", null))).toBe(OTHER_PLOTS);
    expect(OTHER_PLOTS).toMatchObject({ title: "Model plots", section: null });
    // No Explorer section claims it, and it is never dropped from the grouped list.
    const grouped = groupPlots([item("acme.custom_chart"), item("core.energy")]);
    expect(grouped.map((g) => [g.group.title, g.items.map((p) => p.id)])).toEqual([
      ["Sampling", ["core.energy"]],
      ["Model plots", ["acme.custom_chart"]],
    ]);
  });

  it("uses the catalog tags of a recipe it does not know", () => {
    expect(plotGroup(item("acme.posterior_check"), ["acme", "diagnostic"]).id).toBe("checks");
    expect(plotGroup(item("acme.per_class"), ["classification", "diagnostic"]).id).toBe("classification");
    // A known recipe keeps its group whatever its tags say.
    expect(plotGroup(item("core.energy"), ["classification"]).id).toBe("sampling");
  });

  it("lists the groups in reading order, every plot once", () => {
    const items = ["core.loss_curve", "zzz.other", "core.ppc", "mmm.response_curves", "core.convergence"].map((id) => item(id));
    const grouped = groupPlots(items);
    expect(grouped.map((g) => g.group.id)).toEqual(PLOT_GROUPS.map((g) => g.id).filter((id) => grouped.some((g) => g.group.id === id)));
    expect(grouped.flatMap((g) => g.items).length).toBe(items.length);
    expect(grouped.at(-1)?.group).toBe(OTHER_PLOTS);
  });

  it("picks the plots of one Explorer section", () => {
    const items = ["core.convergence", "core.ppc_fan", "acme.custom_chart", "core.roc_pr"].map((id) => item(id));
    expect(sectionPlots(items, "diagnostics").map((p) => p.id)).toEqual(["core.convergence", "core.roc_pr"]);
    expect(sectionPlots(items, "fit").map((p) => p.id)).toEqual(["core.ppc_fan"]);
    expect(sectionPlots(items, "response_curves")).toEqual([]);
  });
});
