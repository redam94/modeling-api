import { parse } from "yaml";
import { describe, expect, it } from "vitest";

import { FIXTURE_DOCS, SAMPLE_SEED_DOCS } from "@/mocks/library";

import { chartStarters, columnsOf, simpleSpec } from "./chart-starters";
import {
  chartAlias,
  fillPrepSlots,
  identifier,
  DRIVER_SOURCE_OPTIONS,
  moveItem,
  newChartTemplate,
  newMadeTerm,
  newModelRecipe,
  newTerm,
  slotOfValue,
  slotsUsed,
  slotValue,
  slugify,
  specFromFragment,
  specNameFor,
  summarizeModelRecipe,
  termSource,
  tidyDoc,
  withChartReads,
  withChartSource,
} from "./doc";
import { docToYaml, yamlToDoc } from "./doc-yaml";
import { LIBRARY_TABS, libraryHref, validateLibrarySearch } from "./search";
import { chartPreviewable, chartRecipes, chartTableRef, chartTables, datasetNamesOf, docOfKind, isChartTemplateDoc, isModelRecipeDoc, validChartAlias } from "./types";

describe("builder ↔ YAML round trip", () => {
  it.each([
    ["declarative model", FIXTURE_DOCS.model],
    ["preset", FIXTURE_DOCS.preset],
    ["prep preset", FIXTURE_DOCS.prep],
    ["chart template", FIXTURE_DOCS.chart],
    ["seed model", SAMPLE_SEED_DOCS[0]!],
  ])("%s survives doc → YAML → doc", (_name, doc) => {
    const kind = doc.kind === "ModelRecipe" ? "model_recipe" : doc.kind === "PrepPreset" ? "prep_preset" : "chart_template";
    const back = yamlToDoc(docToYaml(doc), kind, (v) => docOfKind(kind, v) !== null);
    expect(back.ok).toBe(true);
    if (back.ok) expect(back.doc).toEqual(tidyDoc(doc));
  });

  it("a builder document round-trips with its empty parts left out", () => {
    const doc = newModelRecipe("Store sales, with promo lift!");
    doc.declarative!.outcome.var = "sales";
    doc.declarative!.terms = [{ ...newTerm("price"), label: "", sign: "negative", varies_by: null }];
    const yaml = docToYaml(doc);
    expect(yaml).not.toContain("varies_by");
    expect(yaml).not.toContain("label:");
    expect(yaml).not.toContain("interactions");
    const back = yamlToDoc(yaml, "model_recipe", isModelRecipeDoc);
    expect(back.ok && back.doc).toEqual(tidyDoc(doc));
    expect(parse(yaml)).toMatchObject({ kind: "ModelRecipe", metadata: { name: "store-sales-with-promo-lift" }, declarative: { terms: [{ var: "price", sign: "negative" }] } });
  });

  it("refuses YAML of another kind, broken YAML and aliases", () => {
    expect(yamlToDoc(docToYaml(FIXTURE_DOCS.prep), "model_recipe", isModelRecipeDoc)).toEqual({ ok: false, error: 'The document must be "kind: ModelRecipe".' });
    expect(yamlToDoc("kind: [", "model_recipe", isModelRecipeDoc).ok).toBe(false);
    const bomb = "a: &a [1, 2]\nb: *a\nkind: ModelRecipe\n";
    expect(yamlToDoc(bomb, "model_recipe", isModelRecipeDoc).ok).toBe(false);
  });

  it("keeps a chart's Vega-Lite spec exactly, empty parts included", () => {
    const doc = { ...FIXTURE_DOCS.chart, plot: { data: { name: "fan" }, mark: "line", transform: [], encoding: {} } };
    expect(tidyDoc(doc).plot).toEqual(doc.plot);
  });
});

