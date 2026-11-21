/**
 * The chart template builder's simple mode: the columns of a chart type's example datasets
 * (decoded in the browser, so their names and kinds are known), starting points that fit those
 * columns, the Vega-Lite spec a set of channel choices becomes, and the style choices
 * (axis titles, colours, line and dot weight, legend) written into whatever spec the template
 * currently is: the chart type's own picture, a simple chart, or a hand-edited spec.
 *
 * A spec only ever reads the source recipe's named datasets (`data: {name}`; a Plotly figure
 * by `{"$ref": "dataset.column"}`, see `chart-plotly.ts`): the server keeps the real plot's
 * datasets and swaps the spec (v0.18 D5). No URLs, no `usermeta`, no expressions are generated
 * here; the sanitizer checks whatever the "Advanced" JSON adds.
 */
import type { JsonObject, JsonValue, PlotDatasets, Row } from "@mapi/plot-sandbox/protocol";

import { chartSize, COLOUR_SCALES, isObject, mapStrings, paletteColours, plotlyColumnTitles, plotlyDatasetNames, plotlyTargets, restylePlotly, SIZE_MAX, SIZE_MIN, WEIGHT_FACTOR } from "./chart-plotly";
import { datasetNamesOf, type ChartPlotKind } from "./types";

export type ColumnType = "temporal" | "quantitative" | "nominal";

export interface Column {
  name: string;
  type: ColumnType;
  /** How many different values the example has (counted up to {@link DISTINCT_MAX}; see {@link countedColumnsOf}). */
  distinct?: number;
}

export interface DatasetColumns {
  name: string;
  rows: number;
  columns: Column[];
}

/** Counting different values stops here: more than this is "many". */
const DISTINCT_MAX = 60;
/** A number column with more different values than this is cut into bins on a discrete axis. */
const DISCRETE_MAX = 40;

function isIsoDate(v: string): boolean {
  if (v.length < 10 || v[4] !== "-" || v[7] !== "-") return false;
  for (const i of [0, 1, 2, 3, 5, 6, 8, 9]) {
    const c = v[i]!;
    if (c < "0" || c > "9") return false;
  }
  return true;
}

function typeOf(rows: readonly Row[], column: string): ColumnType {
  let seen = 0;
  let numbers = 0;
  let dates = 0;
  for (const r of rows) {
    const v = r[column];
    if (v === null || v === undefined) continue;
    seen++;
    if (typeof v === "number") numbers++;
    else if (typeof v === "string" && isIsoDate(v)) dates++;
    if (seen >= 50) break;
  }
  if (seen && dates === seen) return "temporal";
  if (seen && numbers === seen) return "quantitative";
  return "nominal";
}

function distinctOf(rows: readonly Row[], column: string): number {
  const seen = new Set<unknown>();
  for (const r of rows.slice(0, 5000)) {
    seen.add(r[column]);
    if (seen.size > DISTINCT_MAX) break;
  }
  return seen.size;
}

/** The columns of each example dataset (names in first-row order, kinds from the values). */
export function columnsOf(datasets: PlotDatasets): DatasetColumns[] {
  return Object.entries(datasets).map(([name, rows]) => {
    const names: string[] = [];
    for (const r of rows.slice(0, 50)) for (const k of Object.keys(r)) if (!names.includes(k)) names.push(k);
    return { name, rows: rows.length, columns: names.map((c) => ({ name: c, type: typeOf(rows, c) })) };
  });
}

/**
 * {@link columnsOf}, with how many different values each column has: what tells a grid
 * coordinate (a few values, repeated) from the number a dataset is about, and a short axis
 * from one that needs bins.
 */
export function countedColumnsOf(datasets: PlotDatasets): DatasetColumns[] {
  return columnsOf(datasets).map((ds) => ({ ...ds, columns: ds.columns.map((c) => ({ ...c, distinct: distinctOf(datasets[ds.name] ?? [], c.name) })) }));
}

/** A table a chart template reads, with the example of the chart type it comes from (when it is known). */
export interface ReadTable {
  alias: string;
  dataset: string;
  example: { kind: ChartPlotKind; spec: JsonObject; datasets: PlotDatasets } | null;
}

