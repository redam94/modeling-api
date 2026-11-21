/**
 * The pictures of an export (decision D1): which charts the web draws, the size limits of
 * one request, and the rule that one chart that cannot be drawn never stops the export.
 */
import { describe, expect, it, vi } from "vitest";

import { collectChartImages, decodedBytes, interactiveCharts, MAX_PNG_BASE64, pngBase64, prepareChartImages, reportCharts, type ChartSource, type PngRenderer } from "./chart-images";
import { MAX_REPORT_ATTACHED_BYTES, MAX_REPORT_CHARTS, MAX_REPORT_PICTURE_BYTES } from "./types";

const MIB = 1024 * 1024;

/** A PNG data URL whose decoded size is about `bytes`. */
function png(bytes: number): string {
  return `data:image/png;base64,${"A".repeat(Math.ceil(bytes / 3) * 4)}`;
}

function chart(id: string, extra: Partial<ChartSource> = {}): ChartSource {
  return { id, title: `Chart ${id}`, kind: "plotly", persona: "both", ...extra };
}

describe("interactiveCharts", () => {
  it("keeps the Plotly charts only: the server draws the Vega-Lite charts", () => {
    const out = interactiveCharts([chart("a", { kind: "vega-lite" }), chart("b"), chart("c", { kind: "vega-lite" }), chart("d")]);
    expect(out.map((c) => c.id)).toEqual(["b", "d"]);
  });

  it("orders the charts as the server does: by id, the charts for everyone before the charts for experts", () => {
    const out = interactiveCharts([chart("y", { persona: "expert" }), chart("g", { persona: "guided" }), chart("b"), chart("x", { persona: "expert" })]);
    expect(out.map((c) => c.id)).toEqual(["b", "g", "x", "y"]);
  });

  it("draws no picture for a chart that the report leaves out: a chart of any kind takes a place", () => {
    // 24 Vega-Lite charts come first by id, so the report has no room for the Plotly chart.
    const vega = Array.from({ length: MAX_REPORT_CHARTS }, (_, i) => chart(`a${String(i).padStart(2, "0")}`, { kind: "vega-lite" }));
    expect(interactiveCharts([chart("z.late"), ...vega])).toEqual([]);
    expect(reportCharts([chart("z.late"), ...vega]).map((c) => c.id)).not.toContain("z.late");
    // an expert chart gives its place to a chart for everyone
    const out = interactiveCharts([chart("a.expert", { persona: "expert" }), ...vega.slice(1), chart("z.everyone")]);
    expect(out.map((c) => c.id)).toEqual(["z.everyone"]);
  });

  it("drops an id the request would refuse, and a second chart with the same id", () => {
    const out = interactiveCharts([chart("ok.id-1_A"), chart("bad id"), chart("slash/id"), chart(""), chart("x".repeat(129)), chart("ok.id-1_A")]);
    expect(out.map((c) => c.id)).toEqual(["ok.id-1_A"]);
  });

  it("keeps at most the number of charts a report holds", () => {
    const many = Array.from({ length: MAX_REPORT_CHARTS + 6 }, (_, i) => chart(`c${i}`));
    expect(interactiveCharts(many)).toHaveLength(MAX_REPORT_CHARTS);
  });
});

describe("the limits of one request", () => {
  it("are the limits of the contract: 6 MiB for all the pictures, and so for one picture", () => {
    expect(MAX_REPORT_ATTACHED_BYTES).toBe(6 * MIB);
    expect(MAX_REPORT_PICTURE_BYTES).toBe(6 * MIB);
    expect(MAX_PNG_BASE64).toBe(8 * MIB);
  });
});

describe("pngBase64 and decodedBytes", () => {
  it("takes the base64 text of a PNG data URL and nothing else", () => {
    expect(pngBase64("data:image/png;base64,iVBORw0KGgo=")).toBe("iVBORw0KGgo=");
    expect(pngBase64("data:image/svg+xml;base64,PHN2Zz4=")).toBeNull();
    expect(pngBase64("data:image/png;base64,not base64!")).toBeNull();
    expect(pngBase64("data:image/png;base64,")).toBeNull();
    expect(pngBase64("https://example.com/a.png")).toBeNull();
  });

  it("counts bytes as the server does: three for each four characters", () => {
    expect(decodedBytes("AAAA")).toBe(3);
    expect(decodedBytes("AAAAAAA=")).toBe(6);
  });
});

