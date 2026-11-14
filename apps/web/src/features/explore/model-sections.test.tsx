/**
 * The diagnostics page shows what each kind of fit recorded (v0.22): the summary tables a fit
 * writes (training history, time in each hidden state) next to the convergence statistics, and
 * nothing new for a fit that recorded none.
 */
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DiagnosticsSection, ResidualsSection, summaryTables } from "./model-sections";
import type { ModelDiagnosticsView, ResidualDiagnosticsView, StatTestResult } from "./views";

const row = (table: string, title: string, label: string, values: Record<string, number | null>) => ({ kind: "summary_row", table, title_plain: title, label, values });

const BASE: ModelDiagnosticsView = {
  format: "mapi.model-explorer.diagnostics/v1",
  inference: "custom",
  stats: { holdout_accuracy: 0.8, n_classes: 3 },
  items: [{ code: "QUANTILE_CROSSING", severity: "info", message_plain: "Some quantiles crossed." }],
  warnings_plain: [],
  caption_plain: "Shows if the fit finished correctly, and its accuracy on held-out data.",
};

const WITH_TABLES: ModelDiagnosticsView = {
  ...BASE,
  items: [
    ...(BASE.items ?? []),
    row("training", "Training history", "loss (split=train)", { steps: 40, first: 1.9, last: 0.14, best: 0.14, best_step: 40 }),
    row("training", "Training history", "loss (split=val)", { steps: 40, first: 2.1, last: 0.83, best: 0.46, best_step: 26 }),
    row("states", "Time in each hidden state", "calm", { share: 0.667, mean_probability: 0.667 }),
    row("states", "Time in each hidden state", "busy", { share: 0.333, mean_probability: 0.333 }),
  ],
  warnings_plain: ["The validation loss (loss (split=val)) was lowest at step 26 and increased after that. More training did not help on new data."],
};

describe("the diagnostics a fit recorded", () => {
  it("groups the summary rows into one table per title, in the order of the view", () => {
    const tables = summaryTables(WITH_TABLES.items ?? []);
    expect(tables.map((t) => [t.title, t.columns, t.rows.map((r) => r.label)])).toEqual([
      ["Training history", ["steps", "first", "last", "best", "best_step"], ["loss (split=train)", "loss (split=val)"]],
      ["Time in each hidden state", ["share", "mean_probability"], ["calm", "busy"]],
    ]);
    // Rows that are not a summary row, or that have no label or values, are left out.
    expect(summaryTables([{ code: "X" }, { kind: "summary_row", table: "t", title_plain: "T" }, { kind: "fit_stats", aic: 1 }])).toEqual([]);
  });

  it("shows the tables with readable column names, and the plain warning", () => {
    render(<DiagnosticsSection view={WITH_TABLES} expert />);
    const training = screen.getByRole("table", { name: "Training history" });
    expect(within(training).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["", "Steps", "First", "Last", "Best", "Best step"]);
    const val = within(training).getByText("loss (split=val)").closest("tr")!;
    expect(within(val).getAllByRole("cell").map((c) => c.textContent)).toEqual(["loss (split=val)", "40", "2.1", "0.83", "0.46", "26"]);
    const states = screen.getByRole("table", { name: "Time in each hidden state" });
    expect(within(states).getByText("calm").closest("tr")).toHaveTextContent("66.7%");
    expect(screen.getByRole("list", { name: "Warnings" })).toHaveTextContent("lowest at step 26");
    // The summary rows are not listed as notes of the fit.
    expect(within(screen.getByRole("list", { name: "Fit diagnostics" })).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByText(/The fit gave 1 note\./)).toBeInTheDocument();
  });

  it("adds no table for a fit that recorded none", () => {
    render(<DiagnosticsSection view={BASE} expert />);
    expect(screen.queryByRole("table", { name: "Training history" })).toBeNull();
    expect(screen.queryByRole("table", { name: "Time in each hidden state" })).toBeNull();
    expect(screen.getByText("holdout_accuracy")).toBeInTheDocument();
    expect(screen.getByText("Inference: custom.")).toBeInTheDocument();
  });
});

const test = (name: string): StatTestResult => ({ test: name, var: "cases", status: "ok", reject: false, decision: "ok", verdict_plain: `${name} passed.`, null_plain: "", alpha: 0.05 });

const RESIDUALS: ResidualDiagnosticsView = {
  format: "mapi.model-explorer.residuals/v1",
  series: [{ var: "cases", facet: {}, coords: ["a", "b", "c"], values: [0.2, -0.1, 0.05] }],
  acf: [{ var: "cases", facet: {}, lags: [1, 2], values: [0.1, -0.05], bound: 0.3 }],
  tests: [test("test.ljung_box"), test("test.jarque_bera")],
  caption_plain: "Shows the errors of the model over time.",
};

describe("the residuals of a model over rows", () => {
  const titles = (container: HTMLElement) => [...container.querySelectorAll("iframe")].map((f) => f.getAttribute("title"));

  it("keeps the time-series reading for a model over time", () => {
    const { container } = render(<ResidualsSection view={RESIDUALS} expert />);
    expect(titles(container)).toEqual(["Residuals over time", "Autocorrelation of the residuals"]);
    expect(screen.getByText(/with no runs and no trend/)).toBeInTheDocument();
  });

  it("does not speak of time when the rows have no order", () => {
    const rows: ResidualDiagnosticsView = { ...RESIDUALS, acf: [], tests: [test("test.jarque_bera"), test("test.breusch_pagan")], caption_plain: "Shows the error of the model for each district." };
    const { container } = render(<ResidualsSection view={rows} expert />);
    expect(titles(container)).toEqual(["Residuals of each row"]);
    expect(screen.queryByText(/with no runs and no trend/)).toBeNull();
    expect(screen.getByText("The errors must look like random noise around zero.")).toBeInTheDocument();
    expect(screen.getByText("Shows the error of the model for each district.")).toBeInTheDocument();
  });
});
