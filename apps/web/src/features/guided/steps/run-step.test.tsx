/**
 * v0.23 (S5): the Guided "Fit the model" step says why a fit did not finish and what to do
 * next in plain words. The server's code and text are behind "Details".
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import type { ReactNode } from "react";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import type { Run } from "@/api/types";
import { runFailed } from "@/mocks/fixtures";
import { createHandlers } from "@/mocks/handlers";

import type { GuidedSession } from "../use-session";
import { RunStep } from "./run-step";

const server = setupServer(...createHandlers());

beforeAll(() => server.listen({ onUnhandledRequest: "bypass" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function session(fit: Run | null): GuidedSession {
  return {
    spec: { id: "spc_guided" },
    latest: { revision: 1 },
    template: { id: "marketing-mix", tasks: [] },
    dataset: null,
    datasetVersion: { status: "ready" },
    fits: fit ? [fit] : [],
    currentFit: fit,
    lastGoodFit: null,
    modelVersion: null,
    advanced: [],
  } as unknown as GuidedSession;
}

/** The step inside a router and a query client (its links and its run queries need both). */
async function renderStep(ui: ReactNode) {
  const root = createRootRoute({ component: () => <>{ui}</> });
  const paths = ["/", "/runs/$runId", "/guided/$specId/$step", "/usage", "/members"];
  const router = createRouter({ routeTree: root.addChildren(paths.map((path) => createRoute({ getParentRoute: () => root, path }))), history: createMemoryHistory({ initialEntries: ["/"] }) });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  );
  return screen.findByText("Technical details");
}

describe("Guided run step: a fit that did not finish (v0.23)", () => {
  it("gives a plain reason and a next step, and keeps the server's text behind Details", async () => {
    await renderStep(<RunStep session={session(runFailed)} />);
    expect(screen.getByRole("heading", { name: "The fit did not finish" })).toBeInTheDocument();
    const reason = screen.getByTestId("fit-problem");
    expect(within(reason).getByText("The work was too large for the resource class that it ran on.")).toBeInTheDocument();
    expect(within(reason).getByText("Try again with a larger resource class, or use less data, fewer draws or fewer chains.")).toBeInTheDocument();
    const details = within(reason).getByText("Details").closest("details")!;
    expect(details.open).toBe(false);
    expect(within(details).getByText("RESOURCE_EXHAUSTED")).toBeInTheDocument();
    expect(within(details).getByText("Run exhausted its resources")).toBeInTheDocument();
    expect(within(details).getByText("the worker was killed (exit 137); retry at class L")).toBeInTheDocument();
    // outside Details: no code and nothing of the server's own text
    const outside = reason.textContent.replace(details.textContent, "");
    expect(outside).not.toContain("RESOURCE_EXHAUSTED");
    expect(outside).not.toContain("exit 137");
    // the way to try again is still there
    expect(screen.getByRole("button", { name: /Fit again/ })).toBeEnabled();
  });

  it("keeps the items of a rejected fit in Details, and does not point to a list that the step does not show", async () => {
    const rejected = {
      ...runFailed,
      id: "run_rejected_fit",
      state: "rejected",
      failure_class: null,
      problem: {
        type: "urn:mapi:error:SETTINGS_INVALID",
        title: "Settings do not match their schema",
        status: 422,
        code: "SETTINGS_INVALID",
        detail: "model.settings failed 1 check",
        errors: [{ code: "SETTINGS_INVALID", severity: "error", pointer: "/model/settings/draws", message: "'many' is not of type 'integer'" }],
      },
    } as Run;
    server.use(http.get("*/v1/runs/run_rejected_fit", () => HttpResponse.json(rejected)));
    await renderStep(<RunStep session={session(rejected)} />);
    const reason = screen.getByTestId("fit-problem");
    expect(within(reason).getByText("One or more settings do not fit what the model or the step accepts.")).toBeInTheDocument();
    expect(within(reason).getByText("Open Details to read what is not valid. Correct it, then try again.")).toBeInTheDocument();
    expect(reason.textContent).not.toContain("list below");
    const details = within(reason).getByText("Details").closest("details")!;
    expect(within(details).getByText("/model/settings/draws")).toBeInTheDocument();
    expect(within(details).getByText("'many' is not of type 'integer'")).toBeInTheDocument();
    expect(within(details).getAllByText("SETTINGS_INVALID")).toHaveLength(2);
  });

  it("says that a cancelled fit was stopped, without an error", async () => {
    const cancelled = { ...runFailed, id: "run_cancelled_fit", state: "cancelled", failure_class: null, problem: null } as Run;
    server.use(http.get("*/v1/runs/run_cancelled_fit", () => HttpResponse.json(cancelled)));
    await renderStep(<RunStep session={session(cancelled)} />);
    expect(screen.getByRole("heading", { name: "The fit was stopped" })).toBeInTheDocument();
    expect(screen.getByText("The fit was cancelled before it finished. Start it again when you are ready.")).toBeInTheDocument();
    expect(screen.queryByText("Details")).toBeNull();
  });

  it("keeps the advice words for a fit that a quota stopped", async () => {
    const quota = { ...runFailed, id: "run_quota_fit", problem: { type: "urn:mapi:error:QUOTA_EXCEEDED", title: "Quota exceeded", status: 429, code: "QUOTA_EXCEEDED", detail: "tenant acme would exceed vcpu_seconds_per_day (3500 + 300 > 3600)" } } as Run;
    server.use(http.get("*/v1/runs/run_quota_fit", () => HttpResponse.json(quota)));
    await renderStep(<RunStep session={session(quota)} />);
    const reason = screen.getByTestId("fit-problem");
    expect(reason).toHaveTextContent("Today's compute budget is used up.");
    expect(reason).toHaveTextContent("Use a smaller resource class, fewer draws or chains, or a shorter horizon.");
    expect(within(within(reason).getByText("Details").closest("details")!).getByText("QUOTA_EXCEEDED")).toBeInTheDocument();
  });

  it("shows a refused start in plain words, with the server's text behind Details", async () => {
    server.use(
      http.post("*/v1/runs", () =>
        HttpResponse.json({ type: "urn:mapi:error:REF_UNRESOLVED", title: "A reference could not be resolved", status: 422, code: "REF_UNRESOLVED", detail: "dataset acme/growth/sales@3 does not exist" }, { status: 422 }),
      ),
    );
    await renderStepReady();
    await userEvent.click(screen.getByRole("button", { name: /Fit the model/ }));
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("The app cannot find an item that this uses")).toBeInTheDocument();
    expect(within(alert).getByText("Make sure that the name is correct and that the item is in this project.")).toBeInTheDocument();
    const details = within(alert).getByText("Details").closest("details")!;
    expect(details.open).toBe(false);
    expect(within(details).getByText("dataset acme/growth/sales@3 does not exist")).toBeInTheDocument();
    expect(within(details).getByText("REF_UNRESOLVED")).toBeInTheDocument();
  });
});

/** The step before a first fit (it has no run, so no "Technical details" link to wait for). */
async function renderStepReady() {
  const ui = <RunStep session={session(null)} />;
  const root = createRootRoute({ component: () => <>{ui}</> });
  const paths = ["/", "/runs/$runId", "/guided/$specId/$step"];
  const router = createRouter({ routeTree: root.addChildren(paths.map((path) => createRoute({ getParentRoute: () => root, path }))), history: createMemoryHistory({ initialEntries: ["/"] }) });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  );
  await screen.findByRole("heading", { name: "Ready to start" });
}