/**
 * The columns of the tables a template reads, each table under the name the template gives
 * it, and the readable names the chart types' own pictures give those columns. A table whose
 * example is not known (or lacks it) is left out.
 */
export function tableColumns(tables: readonly ReadTable[]): { datasets: DatasetColumns[]; titles: ColumnTitles } {
  const datasets: DatasetColumns[] = [];
  const titles = new Map<string, string>();
  for (const t of tables) {
    const rows = t.example?.datasets[t.dataset];
    if (!t.example || !rows) continue;
    datasets.push(...countedColumnsOf({ [t.alias]: rows }));
    for (const [key, title] of columnTitles(t.example.kind, t.example.spec)) {
      if (key.startsWith(`${t.dataset}.`)) titles.set(`${t.alias}.${key.slice(t.dataset.length + 1)}`, title);
    }
  }
  return { datasets, titles };
}

// ------------------------------------------------------------------------------ simple charts

export type Mark = "line" | "area" | "bar" | "point" | "histogram" | "boxplot" | "heatmap" | "stacked";

export const MARKS: { value: Mark; label: string }[] = [
  { value: "line", label: "Line" },
  { value: "area", label: "Area" },
  { value: "bar", label: "Bars" },
  { value: "point", label: "Dots" },
  { value: "histogram", label: "Histogram" },
  { value: "boxplot", label: "Box plot" },
  { value: "heatmap", label: "Heatmap" },
  { value: "stacked", label: "Stacked bars" },
];

/** The kinds that draw one value against another: a band and dots can sit with them. */
const BASIC: ReadonlySet<Mark> = new Set(["line", "area", "bar", "point"]);

/** The simple editor's choices. Empty strings mean "none". */
export interface SimpleChart {
  dataset: string;
  mark: Mark;
  x: string;
  y: string;
  color: string;
  facet: string;
  /** A shaded band behind the mark, from a low and a high column. */
  bandLo: string;
  bandHi: string;
  /** A second layer of dots (actual values), or "". */
  dots: string;
  /** A layer drawn on top from another table (a chart that reads several tables, v0.22). */
  overlay?: Overlay | undefined;
}

/** A layer of a second table over the chart: a line or dots of one of its columns. */
export interface Overlay {
  dataset: string;
  mark: "line" | "point";
  x: string;
  y: string;
}

export type SimpleField = "x" | "y" | "color" | "facet" | "bandLo" | "bandHi" | "dots" | "overlay";

export const EMPTY_CHART: SimpleChart = { dataset: "", mark: "line", x: "", y: "", color: "", facet: "", bandLo: "", bandHi: "", dots: "" };

/** Whether a kind of chart uses a picker (a histogram counts one column, so it has no "up"). */
export function usesField(mark: Mark, field: SimpleField): boolean {
  if (field === "y") return mark !== "histogram";
  if (field === "bandLo" || field === "bandHi" || field === "dots" || field === "overlay") return BASIC.has(mark);
  return true;
}

/**
 * The recipe palette's legible colours (`mapi_plots.palette`, light values: the plot sandbox
 * swaps each for its dark variant, so a chart recoloured with them reads in both themes). A
 * plots-core test (`test_the_chart_builder_offers_palette_colours`) holds this table against
 * the palette.
 */
export const SWATCHES: { name: string; label: string; value: string }[] = [
  { name: "estimate", label: "Blue", value: "#0072b2" },
  { name: "observed", label: "Ink", value: "#1d1d1f" },
  { name: "alert", label: "Red", value: "#c00f2c" },
  { name: "ok", label: "Green", value: "#00704e" },
  { name: "scenario", label: "Amber", value: "#8f5600" },
  { name: "positive", label: "Teal", value: "#1d93a5" },
  { name: "baseline", label: "Grey", value: "#6e6e73" },
];

const ESTIMATE = SWATCHES[0]!.value;
/** The colour of a second table's layer: ink, so it stands apart from the first table's blue. */
const OBSERVED = SWATCHES[1]!.value;

/** `"dataset.column"` → the readable name the chart type's own picture gives the column. */
export type ColumnTitles = ReadonlyMap<string, string>;

const NO_TITLES: ColumnTitles = new Map();