describe("plain words", () => {
  it("summarises a declarative model", () => {
    const lines = summarizeModelRecipe(FIXTURE_DOCS.model);
    expect(lines[0]).toBe("Explains revenue_local, which is a number.");
    expect(lines[1]).toBe("One driver: Media spend (spend_local), logged and standardised, can only lift it, differently in each market.");
    expect(lines[2]).toBe("Each market gets its own starting level.");
  });

  it("summarises a preset", () => {
    expect(summarizeModelRecipe(FIXTURE_DOCS.preset)).toEqual([
      "Uses the catalog model ts.sarimax@^1 with your settings for order, seasonal_order and trend.",
      "People who use it can change order and trend.",
    ]);
  });

  it("says what is missing on a new model, and that no drivers is a baseline", () => {
    expect(summarizeModelRecipe(newModelRecipe())).toEqual(["Explains an outcome you have not picked, which is a number.", "No drivers: a baseline alone explains it."]);
    const grouped = newModelRecipe();
    grouped.declarative = { outcome: { var: "sales", family: "normal" }, terms: [], groups: [{ dim: "store" }] };
    expect(summarizeModelRecipe(grouped)).toEqual(["Explains sales, which is a number.", "No drivers: a baseline alone explains it.", "Each store gets its own starting level."]);
  });

  it("summarises drivers that are not columns", () => {
    const doc = newModelRecipe();
    doc.declarative = {
      outcome: { var: "sales", family: "normal" },
      terms: [newTerm("price"), newMadeTerm("time", []), { ...newMadeTerm("lagged_outcome", []), label: "Momentum", sign: "positive", varies_by: "store" }, newMadeTerm("index", [])],
      groups: [{ dim: "store" }],
    };
    expect(summarizeModelRecipe(doc)[1]).toBe(
      "4 drivers: price, standardised, can move it either way; time (a steady drift over the periods), can move it either way; Momentum (the outcome of the period before), standardised, can only lift it, differently in each store; the row order (the row number), standardised, can move it either way.",
    );
  });

  it("makes names", () => {
    expect(slugify("  Revenue — by Market (EU)  ")).toBe("revenue-by-market-eu");
    expect(slugify("!!!")).toBe("my-item");
    expect(slugify("x".repeat(80))).toHaveLength(64);
    expect(identifier("var list")).toBe("var_list");
    expect(identifier("2nd")).toBe("x_2nd");
    expect(specNameFor("Store sales", new Date(2026, 9, 22, 9, 5))).toBe("store-sales-261022-0905");
  });
});

describe("drivers that are not columns", () => {
  it("offers time, the row order and the lagged outcome, each with a name and plain words", () => {
    expect(DRIVER_SOURCE_OPTIONS.map((o) => [o.value, o.label, o.name])).toEqual([
      ["time", "Time", "time_trend"],
      ["index", "Row order", "row_index"],
      ["lagged_outcome", "Last period's outcome", "lagged_outcome"],
    ]);
    expect(DRIVER_SOURCE_OPTIONS.every((o) => o.hint.length > 20 && o.words.length > 5)).toBe(true);
  });

  it("makes a term the compiler fills: a free name, its source, and the usual prior", () => {
    expect(newMadeTerm("time", [])).toEqual({ var: "time_trend", source: "time", prior: { dist: "normal", mu: 0, sigma: 1 }, sign: "any" });
    // time is standardised by the compiler; the other two get the builder's default, like a column
    expect(newMadeTerm("index", [])).toEqual({ var: "row_index", source: "index", transform: [{ use: "standardize" }], prior: { dist: "normal", mu: 0, sigma: 1 }, sign: "any" });
    expect(newMadeTerm("lagged_outcome", []).transform).toEqual([{ use: "standardize" }]);
    // a dataset column or another driver may hold the name already
    expect(newMadeTerm("time", ["time_trend"]).var).toBe("time_trend_2");
    expect(newMadeTerm("lagged_outcome", ["lagged_outcome", "lagged_outcome_2"]).var).toBe("lagged_outcome_3");
  });

  it("reads a term's source (a column unless it says otherwise) and keeps it through YAML", () => {
    expect(termSource(newTerm("price"))).toBe("column");
    expect(termSource(newMadeTerm("index", []))).toBe("index");
    expect("source" in newTerm("price")).toBe(false);
    const doc = newModelRecipe("Trend only");
    doc.declarative!.outcome.var = "sales";
    doc.declarative!.terms = [newMadeTerm("time", []), newMadeTerm("lagged_outcome", [])];
    const yaml = docToYaml(doc);
    expect(parse(yaml)).toMatchObject({ declarative: { terms: [{ var: "time_trend", source: "time" }, { var: "lagged_outcome", source: "lagged_outcome" }] } });
    const back = yamlToDoc(yaml, "model_recipe", isModelRecipeDoc);
    expect(back.ok && back.doc).toEqual(tidyDoc(doc));
  });

  it("keeps a model with no drivers as an explicit empty list", () => {
    const doc = newModelRecipe("Baseline");
    doc.declarative!.outcome.var = "sales";
    expect(tidyDoc(doc).declarative?.terms).toEqual([]);
    expect(parse(docToYaml(doc))).toMatchObject({ declarative: { outcome: { var: "sales" }, terms: [] } });
    const back = yamlToDoc(docToYaml(doc), "model_recipe", isModelRecipeDoc);
    expect(back.ok && back.doc).toEqual(tidyDoc(doc));
  });
});

