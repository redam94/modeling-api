/**
 * The chart builder's pure parts (v0.22): the starting points a dataset's columns allow, the
 * Vega-Lite spec each kind of simple chart becomes, and the style choices written into a spec
 * without changing what the chart is.
 */
import type { JsonObject } from "@mapi/plot-sandbox/protocol";
import { describe, expect, it } from "vitest";

import type { PlotSpec } from "@/api/types";
import examplesGen from "@/mocks/plot-examples.gen.json";

import {
  chartStarters,
  columnsOf,
  columnTitles,
  countedColumnsOf,
  defaultChart,
  EMPTY_CHART,
  isPlainStyle,
  layeredStarter,
  MARKS,
  NO_STYLE,
  remark,
  restyle,
  simpleSpec,
  styleTargets,
  usesField,
  type DatasetColumns,
  type SimpleChart,
} from "./chart-starters";

const EXAMPLES = (examplesGen as unknown as { plots: Record<string, PlotSpec> }).plots;
const FAN = EXAMPLES["core.ppc_fan@1.0.0"]!.spec as JsonObject;

/** A grid of cells, as `sci.vector_field` has it: two coordinates that repeat and two numbers. */
const CELLS: DatasetColumns = {
  name: "cells",
  rows: 400,
  columns: [
    { name: "x", type: "quantitative", distinct: 20 },
    { name: "y", type: "quantitative", distinct: 20 },
    { name: "mean__0", type: "quantitative", distinct: 61 },
    { name: "sd__0", type: "quantitative", distinct: 61 },
  ],
};
/** A series by group over time, as `core.ppc_fan` has it. */
const FAN_DATA: DatasetColumns = {
  name: "fan",
  rows: 90,
  columns: [
    { name: "x", type: "temporal", distinct: 30 },
    { name: "group", type: "nominal", distinct: 3 },
    { name: "point", type: "quantitative", distinct: 61 },
    { name: "lo_90", type: "quantitative", distinct: 61 },
    { name: "hi_90", type: "quantitative", distinct: 61 },
    { name: "observed", type: "quantitative", distinct: 61 },
  ],
};

const chart = (patch: Partial<SimpleChart>): SimpleChart => ({ ...EMPTY_CHART, ...patch });

describe("countedColumnsOf", () => {
  it("reads names and kinds as columnsOf does, and how many different values a column has", () => {
    const rows = Array.from({ length: 100 }, (_, i) => ({ day: `2026-01-${String((i % 28) + 1).padStart(2, "0")}`, geo: i % 2 ? "north" : "south", value: i / 3 }));
    // the v0.18 reading is unchanged: names and kinds only
    expect(columnsOf({ series: rows })[0]!.columns).toEqual([
      { name: "day", type: "temporal" },
      { name: "geo", type: "nominal" },
      { name: "value", type: "quantitative" },
    ]);
    expect(countedColumnsOf({ series: rows })).toEqual([
      {
        name: "series",
        rows: 100,
        columns: [
          { name: "day", type: "temporal", distinct: 28 },
          { name: "geo", type: "nominal", distinct: 2 },
          { name: "value", type: "quantitative", distinct: 61 },
        ],
      },
    ]);
  });
});