function titleOf(titles: ColumnTitles, dataset: string, column: string): string | undefined {
  return titles.get(`${dataset}.${column}`) ?? titles.get(`.${column}`);
}

/** A column in words: its readable name when the chart type gives one, its own name otherwise. */
export function columnLabel(titles: ColumnTitles, dataset: string, column: string): string {
  return titleOf(titles, dataset, column) ?? column;
}

function typeIn(ds: DatasetColumns | undefined, column: string): ColumnType {
  return ds?.columns.find((c) => c.name === column)?.type ?? "nominal";
}

/** The Vega-Lite spec of a simple chart over one of the source recipe's datasets. */
export function simpleSpec(chart: SimpleChart, datasets: readonly DatasetColumns[], titles: ColumnTitles = NO_TITLES): JsonObject {
  const ds = datasets.find((d) => d.name === chart.dataset);
  const enc = (field: string, extra: JsonObject = {}): JsonObject => ({ field, type: typeIn(ds, field), title: titleOf(titles, chart.dataset, field) ?? null, ...extra });
  /** A column on an axis that has one place for each value: many numbers are cut into bins. */
  const discrete = (field: string): JsonObject => {
    const col = ds?.columns.find((c) => c.name === field);
    if (col?.type === "quantitative") return (col.distinct ?? 0) > DISCRETE_MAX ? enc(field, { bin: { maxbins: 30 } }) : enc(field, { type: "ordinal" });
    return col?.type === "temporal" ? enc(field, { type: "ordinal", timeUnit: "yearmonthdate" }) : enc(field);
  };
  /** One colour for the whole mark, from the palette, unless a column colours it. */
  const mark = (type: string, extra: JsonObject = {}): JsonObject => ({ type, ...extra, ...(chart.color ? {} : { color: ESTIMATE }) });
  const colour: JsonObject = chart.color ? { color: enc(chart.color) } : {};
  const layers: JsonObject[] = [];
  if (chart.mark === "histogram") {
    if (chart.x) {
      const x = typeIn(ds, chart.x) === "quantitative" ? enc(chart.x, { bin: { maxbins: 30 } }) : enc(chart.x);
      layers.push({ mark: mark("bar"), encoding: { x, y: { aggregate: "count", type: "quantitative", title: "Count" }, ...colour } });
    }
  } else if (chart.mark === "boxplot") {
    if (chart.y) layers.push({ mark: mark("boxplot"), encoding: { ...(chart.x ? { x: discrete(chart.x) } : {}), y: enc(chart.y), ...colour } });
  } else if (chart.mark === "heatmap") {
    if (chart.x && chart.y && chart.color) {
      const value = typeIn(ds, chart.color) === "quantitative" ? enc(chart.color, { aggregate: "mean" }) : enc(chart.color);
      layers.push({ mark: { type: "rect" }, encoding: { x: discrete(chart.x), y: discrete(chart.y), color: value } });
    }
  } else if (chart.mark === "stacked") {
    if (chart.x && chart.y) layers.push({ mark: mark("bar"), encoding: { x: discrete(chart.x), y: enc(chart.y, { aggregate: "sum", stack: "zero" }), ...colour } });
  } else {
    const x = chart.x ? enc(chart.x) : null;
    if (chart.bandLo && chart.bandHi && x) {
      layers.push({ mark: { type: "area", opacity: 0.25 }, encoding: { x, y: enc(chart.bandLo), y2: { field: chart.bandHi } } });
    }
    if (chart.y && x) layers.push({ mark: chart.mark === "point" ? mark("point", { filled: true }) : mark(chart.mark), encoding: { x, y: enc(chart.y), ...colour } });
    if (chart.dots && x) {
      layers.push({ mark: { type: "point", size: 14, filled: true }, encoding: { x, y: enc(chart.dots) } });
    }
    // A second table: each layer then names the table it reads (small multiples split one
    // table, so they have no place for a second).
    const over = chart.overlay;
    if (over?.dataset && over.x && over.y && layers.length && !chart.facet) {
      const other = datasets.find((d) => d.name === over.dataset);
      const of = (field: string): JsonObject => ({ field, type: typeIn(other, field), title: titleOf(titles, over.dataset, field) ?? null });
      const top: JsonObject = { data: { name: over.dataset }, mark: over.mark === "point" ? { type: "point", filled: true, color: OBSERVED } : { type: "line", color: OBSERVED }, encoding: { x: of(over.x), y: of(over.y) } };
      return { width: 560, height: 260, layer: [...layers.map((l) => ({ data: { name: chart.dataset }, ...l })), top] };
    }
  }
  const inner: JsonObject = layers.length === 1 ? { ...layers[0]! } : { layer: layers };
  if (chart.facet) {
    return { data: { name: chart.dataset }, facet: enc(chart.facet), columns: 2, spec: { width: 260, height: 160, ...inner } };
  }
  return { data: { name: chart.dataset }, width: 560, height: 260, ...inner };
}