describe("prep presets", () => {
  it("fills slots like the server: whole values, and lists spliced in", () => {
    const { steps, missing } = fillPrepSlots(FIXTURE_DOCS.prep, { time: "date", skewed: ["revenue_local", "spend_local"] });
    expect(missing).toEqual([]);
    expect(steps.map((s) => s.id)).toEqual(["p_weekly", "p_log"]);
    expect(steps[0]!.with).toMatchObject({ dim: "date", freq: "W-SUN" });
    expect(steps[1]!.with).toEqual({ vars: ["revenue_local", "spend_local"] });
  });

  it("reports unfilled required slots", () => {
    expect(fillPrepSlots(FIXTURE_DOCS.prep, { time: "date" }).missing).toEqual(["skewed"]);
  });

  it("finds and writes slot references", () => {
    expect([...slotsUsed(FIXTURE_DOCS.prep.steps)].sort()).toEqual(["skewed", "time"]);
    expect(slotValue("cols", true)).toEqual(["$slot:cols"]);
    expect(slotOfValue(["$slot:cols"])).toBe("cols");
    expect(slotOfValue("$slot:time")).toBe("time");
    expect(slotOfValue(["a", "b"])).toBeNull();
  });

  it("moves items for keyboard reordering", () => {
    expect(moveItem(["a", "b", "c"], 0, 1)).toEqual(["b", "a", "c"]);
    expect(moveItem(["a", "b", "c"], 2, 0)).toEqual(["c", "a", "b"]);
    expect(moveItem(["a", "b"], 1, 9)).toEqual(["a", "b"]);
  });
});

describe("use in Build", () => {
  it("puts a compiled fragment on the dataset, labels kept", () => {
    const fragment = { data: { bind: { vars: { y: "sales" } } }, pipeline: [{ id: "t0_log1p", use: "core.log1p@^1", with: { vars: ["price"] } }], model: { use: "tabular.declarative_glm@^1", settings: { family: "normal" } }, metadata: { labels: { "mapi.library/model": "lib_x-r2" } } };
    const spec = specFromFragment(fragment, { name: "store-sales-1", project: "growth", dataset: "dataset://growth/sales@latest" });
    expect(spec).toEqual({
      apiVersion: "mapi/v1",
      kind: "ModelSpec",
      metadata: { name: "store-sales-1", project: "growth", labels: { "mapi.library/model": "lib_x-r2" } },
      data: { dataset: "dataset://growth/sales@latest", bind: { vars: { y: "sales" } } },
      pipeline: fragment.pipeline,
      model: fragment.model,
    });
  });
});

describe("chart starters", () => {
  const rows = [
    { x: "2025-01-05T00:00:00.000Z", group: "DE", point: 1, lo_90: 0.5, hi_90: 1.5, observed: 1.1 },
    { x: "2025-01-12T00:00:00.000Z", group: "FR", point: 2, lo_90: 1.5, hi_90: 2.5, observed: null },
  ];

  it("reads column kinds from the example rows", () => {
    expect(columnsOf({ fan: rows })[0]!.columns).toEqual([
      { name: "x", type: "temporal" },
      { name: "group", type: "nominal" },
      { name: "point", type: "quantitative" },
      { name: "lo_90", type: "quantitative" },
      { name: "hi_90", type: "quantitative" },
      { name: "observed", type: "quantitative" },
    ]);
  });

  it("offers a band chart first and reads only the named dataset", () => {
    const cols = columnsOf({ fan: rows });
    const starters = chartStarters(cols);
    expect(starters[0]!.label).toBe("Line with a band");
    const spec = simpleSpec(starters[0]!.chart, cols);
    expect(datasetNamesOf(spec)).toEqual(["fan"]);
    expect(JSON.stringify(spec)).not.toContain("url");
    expect(spec).toMatchObject({ data: { name: "fan" }, facet: { field: "group" }, spec: { layer: [{ mark: { type: "area" } }, { mark: { type: "line" } }, { mark: { type: "point" } }] } });
  });

  it("offers a curve for spend-shaped data", () => {
    const curves = [{ channel: "tv", spend: 1, point: 2, lo: 1, hi: 3 }];
    const s = chartStarters(columnsOf({ curves }));
    expect(s[0]).toMatchObject({ label: "Curve", chart: { x: "spend", y: "point", color: "channel", bandLo: "lo", bandHi: "hi" } });
  });
});

