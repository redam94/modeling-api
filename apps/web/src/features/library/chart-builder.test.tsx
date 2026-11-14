/**
 * Make your own › Charts against the mock API (MSW), v0.22: after a chart type is picked the
 * preview is that chart type's own picture (Vega-Lite or Plotly), the first starting point is
 * the chart as the platform draws it, and every control changes the picture the reader is
 * looking at. Each test follows what the builder asks the server to draw
 * (`POST /v1/library/charts:preview`) and what the preview then draws. The plot sandbox is an
 * iframe on another origin, so `PlotFrame` is replaced by a stub that shows the kind and the
 * spec it was given.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, Outlet, RouterProvider } from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { PlotSpec } from "@/api/types";
import { TooltipProvider } from "@/components/ui/overlays";
import { WorkspaceGate } from "@/features/auth/gate";
import { createHandlers } from "@/mocks/handlers";
import { FIXTURE_DOCS } from "@/mocks/library";
import examplesGen from "@/mocks/plot-examples.gen.json";
import { MOCK_SESSION_KEY } from "@/mocks/tenancy";
import { LibraryPage } from "@/routes/library";
import { useAuth } from "@/stores/auth";
import { useScope } from "@/stores/scope";

import { validateLibrarySearch } from "./search";

vi.mock("@/features/plots/plot-frame", () => ({
  PlotFrame: ({ kind, spec, title }: { kind: string; spec: unknown; title: string }) => (
    <div data-testid="plot-frame" data-kind={kind} aria-label={title}>
      {JSON.stringify(spec)}
    </div>
  ),
}));

type Json = Record<string, unknown>;
interface Sent {
  source_recipe: string;
  plot: Json;
  plot_kind?: string;
  metadata: { title: string };
}

const EXAMPLES = (examplesGen as unknown as { plots: Record<string, PlotSpec> }).plots;
const FAN = EXAMPLES["core.ppc_fan@1.0.0"]!;
const VECTOR = EXAMPLES["sci.vector_field@1.0.0"]!;

const calls: { method: string; path: string; body: unknown }[] = [];
const server = setupServer(...createHandlers());
server.events.on("request:start", ({ request }) => {
  const url = new URL(request.url);
  if (!url.pathname.includes("/v1/")) return;
  void request
    .clone()
    .text()
    .then((t) => calls.push({ method: request.method, path: url.pathname, body: t ? (JSON.parse(t) as unknown) : null }))
    .catch(() => calls.push({ method: request.method, path: url.pathname, body: null }));
});

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
  Element.prototype.scrollIntoView ??= () => undefined;
});
afterEach(() => {
  server.resetHandlers();
  calls.length = 0;
});
afterAll(() => server.close());

function renderPage(url: string) {
  localStorage.setItem(MOCK_SESSION_KEY, "ana");
  useAuth.setState({ mode: "unknown", expired: false, dismissed: false });
  useScope.setState({ active: null, preferred: { tenantId: "acme", projectId: "growth" }, recent: [] });
  const root = createRootRoute({ component: () => <Outlet /> });
  const library = createRoute({ getParentRoute: () => root, path: "/library", component: LibraryPage, validateSearch: validateLibrarySearch });
  const router = createRouter({ routeTree: root.addChildren([library]), history: createMemoryHistory({ initialEntries: [url] }) });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <WorkspaceGate>
          <RouterProvider router={router} />
        </WorkspaceGate>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

/** The documents the builder asked the server to draw, oldest first. */
const sent = (): Sent[] => calls.filter((c) => c.method === "POST" && c.path.endsWith("/v1/library/charts:preview")).map((c) => (c.body as { document: Sent }).document);

/** Wait until the preview has drawn a document that passes `check`, and give that document. */
async function drawn(check: (doc: Sent) => void): Promise<Sent> {
  let last: Sent | undefined;
  await waitFor(
    () => {
      last = sent().at(-1);
      expect(last).toBeDefined();
      check(last!);
      expect(within(screen.getByTestId("chart-preview")).getByText("Up to date")).toBeInTheDocument();
    },
    { timeout: 8000 },
  );
  return last!;
}

/** The kind and the spec the preview drew. */
function frame(): { kind: string | null; spec: Json } {
  const el = within(screen.getByTestId("chart-preview")).getByTestId("plot-frame");
  return { kind: el.getAttribute("data-kind"), spec: JSON.parse(el.textContent ?? "{}") as Json };
}

const starters = () => screen.findByRole("group", { name: "Starting points" }, { timeout: 8000 });