function first(ds: DatasetColumns, type: ColumnType, not: readonly string[] = []): string {
  return ds.columns.find((c) => c.type === type && !not.includes(c.name))?.name ?? "";
}

function has(ds: DatasetColumns, name: string): boolean {
  return ds.columns.some((c) => c.name === name);
}

/** The number a dataset is about: `point`, or the number column with the most different values (grid coordinates repeat). */
function measureOf(ds: DatasetColumns): string {
  if (has(ds, "point")) return "point";
  let best: Column | undefined;
  for (const c of ds.columns) if (c.type === "quantitative" && (!best || (c.distinct ?? 0) > (best.distinct ?? 0))) best = c;
  return best?.name ?? "";
}

/** The choices a kind of chart starts with on a dataset, or `null` when the dataset cannot make it. */
export function defaultChart(ds: DatasetColumns, mark: Mark): SimpleChart | null {
  const base = { ...EMPTY_CHART, dataset: ds.name, mark };
  const time = first(ds, "temporal");
  const group = first(ds, "nominal");
  const measure = measureOf(ds);
  const others = ds.columns.filter((c) => c.name !== measure).map((c) => c.name);
  if (mark === "histogram") return measure ? { ...base, x: measure } : null;
  if (mark === "boxplot") return measure ? { ...base, x: group, y: measure } : null;
  if (mark === "heatmap") return measure && others.length >= 2 ? { ...base, x: others[0]!, y: others[1]!, color: measure } : null;
  if (mark === "stacked") {
    const x = time || others.find((c) => c !== group) || "";
    return measure && x ? { ...base, x, y: measure, color: group } : null;
  }
  const x = time || first(ds, "quantitative");
  const y = has(ds, "point") ? "point" : first(ds, "quantitative", [x]);
  return x && y ? { ...base, x, y, color: group } : null;
}

/**
 * `chart` drawn as another kind. Between a line, an area, bars and dots only the mark
 * changes; the other kinds read their columns differently, so they start from their own
 * defaults on the same dataset (the small-multiples column is kept).
 */
export function remark(chart: SimpleChart, mark: Mark, ds: DatasetColumns | undefined): SimpleChart {
  if (BASIC.has(chart.mark) && BASIC.has(mark)) return { ...chart, mark };
  const start = ds ? defaultChart(ds, mark) : null;
  return { ...(start ?? { ...EMPTY_CHART, dataset: chart.dataset, mark }), facet: chart.facet };
}

export interface Starter {
  id: string;
  label: string;
  hint: string;
  chart: SimpleChart;
}

/** At most this many starting points are offered (a chart type can have dozens of datasets). */
export const STARTERS_MAX = 12;

/**
 * Starting points that fit the example's columns: lines, bands and dots as since v0.18, then
 * a histogram, a box plot, a heatmap and stacked bars where the columns allow (v0.22). Hints
 * use the readable names of `titles` where the chart type's own picture gives them.
 */
