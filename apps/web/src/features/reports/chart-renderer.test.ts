/**
 * The sandbox renderer of an export's pictures: one hidden plot-sandbox frame, one chart at
 * a time, through the same protocol as every plot of the app (`PlotHost`). The sandbox is
 * another origin, so the test answers for it with the protocol's messages.
 */
import { PROTOCOL } from "@mapi/plot-sandbox/protocol";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PlotSpec } from "@/api/types";
import { env } from "@/env";
import type { ResolvedPlot } from "@/features/plots/plot-data";

import type { ChartSource } from "./chart-images";
import { FRAME_HEIGHT, FRAME_WIDTH, openChartRenderer } from "./chart-renderer";

const PNG = "data:image/png;base64,iVBORw0KGgo=";
const CHART: ChartSource = { id: "sci.vector_field", title: "Vector field", kind: "plotly", persona: "both" };

function resolved(kind: "plotly" | "vega-lite" = "plotly"): ResolvedPlot {
  const spec = { id: CHART.id, title: CHART.title, kind, spec: { data: [{ type: "scatter" }], layout: {} }, datasets: {} } as unknown as PlotSpec;
  return { spec, body: { data: [{ type: "scatter" }], layout: {} }, datasets: {} };
}

function frameOf(): HTMLIFrameElement {
  const frame = document.querySelector<HTMLIFrameElement>("[data-report-chart-frame] iframe");
  if (!frame) throw new Error("no renderer frame");
  return frame;
}

/** A message from the sandbox frame (its origin is opaque: "null"). */
function fromSandbox(frame: HTMLIFrameElement, data: Record<string, unknown>) {
  window.dispatchEvent(new MessageEvent("message", { data: { protocol: PROTOCOL, ...data }, origin: "null", source: frame.contentWindow }));
}

function sent(post: ReturnType<typeof vi.fn>, type: string): Record<string, unknown>[] {
  return post.mock.calls.map((c) => c[0] as Record<string, unknown>).filter((m) => m.type === type);
}

const tick = () => new Promise((r) => setTimeout(r, 0));

function open(load = vi.fn(async () => resolved()), timeoutMs = 5000) {
  const renderer = openChartRenderer({ load, timeoutMs });
  const frame = frameOf();
  const post = vi.fn();
  vi.spyOn(frame.contentWindow as Window, "postMessage").mockImplementation(post);
  return { renderer, frame, post, load };
}

afterEach(() => {
  document.querySelectorAll("[data-report-chart-frame]").forEach((n) => n.remove());
  vi.useRealTimers();
});

describe("openChartRenderer", () => {
  it("makes one isolated frame that is hidden from people and stays in the viewport", () => {
    const { renderer, frame } = open();
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    expect(frame.getAttribute("src")).toBe(`${env.plotsOrigin}/`);
    expect(frame.getAttribute("referrerpolicy")).toBe("no-referrer");
    expect(frame.getAttribute("loading")).not.toBe("lazy");
    expect(frame.tabIndex).toBe(-1);
    expect(frame.style.width).toBe(`${FRAME_WIDTH}px`);
    expect(frame.style.height).toBe(`${FRAME_HEIGHT}px`);
    const holder = frame.parentElement as HTMLElement;
    expect(holder.getAttribute("aria-hidden")).toBe("true");
    expect(holder.style.position).toBe("fixed");
    expect(holder.style.opacity).toBe("0");
    expect(holder.style.display).not.toBe("none");
    renderer.close();
  });

  it("draws the chart in the light theme, asks for a PNG and gives the data URL", async () => {
    const { renderer, frame, post, load } = open();
    const picture = renderer.png(CHART);
    await tick();
    expect(load).toHaveBeenCalledWith(CHART.id, undefined);
    fromSandbox(frame, { type: "ready" });
    const [render] = sent(post, "render");
    expect(render).toMatchObject({ kind: "plotly", theme: "light", spec: { data: [{ type: "scatter" }] } });
    expect(sent(post, "export")).toEqual([]);
    fromSandbox(frame, { type: "rendered", id: render?.id });
    expect(sent(post, "export")).toEqual([{ protocol: PROTOCOL, type: "export", id: render?.id, format: "png" }]);
    fromSandbox(frame, { type: "exported", id: render?.id, format: "png", dataUrl: PNG });
    await expect(picture).resolves.toBe(PNG);
    renderer.close();
  });

  it("uses the same frame for the next chart after the sandbox reports an error", async () => {
    const { renderer, frame, post } = open();
    fromSandbox(frame, { type: "ready" });
    const first = renderer.png(CHART);
    await tick();
    const [r1] = sent(post, "render");
    fromSandbox(frame, { type: "error", id: r1?.id, code: "RENDER_FAILED", message: "bad trace" });
    await expect(first).rejects.toThrow(/bad trace/);

    const second = renderer.png({ ...CHART, id: "sci.other" });
    await tick();
    const r2 = sent(post, "render")[1];
    fromSandbox(frame, { type: "rendered", id: r2?.id });
    fromSandbox(frame, { type: "exported", id: r2?.id, format: "png", dataUrl: PNG });
    await expect(second).resolves.toBe(PNG);
    expect(document.querySelectorAll("[data-report-chart-frame] iframe")).toHaveLength(1);
    renderer.close();
  });

  it("gives up on a chart after the time limit", async () => {
    vi.useFakeTimers();
    const { renderer, frame } = open(undefined, 5000);
    fromSandbox(frame, { type: "ready" });
    const picture = renderer.png(CHART);
    const failed = expect(picture).rejects.toThrow(/too long/);
    await vi.advanceTimersByTimeAsync(5001);
    await failed;
    renderer.close();
  });

  it("does not send a chart that is not a Plotly chart to the sandbox", async () => {
    const { renderer, frame, post } = open(vi.fn(async () => resolved("vega-lite")));
    fromSandbox(frame, { type: "ready" });
    await expect(renderer.png(CHART)).rejects.toThrow(/Plotly/);
    expect(sent(post, "render")).toEqual([]);
    renderer.close();
  });

  it("fails the picture when the plot cannot be loaded", async () => {
    const { renderer } = open(
      vi.fn(async () => {
        throw new Error("404");
      }),
    );
    await expect(renderer.png(CHART)).rejects.toThrow("404");
    renderer.close();
  });

  it("stops for good when the frame goes to a different page", async () => {
    const { renderer, frame, post } = open();
    frame.dispatchEvent(new Event("load"));
    fromSandbox(frame, { type: "ready" });
    const picture = renderer.png(CHART);
    await tick();
    frame.dispatchEvent(new Event("load"));
    await expect(picture).rejects.toThrow();
    await expect(renderer.png(CHART)).rejects.toThrow();
    expect(sent(post, "render")).toHaveLength(1);
    renderer.close();
  });

  it("removes the frame and ends a picture in progress when it closes", async () => {
    const { renderer, frame } = open();
    fromSandbox(frame, { type: "ready" });
    const picture = renderer.png(CHART);
    await tick();
    renderer.close();
    await expect(picture).rejects.toThrow(/closed/);
    expect(document.querySelector("[data-report-chart-frame]")).toBeNull();
    await expect(renderer.png(CHART)).rejects.toThrow(/closed/);
  });

  it("stops a picture when the caller aborts", async () => {
    const abort = new AbortController();
    const { renderer, frame } = open();
    fromSandbox(frame, { type: "ready" });
    const picture = renderer.png(CHART, abort.signal);
    await tick();
    abort.abort();
    await expect(picture).rejects.toThrow(/stopped/);
    renderer.close();
  });
});