describe("the chart builder starts from the chart type's own picture", () => {
  it("previews a Vega-Lite chart type as the platform draws it", async () => {
    renderPage("/library?tab=charts&new=chart&source=core.ppc_fan");
    const doc = await drawn((d) => expect(d.plot).toEqual(FAN.spec));
    expect(doc.source_recipe).toBe("core.ppc_fan@^1");
    expect(doc.plot_kind).toBeUndefined();
    await waitFor(() => expect(frame()).toEqual({ kind: "vega-lite", spec: FAN.spec }));
    // the chart as the platform draws it is the first starting point, and the one picked
    const first = within(await starters()).getAllByRole("button")[0]!;
    expect(first).toHaveAccessibleName(/As the platform draws it/);
    expect(first).toHaveAttribute("aria-pressed", "true");
  }, 20_000);

  it("previews a Plotly chart type as a Plotly chart (the vector field)", async () => {
    const user = userEvent.setup();
    renderPage("/library?tab=charts&new=chart");
    const pick = await screen.findByLabelText("Chart type", undefined, { timeout: 4000 });
    await waitFor(() => expect(within(pick).getByRole("option", { name: /sci\.vector_field/ })).toBeInTheDocument(), { timeout: 4000 });
    await user.selectOptions(pick, "sci.vector_field");
    const doc = await drawn((d) => expect(d.plot).toEqual(VECTOR.spec));
    expect(doc.plot_kind).toBe("plotly");
    await waitFor(() => expect(frame()).toEqual({ kind: "plotly", spec: VECTOR.spec }));
    // no generic chart of raw columns went out before or after it
    for (const d of sent()) expect(d.plot).toEqual(VECTOR.spec);
    const first = within(await starters()).getAllByRole("button")[0]!;
    expect(first).toHaveAccessibleName(/As the platform draws it/);
    expect(first).toHaveAttribute("aria-pressed", "true");
  }, 20_000);
});

describe("a chart type that keeps its data inside its picture", () => {
  it("says a template cannot start from that picture, and never sends its data", async () => {
    renderPage("/library?tab=charts&new=chart&source=ml.misclassified");
    const group = await starters();
    expect(screen.getByText(/keeps its data inside the chart itself, and a template cannot carry data/)).toBeInTheDocument();
    expect(within(group).queryByRole("button", { name: /As the platform draws it/ })).not.toBeInTheDocument();
    // the first chart of its data is drawn instead
    expect(within(group).getAllByRole("button")[0]).toHaveAttribute("aria-pressed", "true");
    const doc = await drawn((d) => expect(d.plot.data).toEqual({ name: "examples" }));
    expect(doc.plot_kind).toBeUndefined();
    for (const d of sent()) expect(JSON.stringify(d.plot)).not.toContain('"z"');
  }, 20_000);
});

