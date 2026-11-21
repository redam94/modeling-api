/**
 * The Model Explorer's model plots and per-model diagnostics (v0.22), in the whole app against
 * the MSW mock API: every plot of the Plots tab and "Your charts" are one click away, the
 * diagnostics page shows the version's diagnostics table and its diagnostic plots in groups,
 * a section shows the stored plots that belong to it, and versions fitted before v0.22 (an
 * index without new fields, or no index at all) open on what they have.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import type { PlotListItem } from "@/api/types";
import { env } from "@/env";
import { EXTRA_MODEL_IDS } from "@/mocks/explore";
import { MODEL_ID } from "@/mocks/fixtures";
import { createHandlers } from "@/mocks/handlers";
import { useUi } from "@/stores/ui";
import { renderApp } from "@/test/render-app";

const server = setupServer(...createHandlers());
beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
afterEach(() => {
  server.resetHandlers();
  useUi.setState({ persona: null, personas: {} });
});
afterAll(() => server.close());

const T = { timeout: 5000 };
/** Each test renders the whole app (lazy route and library chunks): allow for a loaded machine. */
const SLOW = 20_000;
const API = env.apiBase;

const plot = (id: string, title: string, recipe: string | null = `${id}@1.0.0`): PlotListItem => ({ id, title, kind: "vega-lite", persona: "both", recipe, href: `/v1/models/${MODEL_ID}/versions/1/plots/${id}` });

/** What a Bayesian classifier's fit can leave behind, plus a team's recipe the app does not know. */
const PLOTS = [
  plot("core.ppc_fan", "Fit and forecast"),
  plot("core.convergence", "Sampler convergence"),
  plot("core.energy", "Sampler energy"),
  plot("core.ppc", "Posterior predictive check"),
  plot("core.roc_pr", "ROC and precision-recall curves"),
  plot("core.loss_curve", "Loss curve"),
  plot("mmm.response_curves", "Response curves"),
  plot("acme.team_chart", "Team chart"),
];

function servePlots(items: PlotListItem[]) {
  server.use(http.get(`${API}/v1/models/:id/versions/:v/plots`, () => HttpResponse.json({ items, next_cursor: null })));
}

const explorerNav = () => screen.findByRole("navigation", { name: "Model Explorer sections" }, T);
const listedIds = (nav: HTMLElement) => within(nav).getAllByRole("button").map((b) => b.textContent?.replace(/\(.*\)$/, "").trim());
const headings = (nav: HTMLElement) => within(nav).getAllByRole("heading").map((h) => h.textContent);

describe("model plots in the Model Explorer", () => {
  it("opens every plot of the Plots tab and Your charts from the section list", async () => {
    servePlots(PLOTS);
    renderApp(`/models/${MODEL_ID}/versions/1/explore`);
    await userEvent.click(within(await explorerNav()).getByRole("button", { name: "Model plots" }));
    expect(await screen.findByRole("heading", { name: "Model plots", level: 2 }, T)).toBeInTheDocument();
    const list = await screen.findByRole("navigation", { name: "Plots of this version" }, T);
    // Every plot the Plots tab lists, under the group a reader looks for it in.
    expect(listedIds(list).sort()).toEqual(PLOTS.map((p) => `${p.title}${p.id}`).sort());
    expect(headings(list)).toEqual(["Response curves", "Fit and forecast", "Sampling", "Fit and predictive checks", "Classification", "Training", "Model plots"]);
    // The same viewer as the Plots tab: the plot card with its Share link.
    await userEvent.click(within(list).getByRole("button", { name: /Team chart/ }));
    expect(await screen.findByRole("link", { name: /Share/ })).toHaveAttribute("href", expect.stringContaining("plot=acme.team_chart"));
    // "Your charts", as on the Plots tab.
    expect(await screen.findByLabelText("Your charts", undefined, T)).toBeInTheDocument();
  }, SLOW);

  it("opens straight on Model plots from a link, and keeps the page in the address", async () => {
    const view = renderApp(`/models/${MODEL_ID}/versions/1/explore?section=plots`);
    expect(await screen.findByRole("heading", { name: "Model plots", level: 2 }, T)).toBeInTheDocument();
    expect(view.router.state.location.search).toMatchObject({ section: "plots" });
  });

  it("is not for experts only", async () => {
    useUi.setState({ persona: "guided", personas: {} });
    servePlots(PLOTS);
    renderApp(`/models/${MODEL_ID}/versions/1/explore`);
    await userEvent.click(within(await explorerNav()).getByRole("button", { name: "Model plots" }));
    expect(await screen.findByRole("navigation", { name: "Plots of this version" }, T)).toBeInTheDocument();
  }, SLOW);

  it("shows the stored plots of a section in that section", async () => {
    servePlots(PLOTS);
    renderApp(`/models/${MODEL_ID}/versions/1/explore?section=response_curves`);
    const list = await screen.findByRole("navigation", { name: "Plots of the fit for this view" }, T);
    expect(listedIds(list)).toEqual(["Response curvesmmm.response_curves"]);
    await userEvent.click(within(await explorerNav()).getByRole("button", { name: /Fit vs actual/ }));
    await waitFor(() => expect(listedIds(screen.getByRole("navigation", { name: "Plots of the fit for this view" }))).toEqual(["Fit and forecastcore.ppc_fan"]), T);
  }, SLOW);
});