export function chartStarters(datasets: readonly DatasetColumns[], titles: ColumnTitles = NO_TITLES): Starter[] {
  const out: Starter[] = [];
  const usable = datasets.filter((d) => d.columns.length >= 2);
  for (const ds of usable) {
    const n = (column: string) => columnLabel(titles, ds.name, column);
    const from = usable.length > 1 ? ` From ${ds.name}.` : "";
    const add = (id: string, label: string, hint: string, chart: SimpleChart | null) => {
      if (chart) out.push({ id: `${ds.name}-${id}`, label, hint: hint + from, chart });
    };
    const time = first(ds, "temporal");
    const group = first(ds, "nominal");
    const value = has(ds, "point") ? "point" : first(ds, "quantitative", [time]);
    const base = { ...EMPTY_CHART, dataset: ds.name };
    const loHi = (["lo_90", "hi_90"] as const).every((c) => has(ds, c)) ? ["lo_90", "hi_90"] : (["lo", "hi"] as const).every((c) => has(ds, c)) ? ["lo", "hi"] : null;
    if (time && value) {
      if (loHi) {
        add("band", "Line with a band", "The estimate as a line, its range as a shaded band" + (has(ds, "observed") ? ", actual values as dots." : "."), {
          ...base,
          mark: "line",
          x: time,
          y: value,
          bandLo: loHi[0]!,
          bandHi: loHi[1]!,
          dots: has(ds, "observed") ? "observed" : "",
          facet: group,
        });
      }
      add("line", "Lines over time", `${n(value)} over ${n(time)}${group ? `, one line for each ${n(group)}` : ""}.`, { ...base, mark: "line", x: time, y: value, color: group });
      if (group) add("small", "Small multiples", `One small chart for each ${n(group)}.`, { ...base, mark: "area", x: time, y: value, facet: group });
    } else {
      const x = first(ds, "quantitative");
      const y = first(ds, "quantitative", [x]);
      if (x && y) add("curve", "Curve", `${n(y)} against ${n(x)}${group ? `, one line for each ${n(group)}` : ""}.`, { ...base, mark: "line", x, y, color: group, ...(loHi ? { bandLo: loHi[0]!, bandHi: loHi[1]! } : {}) });
      if (group && y) add("bars", "Bars by group", `${n(y)} for each ${n(group)}.`, { ...base, mark: "bar", x: group, y });
      if (x && y) add("dots", "Scatter", `${n(y)} against ${n(x)} as dots.`, { ...base, mark: "point", x, y, color: group });
    }
    const hist = defaultChart(ds, "histogram");
    add("histogram", "Histogram", hist ? `How often each value of ${n(hist.x)} occurs.` : "", hist);
    const box = defaultChart(ds, "boxplot");
    add("boxplot", "Box plot", box ? `The middle and the spread of ${n(box.y)}${box.x ? ` for each ${n(box.x)}` : ""}.` : "", box);
    const heat = defaultChart(ds, "heatmap");
    add("heatmap", "Heatmap", heat ? `${n(heat.color)} as a colour, for each ${n(heat.x)} and ${n(heat.y)}.` : "", heat);
    const stack = defaultChart(ds, "stacked");
    if (stack?.color) add("stacked", "Stacked bars", `${n(stack.y)} added up for each ${n(stack.x)}, one colour for each ${n(stack.color)}.`, stack);
  }
  return out.slice(0, STARTERS_MAX);
}

/**
 * A starting point that layers two tables: the first as a line, the second as dots on top
 * (for a chart that reads several tables). `null` with fewer than two tables that can draw.
 */
export function layeredStarter(datasets: readonly DatasetColumns[], titles: ColumnTitles = NO_TITLES): Starter | null {
  const [a, b] = datasets.filter((d) => d.columns.length >= 2);
  const main = a ? defaultChart(a, "line") : null;
  const top = b ? defaultChart(b, "point") : null;
  if (!a || !b || !main || !top) return null;
  return {
    id: "layered",
    label: "Two tables, layered",
    hint: `${columnLabel(titles, a.name, main.y)} from ${a.name} as a line, ${columnLabel(titles, b.name, top.y)} from ${b.name} as dots on top.`,
    chart: { ...main, color: "", overlay: { dataset: b.name, mark: "point", x: top.x, y: top.y } },
  };
}

// ------------------------------------------------------------------------------ style

/** Thinner or smaller (`less`), as drawn (`""`), thicker or larger (`more`). */
export type Weight = "" | "less" | "more";

/**
 * What the builder's "Change how it looks" controls ask for. Every part is optional: an empty
 * style leaves the spec exactly as it is. Keys of `axes` and `colors` are the ids and the
 * colours {@link styleTargets} found in the spec.
 */