describe("search params", () => {
  it("keeps only valid values", () => {
    expect(validateLibrarySearch({ tab: "charts", new: "chart", source: "core.ppc_fan", item: "lib_bad", base: "Bad Id" })).toEqual({ tab: "charts", new: "chart", source: "core.ppc_fan", item: undefined, base: undefined });
    expect(validateLibrarySearch({ tab: "nope", item: "lib_01jaf3l1b2r3y4m5n6000000001" }).item).toBeUndefined();
    expect(validateLibrarySearch({ item: "lib_01jaf3l1b2r3y4m5n60000000a" }).item).toBe("lib_01jaf3l1b2r3y4m5n60000000a");
    expect(LIBRARY_TABS).toEqual(["models", "prep", "charts", "workflows"]);
    expect(libraryHref({ tab: "charts", new: "chart" })).toBe("/library?tab=charts&new=chart");
  });

});

describe("chart templates that read a model's tables (v0.22)", () => {
  const tables = withChartReads(newChartTemplate("core.ppc_fan@^1", { data: { name: "fan" }, mark: "line" }, "Fit and fan"), { fit: "core.fit_vs_actual@^1/points", fan: "core.ppc_fan/fan" });

  it("has tables in place of a source chart, and the other way round", () => {
    expect(tables.reads).toEqual({ fit: "core.fit_vs_actual@^1/points", fan: "core.ppc_fan/fan" });
    expect("source_recipe" in tables).toBe(false);
    expect(isChartTemplateDoc(tables)).toBe(true);
    const back = withChartSource(tables, "core.ppc_fan@^1");
    expect(back.source_recipe).toBe("core.ppc_fan@^1");
    expect("reads" in back).toBe(false);
    // a document with neither is not a chart template
    const { reads: _reads, ...neither } = tables;
    expect(isChartTemplateDoc(neither)).toBe(false);
  });

  it("names the tables and the chart types it reads", () => {
    expect(chartTables(tables)).toEqual([
      { alias: "fit", ref: "core.fit_vs_actual@^1", recipe: "core.fit_vs_actual", dataset: "points" },
      { alias: "fan", ref: "core.ppc_fan", recipe: "core.ppc_fan", dataset: "fan" },
    ]);
    expect(chartRecipes(tables)).toEqual(["core.fit_vs_actual", "core.ppc_fan"]);
    // a tenant recipe id has slashes of its own: the table is what follows the last one
    expect(chartTables({ reads: { rows: "t/acme/acme.weekly@^1/rows", bad: "no-slash", worse: 3 } })).toEqual([{ alias: "rows", ref: "t/acme/acme.weekly@^1", recipe: "t/acme/acme.weekly", dataset: "rows" }]);
    expect(chartRecipes(FIXTURE_DOCS.chart)).toEqual(["core.ppc_fan"]);
    expect(chartTables(FIXTURE_DOCS.chart)).toEqual([]);
    expect(chartTableRef("core.ppc_fan@^1", "fan")).toBe("core.ppc_fan@^1/fan");
  });

  it("is previewable once it reads a table and has a spec", () => {
    expect(chartPreviewable(tables)).toBe(true);
    expect(chartPreviewable(withChartReads(tables, {}))).toBe(false);
    expect(chartPreviewable({ ...tables, plot: {} })).toBe(false);
    expect(chartPreviewable(FIXTURE_DOCS.chart)).toBe(true);
    expect(chartPreviewable(newChartTemplate("", { mark: "line" }))).toBe(false);
  });

  it("gives each table a name the chart can use, once", () => {
    expect(chartAlias("points", [])).toBe("points");
    expect(chartAlias("points", ["points"])).toBe("points_2");
    expect(chartAlias("points", ["points", "points_2"])).toBe("points_3");
    expect(chartAlias("9 lives!", [])).toBe("t_9_lives_");
    expect(validChartAlias("fit")).toBe(true);
    expect(validChartAlias("my table")).toBe(false);
    expect(validChartAlias("")).toBe(false);
  });

  it("keeps the YAML of a tables template as it is saved", () => {
    const tidy = tidyDoc(tables);
    expect(parse(docToYaml(tidy))).toEqual(tidy);
    expect(Object.keys(tidy)).toContain("reads");
  });
});