describe("simpleSpec: one kind of chart from a dataset's columns", () => {
  it("draws a histogram: one column cut into bins, counted", () => {
    expect(simpleSpec(chart({ dataset: "cells", mark: "histogram", x: "mean__0" }), [CELLS])).toEqual({
      data: { name: "cells" },
      width: 560,
      height: 260,
      mark: { type: "bar", color: "#0072b2" },
      encoding: { x: { field: "mean__0", type: "quantitative", title: null, bin: { maxbins: 30 } }, y: { aggregate: "count", type: "quantitative", title: "Count" } },
    });
  });

  it("draws a box plot, for each group when there is one", () => {
    const one = simpleSpec(chart({ dataset: "cells", mark: "boxplot", y: "mean__0" }), [CELLS]);
    expect(one.mark).toEqual({ type: "boxplot", color: "#0072b2" });
    expect(one.encoding).toEqual({ y: { field: "mean__0", type: "quantitative", title: null } });
    const grouped = simpleSpec(chart({ dataset: "fan", mark: "boxplot", x: "group", y: "point" }), [FAN_DATA]);
    expect(grouped.encoding).toEqual({ x: { field: "group", type: "nominal", title: null }, y: { field: "point", type: "quantitative", title: null } });
  });

  it("draws a heatmap: a number as a colour for each pair of places", () => {
    const spec = simpleSpec(chart({ dataset: "cells", mark: "heatmap", x: "x", y: "y", color: "sd__0" }), [CELLS]);
    expect(spec.mark).toEqual({ type: "rect" });
    expect(spec.encoding).toEqual({
      // few different numbers are places of their own; many would be cut into bins
      x: { field: "x", type: "ordinal", title: null },
      y: { field: "y", type: "ordinal", title: null },
      color: { field: "sd__0", type: "quantitative", title: null, aggregate: "mean" },
    });
    const binned = simpleSpec(chart({ dataset: "cells", mark: "heatmap", x: "mean__0", y: "y", color: "sd__0" }), [CELLS]);
    expect((binned.encoding as JsonObject).x).toEqual({ field: "mean__0", type: "quantitative", title: null, bin: { maxbins: 30 } });
    // it needs all three: nothing is drawn from two
    expect(simpleSpec(chart({ dataset: "cells", mark: "heatmap", x: "x", y: "y" }), [CELLS]).layer).toEqual([]);
  });

  it("draws stacked bars: a number added up, one colour for each group", () => {
    const spec = simpleSpec(chart({ dataset: "fan", mark: "stacked", x: "x", y: "point", color: "group" }), [FAN_DATA]);
    expect(spec.mark).toEqual({ type: "bar" });
    expect(spec.encoding).toEqual({
      x: { field: "x", type: "ordinal", title: null, timeUnit: "yearmonthdate" },
      y: { field: "point", type: "quantitative", title: null, aggregate: "sum", stack: "zero" },
      color: { field: "group", type: "nominal", title: null },
    });
  });

  it("draws a scatter, and titles its axes with the chart type's own words", () => {
    const titles = new Map([
      ["fan.x", "week"],
      ["fan.point", "revenue"],
    ]);
    const spec = simpleSpec(chart({ dataset: "fan", mark: "point", x: "x", y: "point" }), [FAN_DATA], titles);
    expect(spec.mark).toEqual({ type: "point", filled: true, color: "#0072b2" });
    expect(spec.encoding).toEqual({ x: { field: "x", type: "temporal", title: "week" }, y: { field: "point", type: "quantitative", title: "revenue" } });
  });

  it("keeps the v0.18 line with a band and dots (a column colours the line instead of the palette)", () => {
    const spec = simpleSpec(chart({ dataset: "fan", mark: "line", x: "x", y: "point", color: "group", bandLo: "lo_90", bandHi: "hi_90", dots: "observed", facet: "group" }), [FAN_DATA]);
    const x = { field: "x", type: "temporal", title: null };
    expect(spec).toEqual({
      data: { name: "fan" },
      facet: { field: "group", type: "nominal", title: null },
      columns: 2,
      spec: {
        width: 260,
        height: 160,
        layer: [
          { mark: { type: "area", opacity: 0.25 }, encoding: { x, y: { field: "lo_90", type: "quantitative", title: null }, y2: { field: "hi_90" } } },
          { mark: { type: "line" }, encoding: { x, y: { field: "point", type: "quantitative", title: null }, color: { field: "group", type: "nominal", title: null } } },
          { mark: { type: "point", size: 14, filled: true }, encoding: { x, y: { field: "observed", type: "quantitative", title: null } } },
        ],
      },
    });
  });
});

