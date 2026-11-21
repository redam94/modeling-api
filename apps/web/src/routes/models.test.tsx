/**
 * v0.23 (S5): the model version page explains its metric and diagnostic names. A known name
 * gets a help button with the plain definition; a name without one shows as before.
 */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { createHandlers } from "@/mocks/handlers";
import { MODEL_ID, modelVersion } from "@/mocks/fixtures";
import { renderApp } from "@/test/render-app";

const server = setupServer(...createHandlers());

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
beforeEach(() => server.resetHandlers(...createHandlers()));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

/** The card (the element with the card slot) whose title is `title`. */
async function card(title: string): Promise<HTMLElement> {
  const heading = await screen.findByRole("heading", { level: 2, name: title }, { timeout: 10_000 });
  return heading.closest("[data-slot=card]") as HTMLElement;
}

describe("Model version page: help on metric names (v0.23)", () => {
  it("explains the holdout metrics, and leaves a name without a definition as it was", async () => {
    server.use(
      http.get("*/v1/models/:id/versions/:v", () => HttpResponse.json({ ...modelVersion, metrics: { ...modelVersion.metrics, my_custom_metric: 3 } })),
    );
    const user = userEvent.setup();
    renderApp(`/models/${MODEL_ID}/versions/1`);
    const metrics = within(await card("Metrics"));
    // the raw keys stay as they were
    expect(metrics.getByText("mape")).toBeInTheDocument();
    expect(metrics.getByText("coverage_90")).toBeInTheDocument();
    expect(metrics.getByText("my_custom_metric")).toBeInTheDocument();
    expect(metrics.getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["What does MAPE mean?", "What does Coverage of the 90% range mean?"]);
    await user.click(metrics.getByRole("button", { name: "What does MAPE mean?" }));
    expect(metrics.getByRole("note")).toHaveTextContent("The average size of the error, as a percentage of the actual number. Lower is better.");
  });

  it("explains the rows of the Capabilities card", async () => {
    const user = userEvent.setup();
    renderApp(`/models/${MODEL_ID}/versions/1`);
    const caps = within(await card("Capabilities"));
    for (const row of ["Score modes", "Representation", "Contributions", "Owns", "Deterministic"]) {
      expect(caps.getByText(row)).toBeInTheDocument();
      expect(caps.getByRole("button", { name: `What does ${row} mean?` })).toBeInTheDocument();
    }
    await user.click(caps.getByRole("button", { name: "What does Owns mean?" }));
    expect(caps.getByRole("note")).toHaveTextContent("The steps that the model does itself");
  });

  it("explains the metric of a scorecard item and of a diagnostic", async () => {
    const user = userEvent.setup();
    renderApp(`/models/${MODEL_ID}/versions/1`);
    const scorecard = within(await card("Scorecard"));
    expect(scorecard.getByRole("button", { name: "What does R-hat mean?" })).toBeInTheDocument();
    expect(scorecard.getByRole("button", { name: "What does MAPE mean?" })).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /Diagnostics/ }));
    const table = within(await screen.findByRole("table", { name: "Diagnostics" }));
    expect(table.getByRole("button", { name: "What does R-hat mean?" })).toBeInTheDocument();
    await user.click(table.getByRole("button", { name: "What does Effective sample size (bulk) mean?" }));
    expect(table.getByRole("note")).toHaveTextContent("The number of independent draws that the fit is worth.");
  });
});