describe("a change in the builder modifies the picture", () => {
  it("restyles a Plotly chart: axis title, colour scale, title and caption", async () => {
    const user = userEvent.setup();
    renderPage("/library?tab=charts&new=chart&source=sci.vector_field");
    await drawn((d) => expect(d.plot).toEqual(VECTOR.spec));
    const theirs = VECTOR.spec as { data: Json[]; layout: Record<string, Json> };

    const axis = screen.getByLabelText("Title of Across (x)");
    expect(axis).toHaveValue("x");
    await user.clear(axis);
    await user.type(axis, "East");
    let doc = await drawn((d) => expect((d.plot.layout as Record<string, Json>).xaxis).toMatchObject({ title: { text: "East" } }));
    // still the vector field: the same traces, the same other axes
    expect(doc.plot_kind).toBe("plotly");
    expect(doc.plot.data).toEqual(theirs.data);
    expect((doc.plot.layout as Record<string, Json>).yaxis).toEqual(theirs.layout.yaxis);
    expect((doc.plot.layout as Record<string, Json>).xaxis).toMatchObject({ domain: theirs.layout.xaxis!.domain });

    await user.selectOptions(screen.getByLabelText("Colour scale"), "viridis");
    doc = await drawn((d) => expect((d.plot.data as Json[])[0]!.colorscale).toBe("Viridis"));
    expect((doc.plot.data as Json[])[0]!.z).toEqual(theirs.data[0]!.z);
    expect((doc.plot.data as Json[])[2]).toEqual(theirs.data[2]);
    expect((doc.plot.layout as Record<string, Json>).xaxis).toMatchObject({ title: { text: "East" } });
    await waitFor(() => expect(frame().kind).toBe("plotly"));

    await user.type(screen.getByLabelText("Chart title"), "Traction, restyled");
    await user.type(screen.getByLabelText("Caption (optional)"), "Longer arrows are larger forces.");
    const preview = screen.getByTestId("chart-preview");
    await waitFor(() => expect(within(preview).getByText("Traction, restyled")).toBeInTheDocument());
    expect(within(preview).getByText("Longer arrows are larger forces.")).toBeInTheDocument();
  }, 30_000);

  it("restyles a Vega-Lite chart: an axis title and a colour", async () => {
    const user = userEvent.setup();
    renderPage("/library?tab=charts&new=chart&source=core.ppc_fan");
    await drawn((d) => expect(d.plot).toEqual(FAN.spec));
    const layers = (d: Sent) => (d.plot.spec as { layer: { mark: Json; encoding: Record<string, Json> }[] }).layer;

    const axis = screen.getByLabelText("Title of Up (lo_90)");
    expect(axis).toHaveValue("revenue");
    await user.clear(axis);
    await user.type(axis, "Sales");
    let doc = await drawn((d) => expect(layers(d)[0]!.encoding.y!.title).toBe("Sales"));
    expect(layers(doc)[0]!.encoding.x).toEqual(layers({ plot: FAN.spec } as Sent)[0]!.encoding.x);
    expect(layers(doc)).toHaveLength(5);

    await user.selectOptions(screen.getByLabelText("Change Blue to"), "#c00f2c");
    doc = await drawn((d) => expect(layers(d)[2]!.mark.color).toBe("#c00f2c"));
    expect(layers(doc)[0]!.mark.color).toBe("#bfdcec");
    expect(layers(doc)[0]!.encoding.y!.title).toBe("Sales");
    expect(doc.plot.data).toEqual({ name: "fan" });
    expect(doc.plot.facet).toEqual(FAN.spec.facet);
  }, 30_000);

  it("keeps the advanced editor on the template it is looking at", async () => {
    const user = userEvent.setup();
    renderPage("/library?tab=charts&new=chart&source=sci.vector_field");
    await drawn((d) => expect(d.plot).toEqual(VECTOR.spec));
    await user.click(screen.getByText("Advanced: edit the spec"));
    const json = screen.getByLabelText<HTMLTextAreaElement>("Chart spec as JSON");
    expect(JSON.parse(json.value)).toEqual(VECTOR.spec);
    // a hand edit of the Plotly figure stays a Plotly template
    const edited = structuredClone(VECTOR.spec) as { data: Json[]; layout: Json };
    edited.data = edited.data.slice(0, 1);
    await user.clear(json);
    await user.click(json);
    await user.paste(JSON.stringify(edited));
    const doc = await drawn((d) => expect(d.plot.data).toHaveLength(1));
    expect(doc.plot_kind).toBe("plotly");
    expect(doc.plot).toEqual(edited);
    // the simple controls still work on the hand-edited figure
    await user.clear(screen.getByLabelText("Title of Up (y)"));
    await user.type(screen.getByLabelText("Title of Up (y)"), "North");
    await drawn((d) => {
      expect((d.plot.layout as Record<string, Json>).yaxis).toMatchObject({ title: { text: "North" } });
      expect(d.plot.data).toHaveLength(1);
    });
  }, 30_000);
});