describe("starting points", () => {
  it("offers a histogram, a box plot and a heatmap of the number a grid is about", () => {
    const got = chartStarters([CELLS]).map((s) => [s.label, s.chart.mark, s.chart.x, s.chart.y, s.chart.color]);
    expect(got).toEqual([
      ["Curve", "line", "x", "y", ""],
      ["Scatter", "point", "x", "y", ""],
      ["Histogram", "histogram", "mean__0", "", ""],
      ["Box plot", "boxplot", "", "mean__0", ""],
      ["Heatmap", "heatmap", "x", "y", "mean__0"],
    ]);
  });

  it("keeps the v0.18 starting points first and adds stacked bars where there is a group", () => {
    const got = chartStarters([FAN_DATA]);
    expect(got.map((s) => s.label)).toEqual(["Line with a band", "Lines over time", "Small multiples", "Histogram", "Box plot", "Heatmap", "Stacked bars"]);
    expect(got.find((s) => s.label === "Stacked bars")?.chart).toMatchObject({ mark: "stacked", x: "x", y: "point", color: "group" });
    expect(got.find((s) => s.label === "Box plot")?.chart).toMatchObject({ x: "group", y: "point" });
  });

  it("says columns in the chart type's own words, and names the dataset when there are several", () => {
    const titles = columnTitles("vega-lite", FAN);
    expect(Object.fromEntries(titles)).toMatchObject({ "fan.x": "week", "fan.group": "geo", "fan.lo_90": "revenue" });
    const lines = chartStarters([FAN_DATA], titles).find((s) => s.label === "Lines over time");
    expect(lines?.hint).toBe("point over week, one line for each geo.");
    expect(chartStarters([FAN_DATA, CELLS], titles).find((s) => s.label === "Curve")?.hint).toBe("y against x. From cells.");
  });

  it("every starting point makes a chart that draws something", () => {
    for (const s of chartStarters([FAN_DATA, CELLS])) {
      const spec = simpleSpec(s.chart, [FAN_DATA, CELLS]);
      expect(spec.data, s.id).toEqual({ name: s.chart.dataset });
      expect(JSON.stringify(spec), s.id).toContain('"mark"');
      expect(spec.layer ?? (spec.spec as JsonObject | undefined)?.layer ?? ["one"], s.id).not.toEqual([]);
    }
  });
});

describe("Draw it as", () => {
  it("only changes the mark between a line, an area, bars and dots", () => {
    const line = chart({ dataset: "fan", mark: "line", x: "x", y: "observed", color: "group", dots: "point" });
    expect(remark(line, "point", FAN_DATA)).toEqual({ ...line, mark: "point" });
  });

  it("starts another kind from its own columns on the same data", () => {
    const line = chart({ dataset: "cells", mark: "line", x: "x", y: "y", facet: "x" });
    expect(remark(line, "histogram", CELLS)).toEqual(chart({ dataset: "cells", mark: "histogram", x: "mean__0", facet: "x" }));
    expect(remark(remark(line, "histogram", CELLS), "boxplot", CELLS)).toMatchObject({ mark: "boxplot", y: "mean__0" });
    expect(defaultChart(CELLS, "stacked")).toMatchObject({ x: "x", y: "mean__0", color: "" });
    expect(defaultChart({ name: "one", rows: 3, columns: [{ name: "label", type: "nominal" }] }, "histogram")).toBeNull();
  });

  it("says which pickers a kind of chart uses", () => {
    expect(MARKS.map((m) => m.label)).toEqual(["Line", "Area", "Bars", "Dots", "Histogram", "Box plot", "Heatmap", "Stacked bars"]);
    expect(usesField("histogram", "y")).toBe(false);
    expect(usesField("heatmap", "dots")).toBe(false);
    expect(usesField("line", "bandLo")).toBe(true);
  });
});