export interface ChartStyle {
  /** The heading drawn inside the chart; `null` keeps the chart's own, `""` removes it. */
  heading: string | null;
  /** Axis id → its new title (`""` hides the title). */
  axes: Record<string, string>;
  /** A palette colour in the chart → the palette colour that replaces it. */
  colors: Record<string, string>;
  /** A named colour scale of {@link COLOUR_SCALES}, or `""` for the chart's own. */
  scale: string;
  hideLegend: boolean;
  lines: Weight;
  dots: Weight;
  /** The height and the width of the chart in pixels; `null` keeps the chart's own. */
  height: number | null;
  width: number | null;
}

export const NO_STYLE: ChartStyle = { heading: null, axes: {}, colors: {}, scale: "", hideLegend: false, lines: "", dots: "", height: null, width: null };

/** The size a spec gives a chart now (`null`: none, the frame decides). */
export interface SizeTarget {
  height: number | null;
  width: number | null;
  /** The size is of each small chart of small multiples, not of the whole. */
  each: boolean;
}

export interface AxisTarget {
  id: string;
  /** "Across (week)", "Up (y2)". */
  label: string;
  /** The title the spec gives the axis now (`""` when it has none). */
  title: string;
}

/** What can be restyled in a spec: the controls the builder shows for it. */
export interface StyleTargets {
  /** The heading inside the chart, or `null` when it has none. */
  heading: string | null;
  axes: AxisTarget[];
  /** The palette colours the chart draws with (lower-case `#rrggbb`). */
  colors: string[];
  /** The chart has a colour scale for numbers. */
  scale: boolean;
  lines: boolean;
  dots: boolean;
  legend: boolean;
  /** `null` where the chart has no one size to set (panels that each have their own). */
  size: SizeTarget | null;
}

export { chartSize, COLOUR_SCALES, SIZE_MAX, SIZE_MIN };

const SWAPPABLE: ReadonlySet<string> = new Set([...SWATCHES.map((s) => s.value), "#bfdcec"]);
/** Vega-Lite keys that hold values, not styling. */
const VEGA_DATA: ReadonlySet<string> = new Set(["data", "datasets"]);
const LINE_MARKS: ReadonlySet<string> = new Set(["line", "trail"]);
const DOT_MARKS: ReadonlySet<string> = new Set(["point", "circle", "square"]);
const LEGEND_CHANNELS = ["color", "fill", "stroke", "shape", "size", "opacity"] as const;

/** The name of a palette colour ("Blue"), or the colour itself. */
export function swatchLabel(colour: string): string {
  return SWATCHES.find((s) => s.value === colour.toLowerCase())?.label ?? (colour.toLowerCase() === "#bfdcec" ? "Pale blue" : colour);
}

/** Every object of a Vega-Lite spec outside its data. */
function each(node: JsonValue, visit: (o: JsonObject) => void, depth = 0): void {
  if (depth > 64) return;
  if (Array.isArray(node)) return node.forEach((x) => each(x, visit, depth + 1));
  if (!isObject(node)) return;
  visit(node);
  for (const [k, v] of Object.entries(node)) if (!VEGA_DATA.has(k)) each(v, visit, depth + 1);
}

function markType(o: JsonObject): string | null {
  if (typeof o.mark === "string") return o.mark;
  return isObject(o.mark) && typeof o.mark.type === "string" ? o.mark.type : null;
}

/** The field definitions of `channel` in a view that draw a column (layers of one view share the axis). */
function axisDefs(units: readonly JsonObject[], channel: "x" | "y"): JsonObject[] {
  const out: JsonObject[] = [];
  for (const u of units) {
    const def = isObject(u.encoding) ? u.encoding[channel] : undefined;
    if (isObject(def) && (typeof def.field === "string" || typeof def.aggregate === "string")) out.push(def);
  }
  return out;
}

/**
 * The axes of a Vega-Lite spec: one for each view and channel, where a view is a single chart
 * or a group of layers (the layers share their axes). An id is `"<channel>:<first column>"`,
 * with `#2`, `#3` for further views that draw the same column.
 */
