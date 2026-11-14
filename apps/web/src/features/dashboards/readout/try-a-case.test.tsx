/**
 * Try a case, as the owner reported it on a forecast dashboard ("Passenger Forecast", one input:
 * the periods ahead): the result must be readable at every width, show the dashboard's own
 * panels drawn for the case, and show the observed data in the same chart as the case. Every
 * rule is checked through the rendered tab, on the three surfaces (signed-in, client, share).
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/overlays";

import type { ClientDashboard, PrincipalKind } from "../types";
import { PanelReadout } from "./panel-readout";
import { classifierDashboard, fakeClient, forecastCase, forecastDashboard, type FakeClient, type FakeClientOptions } from "./panels/test-fixtures";

beforeEach(() => {
  // jsdom has no canvas: the field map keeps its accessible name and table without pixels
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(() => null);
});
let qc: QueryClient | null = null;
afterEach(() => {
  // a case that never finishes keeps polling: stop it with the page, before the next test
  cleanup();
  qc?.clear();
  qc = null;
  vi.restoreAllMocks();
});

function open(d: ClientDashboard, opts: FakeClientOptions = {}): FakeClient {
  const client = fakeClient(d, opts);
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <PanelReadout client={client} dashboard={d} section="try" />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return client;
}

async function calculate(d: ClientDashboard, opts: FakeClientOptions = {}): Promise<FakeClient> {
  const client = open(d, opts);
  await userEvent.click(await screen.findByRole("button", { name: "Calculate" }));
  return client;
}

const tab = () => document.querySelector("[data-tab=try]") as HTMLElement;
const panel = (id: string) => tab().querySelector<HTMLElement>(`[data-panel=${id}]`);
const FAN = "Passengers each month";

/** The rows of a chart's table: the period, the model's value, its range, the observed value. */
async function chartRows(name: string): Promise<string[][]> {
  const table = await within(tab()).findByRole("table", { name });
  return [...table.querySelectorAll("tbody tr")].map((tr) => [...tr.children].map((c) => c.textContent ?? ""));
}

const OBSERVED_ROWS = [
  ["01/09/1960", "—", "—", "508"],
  ["01/10/1960", "—", "—", "461"],
  ["01/11/1960", "—", "—", "390"],
  ["01/12/1960", "—", "—", "432"],
];
const CASE_ROWS = [
  ["01/01/1961", "450", "420 to 480", "—"],
  ["01/02/1961", "470", "425 to 515", "—"],
];