describe("restyle: a change modifies the spec it is given", () => {
  it("gives the spec back as it is when nothing is asked", () => {
    expect(isPlainStyle(NO_STYLE)).toBe(true);
    expect(restyle("vega-lite", FAN, NO_STYLE)).toBe(FAN);
  });

  it("finds what a Vega-Lite chart lets the builder change", () => {
    const targets = styleTargets("vega-lite", FAN);
    // the five layers of the fan share one x and one y axis
    expect(targets.axes.slice(0, 2)).toEqual([
      { id: "x:x", label: "Across (x)", title: "week" },
      { id: "y:lo_90", label: "Up (lo_90)", title: "revenue" },
    ]);
    expect(targets.colors).toEqual(["#bfdcec", "#0072b2", "#1d1d1f", "#c00f2c"]);
    expect(targets).toMatchObject({ heading: null, scale: false, lines: true, dots: true, legend: false });
  });

  it("writes titles, colours and weights into a copy, and leaves the rest alone", () => {
    const before = JSON.stringify(FAN);
    const out = restyle("vega-lite", FAN, { ...NO_STYLE, axes: { "y:lo_90": "Sales", "x:x": "" }, colors: { "#0072b2": "#00704e" }, lines: "more", dots: "less", hideLegend: true });
    expect(JSON.stringify(FAN)).toBe(before);
    const layers = (out.spec as { layer: { mark: JsonObject; encoding: Record<string, JsonObject> }[] }).layer;
    const theirs = (FAN.spec as { layer: { mark: JsonObject; encoding: Record<string, JsonObject> }[] }).layer;
    // every layer of the shared axis takes the title, so the chart shows it once
    expect(layers.slice(0, 4).map((l) => l.encoding.y!.title)).toEqual(["Sales", "Sales", "Sales", "Sales"]);
    expect(layers[0]!.encoding.x!.title).toBeNull();
    expect(layers[2]!.mark).toEqual({ ...theirs[2]!.mark, color: "#00704e", strokeWidth: 3.2 });
    expect(layers[3]!.mark).toEqual({ ...theirs[3]!.mark, size: 5.76 });
    expect(layers[0]!.mark).toEqual(theirs[0]!.mark);
    expect((out.config as JsonObject).legend).toEqual({ disable: true });
    // still the same chart: the same data, facet and layers
    expect(out.data).toEqual(FAN.data);
    expect(out.facet).toEqual(FAN.facet);
    expect(layers.map((l) => l.mark.type)).toEqual(theirs.map((l) => l.mark.type));
    expect(layers.map((l) => l.encoding.y?.field)).toEqual(theirs.map((l) => l.encoding.y?.field));
  });

  it("changes a heading and a colour scale where the chart has them", () => {
    const spec: JsonObject = {
      title: "Cells",
      data: { name: "cells" },
      mark: "rect",
      encoding: { x: { field: "x", type: "ordinal" }, y: { field: "y", type: "ordinal" }, color: { field: "mean__0", type: "quantitative", scale: { range: ["#ffffff", "#0072b2"], zero: true } } },
    };
    expect(styleTargets("vega-lite", spec)).toMatchObject({ heading: "Cells", scale: true, legend: true });
    const out = restyle("vega-lite", spec, { ...NO_STYLE, heading: "Mean of each cell", scale: "viridis" });
    expect(out.title).toBe("Mean of each cell");
    expect((out.encoding as Record<string, JsonObject>).color).toEqual({ field: "mean__0", type: "quantitative", scale: { zero: true, scheme: "viridis" } });
    expect(restyle("vega-lite", spec, { ...NO_STYLE, heading: "" }).title).toBeUndefined();
  });

  it("numbers the axes of further panels that draw the same column", () => {
    const panel = (y: string): JsonObject => ({ mark: "line", encoding: { x: { field: "x", type: "temporal" }, y: { field: y, type: "quantitative" } } });
    const spec: JsonObject = { data: { name: "fan" }, vconcat: [panel("point"), panel("observed")] };
    expect(styleTargets("vega-lite", spec).axes.map((a) => [a.id, a.label])).toEqual([
      ["x:x", "Across (x)"],
      ["y:point", "Up (point)"],
      ["x:x#2", "Across (x) 2"],
      ["y:observed", "Up (observed)"],
    ]);
    const out = restyle("vega-lite", spec, { ...NO_STYLE, axes: { "x:x#2": "Week" } }) as { vconcat: { encoding: Record<string, JsonObject> }[] };
    expect(out.vconcat[0]!.encoding.x!.title).toBeUndefined();
    expect(out.vconcat[1]!.encoding.x!.title).toBe("Week");
  });
});

