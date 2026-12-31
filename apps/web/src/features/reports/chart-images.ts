/**
 * The pictures of an export (v0.23, decision D1). The platform draws Vega-Lite charts into a
 * report itself. It cannot draw Plotly charts, so the web app draws each one in the plot
 * sandbox and attaches the PNG to the export request (`images[{plot_id, png_base64}]`).
 *
 * This module decides which charts to draw and keeps the request inside its limits. It holds
 * no renderer: `chart-renderer.ts` (the sandbox frame, plot data and Arrow) is loaded only
 * when a model version has a Plotly chart.
 *
 * Rules:
 * - one picture for each Plotly chart that the report holds (the server takes the first
 *   `MAX_REPORT_CHARTS` plots in its own order, and refuses a request with a picture of any
 *   other chart: `reportCharts` must pick the same charts as `build_report_job`), each id
 *   once, and only an id the request accepts;
 * - a picture larger than `MAX_REPORT_PICTURE_BYTES` (6 MiB) is not attached;
 * - when the next picture would pass `MAX_REPORT_ATTACHED_BYTES` (6 MiB for one request), no
 *   more pictures are made;
 * - a chart that cannot be drawn (an error, a timeout, a reply that is not a PNG) is skipped.
 *   The export never fails for that: a chart without a picture becomes a note in the file.
 *
 * Sizes are counted as the server counts them: one picture by the length of its base64 text,
 * the pictures of a request by three bytes for each four base64 characters.
 */
import { MAX_PLOT_ID, MAX_REPORT_ATTACHED_BYTES, MAX_REPORT_CHARTS, MAX_REPORT_PICTURE_BYTES, type ReportChartImage } from "./types";

/** What this module needs of a plot of the model version (`PlotListItem` has it). */
export interface ChartSource {
  id: string;
  title: string;
  kind: "vega-lite" | "plotly";
  persona?: "guided" | "expert" | "both" | undefined;
}

/** Draws one chart and gives its PNG as a data URL. One chart at a time. */
export interface PngRenderer {
  png(chart: ChartSource, signal?: AbortSignal): Promise<string>;
  close(): void;
}

export type SkipReason = "failed" | "too_large" | "over_total" | "deadline" | "aborted";

export interface CollectOptions {
  signal?: AbortSignal | undefined;
  /** Called before the first chart and after each one. */
  onProgress?: ((done: number, total: number) => void) | undefined;
  /** No new chart starts after this long (default: three minutes). */
  deadlineMs?: number | undefined;
  now?: (() => number) | undefined;
}

export interface CollectResult {
  images: ReportChartImage[];
  /** The charts without a picture: each one becomes a note in the file. */
  skipped: { plot_id: string; why: SkipReason }[];
}

export const DEFAULT_DEADLINE_MS = 3 * 60_000;

const ID_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-";
const PNG_PREFIX = "data:image/png;base64,";
const BASE64 = /^[A-Za-z0-9+/]+={0,2}$/;
/** `ReportChartImage.png_base64` max length (`_PNG_B64_MAX`): the base64 text of one picture. */
export const MAX_PNG_BASE64 = 4 * Math.floor((MAX_REPORT_PICTURE_BYTES + 2) / 3);

/** `ReportChartImage.plot_id`: 1 to 128 letters, digits, `_`, `.` or `-`. */
function validPlotId(id: string): boolean {
  if (id.length < 1 || id.length > MAX_PLOT_ID) return false;
  for (const ch of id) if (!ID_CHARS.includes(ch)) return false;
  return true;
}

/**
 * The charts of a report, as the server picks them (`build_report_job`): every plot of the
 * model version by its id, the ones for every reader before the ones for experts, and no more
 * than a report holds. A chart of any kind takes a place.
 */
