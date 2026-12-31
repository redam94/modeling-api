/**
 * "Your charts" with a template of a Plotly chart type (v0.22): a template saved from the
 * builder with `plot_kind: plotly` is applied on a model version as a Plotly plot, and one
 * that makes another kind of chart from the same data as a Vega-Lite plot. The plot sandbox is
 * an iframe on another origin, so `PlotFrame` is replaced by a stub that shows the kind and the
 * spec it was given.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { PlotSpec } from "@/api/types";
import { env } from "@/env";
import { WorkspaceGate } from "@/features/auth/gate";
import * as fx from "@/mocks/fixtures";
import { createHandlers } from "@/mocks/handlers";
import examplesGen from "@/mocks/plot-examples.gen.json";
import { MOCK_SESSION_KEY, mockCsrfToken, PERSONAS } from "@/mocks/tenancy";
import { useAuth } from "@/stores/auth";
import { useScope } from "@/stores/scope";

import { newChartTemplate, withChartPlot, withChartReads } from "./doc";
import type { JsonObject } from "./types";
import { YourCharts } from "./your-charts";

vi.mock("@/features/plots/plot-frame", () => ({
  PlotFrame: ({ kind, spec, title }: { kind: string; spec: unknown; title: string }) => (
    <div data-testid="plot-frame" data-kind={kind} aria-label={title}>
      {JSON.stringify(spec)}
    </div>
  ),
}));

const VECTOR = (examplesGen as unknown as { plots: Record<string, PlotSpec> }).plots["sci.vector_field@1.0.0"]!;

const uses: unknown[] = [];
const server = setupServer(...createHandlers());
server.events.on("request:start", ({ request }) => {
  if (request.method === "POST" && new URL(request.url).pathname.endsWith(":use")) void request.clone().json().then((b) => uses.push(b));
});
beforeAll(() => server.listen({ onUnhandledRequest: "bypass" }));
afterEach(() => {
  // a fresh mock for each test: the templates one test saves are not there in the next
  server.resetHandlers(...createHandlers());
  uses.length = 0;
});
afterAll(() => server.close());

function renderCharts() {
  localStorage.setItem(MOCK_SESSION_KEY, "ana");
  useAuth.setState({ mode: "unknown", expired: false, dismissed: false });
  useScope.setState({ active: null, preferred: { tenantId: "acme", projectId: "growth" }, recent: [] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <WorkspaceGate>
        <YourCharts modelId={fx.MODEL_ID} version={1} />
      </WorkspaceGate>
    </QueryClientProvider>,
  );
}

/** Save a template as the builder does (`POST /v1/library`). */
async function saveTemplate(document: unknown): Promise<void> {
  const r = await fetch(`${env.apiBase}/v1/library`, {
    method: "POST",
    headers: { "X-Mapi-Project": "acme/growth", "X-CSRF-Token": mockCsrfToken(PERSONAS.ana!), "Content-Type": "application/json" },
    body: JSON.stringify({ document, scope: "project" }),
  });
  expect(r.status, await r.clone().text()).toBe(201);
}

describe("Your charts: templates of a Plotly chart type", () => {
  it("draws a Plotly template as a Plotly plot and a chart made from its data as Vega-Lite", async () => {
    localStorage.setItem(MOCK_SESSION_KEY, "ana");
    useAuth.setState({ mode: "unknown", expired: false, dismissed: false });
    useScope.setState({ active: null, preferred: { tenantId: "acme", projectId: "growth" }, recent: [] });
    const restyled = structuredClone(VECTOR.spec) as { data: JsonObject[] };
    restyled.data[0]!.colorscale = "Viridis";
    await saveTemplate(withChartPlot(newChartTemplate("sci.vector_field@^1", {}, "Traction in viridis"), "plotly", restyled));
    const histogram: JsonObject = { data: { name: "cells" }, mark: { type: "bar" }, encoding: { x: { field: "mean__0", type: "quantitative", bin: { maxbins: 30 } }, y: { aggregate: "count", type: "quantitative" } } };
    await saveTemplate(withChartPlot(newChartTemplate("sci.vector_field@^1", {}, "Traction histogram"), "vega-lite", histogram));

    const user = userEvent.setup();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <WorkspaceGate>
          <YourCharts modelId={fx.MODEL_ID} version={1} />
        </WorkspaceGate>
      </QueryClientProvider>,
    );
    const card = await screen.findByRole("region", { name: "Your charts" }, { timeout: 4000 });
    // this version has no vector field of its own: the templates wait for a click
    const more = await within(card).findByRole("group", { name: "More of your charts" }, { timeout: 4000 });
    await user.click(within(more).getByRole("button", { name: /Traction in viridis/ }));
    const plotly = await within(card).findByLabelText("Traction in viridis", undefined, { timeout: 4000 });
    expect(plotly).toHaveAttribute("data-kind", "plotly");
    expect((JSON.parse(plotly.textContent ?? "{}") as { data: JsonObject[] }).data[0]!.colorscale).toBe("Viridis");

    await user.click(within(more).getByRole("button", { name: /Traction histogram/ }));
    const vega = await within(card).findByLabelText("Traction histogram", undefined, { timeout: 4000 });
    await waitFor(() => expect(vega).toHaveAttribute("data-kind", "vega-lite"));
    expect((JSON.parse(vega.textContent ?? "{}") as { mark: JsonObject }).mark).toEqual({ type: "bar" });
  }, 20_000);
});

describe("Your charts: templates that read a model's tables (v0.22)", () => {
  it("offers one only when the version has a chart of every recipe it reads", async () => {
    localStorage.setItem(MOCK_SESSION_KEY, "ana");
    const line: JsonObject = { data: { name: "band" }, mark: "line", encoding: { x: { field: "x", type: "temporal" }, y: { field: "point", type: "quantitative" } } };
    // this version has a fan chart (core.ppc_fan) and no predicted-vs-actual chart
    await saveTemplate(withChartReads(newChartTemplate("", line, "Fan as one line"), { band: "core.ppc_fan@^1/fan" }));
    const both: JsonObject = { layer: [{ ...line }, { data: { name: "fit" }, mark: "point" }] };
    await saveTemplate(withChartReads(newChartTemplate("", both, "Fan and fit together"), { band: "core.ppc_fan@^1/fan", fit: "core.fit_vs_actual@^1/points" }));

    renderCharts();
    const card = await screen.findByRole("region", { name: "Your charts" }, { timeout: 4000 });
    // the one whose tables are all here is drawn, on its table under its own name
    const drawn = await within(card).findByLabelText("Fan as one line", undefined, { timeout: 4000 });
    expect(drawn).toHaveAttribute("data-kind", "vega-lite");
    expect((JSON.parse(drawn.textContent ?? "{}") as { data: JsonObject }).data).toEqual({ name: "band" });
    // the other is not offered at all: not drawn, no chip to draw it, no error card
    await waitFor(() => expect(within(card).getByLabelText("Fit with a 90% band")).toBeInTheDocument(), { timeout: 4000 });
    expect(within(card).queryByText(/Fan and fit together/)).not.toBeInTheDocument();
    expect(within(card).queryByText(/could not be drawn/)).not.toBeInTheDocument();
    // and the server was asked for the two that fit, never for the one that does not
    await waitFor(() => expect(uses).toHaveLength(2), { timeout: 4000 });
  }, 20_000);
});
