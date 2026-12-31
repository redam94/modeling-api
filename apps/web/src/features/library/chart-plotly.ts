/**
 * Plotly figures in the chart template builder (v0.22).
 *
 * A chart type drawn with Plotly is a figure `{data, layout}` whose traces read the chart's
 * named datasets by reference: `{"$ref": "<dataset>.<column>"}` (the plot sandbox puts the
 * column in). A template of such a chart keeps that form: the figure carries no data of its
 * own. This module reads a figure (which datasets it uses, what its axes are called, what can
 * be restyled) and writes the builder's style choices into a copy of it. It never draws
 * anything: every chart is drawn by the plot sandbox.
 */
import type { JsonObject, JsonValue } from "@mapi/plot-sandbox/protocol";

import type { ChartStyle, StyleTargets, Weight } from "./chart-starters";

export function isObject(v: unknown): v is JsonObject {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** How much thinner or thicker a line gets (dots scale with it). */
export const WEIGHT_FACTOR: Record<Exclude<Weight, "">, number> = { less: 0.6, more: 1.6 };

/** The named colour scales the builder offers (`""` keeps the chart's own). */
export const COLOUR_SCALES: { value: string; label: string; plotly: string }[] = [
  { value: "blues", label: "Blues", plotly: "Blues" },
  { value: "viridis", label: "Viridis", plotly: "Viridis" },
  { value: "magma", label: "Magma", plotly: "Magma" },
  { value: "cividis", label: "Cividis", plotly: "Cividis" },
  { value: "redblue", label: "Red to blue", plotly: "RdBu" },
];

const HEX = /^#[0-9a-f]{6}$/i;
/** Trace attributes that hold values, not styling (the sandbox's `PLOTLY_DATA_KEYS`), and colour scale stops. */
const NOT_COLOURS: ReadonlySet<string> = new Set(["x", "y", "z", "text", "hovertext", "customdata", "ids", "labels", "values", "parents", "colorscale"]);
const AXIS_KEY = /^([xy])axis(\d*)$/;
/** Trace types drawn on x and y axes (the ones a default `xaxis`/`yaxis` belongs to). */
const CARTESIAN: ReadonlySet<string> = new Set(["scatter", "scattergl", "bar", "heatmap", "histogram", "histogram2d", "box", "violin", "contour", "image", "waterfall", "funnel"]);
const LINE_TRACES: ReadonlySet<string> = new Set(["scatter", "scattergl", "scatterpolar", "scatterpolargl"]);

/**
 * `node` with every text outside the keys of `skip` passed through `fn` (colours are text;
 * data is not styling, so the keys that hold it are left alone).
 */
export function mapStrings(node: JsonValue, fn: (text: string) => string, skip: ReadonlySet<string>, depth = 0): JsonValue {
  if (depth > 64) return node;
  if (typeof node === "string") return fn(node);
  if (Array.isArray(node)) return node.map((x) => mapStrings(x, fn, skip, depth + 1));
  if (!isObject(node)) return node;
  const out: JsonObject = {};
  for (const [k, v] of Object.entries(node)) out[k] = skip.has(k) ? v : mapStrings(v, fn, skip, depth + 1);
  return out;
}

/** The palette colours of `swappable` a spec draws with, in the order they appear (lower-case). */
export function paletteColours(spec: JsonObject, swappable: ReadonlySet<string>, skip: ReadonlySet<string>): string[] {
  const out: string[] = [];
  mapStrings(
    spec,
    (text) => {
      const c = text.toLowerCase();
      if (HEX.test(c) && swappable.has(c) && !out.includes(c)) out.push(c);
      return text;
    },
    skip,
  );
  return out;
}

function refOf(v: unknown): { dataset: string; column: string } | null {
  if (!isObject(v)) return null;
  const keys = Object.keys(v);
  const ref = v.$ref;
  if (keys.length !== 1 || typeof ref !== "string") return null;
  const dot = ref.indexOf(".");
  return dot > 0 && dot < ref.length - 1 ? { dataset: ref.slice(0, dot), column: ref.slice(dot + 1) } : null;
}

function traces(spec: JsonObject): JsonObject[] {
  return Array.isArray(spec.data) ? spec.data.filter(isObject) : [];
}

/** The dataset names a Plotly figure reads (`{"$ref": "dataset.column"}` at any depth). */
export function plotlyDatasetNames(spec: unknown): string[] {
  const out = new Set<string>();
  const walk = (v: unknown, depth: number) => {
    if (depth > 64) return;
    if (Array.isArray(v)) return v.forEach((x) => walk(x, depth + 1));
    if (!isObject(v)) return;
    const ref = refOf(v);
    if (ref) out.add(ref.dataset);
    else for (const x of Object.values(v)) walk(x, depth + 1);
  };
  walk(spec, 0);
  return [...out];
}

function titleText(title: unknown): string {
  if (typeof title === "string") return title;
  return isObject(title) && typeof title.text === "string" ? title.text : "";
}

/** `"x2"` (a trace's `xaxis`) → `"xaxis2"` (the layout key). */
function axisKey(ref: unknown, letter: "x" | "y"): string {
  return typeof ref === "string" && ref.startsWith(letter) ? `${letter}axis${ref.slice(1)}` : `${letter}axis`;
}

/**
 * The readable name a figure gives a column (`"dataset.column"` → `"Mean"`): the title of the
 * axis the column is drawn on, or of its colour bar.
 */
export function plotlyColumnTitles(spec: JsonObject): Map<string, string> {
  const out = new Map<string, string>();
  const layout = isObject(spec.layout) ? spec.layout : {};
  const note = (value: unknown, title: string) => {
    const ref = refOf(value);
    const key = ref ? `${ref.dataset}.${ref.column}` : "";
    if (ref && title.trim() && title !== ref.column && !out.has(key)) out.set(key, title.trim());
  };
  for (const t of traces(spec)) {
    for (const letter of ["x", "y"] as const) {
      const axis = layout[axisKey(t[`${letter}axis`], letter)];
      note(t[letter], titleText(isObject(axis) ? axis.title : undefined));
    }
    const marker = isObject(t.marker) ? t.marker : {};
    note(t.z, titleText(isObject(t.colorbar) ? t.colorbar.title : undefined));
    note(marker.color, titleText(isObject(marker.colorbar) ? marker.colorbar.title : undefined));
  }
  return out;
}

function hasLines(t: JsonObject): boolean {
  return LINE_TRACES.has(typeof t.type === "string" ? t.type : "scatter") && (typeof t.mode !== "string" || t.mode.includes("lines"));
}

function hasDots(t: JsonObject): boolean {
  return LINE_TRACES.has(typeof t.type === "string" ? t.type : "scatter") && typeof t.mode === "string" && t.mode.includes("markers");
}

function hasScale(t: JsonObject): boolean {
  return t.colorscale !== undefined || (isObject(t.marker) && t.marker.colorscale !== undefined);
}

/** What the builder can restyle in a Plotly figure. `swappable`: the palette colours it may change. */
export function plotlyTargets(spec: JsonObject, swappable: ReadonlySet<string>): StyleTargets {
  const layout = isObject(spec.layout) ? spec.layout : {};
  const all = traces(spec);
  const keys = new Set(Object.keys(layout).filter((k) => AXIS_KEY.test(k)));
  for (const t of all) {
    if (!CARTESIAN.has(typeof t.type === "string" ? t.type : "scatter")) continue;
    keys.add(axisKey(t.xaxis, "x"));
    keys.add(axisKey(t.yaxis, "y"));
  }
  const order = (k: string) => {
    const m = AXIS_KEY.exec(k)!;
    return Number(m[2] || 1) * 2 + (m[1] === "x" ? 0 : 1);
  };
  const axes = [...keys]
    .sort((a, b) => order(a) - order(b))
    .map((k) => {
      const m = AXIS_KEY.exec(k)!;
      const axis = layout[k];
      return { id: k, label: `${m[1] === "x" ? "Across" : "Up"} (${m[1]}${m[2]})`, title: titleText(isObject(axis) ? axis.title : undefined) };
    });
  return {
    heading: layout.title === undefined ? null : titleText(layout.title),
    axes,
    colors: paletteColours(spec, swappable, NOT_COLOURS),
    scale: all.some(hasScale) || Object.keys(layout).some((k) => k.startsWith("coloraxis")),
    lines: all.some(hasLines),
    dots: all.some(hasDots),
    legend: layout.showlegend !== false && all.some((t) => t.showlegend !== false) && all.length > 1,
    size: { height: typeof layout.height === "number" ? layout.height : null, width: typeof layout.width === "number" ? layout.width : null, each: false },
  };
}

/** A chart is between this many pixels high or wide. */
export const SIZE_MIN = 60;
export const SIZE_MAX = 2000;

/** A size the reader typed, as whole pixels within bounds. */
export function chartSize(pixels: number): number {
  return Math.min(SIZE_MAX, Math.max(SIZE_MIN, Math.round(pixels)));
}

function scaled(value: unknown, fallback: number, factor: number): number {
  return Math.round((typeof value === "number" ? value : fallback) * factor * 100) / 100;
}

/** A copy of `spec` with the builder's style choices written in (an empty style changes nothing). */
export function restylePlotly(spec: JsonObject, style: ChartStyle): JsonObject {
  const out = mapStrings(structuredClone(spec), (text) => style.colors[text.toLowerCase()] ?? text, NOT_COLOURS) as JsonObject;
  const layout: JsonObject = isObject(out.layout) ? out.layout : {};
  if (style.heading !== null) {
    if (style.heading.trim()) layout.title = { ...(isObject(layout.title) ? layout.title : {}), text: style.heading };
    else delete layout.title;
  }
  for (const [id, title] of Object.entries(style.axes)) {
    if (!AXIS_KEY.test(id)) continue;
    const axis: JsonObject = isObject(layout[id]) ? layout[id] : {};
    layout[id] = { ...axis, title: { ...(isObject(axis.title) ? axis.title : {}), text: title } };
  }
  if (style.hideLegend) layout.showlegend = false;
  if (style.height !== null) layout.height = chartSize(style.height);
  if (style.width !== null) layout.width = chartSize(style.width);
  const named = COLOUR_SCALES.find((s) => s.value === style.scale)?.plotly;
  if (named) for (const k of Object.keys(layout)) if (k.startsWith("coloraxis") && isObject(layout[k])) layout[k] = { ...layout[k], colorscale: named };
  for (const t of traces(out)) {
    if (named && t.colorscale !== undefined) t.colorscale = named;
    if (named && isObject(t.marker) && t.marker.colorscale !== undefined) t.marker = { ...t.marker, colorscale: named };
    if (style.lines && hasLines(t)) {
      const line: JsonObject = isObject(t.line) ? t.line : {};
      t.line = { ...line, width: scaled(line.width, 2, WEIGHT_FACTOR[style.lines]) };
    }
    if (style.dots && hasDots(t)) {
      const marker: JsonObject = isObject(t.marker) ? t.marker : {};
      // a size read from a column (one per point) stays as it is
      if (marker.size === undefined || typeof marker.size === "number") t.marker = { ...marker, size: scaled(marker.size, 6, WEIGHT_FACTOR[style.dots]) };
    }
  }
  if (Object.keys(layout).length || out.layout !== undefined) out.layout = layout;
  return out;
}
