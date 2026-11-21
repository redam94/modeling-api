/**
 * v0.23 (S5): the signed-in shell loads the finish notice (a lazy chunk), so the user is told
 * on a page that is not the run's own page. A signed-out visitor does not get it.
 */
import { screen, waitFor, within } from "@testing-library/react";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { RUN_DONE, RUN_FAILED } from "@/mocks/fixtures";
import { createHandlers } from "@/mocks/handlers";
import { renderApp } from "@/test/render-app";

import { addTracked, readTracked } from "./tracked";

const ANA = "usr_01jaf3a9b8c7d6e5f4g3h2j1k0";
const server = setupServer(...createHandlers());

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
beforeEach(() => {
  localStorage.clear();
  server.resetHandlers(...createHandlers());
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

describe("the finish notice in the app shell", () => {
  it("tells the user on another page that a run finished and that a run failed, with links", async () => {
    addTracked(ANA, { id: RUN_DONE, scope: "acme/growth", at: Date.now() - 60_000 });
    addTracked(ANA, { id: RUN_FAILED, scope: "acme/growth", at: Date.now() - 50_000 });
    const { router } = renderApp("/datasets", "ana", { tenantId: "acme", projectId: "growth" });
    const region = await screen.findByRole("region", { name: "Finished runs" }, { timeout: 10_000 });
    await waitFor(() => expect(within(region).getAllByRole("status")).toHaveLength(2), { timeout: 10_000 });
    expect(router.state.location.pathname).toBe("/datasets");
    expect(region).toHaveTextContent("Your fit is finished.");
    expect(region).toHaveTextContent("Your fit did not finish.");
    expect(within(region).getByRole("link", { name: "See the result" })).toHaveAttribute("href", `/runs/${RUN_DONE}`);
    expect(within(region).getByRole("link", { name: "See what happened" })).toHaveAttribute("href", `/runs/${RUN_FAILED}`);
    expect(region.textContent).not.toMatch(/exit 137|RESOURCE_EXHAUSTED|MemoryError/);
    expect(readTracked(ANA)).toEqual([]);
  });

  it("does not follow a run that a different user of this browser started", async () => {
    addTracked("usr_someone_else", { id: RUN_DONE, scope: "acme/growth", at: Date.now() - 60_000 });
    renderApp("/datasets", "ana", { tenantId: "acme", projectId: "growth" });
    const region = await screen.findByRole("region", { name: "Finished runs" }, { timeout: 10_000 });
    await new Promise((r) => setTimeout(r, 300));
    expect(within(region).queryByRole("status")).toBeNull();
    expect(readTracked("usr_someone_else")).toHaveLength(1);
  });

  it("is not loaded for a visitor who is not signed in", async () => {
    renderApp("/datasets", "signed-out");
    await new Promise((r) => setTimeout(r, 600));
    expect(screen.queryByRole("region", { name: "Finished runs" })).toBeNull();
  });
});
