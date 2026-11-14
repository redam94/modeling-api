/**
 * Make your own › Charts: the chart template builder (v0.18 D5, §3.4; v0.22).
 *
 * A chart template is a chart of a platform chart type's data. Pick the chart type: the preview
 * starts as that chart exactly as the platform draws it (a Vega-Lite spec, or a Plotly figure
 * for the chart types drawn with Plotly), and that is the first starting point. Every control
 * then changes the picture the reader is looking at: titles, colours, line and dot weight and
 * the legend are written into the current spec, whatever it is. The other starting points make
 * another kind of chart from the same data (lines, bars, dots, a histogram, a box plot, a
 * heatmap, stacked bars), with pickers for what goes where. "Advanced: edit the spec" opens the
 * current spec as JSON, and the simple controls keep working on a hand-edited one.
 *
 * The second way in (v0.22) is "From a model's tables": the template is tied to no chart
 * type. The reader picks one or more tables (a chart type and one of its datasets), each gets
 * a name the chart reads it by (`reads` in the document, in place of `source_recipe`), and the
 * same starting points, pickers and controls work on those tables. A second table can be
 * layered over the first. Such a chart works on every model version that has those charts.
 *
 * The preview is drawn on the chart type's example data by `POST /v1/library/charts:preview`
 * (JSON only, no run) 250 ms after you stop editing, in the plot sandbox like every other
 * chart. What the safety check found is shown in plain words when the reader can act on it.
 * Saved templates show on run and model pages under "Your charts" (signed-in only; never in
 * share links or client portals).
 */
import type { JsonObject as PlotJson } from "@mapi/plot-sandbox/protocol";
import { useQuery } from "@tanstack/react-query";
import { Plus, Save, Trash2, Wand2 } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";