function vegaAxes(spec: JsonObject): { target: AxisTarget; defs: JsonObject[] }[] {
  const out: { target: AxisTarget; defs: JsonObject[] }[] = [];
  const seen = new Map<string, number>();
  const view = (units: JsonObject[]) => {
    for (const channel of ["x", "y"] as const) {
      const defs = axisDefs(units, channel);
      // the layer that titles the axis names it (a reference line under it does not)
      const titled = defs.find((d) => typeof d.title === "string");
      const head = titled ?? defs[0];
      if (!head) continue;
      const name = typeof head.field === "string" ? head.field : typeof head.aggregate === "string" ? head.aggregate : "";
      const key = `${channel}:${name}`;
      const count = (seen.get(key) ?? 0) + 1;
      seen.set(key, count);
      out.push({
        target: { id: count > 1 ? `${key}#${count}` : key, label: `${channel === "x" ? "Across" : "Up"} (${name})${count > 1 ? ` ${count}` : ""}`, title: typeof titled?.title === "string" ? titled.title : "" },
        defs,
      });
    }
  };
  const walk = (node: JsonValue, depth: number) => {
    if (depth > 64) return;
    if (Array.isArray(node)) return node.forEach((x) => walk(x, depth + 1));
    if (!isObject(node)) return;
    if (Array.isArray(node.layer)) view([node, ...node.layer.filter(isObject)]);
    else if (isObject(node.encoding)) view([node]);
    for (const [k, v] of Object.entries(node)) if (!VEGA_DATA.has(k) && k !== "layer" && k !== "encoding") walk(v, depth + 1);
  };
  walk(spec, 0);
  return out;
}

/**
 * The view of a Vega-Lite spec whose `height` and `width` size the chart: the spec itself for
 * a single chart or layers, the inner `spec` of small multiples (each one takes the size),
 * and none for panels put side by side, which each have their own.
 */
function sizedView(spec: JsonObject): { view: JsonObject; each: boolean } | null {
  if (spec.mark !== undefined || Array.isArray(spec.layer)) return { view: spec, each: false };
  return isObject(spec.spec) && (spec.facet !== undefined || spec.repeat !== undefined) ? { view: spec.spec, each: true } : null;
}

function pixels(value: unknown): number | null {
  return typeof value === "number" ? value : null;
}

function vegaHeading(spec: JsonObject): string | null {
  if (typeof spec.title === "string") return spec.title;
  return isObject(spec.title) && typeof spec.title.text === "string" ? spec.title.text : null;
}

function isNumberScale(def: JsonValue | undefined): def is JsonObject {
  return isObject(def) && def.type === "quantitative" && (typeof def.field === "string" || typeof def.aggregate === "string");
}

function vegaTargets(spec: JsonObject): StyleTargets {
  const sized = sizedView(spec);
  const size = sized ? { height: pixels(sized.view.height), width: pixels(sized.view.width), each: sized.each } : null;
  const out: StyleTargets = { heading: vegaHeading(spec), axes: vegaAxes(spec).map((a) => a.target), colors: paletteColours(spec, SWAPPABLE, VEGA_DATA), scale: false, lines: false, dots: false, legend: false, size };
  each(spec, (o) => {
    const type = markType(o);
    if (type && LINE_MARKS.has(type)) out.lines = true;
    if (type && DOT_MARKS.has(type)) out.dots = true;
    if (isObject(o.encoding)) {
      const enc = o.encoding;
      if (isNumberScale(enc.color) || isNumberScale(enc.fill)) out.scale = true;
      if (LEGEND_CHANNELS.some((c) => isObject(enc[c]) && typeof enc[c].field === "string" && enc[c].legend !== null)) out.legend = true;
    }
  });
  return out;
}

function scaled(value: unknown, fallback: number, factor: number): number {
  return Math.round((typeof value === "number" ? value : fallback) * factor * 100) / 100;
}

