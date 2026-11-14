/**
 * Where a stored model plot belongs in the Model Explorer (v0.22): the group a reader looks for
 * it in ("Sampling", "Classification", ...) and the Explorer section that group is part of.
 *
 * The mapping reads only what a plot already carries: its recipe id (a plot's id is its recipe
 * id) and, for a recipe this file does not know, the recipe's catalog tags. A plot that matches
 * nothing (a plugin's own plot, a team's recipe) lands in {@link OTHER_PLOTS}: it stays on the
 * "Model plots" page and is never dropped.
 */
import type { PlotListItem } from "@/api/types";

/** The Model Explorer sections that also show the stored plots that belong to them. */
export type PlotSection = "params" | "decomposition" | "response_curves" | "diagnostics" | "fit" | "residuals";

export interface PlotGroup {
  id: string;
  /** The heading a reader sees. */
  title: string;
  /** The Explorer section whose page also shows the group (`null`: only "Model plots"). */
  section: PlotSection | null;
}

/** The fallback group: plots of recipes that no other group claims. */
export const OTHER_PLOTS: PlotGroup = { id: "other", title: "Model plots", section: null };

/** Every group, in reading order (what the model learned, then whether to trust it). */
export const PLOT_GROUPS: readonly PlotGroup[] = [
  { id: "estimates", title: "Estimates", section: "params" },
  { id: "contributions", title: "Contributions and effects", section: "decomposition" },
  { id: "response", title: "Response curves", section: "response_curves" },
  { id: "fit", title: "Fit and forecast", section: "fit" },
  { id: "residuals", title: "Residuals", section: "residuals" },
  { id: "sampling", title: "Sampling", section: "diagnostics" },
  { id: "checks", title: "Fit and predictive checks", section: "diagnostics" },
  { id: "classification", title: "Classification", section: "diagnostics" },
  { id: "training", title: "Training", section: "diagnostics" },
  { id: "states", title: "Hidden states", section: "diagnostics" },
  OTHER_PLOTS,
];

/** Recipe id → group id, for the recipes of the platform and its plugins. */
const RECIPE_GROUP: Readonly<Record<string, string>> = {
  "core.posterior_forest": "estimates",
  "core.ridge": "estimates",
  "ml.feature_importance": "estimates",
  "causal.donor_weights": "estimates",
  "mmm.prior_beliefs": "estimates",
  "mmm.cross_effects": "estimates",
  "mmm.mediation": "estimates",
  "core.decomposition": "contributions",
  "mmm.decomposition": "contributions",
  "mmm.waterfall": "contributions",
  "mmm.spend_effect": "contributions",
  "causal.impact": "contributions",
  "causal.event_study": "contributions",
  "mmm.response_curves": "response",
  "mmm.roi": "response",
  "mmm.marginal_cost": "response",
  "mmm.adstock": "response",
  "mmm.effectiveness": "response",
  "core.fit_vs_actual": "fit",
  "core.ppc_fan": "fit",
  "causal.pre_fit": "fit",
  "core.residuals_over_time": "residuals",
  "core.convergence": "sampling",
  "core.energy": "sampling",
  "core.pair": "sampling",
  "core.rank_matrix": "sampling",
  "core.ppc": "checks",
  "core.loo_pit": "checks",
  "core.prior_posterior": "checks",
  "core.prior_predictive": "checks",
  "core.calibration": "checks",
  "mmm.lift_tests": "checks",
  "sci.ppc_image_grid": "checks",
  "sci.image_residuals": "checks",
  "core.confusion": "classification",
  "core.roc_pr": "classification",
  "ml.confusion_epochs": "classification",
  "ml.misclassified": "classification",
  "core.loss_curve": "training",
  "ml.training_curves": "training",
  "core.state_sequence": "states",
};

/** Catalog tag → group id, tried in this order for a recipe {@link RECIPE_GROUP} does not list. */
const TAG_GROUP: readonly (readonly [string, string])[] = [
  ["classification", "classification"],
  ["training", "training"],
  ["diagnostic", "checks"],
];

const BY_ID = new Map(PLOT_GROUPS.map((g) => [g.id, g]));

/** `core.ppc_fan@1.0.0` → `core.ppc_fan`; a plot without a recipe (a plugin's own) is its id. */
export function recipeId(item: Pick<PlotListItem, "id" | "recipe">): string {
  return (item.recipe ?? item.id).split("@")[0] ?? item.id;
}

/** The group of a stored plot; `tags` are its recipe's catalog tags, when the caller has them. */
export function plotGroup(item: Pick<PlotListItem, "id" | "recipe">, tags?: readonly string[] | null): PlotGroup {
  const known = RECIPE_GROUP[recipeId(item)];
  if (known) return BY_ID.get(known) ?? OTHER_PLOTS;
  const byTag = TAG_GROUP.find(([tag]) => tags?.includes(tag));
  return (byTag && BY_ID.get(byTag[1])) ?? OTHER_PLOTS;
}

/** The catalog tags of a plot's recipe, when known. */
export type TagsOf = (item: Pick<PlotListItem, "id" | "recipe">) => readonly string[] | null | undefined;

/** The plots under their groups, in {@link PLOT_GROUPS} order; a group with no plot is left out. */
export function groupPlots<T extends Pick<PlotListItem, "id" | "recipe">>(items: readonly T[], tagsOf?: TagsOf): { group: PlotGroup; items: T[] }[] {
  const by = new Map<string, T[]>();
  for (const item of items) {
    const g = plotGroup(item, tagsOf?.(item));
    by.set(g.id, [...(by.get(g.id) ?? []), item]);
  }
  return PLOT_GROUPS.filter((g) => by.has(g.id)).map((group) => ({ group, items: by.get(group.id) ?? [] }));
}

/** The plots that belong to one Explorer section, in the order of the list. */
export function sectionPlots<T extends Pick<PlotListItem, "id" | "recipe">>(items: readonly T[], section: PlotSection, tagsOf?: TagsOf): T[] {
  return items.filter((item) => plotGroup(item, tagsOf?.(item)).section === section);
}