export function reportCharts<T extends ChartSource>(plots: readonly T[]): T[] {
  const byId = [...plots].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const everyone = byId.filter((p) => p.persona !== "expert");
  const experts = byId.filter((p) => p.persona === "expert");
  return [...everyone, ...experts].slice(0, MAX_REPORT_CHARTS);
}

/**
 * The charts the web draws for a report: the Plotly charts among the charts of the report (a
 * picture of a chart that the report leaves out would only use the room of the request), each
 * id once, and only an id the request accepts.
 */
export function interactiveCharts<T extends ChartSource>(plots: readonly T[]): T[] {
  const seen = new Set<string>();
  return reportCharts(plots).filter((p) => {
    if (p.kind !== "plotly" || !validPlotId(p.id) || seen.has(p.id)) return false;
    seen.add(p.id);
    return true;
  });
}

/** The base64 text of a PNG data URL, or `null` for anything else. */
export function pngBase64(dataUrl: string): string | null {
  if (!dataUrl.startsWith(PNG_PREFIX)) return null;
  const b64 = dataUrl.slice(PNG_PREFIX.length);
  return BASE64.test(b64) ? b64 : null;
}

/** The decoded size of base64 text, as `mapi_spec.reports` counts it. */
export function decodedBytes(b64: string): number {
  return Math.floor((b64.length * 3) / 4);
}

/** Draw `charts` one at a time and keep the pictures that fit the request. It never throws. */
export async function collectChartImages(charts: readonly ChartSource[], render: PngRenderer["png"], options: CollectOptions = {}): Promise<CollectResult> {
  const { signal, onProgress } = options;
  const now = options.now ?? Date.now;
  const stopAt = now() + (options.deadlineMs ?? DEFAULT_DEADLINE_MS);
  const images: ReportChartImage[] = [];
  const skipped: CollectResult["skipped"] = [];
  let total = 0;
  let stopped: SkipReason | null = null;
  onProgress?.(0, charts.length);
  for (const [i, chart] of charts.entries()) {
    if (!stopped && signal?.aborted) stopped = "aborted";
    if (!stopped && now() >= stopAt) stopped = "deadline";
    if (stopped) {
      skipped.push({ plot_id: chart.id, why: stopped });
      continue;
    }
    let b64: string | null = null;
    try {
      b64 = pngBase64(await render(chart, signal));
    } catch {
      b64 = null;
    }
    if (b64 === null) {
      skipped.push({ plot_id: chart.id, why: "failed" });
    } else {
      const size = decodedBytes(b64);
      if (b64.length > MAX_PNG_BASE64) {
        skipped.push({ plot_id: chart.id, why: "too_large" });
      } else if (total + size > MAX_REPORT_ATTACHED_BYTES) {
        stopped = "over_total";
        skipped.push({ plot_id: chart.id, why: stopped });
      } else {
        total += size;
        images.push({ plot_id: chart.id, png_base64: b64 });
      }
    }
    onProgress?.(i + 1, charts.length);
  }
  return { images, skipped };
}

export interface PrepareDeps extends CollectOptions {
  /** The plots of the model version. */
  listPlots: () => Promise<readonly ChartSource[]>;
  /** Opens the sandbox renderer (a lazy import in the app). Called only for a Plotly chart. */
  openRenderer: () => Promise<PngRenderer>;
}

/**
 * The pictures to attach to an export of one model version. It never throws: when the plots
 * cannot be listed or the renderer cannot open, the export goes on without pictures.
 */
export async function prepareChartImages(deps: PrepareDeps): Promise<ReportChartImage[]> {
  let charts: ChartSource[];
  try {
    charts = interactiveCharts(await deps.listPlots());
  } catch {
    return [];
  }
  if (!charts.length) return [];
  let renderer: PngRenderer;
  try {
    renderer = await deps.openRenderer();
  } catch {
    return [];
  }
  try {
    return (await collectChartImages(charts, (chart, signal) => renderer.png(chart, signal), deps)).images;
  } finally {
    renderer.close();
  }
}