import { can } from "@/api/access";
import { ErrorNotice, IssueList, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/primitives";
import { useGrants } from "@/features/auth/workspace";
import { PlotFrame } from "@/features/plots/plot-frame";
import { actionableIssue, plainIssue } from "@/lib/plain-issue";
import { cn } from "@/lib/utils";
import { useDebounced } from "@/hooks/use-debounced";

import { decodeInline, useChartExample, useChartExamples } from "./chart-data";
import { useSaveDoc, type Saved } from "./actions";
import { useChartTypes } from "./catalog";
import { docKey, isStaleRevision, useChartPreview, useLibraryItem, useLibraryValidation } from "./api";
import {
  chartStarters,
  COLOUR_SCALES,
  columnLabel,
  columnTitles,
  countedColumnsOf,
  defaultChart,
  EMPTY_CHART,
  layeredStarter,
  MARKS,
  NO_STYLE,
  remark,
  restyle,
  simpleSpec,
  specDatasets,
  STARTERS_MAX,
  styleTargets,
  swatchLabel,
  SWATCHES,
  tableColumns,
  usesField,
  type ChartStyle,
  type ColumnTitles,
  type DatasetColumns,
  type Overlay,
  type SimpleChart,
  type SimpleField,
  type StyleTargets,
  type Weight,
} from "./chart-starters";
import { chartAlias, tidyDoc, withChartPlot, withChartReads, withChartSource } from "./doc";
import { BuilderSection, Chip, focusPointer, IssueLines, issueText, MetadataFields, NumberInput, PILL, PILL_SM, QUIET, ScopeChoice, ToggleChip } from "./ui";
import { LazyYamlTab as YamlTab } from "./yaml-tab-lazy";
import {
  CHART_READS_MAX,
  chartPlotKind,
  chartPreviewable,
  chartTableRef,
  chartTables,
  isChartTemplateDoc,
  PLOT_SPEC_MAX_BYTES,
  jsonBytes,
  splitUseRef,
  validChartAlias,
  type ChartPlotKind,
  type ChartTemplateDoc,
  type JsonObject,
  type LibraryDoc,
  type LibraryScope,
} from "./types";
import type { Issue, PlotCatalogEntry } from "@/api/types";

const PREVIEW_DEBOUNCE_MS = 250;
/** At most this many axis titles are offered (a chart of many panels has many axes). */
const AXES_MAX = 8;

/** Where the template's spec comes from: the chart type's own picture, the pickers, or a spec edited by hand (or saved). */
type Origin = "source" | "simple" | "custom";

interface Base {
  kind: ChartPlotKind;
  spec: JsonObject;
}

const KIND_WORDS: Record<ChartPlotKind, string> = { "vega-lite": "Vega-Lite", plotly: "Plotly" };

/**
 * One table a template reads, as the picker holds it. A row may be half filled; the document's
 * `reads` has the complete ones.
 */
interface TableRow {
  key: number;
  /** The chart type as the document names it (`"core.ppc_fan@^1"`), or `""`. */
  ref: string;
  dataset: string;
  /** The name the chart reads the table by. */
  alias: string;
  /** The name follows the table until the reader types one. */
  auto: boolean;
}

const refOf = (p: PlotCatalogEntry): string => `${p.id}@^${(p.version ?? "1").split(".")[0]}`;

function rowsOf(doc: ChartTemplateDoc): TableRow[] {
  return chartTables(doc).map((t, key) => ({ key, ref: t.ref, dataset: t.dataset, alias: t.alias, auto: false }));
}

/** A row the chart can read: a chart type, a table, and a name no earlier row has. */
function complete(row: TableRow, rows: readonly TableRow[]): boolean {
  return Boolean(row.ref && row.dataset) && validChartAlias(row.alias) && rows.findIndex((r) => r.alias === row.alias) === rows.indexOf(row);
}

/** `reads` of the document: the complete rows, by their names. */
function readsOf(rows: readonly TableRow[]): Record<string, string> {
  return Object.fromEntries(rows.filter((r) => complete(r, rows)).map((r) => [r.alias, chartTableRef(r.ref, r.dataset)]));
}

/**
 * Whether the builder tells the reader a finding. Not the checker's bookkeeping, and not that
 * the server does not know a chart type's columns: the builder reads them from the example and
 * offers only those.
 */
function worthTelling(issue: Issue): boolean {
  return actionableIssue(issue) && !/^The columns of .+ are not known\./.test(issue.message);
}

function sameJson(text: string, value: unknown): boolean {
  try {
    return JSON.stringify(JSON.parse(text)) === JSON.stringify(value);
  } catch {
    return false;
  }
}

function ColumnSelect({ label, value, onChange, ds, titles, optional = false, disabled = false }: { label: string; value: string; onChange: (v: string) => void; ds: DatasetColumns | undefined; titles: ColumnTitles; optional?: boolean; disabled?: boolean }) {
  const id = useId();
  return (
    <Field label={label} htmlFor={id}>
      <NativeSelect id={id} value={disabled ? "" : value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        <option value="">{disabled ? "Not used by this kind of chart" : optional ? "None" : "Pick a column"}</option>
        {(ds?.columns ?? []).map((c) => {
          const title = ds ? columnLabel(titles, ds.name, c.name) : c.name;
          return (
            <option key={c.name} value={c.name}>
              {title === c.name ? "" : `${title}: `}
              {c.name} ({c.type === "temporal" ? "date" : c.type === "quantitative" ? "number" : "category"})
            </option>
          );
        })}
      </NativeSelect>
    </Field>
  );
}

function WeightChoice({ label, value, onChange, less, more }: { label: string; value: Weight; onChange: (v: Weight) => void; less: string; more: string }) {
  const options: [Weight, string][] = [
    ["less", less],
    ["", "As drawn"],
    ["more", more],
  ];
  return (
    <div className="grid gap-1.5">
      <span className="text-sm font-medium">{label}</span>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label={label}>
        {options.map(([v, words]) => (
          <ToggleChip key={v} pressed={value === v} onClick={() => onChange(v)}>
            {words}
          </ToggleChip>
        ))}
      </div>
    </div>
  );
}

/** Titles, colours, weights and the legend of the current spec. Each change is written into that spec. */
function StyleControls({ targets, style, onChange }: { targets: StyleTargets; style: ChartStyle; onChange: (s: ChartStyle) => void }) {
  const id = useId();
  const axes = targets.axes.slice(0, AXES_MAX);
  const nothing = targets.heading === null && !axes.length && !targets.colors.length && !targets.scale && !targets.lines && !targets.dots && !targets.legend && !targets.size;
  const sizeHint = targets.size?.each ? "Of each small chart, in pixels." : "In pixels.";
  if (nothing) return <p className="text-muted-foreground">This chart has no titles, colours or marks the simple controls can change. Use the advanced editor below.</p>;
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {targets.heading !== null ? (
        <Field label="Heading inside the chart" htmlFor={`${id}-heading`} className="sm:col-span-2">
          <Input id={`${id}-heading`} value={style.heading ?? targets.heading} onChange={(e) => onChange({ ...style, heading: e.target.value })} />
        </Field>
      ) : null}
      {axes.map((a) => (
        <Field key={a.id} label={`Title of ${a.label}`} htmlFor={`${id}-axis-${a.id}`}>
          <Input id={`${id}-axis-${a.id}`} value={style.axes[a.id] ?? a.title} placeholder="No title" onChange={(e) => onChange({ ...style, axes: { ...style.axes, [a.id]: e.target.value } })} />
        </Field>
      ))}
      {targets.colors.map((c) => (
        <Field key={c} label={`Change ${swatchLabel(c)} to`} htmlFor={`${id}-colour-${c}`}>
          <NativeSelect
            id={`${id}-colour-${c}`}
            value={style.colors[c] ?? c}
            onChange={(e) => {
              const { [c]: _was, ...rest } = style.colors;
              onChange({ ...style, colors: e.target.value === c ? rest : { ...rest, [c]: e.target.value } });
            }}
          >
            {SWATCHES.some((s) => s.value === c) ? null : <option value={c}>{swatchLabel(c)} (as drawn)</option>}
            {SWATCHES.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
                {s.value === c ? " (as drawn)" : ""}
              </option>
            ))}
          </NativeSelect>
        </Field>
      ))}
      {targets.scale ? (
        <Field label="Colour scale" htmlFor={`${id}-scale`} hint="The colours that show small to large numbers.">
          <NativeSelect id={`${id}-scale`} value={style.scale} onChange={(e) => onChange({ ...style, scale: e.target.value })}>
            <option value="">As drawn</option>
            {COLOUR_SCALES.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </NativeSelect>
        </Field>
      ) : null}
      {targets.size ? (
        <>
          <Field label="Chart height" htmlFor={`${id}-height`} hint={sizeHint}>
            <NumberInput id={`${id}-height`} value={style.height} placeholder={targets.size.height === null ? "As drawn" : String(targets.size.height)} onValue={(v) => onChange({ ...style, height: v ?? null })} />
          </Field>
          <Field label="Chart width" htmlFor={`${id}-width`} hint={sizeHint}>
            <NumberInput id={`${id}-width`} value={style.width} placeholder={targets.size.width === null ? "As drawn" : String(targets.size.width)} onValue={(v) => onChange({ ...style, width: v ?? null })} />
          </Field>
        </>
      ) : null}
      {targets.lines ? <WeightChoice label="Lines" value={style.lines} onChange={(lines) => onChange({ ...style, lines })} less="Thinner" more="Thicker" /> : null}
      {targets.dots ? <WeightChoice label="Dots" value={style.dots} onChange={(dots) => onChange({ ...style, dots })} less="Smaller" more="Larger" /> : null}
      {targets.legend ? (
        <div className="grid gap-1.5">
          <span className="text-sm font-medium">Legend</span>
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Legend">
            <ToggleChip pressed={style.hideLegend} onClick={() => onChange({ ...style, hideLegend: !style.hideLegend })}>
              Hide the legend
            </ToggleChip>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/** The live preview: the server draws the template on the example, the sandbox renders it. */
function ChartPreviewPanel({ doc: raw, enabled }: { doc: ChartTemplateDoc; enabled: boolean }) {
  // An untitled template still previews (the title is checked when you save).
  const doc = useMemo(() => (raw.metadata.title.trim() && raw.metadata.name ? raw : { ...raw, metadata: { ...raw.metadata, title: raw.metadata.title.trim() || "Untitled chart", name: raw.metadata.name || "untitled-chart" } }), [raw]);
  const debounced = useDebounced(doc, PREVIEW_DEBOUNCE_MS);
  // v0.18 live: `enabled` follows the doc at once, the debounced copy lags behind it; right
  // after a chart type is picked the copy still has no type (or no spec), and previewing it
  // only earned a 422 `/source_recipe`. Ask only for a copy that has both.
  const ready = enabled && chartPreviewable(debounced);
  const preview = useChartPreview(ready ? (debounced as unknown as JsonObject) : null, ready);
  const plot = preview.data?.plot ?? null;
  const data = useQuery({
    queryKey: ["library", "chart-preview-data", plot ? docKey(plot.datasets ?? {}) : ""],
    enabled: Boolean(plot),
    staleTime: Infinity,
    queryFn: ({ signal }) => decodeInline(plot!, signal),
  });
  const pending = enabled && (preview.isFetching || docKey(debounced) !== docKey(doc));
  // Only what the reader can act on: the checker's own bookkeeping ("added $schema") is not a problem.
  const issues = (preview.data?.issues ?? []).filter(worthTelling);
  const title = raw.metadata.title.trim();
  const caption = (raw.caption_plain ?? "").trim();
  return (
    <section aria-label="Preview" className="grid gap-3 rounded-2xl border bg-card p-4" data-testid="chart-preview" data-tour="library.chart-preview">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Preview on example data</h2>
        <span role="status" className="flex items-center gap-1.5 text-xs text-muted-foreground">
          {pending ? (
            <>
              <Spinner className="size-3" /> Drawing…
            </>
          ) : plot ? (
            "Up to date"
          ) : null}
        </span>
      </div>
      {!enabled ? (
        <p className="rounded-xl border border-dashed border-border-strong p-6 text-center text-muted-foreground">Pick a chart type, or a model's tables, to see your chart here.</p>
      ) : preview.isError ? (
        <ErrorNotice error={preview.error} title="The preview did not draw" />
      ) : plot && data.data ? (
        <figure className="grid min-w-0 gap-2">
          {/* The title and the caption as "Your charts" shows them with the chart. */}
          {title || caption ? (
            <figcaption>
              {title ? <span className="block text-sm font-semibold [overflow-wrap:anywhere]">{title}</span> : null}
              {caption ? <span className="block text-xs text-muted-foreground [overflow-wrap:anywhere]">{caption}</span> : null}
            </figcaption>
          ) : null}
          <PlotFrame kind={plot.kind} spec={plot.spec as PlotJson} datasets={data.data} title={plot.title || "Chart preview"} height={320} exportName={plot.id} />
        </figure>
      ) : (
        <div className="grid h-80 place-items-center rounded-xl bg-muted text-sm text-muted-foreground" aria-hidden={pending ? undefined : true}>
          {pending ? "Drawing your chart…" : "Fix the problems below to see the chart."}
        </div>
      )}
      {issues.length ? (
        <ul className="grid gap-1" aria-label="What the safety check says">
          {issues.map((i, k) => (
            <li key={k} className={cn("text-xs", (i.severity ?? "error") === "error" ? "font-medium text-destructive" : "text-muted-foreground")}>
              {plainIssue(i)}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

export interface ChartBuilderProps {
  itemId: string | null;
  initial: ChartTemplateDoc;
  onCreated?: (saved: Saved) => void;
}

export function ChartBuilder({ itemId, initial, onCreated }: ChartBuilderProps) {
  const id = useId();
  const grants = useGrants();
  const item = useLibraryItem(itemId ?? undefined);
  const types = useChartTypes();
  const [doc, setDoc] = useState<ChartTemplateDoc>(initial);
  /** The two ways in: from one chart type (`source_recipe`), or from a model's tables (`reads`). */
  const [fromTables, setFromTables] = useState(initial.reads !== undefined);
  const [rows, setRows] = useState<TableRow[]>(() => rowsOf(initial));
  const nextKey = useRef(rows.length);
  /** `null` until a new template's chart type has its example: then it starts as that chart's own picture. */
  const [origin, setOrigin] = useState<Origin | null>(itemId || Object.keys(initial.plot).length ? "custom" : null);
  /** The pickers' choices (the spec, when the origin is "simple"). */
  const [simple, setSimple] = useState<SimpleChart>(EMPTY_CHART);
  /** A saved or hand-edited spec (the spec, when the origin is "custom"). */
  const [custom, setCustom] = useState<Base>(() => ({ kind: chartPlotKind(initial), spec: initial.plot }));
  /** What "Change how it looks" asks for, on top of the spec of the origin. */
  const [style, setStyle] = useState<ChartStyle>(NO_STYLE);
  const [json, setJson] = useState(() => JSON.stringify(initial.plot, null, 2));
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [view, setView] = useState<"builder" | "yaml">("builder");
  const [scope, setScope] = useState<LibraryScope>("project");
  const [savedKey, setSavedKey] = useState<string | null>(itemId ? docKey(tidyDoc(initial)) : null);
  const root = useRef<HTMLDivElement>(null);
  const save = useSaveDoc(item.data);

  const [sourceId] = splitUseRef(doc.source_recipe ?? "");
  const entry = fromTables ? undefined : types.plots.find((p) => p.id === sourceId);
  const example = useChartExample(sourceId, entry?.version ?? "1.0.0", Boolean(entry));
  /** The chart type's own picture: the spec the platform draws on the example. */
  const source = useMemo<Base | null>(() => (!fromTables && example.data ? { kind: example.data.spec.kind, spec: example.data.body } : null), [fromTables, example.data]);
  // The tables a template reads come from the examples of their chart types.
  const tableTypes = useMemo(
    () => (fromTables ? rows.flatMap((r) => types.plots.filter((p) => p.id === splitUseRef(r.ref)[0]).map((p) => ({ id: p.id, version: p.version ?? "1.0.0" }))) : []),
    [fromTables, rows, types.plots],
  );
  const tableExamples = useChartExamples(tableTypes);
  const tables = useMemo(
    () =>
      tableColumns(
        rows
          .filter((r) => complete(r, rows))
          .map((r) => {
            const ex = tableExamples.get(splitUseRef(r.ref)[0]);
            return { alias: r.alias, dataset: r.dataset, example: ex ? { kind: ex.spec.kind, spec: ex.body, datasets: ex.datasets } : null };
          }),
      ),
    [rows, tableExamples],
  );
  const sourceData = useMemo(() => (example.data ? countedColumnsOf(example.data.datasets) : []), [example.data]);
  const sourceTitles = useMemo<ColumnTitles>(() => (source ? columnTitles(source.kind, source.spec) : new Map<string, string>()), [source]);
  const datasets = fromTables ? tables.datasets : sourceData;
  const titles = fromTables ? tables.titles : sourceTitles;
  const starters = useMemo(() => {
    const layered = fromTables ? layeredStarter(datasets, titles) : null;
    const simpler = chartStarters(datasets, titles);
    return layered ? [layered, ...simpler].slice(0, STARTERS_MAX) : simpler;
  }, [fromTables, datasets, titles]);
  const ds = datasets.find((d) => d.name === simple.dataset);
  const overlayDs = datasets.find((d) => d.name === simple.overlay?.dataset);
  /** Whether the chart type's own picture can be a template: it reads its data by name (a template cannot carry data). */
  const ownPicture = useMemo(() => source !== null && specDatasets(source.kind, source.spec).length > 0, [source]);

  // A new template starts as the chart the platform draws, once the example is known (or as
  // the first chart of its data, for a chart type that keeps its data inside its picture and
  // for a template that reads tables).
  useEffect(() => {
    if (origin !== null || (!source && !fromTables)) return;
    if (ownPicture) setOrigin("source");
    else if (starters[0]) {
      setSimple(starters[0].chart);
      setOrigin("simple");
    }
  }, [origin, source, fromTables, ownPicture, starters]);

  // A table whose chart type was just picked takes that chart's first table.
  useEffect(() => {
    const filled = [...rows];
    rows.forEach((r, i) => {
      const first = r.ref && !r.dataset ? Object.keys(tableExamples.get(splitUseRef(r.ref)[0])?.datasets ?? {})[0] : undefined;
      if (first === undefined) return;
      const taken = filled.filter((_, k) => k !== i).map((o) => o.alias);
      filled[i] = { ...r, dataset: first, alias: r.auto ? chartAlias(first, taken) : r.alias };
    });
    if (filled.every((r, i) => r === rows[i])) return;
    setRows(filled);
    setDoc((d) => withChartReads(d, readsOf(filled)));
  }, [rows, tableExamples]);

  const base = useMemo<Base | null>(() => {
    if (origin === "source") return source;
    if (origin === "simple") return { kind: "vega-lite", spec: simpleSpec(simple, datasets, titles) };
    return origin === "custom" ? custom : null;
  }, [origin, source, simple, datasets, titles, custom]);
  const targets = useMemo(() => (base ? styleTargets(base.kind, base.spec) : null), [base]);
  const plot = useMemo(() => (base ? restyle(base.kind, base.spec, style) : null), [base, style]);

  // The spec of the origin, restyled, is the template's spec.
  useEffect(() => {
    if (!base || !plot) return;
    setDoc((d) => (chartPlotKind(d) === base.kind && JSON.stringify(d.plot) === JSON.stringify(plot) ? d : withChartPlot(d, base.kind, plot)));
    // Text the reader is typing is left alone when it already says the same.
    setJson((text) => (sameJson(text, plot) ? text : JSON.stringify(plot, null, 2)));
  }, [base, plot]);

  const tidy = useMemo(() => tidyDoc(doc), [doc]);
  const debounced = useDebounced(tidy, 300);
  const validation = useLibraryValidation(debounced as unknown as JsonObject);
  const issues = useMemo(() => validation.data?.issues?.filter(worthTelling), [validation.data]);
  const dirty = docKey(tidy) !== savedKey;
  const errors = (issues ?? []).filter((i) => (i.severity ?? "error") === "error").length;
  const hasPlot = Object.keys(doc.plot).length > 0;
  const kind = base?.kind ?? chartPlotKind(doc);

  /** Start from a spec that is not the pickers' or the chart type's own: a saved, pasted or typed one. */
  const editAsCustom = (next: Base) => {
    setCustom(next);
    setOrigin("custom");
    setStyle(NO_STYLE);
  };
  const startFrom = (next: Origin, chart?: SimpleChart) => {
    if (chart) setSimple(chart);
    setOrigin(next);
    setStyle(NO_STYLE);
    setJsonError(null);
  };
  const pick = (field: Exclude<SimpleField, "overlay">) => (value: string) => setSimple({ ...simple, [field]: value });
  const column = (field: Exclude<SimpleField, "overlay">, label: string, optional = false) => (
    <ColumnSelect label={label} value={simple[field]} ds={ds} titles={titles} optional={optional} disabled={!usesField(simple.mark, field)} onChange={pick(field)} />
  );
  /** A second table layered over the chart: it starts as dots of that table's own columns. */
  const layer = (name: string) => {
    const other = datasets.find((d) => d.name === name);
    const start = other ? defaultChart(other, "point") : null;
    const { overlay: _was, ...rest } = simple;
    setSimple(other ? { ...rest, overlay: { dataset: name, mark: "point", x: start?.x ?? "", y: start?.y ?? "" } } : rest);
  };
  const setOverlay = (patch: Partial<Overlay>) => simple.overlay && setSimple({ ...simple, overlay: { ...simple.overlay, ...patch } });
  const canLayer = usesField(simple.mark, "overlay") && !simple.facet;

  /** The tables the template reads changed: the document's `reads` follows. */
  const changeRows = (next: TableRow[]) => {
    setRows(next);
    setDoc((d) => withChartReads(d, readsOf(next)));
  };
  const restart = () => {
    setSimple(EMPTY_CHART);
    setOrigin(null);
    setStyle(NO_STYLE);
    setJsonError(null);
  };
  /** One row of the tables changed. A chart drawn from that table follows its new name, and starts again from its new columns. */
  const changeRow = (key: number, patch: Partial<TableRow>) => {
    const was = rows.find((r) => r.key === key);
    if (!was) return;
    let now: TableRow = { ...was, ...patch };
    const others = rows.filter((r) => r.key !== key).map((r) => r.alias);
    if (patch.ref !== undefined) now = { ...now, dataset: "" };
    if (now.auto && patch.alias === undefined) now = { ...now, alias: now.dataset ? chartAlias(now.dataset, others) : "" };
    changeRows(rows.map((r) => (r.key === key ? now : r)));
    if (origin !== "simple") return;
    const renamed = (name: string) => (name === was.alias ? now.alias : name);
    if (now.dataset !== was.dataset && simple.dataset === was.alias) restart();
    else if (now.dataset !== was.dataset && simple.overlay?.dataset === was.alias) setSimple(({ overlay: _was, ...rest }) => rest);
    else if (now.alias !== was.alias) setSimple({ ...simple, dataset: renamed(simple.dataset), ...(simple.overlay ? { overlay: { ...simple.overlay, dataset: renamed(simple.overlay.dataset) } } : {}) });
  };
  const removeRow = (key: number) => {
    const gone = rows.find((r) => r.key === key);
    changeRows(rows.filter((r) => r.key !== key));
    if (origin !== "simple" || !gone) return;
    if (simple.dataset === gone.alias) restart();
    else if (simple.overlay?.dataset === gone.alias) setSimple(({ overlay: _was, ...rest }) => rest);
  };
  const addRow = () => changeRows([...rows, { key: nextKey.current++, ref: "", dataset: "", alias: "", auto: true }]);
  /** The other way in: a template has one way to start, so the spec starts again. */
  const switchWay = (toTables: boolean) => {
    if (toTables === fromTables) return;
    const first = rows.length ? rows : [{ key: nextKey.current++, ref: "", dataset: "", alias: "", auto: true }];
    setFromTables(toTables);
    setRows(first);
    setDoc((d) => withChartPlot(toTables ? withChartReads(d, readsOf(first)) : withChartSource(d, ""), "vega-lite", {}));
    restart();
  };

  const doSave = async () => {
    try {
      const saved = await save.save(doc, { scope });
      setSavedKey(docKey(tidy));
      if (!itemId) onCreated?.(saved);
    } catch (e) {
      if (isStaleRevision(e)) void item.refetch();
    }
  };

  // Sections are numbered as they show: the pickers only for a chart made from the data.
  const picked = fromTables ? datasets.length > 0 : Boolean(entry);
  const showStart = fromTables ? starters.length > 0 : Boolean(entry && source);
  const showPickers = picked && origin === "simple";
  const showLook = Boolean(picked && base && targets);
  const nPickers = 2 + Number(showStart);
  const nLook = nPickers + Number(showPickers);
  const nName = nLook + Number(showLook);
  return (
    <div ref={root} className="grid gap-6">
      <div className="flex flex-wrap gap-2" role="group" aria-label="How to edit">
        <ToggleChip pressed={view === "builder"} onClick={() => setView("builder")}>
          Builder
        </ToggleChip>
        <ToggleChip pressed={view === "yaml"} onClick={() => setView("yaml")}>
          YAML
        </ToggleChip>
      </div>
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(22rem,34rem)]">
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-5">
          {view === "yaml" ? (
            <YamlTab
              kind="chart_template"
              doc={doc}
              issues={issues}
              onDoc={(d: LibraryDoc) => {
                if (!isChartTemplateDoc(d)) return;
                setDoc(d);
                setFromTables(d.reads !== undefined);
                setRows(rowsOf(d).map((r) => ({ ...r, key: nextKey.current++ })));
                editAsCustom({ kind: chartPlotKind(d), spec: d.plot });
              }}
            />
          ) : (
            <>
              <BuilderSection
                n={1}
                title={fromTables ? "Start from a model's tables" : "Start from a chart type"}
                hint={
                  fromTables
                    ? "Your chart reads the tables behind a model's charts and is tied to none of them. It works on every model version that has those charts."
                    : "Your template is a chart of this chart's data. It works on every run and model that has this chart."
                }
                done={fromTables ? Object.keys(doc.reads ?? {}).length > 0 : Boolean(entry)}
              >
                <div className="mb-4 flex flex-wrap gap-1.5" role="group" aria-label="How to start">
                  <ToggleChip pressed={!fromTables} onClick={() => switchWay(false)}>
                    From a chart type
                  </ToggleChip>
                  <ToggleChip pressed={fromTables} onClick={() => switchWay(true)}>
                    From a model's tables
                  </ToggleChip>
                </div>
                {fromTables ? (
                  <div className="grid gap-3" data-pointer="/reads">
                    <ol className="grid gap-3" aria-label="Tables">
                      {rows.map((r, i) => {
                        const n = i + 1;
                        const [typeId] = splitUseRef(r.ref);
                        const known = types.plots.some((p) => p.id === typeId);
                        const ex = tableExamples.get(typeId);
                        const taken = rows.findIndex((o) => o.alias === r.alias) !== i;
                        const nameError = !r.dataset ? undefined : taken ? "Another table has this name. Give it another." : !validChartAlias(r.alias) ? "Use letters, digits, _ and -, and start with a letter or _." : issueText(issues, `/reads/${r.alias}`);
                        return (
                          <li key={r.key} className="grid items-start gap-3 rounded-xl border p-3 sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1fr)_auto]">
                            <Field label={`Chart type of table ${n}`} htmlFor={`${id}-type-${r.key}`}>
                              <NativeSelect id={`${id}-type-${r.key}`} value={typeId} disabled={types.isPending} onChange={(e) => changeRow(r.key, { ref: types.plots.filter((p) => p.id === e.target.value).map(refOf)[0] ?? "" })}>
                                <option value="">{types.isPending ? "Loading the catalog…" : "Pick a chart type"}</option>
                                {typeId && !known && !types.isPending ? <option value={typeId}>{typeId} (not in this catalog)</option> : null}
                                {types.plots.map((p) => (
                                  <option key={p.id} value={p.id}>
                                    {p.title} ({p.id})
                                  </option>
                                ))}
                              </NativeSelect>
                            </Field>
                            <Field label={`Table ${n}`} htmlFor={`${id}-table-${r.key}`} hint={ex === null ? "This chart type has no example data to read tables from." : undefined}>
                              <NativeSelect id={`${id}-table-${r.key}`} value={r.dataset} disabled={!ex} onChange={(e) => changeRow(r.key, { dataset: e.target.value })}>
                                {r.dataset && ex && !(r.dataset in ex.datasets) ? <option value={r.dataset}>{r.dataset} (not in this chart type)</option> : null}
                                {!r.dataset ? <option value="">{typeId ? "Loading…" : "Pick a chart type first"}</option> : null}
                                {countedColumnsOf(ex?.datasets ?? {}).map((d) => (
                                  <option key={d.name} value={d.name}>
                                    {d.name} ({d.columns.map((c) => c.name).join(", ")})
                                  </option>
                                ))}
                              </NativeSelect>
                            </Field>
                            <Field label={`Name of table ${n}`} htmlFor={`${id}-alias-${r.key}`} error={nameError}>
                              <Input id={`${id}-alias-${r.key}`} value={r.alias} maxLength={64} spellCheck={false} placeholder="The name in the chart" onChange={(e) => changeRow(r.key, { alias: e.target.value, auto: false })} />
                            </Field>
                            <Button variant="ghost" size="sm" className={cn(PILL_SM, QUIET, "sm:mt-7")} aria-label={`Remove table ${n}`} disabled={rows.length <= 1} onClick={() => removeRow(r.key)}>
                              <Trash2 /> Remove
                            </Button>
                          </li>
                        );
                      })}
                    </ol>
                    <div className="flex flex-wrap items-center gap-3">
                      <Button variant="ghost" size="sm" className={cn(PILL_SM, QUIET)} disabled={rows.length >= CHART_READS_MAX} onClick={addRow}>
                        <Plus /> Add a table
                      </Button>
                      <p className="max-w-[60ch] text-xs text-muted-foreground">A table is the data behind one of a model's charts. Add a second one to draw two tables in one chart. The chart reads each table by its name.</p>
                    </div>
                    <IssueLines issues={issues} pointer="/reads" />
                  </div>
                ) : (
                  <>
                    <Field label="Chart type" htmlFor={`${id}-source`} error={issueText(issues, "/source_recipe")} className="max-w-lg">
                      <NativeSelect
                        id={`${id}-source`}
                        data-pointer="/source_recipe"
                        value={sourceId}
                        disabled={types.isPending}
                        onChange={(e) => {
                          const next = types.plots.find((p) => p.id === e.target.value);
                          // the new chart type's own picture is drawn as soon as its example is here
                          setDoc(withChartPlot(withChartSource(doc, next ? refOf(next) : ""), "vega-lite", {}));
                          setSimple(EMPTY_CHART);
                          setOrigin(null);
                          setStyle(NO_STYLE);
                          setJsonError(null);
                        }}
                      >
                        <option value="">{types.isPending ? "Loading the catalog…" : "Pick a chart type"}</option>
                        {sourceId && !entry && !types.isPending ? <option value={sourceId}>{sourceId} (not in this catalog)</option> : null}
                        {types.plots.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.title} ({p.id})
                          </option>
                        ))}
                      </NativeSelect>
                    </Field>
                    {entry?.about?.summary_plain ?? entry?.summary ? <p className="mt-3 max-w-[70ch] text-muted-foreground">{entry?.about?.summary_plain ?? entry?.summary}</p> : null}
                    {entry && example.data === null ? <p className="mt-2 text-sm text-warning">This chart type has no example data, so there is nothing to preview on. Pick another one.</p> : null}
                    {datasets.length ? (
                      <p className="mt-3 text-xs text-muted-foreground">
                        Its data: {datasets.map((d) => `${d.name} (${d.columns.map((c) => c.name).join(", ")})`).join("; ")}
                      </p>
                    ) : null}
                  </>
                )}
              </BuilderSection>

              {showStart ? (
                <BuilderSection
                  n={2}
                  title="Pick a starting point"
                  hint={fromTables ? "Each one makes a chart from the tables you picked. You can change everything after." : "The first one is the chart as the platform draws it. The others make another kind of chart from the same data. You can change everything after."}
                >
                  {ownPicture || fromTables ? null : (
                    <p className="mb-3 max-w-[70ch] text-sm text-muted-foreground">
                      This chart type keeps its data inside the chart itself, and a template cannot carry data. So it cannot start from the chart as the platform draws it. {starters.length ? "Start from a chart of its data instead." : "Pick another chart type."}
                    </p>
                  )}
                  <div className="grid gap-2 sm:grid-cols-2" role="group" aria-label="Starting points">
                    {[...(ownPicture && entry ? [{ id: "source", label: "As the platform draws it", hint: `${entry.title}, unchanged. Change how it looks below.`, chart: null }] : []), ...starters].map((s) => {
                      const on = s.chart ? origin === "simple" && docKey(simple) === docKey(s.chart) : origin === "source";
                      return (
                        <button
                          key={s.id}
                          type="button"
                          aria-pressed={on}
                          onClick={() => (s.chart ? startFrom("simple", s.chart) : startFrom("source"))}
                          className={cn("focus-ring grid gap-1 rounded-xl border p-3 text-left transition-colors", on ? "border-primary bg-accent" : "border-transparent bg-background hover:border-border-strong")}
                        >
                          <span className="display flex items-center gap-2 text-base font-semibold">
                            <Wand2 aria-hidden className="size-4 text-attention" />
                            {s.label}
                          </span>
                          <span className="text-xs text-muted-foreground">{s.hint}</span>
                        </button>
                      );
                    })}
                  </div>
                </BuilderSection>
              ) : null}

              {showPickers ? (
                <BuilderSection n={nPickers} title="Choose what goes where" hint="Each choice redraws the preview.">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field label="Data" htmlFor={`${id}-ds`}>
                      <NativeSelect
                        id={`${id}-ds`}
                        value={simple.dataset}
                        onChange={(e) => {
                          const next = datasets.find((d) => d.name === e.target.value);
                          const start = (next && defaultChart(next, simple.mark)) ?? { ...EMPTY_CHART, mark: simple.mark, dataset: e.target.value };
                          // a second table stays on top, unless it is now the first
                          setSimple(simple.overlay && simple.overlay.dataset !== e.target.value ? { ...start, overlay: simple.overlay } : start);
                        }}
                      >
                        {datasets.map((d) => (
                          <option key={d.name} value={d.name}>
                            {d.name}
                          </option>
                        ))}
                      </NativeSelect>
                    </Field>
                    <div className="grid gap-1.5">
                      <span className="text-sm font-medium">Draw it as</span>
                      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Mark">
                        {MARKS.map((m) => (
                          <ToggleChip key={m.value} pressed={simple.mark === m.value} onClick={() => setSimple(remark(simple, m.value, ds))}>
                            {m.label}
                          </ToggleChip>
                        ))}
                      </div>
                    </div>
                    {column("x", "Across (x)", simple.mark === "boxplot")}
                    {column("y", "Up (y)")}
                    {column("color", "Colour by", simple.mark !== "heatmap")}
                    {column("facet", "One small chart for each", true)}
                    {column("bandLo", "Band from", true)}
                    {column("bandHi", "Band to", true)}
                    {column("dots", "Dots on top", true)}
                  </div>
                  {datasets.length > 1 ? (
                    <div className="mt-5 grid gap-4 border-t pt-4 sm:grid-cols-2">
                      <Field label="Second table" htmlFor={`${id}-overlay`} hint={canLayer ? "Drawn on top of the chart, from another table." : "A line, an area, bars or dots without small charts can take a second table."} className="sm:col-span-2 sm:max-w-sm">
                        <NativeSelect id={`${id}-overlay`} value={canLayer ? (simple.overlay?.dataset ?? "") : ""} disabled={!canLayer} onChange={(e) => layer(e.target.value)}>
                          <option value="">None</option>
                          {datasets
                            .filter((d) => d.name !== simple.dataset)
                            .map((d) => (
                              <option key={d.name} value={d.name}>
                                {d.name}
                              </option>
                            ))}
                        </NativeSelect>
                      </Field>
                      {canLayer && simple.overlay ? (
                        <>
                          <ColumnSelect label="Its across (x)" value={simple.overlay.x} ds={overlayDs} titles={titles} onChange={(x) => setOverlay({ x })} />
                          <ColumnSelect label="Its up (y)" value={simple.overlay.y} ds={overlayDs} titles={titles} onChange={(y) => setOverlay({ y })} />
                          <div className="grid gap-1.5">
                            <span className="text-sm font-medium">Draw the second table as</span>
                            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Mark of the second table">
                              <ToggleChip pressed={simple.overlay.mark === "line"} onClick={() => setOverlay({ mark: "line" })}>
                                Line
                              </ToggleChip>
                              <ToggleChip pressed={simple.overlay.mark === "point"} onClick={() => setOverlay({ mark: "point" })}>
                                Dots
                              </ToggleChip>
                            </div>
                          </div>
                        </>
                      ) : null}
                    </div>
                  ) : null}
                </BuilderSection>
              ) : null}

              {showLook && targets ? (
                <BuilderSection
                  n={nLook}
                  title="Change how it looks"
                  hint={origin === "source" ? "Each change is made to the chart in the preview. It stays the same chart." : origin === "custom" ? "These work on the spec as it is now, hand edits included." : "Each change is made to the chart in the preview."}
                >
                  <StyleControls targets={targets} style={style} onChange={setStyle} />
                  <details className="mt-5 rounded-xl border p-3" open={origin === "custom" && !itemId ? true : undefined}>
                    <summary className="cursor-pointer text-sm font-medium">Advanced: edit the spec</summary>
                    <div className="mt-3 grid gap-2">
                      <Field label="Spec format" htmlFor={`${id}-kind`} className="max-w-xs">
                        <NativeSelect id={`${id}-kind`} data-pointer="/plot_kind" value={kind} onChange={(e) => editAsCustom({ kind: e.target.value === "plotly" ? "plotly" : "vega-lite", spec: plot ?? {} })}>
                          <option value="vega-lite">{KIND_WORDS["vega-lite"]}</option>
                          <option value="plotly">{KIND_WORDS.plotly}</option>
                        </NativeSelect>
                      </Field>
                      <p className="text-xs text-muted-foreground">
                        {kind === "plotly"
                          ? `This is a Plotly figure. A trace reads ${fromTables ? "the tables above" : "the chart type's data"} by reference ({"$ref": "${fromTables ? "name" : "dataset"}.column"}) and cannot hold data of its own.`
                          : fromTables
                            ? "This is a Vega-Lite spec. It may read only the tables above, by their names (data: name). Layers can each read another table."
                            : "This is a Vega-Lite spec. It may read only the chart type's datasets (data: name)."}{" "}
                        Links, images from the web and custom code are removed by the safety check.
                      </p>
                      <Textarea
                        aria-label="Chart spec as JSON"
                        data-pointer="/plot"
                        className="min-h-64 font-mono text-xs"
                        spellCheck={false}
                        value={json}
                        onChange={(e) => {
                          setJson(e.target.value);
                          try {
                            const parsed = JSON.parse(e.target.value) as unknown;
                            if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) throw new Error("not an object");
                            if (jsonBytes(parsed) > PLOT_SPEC_MAX_BYTES) {
                              setJsonError("The spec is larger than 64 KiB. Make it smaller.");
                              return;
                            }
                            setJsonError(null);
                            editAsCustom({ kind, spec: parsed as JsonObject });
                          } catch {
                            setJsonError("The JSON is not correct. The preview shows your last correct spec.");
                          }
                        }}
                      />
                      {jsonError ? (
                        <p role="alert" className="text-xs font-medium text-destructive">
                          {jsonError}
                        </p>
                      ) : null}
                      <IssueLines issues={issues} pointer="/plot" />
                    </div>
                  </details>
                </BuilderSection>
              ) : null}

              <BuilderSection n={nName} title="Name it and say what it shows" done={Boolean(doc.metadata.title.trim())}>
                <div className="grid gap-5">
                  <MetadataFields value={doc.metadata} onChange={(metadata) => setDoc({ ...doc, metadata })} issues={issues} locked={Boolean(itemId)} titleLabel="Chart title" titlePlaceholder="Fit with a 90% band" />
                  <Field label="Caption (optional)" htmlFor={`${id}-caption`} hint="One plain sentence under the chart: what to look at." error={issueText(issues, "/caption_plain")}>
                    <Textarea id={`${id}-caption`} data-pointer="/caption_plain" className="min-h-16" maxLength={300} value={doc.caption_plain ?? ""} onChange={(e) => setDoc({ ...doc, caption_plain: e.target.value })} />
                  </Field>
                  <ScopeChoice value={scope} onChange={setScope} tenantAllowed={!itemId && can(grants, "create", "tenant_library")} />
                </div>
              </BuilderSection>
            </>
          )}
          {issues?.length ? (
            <section aria-label="What the check found" className="rounded-2xl border bg-card p-4 [overflow-wrap:anywhere]">
              <h2 className="mb-2 text-base font-semibold">What the check found</h2>
              <IssueList
                issues={issues}
                onSelect={(i) => {
                  if (view === "yaml") setView("builder");
                  requestAnimationFrame(() => focusPointer(root.current, i.pointer));
                }}
              />
            </section>
          ) : null}
          {save.error ? <ErrorNotice error={save.error} title={isStaleRevision(save.error) ? "Someone saved this item after you opened it" : "The chart template was not saved"} /> : null}
        </div>

        <div className="grid min-w-0 content-start gap-4 xl:sticky xl:top-6">
          <ChartPreviewPanel doc={doc} enabled={(fromTables ? Object.keys(doc.reads ?? {}).length > 0 : Boolean(entry)) && hasPlot} />
          <aside aria-label="Save the chart template" className="grid gap-3 rounded-3xl bg-block p-5 text-block-foreground">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="display text-lg font-semibold [overflow-wrap:anywhere]">{doc.metadata.title.trim() || "Your chart"}</p>
              <Chip tone="block">{errors ? `${errors} ${errors === 1 ? "thing" : "things"} to fix` : "Looks good"}</Chip>
            </div>
            <Button className={cn(PILL, "w-full")} disabled={save.isPending || (!dirty && savedKey !== null)} onClick={() => void doSave()}>
              {save.isPending ? <Spinner /> : <Save />}
              {savedKey !== null && !dirty ? "Saved" : savedKey !== null ? "Save a new version" : "Save chart template"}
            </Button>
            <p className="text-xs text-block-muted">Saved charts show on run and model pages under "Your charts", on the real data. They never appear in share links.</p>
            {origin === "custom" && entry && ownPicture ? (
              <Button variant="ghost" className={cn(PILL_SM, "justify-self-start text-block-foreground hover:bg-block-raised hover:text-block-foreground")} onClick={() => startFrom("source")}>
                <Wand2 /> Start over from the chart as the platform draws it
              </Button>
            ) : null}
            {origin === "custom" && fromTables && starters[0] ? (
              <Button variant="ghost" className={cn(PILL_SM, "justify-self-start text-block-foreground hover:bg-block-raised hover:text-block-foreground")} onClick={() => startFrom("simple", starters[0]!.chart)}>
                <Wand2 /> Start over from a chart of the tables
              </Button>
            ) : null}
          </aside>
        </div>
      </div>
    </div>
  );
}
