/**
 * Plotly figures in the chart builder (v0.22): which datasets a figure reads, what its axes
 * are called, what can be restyled, and the style choices written into a copy of the figure
 * (never into its data references).
 */
import type { JsonObject } from "@mapi/plot-sandbox/protocol";
import { describe, expect, it } from "vitest";

import type { PlotSpec } from "@/api/types";
import examplesGen from "@/mocks/plot-examples.gen.json";

import { plotlyColumnTitles, plotlyDatasetNames, plotlyTargets, restylePlotly } from "./chart-plotly";
import { NO_STYLE, restyle, styleTargets } from "./chart-starters";

const EXAMPLES = (examplesGen as unknown as { plots: Record<string, PlotSpec> }).plots;
const VECTOR = EXAMPLES["sci.vector_field@1.0.0"]!.spec as JsonObject;
type Figure = { data: JsonObject[]; layout: Record<string, JsonObject> };
const theirs = VECTOR as unknown as Figure;

const LINES: JsonObject = {
  data: [
    { type: "scatter", mode: "lines", name: "Mean", x: { $ref: "summary.t" }, y: { $ref: "summary.mean" }, line: { color: "#0072B2", width: 2 } },
    { type: "scatter", mode: "markers", name: "Seen", x: { $ref: "summary.t" }, y: { $ref: "summary.seen" }, marker: { color: "#1d1d1f", size: { $ref: "summary.weight" }, colorscale: [[0, "#0072b2"], [1, "#c00f2c"]] } },
    { type: "scatter", mode: "lines+markers", x: { $ref: "draws.t" }, y: { $ref: "draws.value" }, marker: { size: 5 } },
  ],
  layout: { title: { text: "Ensemble" }, xaxis: { title: { text: "Time (s)" } }, yaxis: { title: "Height" } },
};

describe("reading a Plotly figure", () => {
  it("lists the datasets it reads by reference", () => {
    expect(plotlyDatasetNames(VECTOR)).toEqual(["cells", "arrows"]);
    expect(plotlyDatasetNames(LINES)).toEqual(["summary", "draws"]);
    expect(plotlyDatasetNames({ data: [{ x: [1, 2] }] })).toEqual([]);
  });

  it("names a column by the title of the axis it is drawn on", () => {
    expect(Object.fromEntries(plotlyColumnTitles(LINES))).toEqual({ "summary.t": "Time (s)", "summary.mean": "Height", "summary.seen": "Height", "draws.t": "Time (s)", "draws.value": "Height" });
  });

  it("finds what the builder can change", () => {
    const palette = new Set(["#0072b2", "#1d1d1f", "#c00f2c"]);
    expect(plotlyTargets(LINES, palette)).toEqual({
      heading: "Ensemble",
      axes: [
        { id: "xaxis", label: "Across (x)", title: "Time (s)" },
        { id: "yaxis", label: "Up (y)", title: "Height" },
      ],
      // the stops of a colour scale are not colours to swap one by one
      colors: ["#0072b2", "#1d1d1f"],
      scale: true,
      lines: true,
      dots: true,
      legend: true,
      size: { height: null, width: null, each: false },
    });
    const field = styleTargets("plotly", VECTOR);
    expect(field.axes.map((a) => [a.id, a.title])).toEqual([
      ["xaxis", "x"],
      ["yaxis", "y"],
      ["xaxis2", "x"],
      ["yaxis2", ""],
    ]);
    // its legend is already off, and it has no heading of its own
    expect(field).toMatchObject({ heading: null, scale: true, lines: true, dots: false, legend: false });
  });
});

describe("restyling a Plotly figure", () => {
  it("changes nothing when nothing is asked", () => {
    expect(restyle("plotly", VECTOR, NO_STYLE)).toBe(VECTOR);
    expect(restylePlotly(VECTOR, NO_STYLE)).toEqual(VECTOR);
  });

  it("writes an axis title and a colour scale into the vector field, and keeps it a vector field", () => {
    const before = JSON.stringify(VECTOR);
    const out = restylePlotly(VECTOR, { ...NO_STYLE, axes: { xaxis: "East", yaxis2: "North" }, scale: "viridis", lines: "less" }) as unknown as Figure;
    expect(JSON.stringify(VECTOR)).toBe(before);
    expect(out.layout.xaxis).toEqual({ ...theirs.layout.xaxis, title: { text: "East" } });
    expect(out.layout.yaxis2).toEqual({ ...theirs.layout.yaxis2, title: { text: "North" } });
    expect(out.layout.yaxis).toEqual(theirs.layout.yaxis);
    expect(out.data.map((t) => t.colorscale)).toEqual(["Viridis", "Viridis", undefined, undefined]);
    // the arrows keep their two strokes, each thinner by the same share
    expect(out.data.map((t) => (t.line as JsonObject | undefined)?.width)).toEqual([undefined, undefined, 1.8, 0.78]);
    // the data references and everything else are as the platform draws them
    expect(out.data.map((t) => [t.type, t.x, t.y, t.z])).toEqual(theirs.data.map((t) => [t.type, t.x, t.y, t.z]));
    expect(out.data[0]!.colorbar).toEqual(theirs.data[0]!.colorbar);
    expect(plotlyDatasetNames(out as unknown as JsonObject)).toEqual(["cells", "arrows"]);
  });

  it("swaps palette colours, sizes dots, hides the legend and renames the heading", () => {
    const out = restylePlotly(LINES, { ...NO_STYLE, heading: "Runs", colors: { "#0072b2": "#00704e" }, dots: "more", hideLegend: true }) as unknown as Figure;
    expect(out.layout.title).toEqual({ text: "Runs" });
    expect(out.layout.showlegend).toBe(false);
    expect(out.data[0]!.line).toEqual({ color: "#00704e", width: 2 });
    // a size read from a column stays a reference; the stops of a colour scale are not recoloured
    expect(out.data[1]!.marker).toEqual((LINES.data as JsonObject[])[1]!.marker);
    expect(out.data[2]!.marker).toEqual({ size: 8 });
    expect(restylePlotly(LINES, { ...NO_STYLE, heading: "" }).layout).not.toHaveProperty("title");
  });
});

describe("the size of a Plotly figure (v0.22)", () => {
  it("reads and writes the height and the width of the layout", () => {
    expect(styleTargets("plotly", VECTOR).size).toEqual({ height: 330, width: 760, each: false });
    expect(styleTargets("plotly", LINES).size).toEqual({ height: null, width: null, each: false });
    const out = restylePlotly(VECTOR, { ...NO_STYLE, height: 500 }) as unknown as Figure;
    expect(out.layout.height).toBe(500);
    expect(out.layout.width).toBe(760);
    expect(out.data).toEqual(theirs.data);
    expect((restylePlotly(LINES, { ...NO_STYLE, width: 640 }).layout as JsonObject).width).toBe(640);
  });
});