function restyleVega(spec: JsonObject, style: ChartStyle): JsonObject {
  const out = mapStrings(structuredClone(spec), (text) => style.colors[text.toLowerCase()] ?? text, VEGA_DATA) as JsonObject;
  if (style.heading !== null && vegaHeading(out) !== null) {
    if (!style.heading.trim()) delete out.title;
    else if (isObject(out.title)) out.title = { ...out.title, text: style.heading };
    else out.title = style.heading;
  }
  for (const axis of vegaAxes(out)) {
    const title = style.axes[axis.target.id];
    if (title !== undefined) for (const def of axis.defs) def.title = title.trim() ? title : null;
  }
  each(out, (o) => {
    if (style.scale && isObject(o.encoding)) {
      for (const channel of ["color", "fill"] as const) {
        const def = o.encoding[channel];
        if (!isNumberScale(def)) continue;
        // a named scheme replaces the chart's own range of colours
        const { range: _range, ...scale } = isObject(def.scale) ? def.scale : {};
        def.scale = { ...scale, scheme: style.scale };
      }
    }
    const type = markType(o);
    if (style.lines && type && LINE_MARKS.has(type)) {
      const mark: JsonObject = isObject(o.mark) ? o.mark : { type };
      o.mark = { ...mark, strokeWidth: scaled(mark.strokeWidth, 2, WEIGHT_FACTOR[style.lines]) };
    }
    if (style.dots && type && DOT_MARKS.has(type)) {
      const mark: JsonObject = isObject(o.mark) ? o.mark : { type };
      // a mark's size is an area: both sides scale
      o.mark = { ...mark, size: scaled(mark.size, 30, WEIGHT_FACTOR[style.dots] ** 2) };
    }
  });
  const sized = sizedView(out);
  if (sized && style.height !== null) sized.view.height = chartSize(style.height);
  if (sized && style.width !== null) sized.view.width = chartSize(style.width);
  if (style.hideLegend) {
    const config: JsonObject = isObject(out.config) ? out.config : {};
    out.config = { ...config, legend: { ...(isObject(config.legend) ? config.legend : {}), disable: true } };
  }
  return out;
}

/** Whether a style asks for nothing. */
export function isPlainStyle(style: ChartStyle): boolean {
  return style.heading === null && !Object.keys(style.axes).length && !Object.keys(style.colors).length && !style.scale && !style.hideLegend && !style.lines && !style.dots && style.height === null && style.width === null;
}

/** What the builder can restyle in `spec` (a Vega-Lite spec or a Plotly figure). */
export function styleTargets(kind: ChartPlotKind, spec: JsonObject): StyleTargets {
  return kind === "plotly" ? plotlyTargets(spec, SWAPPABLE) : vegaTargets(spec);
}

/**
 * `spec` with the style choices written in. The chart stays the chart it was: only titles,
 * colours, weights and the legend change. An empty style gives the spec back as it is.
 */
export function restyle(kind: ChartPlotKind, spec: JsonObject, style: ChartStyle): JsonObject {
  if (isPlainStyle(style)) return spec;
  return kind === "plotly" ? restylePlotly(spec, style) : restyleVega(spec, style);
}

/**
 * The datasets a spec reads by name. A chart type whose own picture reads none keeps its data
 * inside the spec (pictures as pixels, for one): a template cannot carry data, so it cannot
 * start from that picture.
 */
export function specDatasets(kind: ChartPlotKind, spec: JsonObject): string[] {
  return kind === "plotly" ? plotlyDatasetNames(spec) : datasetNamesOf(spec);
}

/** The readable names a chart type's own picture gives its columns (`"dataset.column"` → title). */
export function columnTitles(kind: ChartPlotKind, spec: JsonObject): ColumnTitles {
  if (kind === "plotly") return plotlyColumnTitles(spec);
  const out = new Map<string, string>();
  const walk = (node: JsonValue, dataset: string, depth: number) => {
    if (depth > 64) return;
    if (Array.isArray(node)) return node.forEach((x) => walk(x, dataset, depth + 1));
    if (!isObject(node)) return;
    const scope = isObject(node.data) && typeof node.data.name === "string" ? node.data.name : dataset;
    if (typeof node.field === "string" && typeof node.title === "string" && node.title.trim() && node.title !== node.field) {
      const key = `${scope}.${node.field}`;
      if (!out.has(key)) out.set(key, node.title.trim());
    }
    for (const [k, v] of Object.entries(node)) if (!VEGA_DATA.has(k)) walk(v, scope, depth + 1);
  };
  walk(spec, "", 0);
  return out;
}