describe("per-model diagnostics in the Model Explorer", () => {
  it("shows the diagnostics table of the version", async () => {
    renderApp(`/models/${MODEL_ID}/versions/1/explore?section=diagnostics`);
    const table = await screen.findByRole("table", { name: "Diagnostics" }, T);
    // The rows of the model page's Diagnostics tab.
    expect(within(table).getByText("RHAT_OK")).toBeInTheDocument();
    expect(within(table).getByText("ESS_LOW")).toBeInTheDocument();
    expect(within(table).getByText("bulk ESS 310 for lam[tv]")).toBeInTheDocument();
  }, SLOW);

  it("keeps the table one click away in Guided mode", async () => {
    useUi.setState({ persona: "guided", personas: {} });
    renderApp(`/models/${MODEL_ID}/versions/1/explore?section=diagnostics`);
    const toggle = await screen.findByText("Show the diagnostics table", { selector: "summary" }, T);
    expect(toggle.closest("details")!.open).toBe(false);
    await userEvent.click(toggle);
    expect(await screen.findByRole("table", { name: "Diagnostics" })).toBeVisible();
  }, SLOW);

  it("groups the diagnostic plots the model made, and only those", async () => {
    servePlots(PLOTS);
    renderApp(`/models/${MODEL_ID}/versions/1/explore?section=diagnostics`);
    const list = await screen.findByRole("navigation", { name: "Plots of the fit for this view" }, T);
    expect(headings(list)).toEqual(["Sampling", "Fit and predictive checks", "Classification", "Training"]);
    expect(listedIds(list)).toEqual(["Sampler convergencecore.convergence", "Sampler energycore.energy", "Posterior predictive checkcore.ppc", "ROC and precision-recall curvescore.roc_pr", "Loss curvecore.loss_curve"]);
    // A recipe the app does not know is on "Model plots", in the fallback group, not lost.
    expect(within(list).queryByText("Team chart")).toBeNull();
    await userEvent.click(within(await explorerNav()).getByRole("button", { name: "Model plots" }));
    const all = await screen.findByRole("navigation", { name: "Plots of this version" }, T);
    expect(headings(all).at(-1)).toBe("Model plots");
    expect(listedIds(all).at(-1)).toBe("Team chartacme.team_chart");
  }, SLOW);

  it("shows no plot list when the model made no diagnostic plot", async () => {
    servePlots([plot("core.ppc_fan", "Fit and forecast")]);
    renderApp(`/models/${MODEL_ID}/versions/1/explore?section=diagnostics`);
    expect(await screen.findByRole("table", { name: "Diagnostics" }, T)).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Plots of the fit for this view" })).toBeNull();
  }, SLOW);
});

