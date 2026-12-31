/**
 * Saved Plotly plots when the server does not render Plotly: PNG and SVG are exported in the
 * browser from the plot sandbox, so the card always has a working export. The sandbox itself
 * is replaced here by a stub that reports "drawn" at once (jsdom has no plot-sandbox origin).
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { env } from "@/env";
import { createHandlers } from "@/mocks/handlers";
import { SAVED_PLOTLY_ID } from "@/mocks/integrations";
import { renderApp } from "@/test/render-app";

const exported = vi.hoisted(() => [] as { format: string; name: string | undefined; kind: string }[]);

vi.mock("@/features/plots/plot-frame", async () => {
  const { useEffect } = await import("react");
  return {
    PlotFrame: (props: { kind: string; title: string; exportName?: string; onRendered?: (exportAs: (f: "svg" | "png") => void) => void }) => {
      useEffect(() => {
        props.onRendered?.((format) => exported.push({ format, name: props.exportName, kind: props.kind }));
        // eslint-disable-next-line react-hooks/exhaustive-deps
      }, []);
      return <div data-testid="plot-frame" aria-label={props.title} />;
    },
  };
});

const server = setupServer(...createHandlers());
const renders: string[] = [];

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  server.events.on("request:start", ({ request }) => {
    if (new URL(request.url).pathname === "/v1/plots:render") renders.push(request.method);
  });
  window.scrollTo = () => undefined;
});
beforeEach(() => {
  exported.length = 0;
  renders.length = 0;
  server.resetHandlers(...createHandlers());
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

async function plotlyCard() {
  renderApp("/integrations?tab=sharing");
  const cards = await screen.findAllByTestId("saved-plot");
  return cards.find((c) => within(c).queryByText("Spend by market (3D)"))!;
}

describe("a saved Plotly plot on a server that does not render Plotly", () => {
  it("exports the PNG in the browser when the server refuses the download", async () => {
    const user = userEvent.setup();
    const card = await plotlyCard();
    await user.click(within(card).getByRole("button", { name: "Download PNG" }));
    // The click still ends in a file: the sandbox draws the plot on the card and exports it.
    await waitFor(() => expect(exported).toEqual([{ format: "png", name: "Spend_by_market_3D", kind: "plotly" }]));
    expect(within(card).getByTestId("plot-frame")).toBeInTheDocument();
    const note = within(card).getByTestId("plotly-refused");
    expect(note).toHaveTextContent("PNG and SVG are exported here, in your browser");
    expect(note).toHaveTextContent("MAPI_RENDER_PLOTLY_ENABLED");
  });

  it("keeps PNG and SVG working after the refusal, without asking the server again, and turns PDF off", async () => {
    const user = userEvent.setup();
    const card = await plotlyCard();
    await user.click(within(card).getByRole("button", { name: "Download PNG" }));
    await waitFor(() => expect(exported).toHaveLength(1));
    expect(renders).toHaveLength(1);
    expect(within(card).getByRole("button", { name: "Download PNG" })).toBeEnabled();
    expect(within(card).getByRole("button", { name: "Download PDF" })).toBeDisabled();
    await user.click(within(card).getByRole("button", { name: "Download SVG" }));
    await waitFor(() => expect(exported.map((e) => e.format)).toEqual(["png", "svg"]));
    expect(renders).toHaveLength(1);
  });

  it("links a plot saved from a model to that model's Plots tab", async () => {
    server.use(
      http.get(`${env.apiBase}/v1/plots`, () =>
        HttpResponse.json({
          items: [
            {
              id: SAVED_PLOTLY_ID,
              tenant_id: "acme",
              project_id: "growth",
              title: "Response surface",
              description: null,
              kind: "plotly",
              source_kind: "model_plot",
              source: { model_id: "mdl_01jaf3c1d2e3f4g5h6j7k8m9n0", version: 2, plot_id: "sci.surface" },
              provenance: "plugin",
              recipe: null,
              embeddable: false,
              created_by: null,
              created_at: "2026-10-13T10:00:00Z",
              updated_at: "2026-10-13T10:00:00Z",
            },
          ],
          next_cursor: null,
        }),
      ),
    );
    const user = userEvent.setup();
    renderApp("/integrations?tab=sharing");
    const card = await screen.findByTestId("saved-plot");
    // The link is there before any download is tried.
    const link = within(card).getByRole("link", { name: "Open on the model's Plots tab" });
    expect(link).toHaveAttribute("href", "/models/mdl_01jaf3c1d2e3f4g5h6j7k8m9n0/versions/2?tab=plots");
    await user.click(within(card).getByRole("button", { name: "Download SVG" }));
    expect(await within(card).findByTestId("plotly-refused")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "Open on the model's Plots tab" })).toBeInTheDocument();
  });
});
