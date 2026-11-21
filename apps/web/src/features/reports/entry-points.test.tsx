/**
 * Report export through the app's own router (`router.tsx`) against the mock API: the Report
 * templates page has its route, the Model Explorer shows the Export report button, and Make
 * your own links to the templates page.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { createHandlers } from "@/mocks/handlers";
import * as fx from "@/mocks/fixtures";
import { renderApp } from "@/test/render-app";

const server = setupServer(...createHandlers());
beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
  Element.prototype.scrollIntoView ??= () => undefined;
});
afterEach(() => server.resetHandlers(...createHandlers()));
afterAll(() => server.close());

const GROWTH = { tenantId: "acme", projectId: "growth" };

describe("report export in the app", () => {
  it("opens the Report templates page at its route", async () => {
    renderApp("/library/report-templates", "ana", GROWTH);
    expect(await screen.findByRole("heading", { name: "Report templates", level: 1 }, { timeout: 8000 })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Brand deck" }, { timeout: 4000 })).toBeInTheDocument();
  });

  it("shows Export report in the Model Explorer and opens the dialog", async () => {
    renderApp(`/models/${fx.MODEL_ID}/versions/1/explore`, "ana", GROWTH);
    const button = await screen.findByRole("button", { name: "Export report" }, { timeout: 8000 });
    await userEvent.setup().click(button);
    expect(await screen.findByRole("dialog", { name: "Export report" }, { timeout: 8000 })).toBeInTheDocument();
  });

  it("links from Make your own to the Report templates page", async () => {
    const { router } = renderApp("/library", "ana", GROWTH);
    const link = await screen.findByRole("link", { name: "Manage report templates" }, { timeout: 8000 });
    expect(link).toHaveAttribute("href", "/library/report-templates");
    await userEvent.setup().click(link);
    expect(await screen.findByRole("heading", { name: "Report templates", level: 1 }, { timeout: 8000 })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/library/report-templates");
  });
});