describe("other kinds of chart from the same data", () => {
  it("draws a histogram, a box plot, a heatmap, stacked bars and a scatter from a Plotly chart's data", async () => {
    const user = userEvent.setup();
    renderPage("/library?tab=charts&new=chart&source=sci.vector_field");
    await drawn((d) => expect(d.plot).toEqual(VECTOR.spec));
    const mark = (d: Sent) => (d.plot.mark as { type: string }).type;
    const enc = (d: Sent) => d.plot.encoding as Record<string, Json>;

    // a further starting point: explicit, never a silent replacement
    await user.click(within(await starters()).getByRole("button", { name: /^Histogram.*From cells/ }));
    let doc = await drawn((d) => expect(d.plot.mark).toBeDefined());
    expect(doc.plot_kind).toBeUndefined();
    expect(mark(doc)).toBe("bar");
    expect(enc(doc).x).toMatchObject({ field: "mean__0", type: "quantitative", bin: { maxbins: 30 } });
    expect(enc(doc).y).toMatchObject({ aggregate: "count" });
    expect(doc.plot.data).toEqual({ name: "cells" });
    await waitFor(() => expect(frame().kind).toBe("vega-lite"));

    const drawAs = screen.getByRole("group", { name: "Mark" });
    await user.click(within(drawAs).getByRole("button", { name: "Box plot" }));
    doc = await drawn((d) => expect(mark(d)).toBe("boxplot"));
    expect(enc(doc).y).toMatchObject({ field: "mean__0", type: "quantitative" });

    await user.click(within(drawAs).getByRole("button", { name: "Heatmap" }));
    await user.selectOptions(screen.getByLabelText("Across (x)"), "x");
    await user.selectOptions(screen.getByLabelText("Up (y)"), "y");
    await user.selectOptions(screen.getByLabelText("Colour by"), "sd__0");
    doc = await drawn((d) => {
      expect(mark(d)).toBe("rect");
      expect(enc(d).color).toMatchObject({ field: "sd__0", type: "quantitative", aggregate: "mean" });
    });
    expect(enc(doc).x).toMatchObject({ field: "x" });
    expect(enc(doc).y).toMatchObject({ field: "y" });

    await user.click(within(drawAs).getByRole("button", { name: "Stacked bars" }));
    await user.selectOptions(screen.getByLabelText("Colour by"), "y");
    await user.selectOptions(screen.getByLabelText("Up (y)"), "mean__0");
    doc = await drawn((d) => {
      expect(mark(d)).toBe("bar");
      expect(enc(d).y).toMatchObject({ field: "mean__0", aggregate: "sum", stack: "zero" });
    });
    expect(enc(doc).color).toMatchObject({ field: "y" });

    // the figure calls the arrows' columns "x" and "y": the starting point says so
    await user.click(within(await starters()).getByRole("button", { name: /^Scatter y against x as dots\. From arrows/ }));
    doc = await drawn((d) => expect(mark(d)).toBe("point"));
    expect(doc.plot.data).toEqual({ name: "arrows" });
    expect(enc(doc).x).toMatchObject({ field: "x__0" });
    await waitFor(() => expect(frame().kind).toBe("vega-lite"));
  }, 40_000);

  it("names starting points with the chart's own words where it has them", async () => {
    renderPage("/library?tab=charts&new=chart&source=core.ppc_fan");
    await drawn((d) => expect(d.plot).toEqual(FAN.spec));
    // the fan's example calls `x` "week" and `group` "geo"
    expect(within(await starters()).getByRole("button", { name: /Lines over time.*over week, one line for each geo/ })).toBeInTheDocument();
  }, 20_000);
});

describe("what the safety check says under the preview", () => {
  it("does not show an informational note as a problem", async () => {
    server.use(
      http.post("*/v1/library/charts:preview", () =>
        HttpResponse.json({
          plot: { ...FAN, id: "lib.mine", provenance: { author: "library-preview", generated_at: "2026-11-14T00:00:00Z" } },
          issues: [
            { code: "PLOT_UNSAFE", severity: "info", pointer: "/plot/$schema", message: "added $schema", context: { rule: "schema_url" } },
            { code: "PLOT_UNSAFE", severity: "info", pointer: "/plot/title", message: "removed HTML outside the allowed tags", context: { rule: "html_stripped" } },
          ],
        }),
      ),
    );
    renderPage("/library?tab=charts&new=chart&source=core.ppc_fan");
    const preview = await screen.findByTestId("chart-preview", undefined, { timeout: 4000 });
    await waitFor(() => expect(within(preview).getByTestId("plot-frame")).toBeInTheDocument(), { timeout: 8000 });
    // a note the reader can act on is still told
    expect(await within(preview).findByText("removed HTML outside the allowed tags")).toBeInTheDocument();
    expect(within(preview).queryByText(/added \$schema/)).not.toBeInTheDocument();
  }, 20_000);
});

describe("a template saved before v0.22", () => {
  it("opens, previews and stays saved exactly as it was", async () => {
    const user = userEvent.setup();
    renderPage("/library?tab=charts");
    await user.click(await screen.findByRole("button", { name: "Open Fit with a 90% band" }, { timeout: 8000 }));
    const doc = await drawn((d) => expect(d.plot).toEqual(FIXTURE_DOCS.chart.plot));
    expect(doc.plot_kind).toBeUndefined();
    expect(doc.source_recipe).toBe("core.ppc_fan@^1");
    await waitFor(() => expect(frame().kind).toBe("vega-lite"));
    // nothing changed by opening it: there is nothing to save
    expect(screen.getByRole("button", { name: "Saved" })).toBeDisabled();
    for (const d of sent()) expect(d.plot).toEqual(FIXTURE_DOCS.chart.plot);
  }, 20_000);
});
