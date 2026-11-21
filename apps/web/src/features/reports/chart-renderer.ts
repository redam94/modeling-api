/**
 * Draws the Plotly charts of a model version as PNG pictures for a report (v0.23, D1).
 *
 * The app renders Plotly only inside the plot-sandbox origin. This module opens one sandbox
 * frame of its own and drives it through `PlotHost`, the same protocol and the same checks
 * as every plot of the app: render, wait for "rendered", ask for a PNG, take the one reply.
 * It does not use `PlotFrame`, which saves an export as a download and loads its frame
 * lazily.
 *
 * - The frame is `sandbox="allow-scripts"` with no referrer, as `PlotFrame`'s. It is not for
 *   people: `aria-hidden`, not focusable, no pointer events, fully transparent. It stays
 *   inside the viewport, because a browser can stop the scripts of a frame on another origin
 *   that is not displayed or is far outside the viewport.
 * - It is about 800 CSS px wide. The sandbox exports a PNG at twice the size, which gives a
 *   picture about 1600 px wide.
 * - The theme is always light: the report run puts each picture on a white ground.
 * - One chart at a time, with a time limit for each chart. An error, a time limit or a frame
 *   that went to a different page fails that picture only (`chart-images.ts` then goes on).
 *
 * This module imports the plot data loader (Arrow). The export dialog loads it with
 * `import()` only when the model version has a Plotly chart.
 */
import type { JsonObject } from "@mapi/plot-sandbox/protocol";

import { api, unwrap } from "@/api/client";
import { modelArtifactLink, type ProjectScope } from "@/api/queries";
import { env } from "@/env";
import { resolvePlotDatasets, type ResolvedPlot } from "@/features/plots/plot-data";
import { MIN_HEIGHT, PlotHost } from "@/features/plots/plot-host";

import type { ChartSource, PngRenderer } from "./chart-images";

/** The frame's size in CSS px. The sandbox exports a PNG at twice this size. */
export const FRAME_WIDTH = 800;
export const FRAME_HEIGHT = 450;
/** How long one chart can take, from its data to its PNG. */
export const CHART_TIMEOUT_MS = 20_000;

export type PlotLoader = (plotId: string, signal?: AbortSignal) => Promise<ResolvedPlot>;

/** Loads a plot of a model version and its data, as the plot pages do. */
export function modelPlotLoader(scope: Pick<ProjectScope, "headers">, modelId: string, version: number): PlotLoader {
  return async (plotId, signal) => {
    const spec = await unwrap(
      api.GET("/v1/models/{model_id}/versions/{version}/plots/{plot_id}", {
        params: { path: { model_id: modelId, version, plot_id: plotId } },
        headers: scope.headers,
        ...(signal ? { signal } : {}),
      }),
    );
    const datasets = await resolvePlotDatasets(spec, (path) => modelArtifactLink(modelId, version, path), signal);
    return { spec, body: spec.spec as JsonObject, datasets };
  };
}

export interface ChartRendererOptions {
  load: PlotLoader;
  timeoutMs?: number;
}

interface Pending {
  resolve: (dataUrl: string) => void;
  reject: (err: Error) => void;
}

function makeFrame(): { holder: HTMLDivElement; frame: HTMLIFrameElement } {
  const holder = document.createElement("div");
  holder.setAttribute("aria-hidden", "true");
  holder.setAttribute("data-report-chart-frame", "");
  // Style properties, not a style attribute: the app's CSP has no inline styles.
  holder.style.position = "fixed";
  holder.style.top = "0";
  holder.style.left = "0";
  holder.style.opacity = "0";
  holder.style.pointerEvents = "none";
  holder.style.zIndex = "-1";
  holder.style.overflow = "hidden";
  const frame = document.createElement("iframe");
  frame.title = "Chart for the report";
  frame.tabIndex = -1;
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.setAttribute("allow", "");
  frame.style.display = "block";
  frame.style.border = "0";
  frame.style.width = `${FRAME_WIDTH}px`;
  frame.style.height = `${FRAME_HEIGHT}px`;
  holder.appendChild(frame);
  return { holder, frame };
}

/** Open the sandbox frame. Call `close()` when the pictures are made. */
export function openChartRenderer({ load, timeoutMs = CHART_TIMEOUT_MS }: ChartRendererOptions): PngRenderer {
  const { holder, frame } = makeFrame();
  let pending: Pending | null = null;
  /** Why no more pictures can be made (closed, or the frame went to a different page). */
  let dead: string | null = null;

  const settle = (): Pending | null => {
    const p = pending;
    pending = null;
    return p;
  };

  const host = new PlotHost(frame, {
    onRendered: () => host.requestExport("png"),
    onResize: (h) => {
      frame.style.height = `${Math.max(MIN_HEIGHT, h)}px`;
    },
    onExported: (format, dataUrl) => {
      if (format === "png") settle()?.resolve(dataUrl);
    },
    onError: (code, message) => {
      if (code === "COMPROMISED") dead = message;
      settle()?.reject(new Error(message));
    },
  });
  // The host must listen before the frame loads: the sandbox says "ready" one time only.
  host.attach();
  frame.src = `${env.plotsOrigin}/`;
  document.body.appendChild(holder);

  return {
    async png(chart: ChartSource, signal?: AbortSignal): Promise<string> {
      if (dead) throw new Error(dead);
      if (pending) throw new Error("The renderer draws one chart at a time.");
      const plot = await load(chart.id, signal);
      if (dead) throw new Error(dead);
      if (signal?.aborted) throw new Error("The export stopped.");
      if (plot.spec.kind !== "plotly") throw new Error("This chart is not a Plotly chart.");
      return new Promise<string>((resolve, reject) => {
        const onAbort = () => settle()?.reject(new Error("The export stopped."));
        const timer = setTimeout(() => settle()?.reject(new Error("The chart took too long to draw.")), timeoutMs);
        const done = () => {
          clearTimeout(timer);
          signal?.removeEventListener("abort", onAbort);
        };
        pending = {
          resolve: (dataUrl) => {
            done();
            resolve(dataUrl);
          },
          reject: (err) => {
            done();
            reject(err);
          },
        };
        signal?.addEventListener("abort", onAbort, { once: true });
        host.render("plotly", plot.body, plot.datasets, "light");
      });
    },
    close(): void {
      dead = "The renderer is closed.";
      settle()?.reject(new Error(dead));
      host.detach();
      holder.remove();
    },
  };
}