describe("sections that apply to a model", () => {
  it("counts a section with stored plots as applicable, and leaves the rest under Does not apply", async () => {
    // An ARIMAX has no contributions view; here its fit left a decomposition plot.
    servePlots([plot("core.decomposition", "Decomposition")]);
    renderApp(`/models/${EXTRA_MODEL_IDS.arimax}/versions/1/explore?section=decomposition`);
    const nav = await explorerNav();
    const list = await screen.findByRole("navigation", { name: "Plots of the fit for this view" }, T);
    expect(listedIds(list)).toEqual(["Decompositioncore.decomposition"]);
    const entry = nav.querySelector('[data-section="decomposition"]')!;
    await waitFor(() => expect(entry.closest("div")!.querySelector("h2")).toHaveTextContent("What it learned"));
    expect(entry).toHaveAttribute("data-status", "ok");
    // The computed view is still not there, and the page says why.
    expect(screen.getByTestId("section-skipped")).toHaveTextContent(/Not available/);
    // No plot belongs to these: they still do not apply.
    for (const s of ["response_curves", "irf", "fevd", "fields"]) {
      const other = nav.querySelector(`[data-section="${s}"]`)!;
      expect(other).toHaveAttribute("data-status", "skipped");
      expect(other.closest("div")!.querySelector("h2")).toHaveTextContent("Does not apply");
    }
  }, SLOW);

  it("opens a version that has no fit-time views on its plots and diagnostics", async () => {
    // A version fitted before the Explorer existed: no ui/explore/index.json.
    server.use(
      http.get(new RegExp(`/v1/models/[^/]+/versions/\\d+/artifacts/(ui%2Fexplore|ui/explore)(.*)$`), () =>
        HttpResponse.json({ type: "about:blank", title: "Not found", status: 404, code: "NOT_FOUND", detail: "no such artifact" }, { status: 404, headers: { "Content-Type": "application/problem+json" } }),
      ),
    );
    servePlots(PLOTS);
    renderApp(`/models/${MODEL_ID}/versions/1/explore`);
    expect(await screen.findByRole("heading", { name: "At a glance" }, T)).toBeInTheDocument();
    // Not an empty shell: the plots and the diagnostics table are the page.
    const list = await screen.findByRole("navigation", { name: "Plots of this version" }, T);
    expect(listedIds(list)).toHaveLength(PLOTS.length);
    expect(await screen.findByRole("table", { name: "Diagnostics" }, T)).toBeInTheDocument();
    expect(screen.getByTestId("plain-summary")).toHaveTextContent("The fit of this version made 8 plots and 2 diagnostic notes.");
  }, SLOW);

  it("keeps the section list of an MMM and of a statsmodels model", async () => {
    // The mock versions were fitted before v0.22: their index has no new field.
    const sections = async (modelId: string) => {
      const view = renderApp(`/models/${modelId}/versions/1/explore`);
      const nav = await explorerNav();
      await waitFor(() => expect(nav.querySelector('[data-section="params"]')).toHaveAttribute("data-status", "ok"), T);
      const out = [...nav.querySelectorAll("[data-section]")].map((e) => `${e.getAttribute("data-section")}:${e.getAttribute("data-status") ?? "-"}`).filter((s) => !s.startsWith("plots:"));
      const groups = [...nav.querySelectorAll("h2")].map((h) => h.textContent);
      view.unmount();
      return { out, groups };
    };
    const mmm = await sections(MODEL_ID);
    expect(mmm.out).toEqual(["summary:-", "params:ok", "decomposition:ok", "response_curves:ok", "diagnostics:ok", "fit:ok", "residuals:ok", "backtest:missing", "forecast:missing", "governance:-", "lineage:-", "irf:skipped", "fevd:skipped", "fields:skipped"]);
    expect(mmm.groups).toEqual(["Overview", "What it learned", "Can you trust it?", "Looking ahead", "Trust and origin", "Does not apply"]);
    const arimax = await sections(EXTRA_MODEL_IDS.arimax);
    expect(arimax.out).toEqual(["summary:-", "params:ok", "diagnostics:ok", "fit:ok", "residuals:ok", "backtest:missing", "forecast:missing", "governance:-", "lineage:-", "decomposition:skipped", "response_curves:skipped", "irf:skipped", "fevd:skipped", "fields:skipped"]);
  }, SLOW);
});