describe("a chart of two tables, layered (v0.22)", () => {
  /** Two tables a template reads, under the names it gave them. */
  const FIT: DatasetColumns = { ...FAN_DATA, name: "fit" };
  const RESPONSE: DatasetColumns = {
    name: "response",
    rows: 60,
    columns: [
      { name: "x", type: "temporal", distinct: 30 },
      { name: "observed", type: "quantitative", distinct: 61 },
    ],
  };

  it("draws each layer from its own table", () => {
    const spec = simpleSpec(chart({ dataset: "fit", mark: "line", x: "x", y: "point", bandLo: "lo_90", bandHi: "hi_90", overlay: { dataset: "response", mark: "point", x: "x", y: "observed" } }), [FIT, RESPONSE]);
    const x = { field: "x", type: "temporal", title: null };
    expect(spec).toEqual({
      width: 560,
      height: 260,
      layer: [
        { data: { name: "fit" }, mark: { type: "area", opacity: 0.25 }, encoding: { x, y: { field: "lo_90", type: "quantitative", title: null }, y2: { field: "hi_90" } } },
        { data: { name: "fit" }, mark: { type: "line", color: "#0072b2" }, encoding: { x, y: { field: "point", type: "quantitative", title: null } } },
        { data: { name: "response" }, mark: { type: "point", filled: true, color: "#1d1d1f" }, encoding: { x, y: { field: "observed", type: "quantitative", title: null } } },
      ],
    });
    // no data at the top: every layer names the table it reads
    expect(spec.data).toBeUndefined();
  });

  it("leaves the second table out where a kind of chart has no place for it", () => {
    const overlay = { dataset: "response", mark: "point" as const, x: "x", y: "observed" };
    // small multiples split one table: a second one cannot be layered into them
    const faceted = simpleSpec(chart({ dataset: "fit", mark: "line", x: "x", y: "point", facet: "group", overlay }), [FIT, RESPONSE]);
    expect(faceted.data).toEqual({ name: "fit" });
    expect(JSON.stringify(faceted)).not.toContain("response");
    const histogram = simpleSpec(chart({ dataset: "fit", mark: "histogram", x: "point", overlay }), [FIT, RESPONSE]);
    expect(JSON.stringify(histogram)).not.toContain("response");
    expect(usesField("line", "overlay")).toBe(true);
    expect(usesField("histogram", "overlay")).toBe(false);
  });

  it("offers a layered starting point when there are two tables", () => {
    const s = layeredStarter([FIT, RESPONSE]);
    expect(s).toMatchObject({ id: "layered", label: "Two tables, layered", hint: "point from fit as a line, observed from response as dots on top." });
    expect(s?.chart).toMatchObject({ dataset: "fit", mark: "line", x: "x", y: "point", overlay: { dataset: "response", mark: "point", x: "x", y: "observed" } });
    expect(layeredStarter([FIT])).toBeNull();
    // the axes of the two layers are one pair: a title goes to both
    const spec = simpleSpec(s!.chart, [FIT, RESPONSE]);
    expect(styleTargets("vega-lite", spec).axes.map((a) => a.id)).toEqual(["x:x", "y:point"]);
  });
});

describe("chart size (v0.22)", () => {
  it("sets the height and the width of a single chart", () => {
    const spec = simpleSpec(chart({ dataset: "cells", mark: "histogram", x: "mean__0" }), [CELLS]);
    expect(styleTargets("vega-lite", spec).size).toEqual({ height: 260, width: 560, each: false });
    const out = restyle("vega-lite", spec, { ...NO_STYLE, height: 400, width: 300 });
    expect([out.height, out.width]).toEqual([400, 300]);
    expect(out.mark).toEqual(spec.mark);
    expect(isPlainStyle({ ...NO_STYLE, height: 400 })).toBe(false);
    // a size that is not a sensible number of pixels is kept in bounds
    expect(restyle("vega-lite", spec, { ...NO_STYLE, height: 5 }).height).toBe(60);
    expect(restyle("vega-lite", spec, { ...NO_STYLE, width: 99999 }).width).toBe(2000);
  });

  it("sizes each small chart of small multiples, and offers no size where panels have their own", () => {
    expect(styleTargets("vega-lite", FAN).size).toEqual({ height: 180, width: 160, each: true });
    const out = restyle("vega-lite", FAN, { ...NO_STYLE, height: 120 }) as { spec: JsonObject; height?: number };
    expect(out.spec.height).toBe(120);
    expect(out.spec.width).toBe(160);
    expect(out.height).toBeUndefined();
    const panels: JsonObject = { data: { name: "fan" }, vconcat: [{ mark: "line", height: 100 }, { mark: "point" }] };
    expect(styleTargets("vega-lite", panels).size).toBeNull();
    expect(restyle("vega-lite", panels, { ...NO_STYLE, height: 300 })).toEqual(panels);
  });
});
