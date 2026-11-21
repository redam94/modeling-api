/**
 * The finish notice must not change how the run page behaves. The watcher follows a run with
 * `retry: false` (a refusal does not get better with a second request). When it shared the run
 * page's query, one failed poll put the page into its error state; without the watcher the
 * page retries and never shows the error. The watcher now reads through its own query.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { act, render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, beforeAll, beforeEach, expect, it } from "vitest";

import { qk, useRun } from "@/api/queries";
import type { Run } from "@/api/types";
import { runRunning } from "@/mocks/fixtures";
import { useScope } from "@/stores/scope";

import RunWatcher from "./run-watcher";
import { addTracked } from "./tracked";

const USER = "usr_local";
const SCOPE = "acme/growth";
let n = 0;
let failOn = new Set<number>();
const server = setupServer(
  http.get("*/v1/runs/:id", ({ params }) => {
    n += 1;
    if (failOn.has(n)) return HttpResponse.json({ type: "urn:mapi:error:INFRA_ERROR", title: "Unavailable", status: 503, code: "INFRA_ERROR" }, { status: 503 });
    return HttpResponse.json({ ...runRunning, id: String(params.id), kind: "fit", name: "Weekly sales", labels: {}, problem: null } as Run);
  }),
);
beforeAll(() => server.listen({ onUnhandledRequest: "bypass" }));
afterAll(() => server.close());
beforeEach(() => {
  localStorage.clear();
  n = 0;
  useScope.setState({ active: { tenantId: "acme", projectId: "growth" } });
});

/** `app.tsx`'s defaults (the retry rule copied), with a short delay so the probe is fast. */
const client = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        retryDelay: 5,
        retry: (count, err) => {
          const status = (err as { status?: number } | null)?.status ?? null;
          return !(status !== null && status < 500) && count < 2;
        },
      },
    },
  });

const pageStates: string[] = [];
function Page() {
  const run = useRun("run_a");
  pageStates.push(run.isError ? "ERROR" : run.isPending ? "pending" : "ok");
  // routes/run-detail.tsx:212-213
  if (run.isPending) return <p>loading</p>;
  if (run.isError) return <p>The app could not load this run</p>;
  return <p>page shows {run.data.state}</p>;
}

function mount(withWatcher: boolean, queryClient: QueryClient) {
  const root = createRootRoute({ component: () => (<>{withWatcher ? <RunWatcher pollMs={40} /> : null}<Page /></>) });
  const paths = ["/", "/runs/$runId", "/guided/$specId/$step", "/workflow-runs/$runId"];
  const router = createRouter({ routeTree: root.addChildren(paths.map((path) => createRoute({ getParentRoute: () => root, path }))), history: createMemoryHistory({ initialEntries: ["/"] }) });
  return render(<QueryClientProvider client={queryClient}><RouterProvider router={router as never} /></QueryClientProvider>);
}
const pause = (ms: number) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

it("without the watcher, one failed read of the run is tried again and the page never shows the error", async () => {
  pageStates.length = 0;
  failOn = new Set([3]);
  const qc = client();
  mount(false, qc);
  await screen.findByText("page shows running");
  for (let i = 0; i < 4; i += 1) {
    await act(() => qc.refetchQueries({ queryKey: qk.run(SCOPE, "run_a") }));
    await pause(30);
  }
  expect(n).toBeGreaterThanOrEqual(4);
  expect(pageStates).not.toContain("ERROR");
});

it("with the run followed by the finish notice, one failed poll does not put the run page in its error state", async () => {
  pageStates.length = 0;
  failOn = new Set([3]);
  addTracked(USER, { id: "run_a", scope: SCOPE, at: Date.now() - 1000 });
  mount(true, client());
  await screen.findByText("page shows running");
  await pause(400);
  expect(pageStates).not.toContain("ERROR");
});