describe("collectChartImages", () => {
  it("attaches one picture for each chart, in order, and reports the progress", async () => {
    const progress: [number, number][] = [];
    const out = await collectChartImages([chart("a"), chart("b")], async (c) => png(c.id === "a" ? 300 : 600), { onProgress: (done, total) => progress.push([done, total]) });
    expect(out.images.map((i) => i.plot_id)).toEqual(["a", "b"]);
    expect(out.images[0]?.png_base64).toMatch(/^A+$/);
    expect(out.skipped).toEqual([]);
    expect(progress).toEqual([
      [0, 2],
      [1, 2],
      [2, 2],
    ]);
  });

  it("goes on when one picture cannot be made", async () => {
    const out = await collectChartImages([chart("a"), chart("broken"), chart("c")], async (c) => {
      if (c.id === "broken") throw new Error("the sandbox refused the plot");
      return png(300);
    });
    expect(out.images.map((i) => i.plot_id)).toEqual(["a", "c"]);
    expect(out.skipped).toEqual([{ plot_id: "broken", why: "failed" }]);
  });

  it("skips a reply that is not a PNG data URL", async () => {
    const out = await collectChartImages([chart("a"), chart("b")], async (c) => (c.id === "a" ? "data:text/html;base64,PGI+" : png(300)));
    expect(out.images.map((i) => i.plot_id)).toEqual(["b"]);
    expect(out.skipped).toEqual([{ plot_id: "a", why: "failed" }]);
  });

  it("skips a picture over the limit of one picture and keeps the next ones", async () => {
    const out = await collectChartImages([chart("big"), chart("small")], async (c) => png(c.id === "big" ? MAX_REPORT_PICTURE_BYTES + 3 : 300));
    expect(out.images.map((i) => i.plot_id)).toEqual(["small"]);
    expect(out.skipped).toEqual([{ plot_id: "big", why: "too_large" }]);
  });

  it("keeps a picture that is exactly at the limit of one picture", async () => {
    const out = await collectChartImages([chart("edge")], async () => png(MAX_REPORT_PICTURE_BYTES));
    expect(out.images.map((i) => i.plot_id)).toEqual(["edge"]);
  });

  it("stops when the next picture would pass the limit of one request, and draws no more", async () => {
    const render = vi.fn(async () => png(2.5 * MIB));
    const out = await collectChartImages([chart("a"), chart("b"), chart("c"), chart("d")], render);
    // 2.5 + 2.5 = 5 MiB fits, a third picture would make 7.5 MiB (the limit is 6 MiB).
    expect(out.images.map((i) => i.plot_id)).toEqual(["a", "b"]);
    expect(out.skipped).toEqual([
      { plot_id: "c", why: "over_total" },
      { plot_id: "d", why: "over_total" },
    ]);
    expect(render).toHaveBeenCalledTimes(3);
    const total = out.images.reduce((n, i) => n + decodedBytes(i.png_base64), 0);
    expect(total).toBeLessThanOrEqual(MAX_REPORT_ATTACHED_BYTES);
  });

  it("stops at the deadline and leaves the remaining charts as notes", async () => {
    let now = 0;
    const out = await collectChartImages(
      [chart("a"), chart("b"), chart("c")],
      async () => {
        now += 40_000;
        return png(300);
      },
      { deadlineMs: 60_000, now: () => now },
    );
    expect(out.images.map((i) => i.plot_id)).toEqual(["a", "b"]);
    expect(out.skipped).toEqual([{ plot_id: "c", why: "deadline" }]);
  });

  it("stops when the caller aborts", async () => {
    const abort = new AbortController();
    const out = await collectChartImages(
      [chart("a"), chart("b")],
      async () => {
        abort.abort();
        return png(300);
      },
      { signal: abort.signal },
    );
    expect(out.images.map((i) => i.plot_id)).toEqual(["a"]);
    expect(out.skipped).toEqual([{ plot_id: "b", why: "aborted" }]);
  });
});

describe("prepareChartImages", () => {
  const renderer = (png_: (c: ChartSource) => Promise<string>): PngRenderer & { close: ReturnType<typeof vi.fn> } => ({ png: png_, close: vi.fn() });

  it("opens no renderer when the version has no Plotly chart", async () => {
    const open = vi.fn();
    const out = await prepareChartImages({ listPlots: async () => [chart("a", { kind: "vega-lite" })], openRenderer: open });
    expect(out).toEqual([]);
    expect(open).not.toHaveBeenCalled();
  });

  it("draws the Plotly charts and closes the renderer", async () => {
    const r = renderer(async () => png(300));
    const out = await prepareChartImages({ listPlots: async () => [chart("v", { kind: "vega-lite" }), chart("p")], openRenderer: async () => r });
    expect(out.map((i) => i.plot_id)).toEqual(["p"]);
    expect(r.close).toHaveBeenCalledTimes(1);
  });

  it("gives no pictures, and no error, when the list of plots cannot be read", async () => {
    const out = await prepareChartImages({
      listPlots: async () => {
        throw new Error("offline");
      },
      openRenderer: vi.fn(),
    });
    expect(out).toEqual([]);
  });

  it("gives no pictures, and no error, when the renderer cannot open", async () => {
    const out = await prepareChartImages({
      listPlots: async () => [chart("p")],
      openRenderer: async () => {
        throw new Error("chunk failed to load");
      },
    });
    expect(out).toEqual([]);
  });

  it("closes the renderer when a picture fails", async () => {
    const r = renderer(async () => {
      throw new Error("no");
    });
    const out = await prepareChartImages({ listPlots: async () => [chart("p")], openRenderer: async () => r });
    expect(out).toEqual([]);
    expect(r.close).toHaveBeenCalledTimes(1);
  });
});