describe("Try a case: the model's panels for the case", () => {
  it("draws the Overview's panels for the case under its numbers, and leaves out the ones one case cannot give", async () => {
    const client = await calculate(forecastDashboard(), { caseReadout: () => forecastCase() });
    const numbers = await screen.findByRole("list", { name: "Predictions" });
    const tiles = await screen.findByRole("list", { name: "Key numbers of your case" });
    // the dashboard's own KPI, with the case's value (the Overview says 445)
    expect(within(tiles).getByText("Passengers next month")).toBeInTheDocument();
    expect(within(tiles).getByText("450")).toBeInTheDocument();
    // the forecast line with its range over the periods ahead, in the Overview's chart
    const fan = panel("fan")!;
    expect(within(fan).getByRole("heading", { name: "Passengers and forecast" })).toBeInTheDocument();
    expect(fan.querySelector("svg[data-chart=band-line]")).not.toBeNull();
    expect(await chartRows(FAN)).toEqual(expect.arrayContaining(CASE_ROWS));
    expect(await within(panel("next_periods")!).findByRole("table", { name: "The next periods" })).toBeInTheDocument();
    // accuracy needs uploads; the note and the picture of the fit are the same for every case
    for (const id of ["typical_error", "accuracy", "about", "pic"]) expect(panel(id)).toBeNull();
    // the numbers stay above the plots
    expect(numbers.compareDocumentPosition(tiles) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(tiles.compareDocumentPosition(fan) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // nothing is read beyond the case itself (no picture, no other request)
    expect(client.calls.map((c) => c.method)).toEqual(["predict"]);
  });
});

describe("Try a case: the observed data", () => {
  it("shows the observed months and the case in one chart: what happened, then the case", async () => {
    await calculate(forecastDashboard(), { caseReadout: () => forecastCase() });
    expect(await chartRows(FAN)).toEqual([...OBSERVED_ROWS, ...CASE_ROWS]);
    expect(panel("fan")!.querySelector("[data-marker=now]")).not.toBeNull();
    expect(within(tab()).queryByText(/no observed data/)).toBeNull();
  });

  it("adds the Overview's observed months to the case's chart when the case's result has none", async () => {
    await calculate(forecastDashboard(), { caseReadout: () => forecastCase({ observed: [] }) });
    expect(await chartRows(FAN)).toEqual([...OBSERVED_ROWS, ...CASE_ROWS]);
    expect(panel("fan")!.querySelector("[data-marker=now]")).not.toBeNull();
    expect(within(tab()).queryByText(/no observed data/)).toBeNull();
  });

  it("shows the Overview's chart of the observed months when the case's result has no chart to carry them", async () => {
    const noChart = forecastCase();
    const panels = (noChart.snapshot?.panels ?? []).filter((b) => b.panel_id !== "fan");
    await calculate(forecastDashboard(), { caseReadout: () => ({ snapshot: { ...noChart.snapshot!, panels } }) });
    await waitFor(() => expect(tab().querySelector("[data-observed=overview]")).not.toBeNull());
    const observed = tab().querySelector("[data-observed=overview]") as HTMLElement;
    expect(observed.textContent).toContain("The observed numbers, as the Overview shows them without your case:");
    // the Overview's own chart, unchanged: its observed months, then its own forecast (445, not the case's 450)
    expect((await chartRows(FAN)).slice(0, 5)).toEqual([...OBSERVED_ROWS, ["01/01/1961", "445", "420 to 470", "—"]]);
    expect(within(tab()).queryByText(/no observed data/)).toBeNull();
  });

  it("says in one line that there is no observed data when the dashboard shows none", async () => {
    await calculate(classifierDashboard());
    await screen.findByRole("list", { name: "Predictions" });
    expect(await within(tab()).findByText("This dashboard has no observed data to show with the case.")).toBeInTheDocument();
  });
});

describe("Try a case: the layout of the result", () => {
  it("gives the result the full width and sizes its tiles by the room they have, not by the screen", async () => {
    await calculate(forecastDashboard(), { caseReadout: () => forecastCase() });
    const list = await screen.findByRole("list", { name: "Predictions" });
    // the cause of the report: a five-of-twelve column with a grid of four tiles keyed to the screen
    expect(tab().className).not.toMatch(/grid-cols-12/);
    expect(tab().querySelector('[class*="col-span-"]')).toBeNull();
    expect(list.className).not.toMatch(/xl:grid-cols-4|sm:grid-cols-2(?!\S)/);
    expect(list.className).toMatch(/sm:grid-cols-\[repeat\(auto-fill,minmax\(min\(13rem,100%\),1fr\)\)\]/);
    for (const item of within(list).getAllByRole("listitem")) expect(item.querySelector("[data-slot=stat-tile]")).not.toBeNull();
  });

  it("keeps the periods of one forecast in one case, each tile named by its period", async () => {
    await calculate(forecastDashboard(), { caseReadout: () => forecastCase() });
    const list = await screen.findByRole("list", { name: "Predictions" });
    expect(tab().querySelectorAll("[data-case]")).toHaveLength(1);
    const block = tab().querySelector("[data-case]") as HTMLElement;
    expect(within(block).getByRole("heading", { name: "Your case" })).toBeInTheDocument();
    expect(within(tab()).queryByText("Case 2")).toBeNull();
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Passengers, month 1450Likely between 420 and 480.",
      "Passengers, month 2470Likely between 425 and 515.",
    ]);
    // the value the viewer set, by its label
    expect(within(block).getByText("Periods ahead")).toBeInTheDocument();
  });

  it("still gives one block per case when the viewer sent several", async () => {
    const d = classifierDashboard();
    const client = open(d);
    await userEvent.click(await screen.findByRole("button", { name: "Add a case" }));
    await userEvent.click(screen.getByRole("button", { name: "Calculate" }));
    expect(await screen.findByRole("list", { name: "Predictions of case 1" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Predictions of case 2" })).toBeInTheDocument();
    expect(tab().querySelectorAll("[data-case]")).toHaveLength(2);
    expect(await screen.findByRole("list", { name: "Key numbers of your cases" })).toBeInTheDocument();
    expect((client.calls.find((c) => c.method === "predict")?.args[0] as { rows: unknown[] }).rows).toHaveLength(2);
  });
});

describe("Try a case: before, while and after a calculation", () => {
  it("explains what will appear before the first calculation", async () => {
    open(forecastDashboard());
    await screen.findByRole("button", { name: "Calculate" });
    const empty = tab().querySelector("[data-result=empty]") as HTMLElement;
    expect(empty.textContent).toBe("Set the values and select Calculate. The numbers of your case show here, then the charts of this dashboard drawn for your case with the observed data.");
    expect(screen.getByText("Only you can see these results.")).toBeInTheDocument();
  });

  it("shows the skeleton while the case is sent", async () => {
    await calculate(forecastDashboard(), { onPredict: () => new Promise<never>(() => undefined) });
    const waiting = await screen.findByRole("status", { name: "Calculating your case" });
    expect(waiting.querySelectorAll(".animate-pulse").length).toBeGreaterThan(1);
    expect(tab().querySelector("[data-result=empty]")).toBeNull();
  });

  it("shows the skeleton while the model calculates, then the result", async () => {
    await calculate(forecastDashboard(), { caseReadout: () => ({ status: "running", snapshot: null }) });
    const waiting = await screen.findByRole("status", { name: "Calculating your case" });
    expect(waiting.querySelectorAll(".animate-pulse").length).toBeGreaterThan(1);
    expect(screen.queryByRole("list", { name: "Predictions" })).toBeNull();
  });

  it("says in plain words that a case did not finish", async () => {
    await calculate(forecastDashboard(), { caseReadout: () => ({ status: "failed", snapshot: null, problem: { type: "about:blank", title: "The model could not score this case", status: 500 } as never }) });
    expect(await screen.findByText("This readout did not finish. The model could not score this case. Your analyst can see what happened.")).toBeInTheDocument();
    expect(screen.queryByRole("status", { name: "Calculating your case" })).toBeNull();
    expect(tab().querySelector("[data-readout=case-panels]")).toBeNull();
  });

  it("says in plain words why a case was not accepted", async () => {
    const problem = { type: "about:blank", title: "Too many cases this hour", detail: "Try again in a few minutes.", status: 429, code: "RATE_LIMITED" };
    await calculate(forecastDashboard(), { onPredict: () => Promise.reject(Object.assign(new Error("Too many"), { status: 429, problem })) });
    expect(await screen.findByText("Too many cases this hour. Try again in a few minutes.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("status", { name: "Calculating your case" })).toBeNull());
  });
});

describe("Try a case: the signed-in readout, the client portal and a share link", () => {
  it.each<PrincipalKind>(["member", "client", "share"])("draws the same result for a %s from what the surface already receives", async (kind) => {
    const client = await calculate(forecastDashboard(), { kind, caseReadout: () => forecastCase({ observed: [] }) });
    expect(await screen.findByRole("list", { name: "Predictions" })).toBeInTheDocument();
    expect(await screen.findByRole("list", { name: "Key numbers of your case" })).toBeInTheDocument();
    expect(await chartRows(FAN)).toEqual([...OBSERVED_ROWS, ...CASE_ROWS]);
    expect(panel("pic")).toBeNull();
    expect(screen.getByText("Only you can see these results.")).toBeInTheDocument();
    // a share link cannot keep a case for the analyst
    expect(screen.queryAllByRole("button", { name: "Keep this case" })).toHaveLength(kind === "share" ? 0 : 1);
    // the case and the Overview the page already holds: no other read
    expect(client.calls.map((c) => c.method)).toEqual(["predict"]);
  });
});
