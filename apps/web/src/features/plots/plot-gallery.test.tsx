/**
 * The plot gallery of a model version: the Plots tab's flat list (unchanged), and the filtered
 * and grouped lists the Model Explorer asks for.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import type { PlotListItem } from "@/api/types";
import { env } from "@/env";
import { MODEL_ID, plotSpec } from "@/mocks/fixtures";

import { PlotGallery } from "./plot-gallery";
import { groupPlots, plotGroup } from "./plot-groups";

const item = (id: string, title: string): PlotListItem => ({ id, title, kind: "vega-lite", recipe: `${id}@1.0.0`, href: `/v1/models/${MODEL_ID}/versions/1/plots/${id}` });
const ITEMS = [item("core.ppc_fan", "Fit and forecast"), item("core.energy", "Sampler energy"), item("acme.custom", "Team chart"), item("core.roc_pr", "ROC curves")];

let items: PlotListItem[] = ITEMS;
const server = setupServer(
  http.get(`${env.apiBase}/v1/models/:id/versions/:v/plots`, () => HttpResponse.json({ items, next_cursor: null })),
  http.get(`${env.apiBase}/v1/models/:id/versions/:v/plots/:plotId`, ({ params }) => HttpResponse.json({ ...plotSpec, id: String(params.plotId), datasets: {} })),
);
beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
afterEach(() => {
  server.resetHandlers();
  items = ITEMS;
});
afterAll(() => server.close());

function show(ui: React.ReactNode) {
  const root = createRootRoute({ component: () => <>{ui}</> });
  const routes = ["/", "/integrations"].map((path) => createRoute({ getParentRoute: () => root, path }));
  const router = createRouter({ routeTree: root.addChildren(routes), history: createMemoryHistory({ initialEntries: ["/"] }) });
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  );
}

const listed = (nav: HTMLElement) => within(nav).getAllByRole("button").map((b) => b.textContent);

describe("PlotGallery", () => {
  it("lists every plot in one flat list and opens the first (the Plots tab)", async () => {
    show(<PlotGallery modelId={MODEL_ID} version={1} />);
    const nav = await screen.findByRole("navigation", { name: "Plots" });
    expect(listed(nav)).toEqual(["Fit and forecastcore.ppc_fan", "Sampler energycore.energy", "Team chartacme.custom", "ROC curvescore.roc_pr"]);
    expect(within(nav).queryByRole("heading")).toBeNull();
    expect(within(nav).getByRole("button", { name: /Fit and forecast/ })).toHaveAttribute("aria-current", "true");
    await userEvent.click(within(nav).getByRole("button", { name: /Team chart/ }));
    expect(within(nav).getByRole("button", { name: /Team chart/ })).toHaveAttribute("aria-current", "true");
    // A platform recipe keeps its Share link.
    expect(await screen.findByRole("link", { name: /Share/ })).toHaveAttribute("href", expect.stringContaining("plot=acme.custom"));
  });

  it("says so when the version has no plots", async () => {
    items = [];
    show(<PlotGallery modelId={MODEL_ID} version={1} />);
    expect(await screen.findByText("This version has no plots")).toBeInTheDocument();
  });

  it("keeps only the plots a filter accepts, and shows the given empty state", async () => {
    const { unmount } = show(<PlotGallery modelId={MODEL_ID} version={1} filter={(p) => plotGroup(p).section === "diagnostics"} />);
    const nav = await screen.findByRole("navigation", { name: "Plots" });
    expect(listed(nav)).toEqual(["Sampler energycore.energy", "ROC curvescore.roc_pr"]);
    unmount();
    show(<PlotGallery modelId={MODEL_ID} version={1} filter={() => false} empty={<p>Nothing for this section.</p>} />);
    expect(await screen.findByText("Nothing for this section.")).toBeInTheDocument();
    expect(screen.queryByText("This version has no plots")).toBeNull();
  });

  it("groups the list under headings, in the order of the groups", async () => {
    show(<PlotGallery modelId={MODEL_ID} version={1} groups={(all) => groupPlots(all).map((g) => ({ title: g.group.title, items: g.items }))} label="Model plots" />);
    const nav = await screen.findByRole("navigation", { name: "Model plots" });
    expect(within(nav).getAllByRole("heading").map((h) => h.textContent)).toEqual(["Fit and forecast", "Sampling", "Classification", "Model plots"]);
    expect(listed(nav)).toEqual(["Fit and forecastcore.ppc_fan", "Sampler energycore.energy", "ROC curvescore.roc_pr", "Team chartacme.custom"]);
    // The first plot of the first group is open.
    expect(within(nav).getByRole("button", { name: /core\.ppc_fan/ })).toHaveAttribute("aria-current", "true");
  });
});
