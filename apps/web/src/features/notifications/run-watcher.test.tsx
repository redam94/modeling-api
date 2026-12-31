/**
 * v0.23 (S5): the app says when a run that this user started in this browser finishes, fails
 * or is cancelled, on whatever page the user is on.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { api, unwrap } from "@/api/client";
import { qk } from "@/api/queries";
import type { Run } from "@/api/types";
import { GUIDED_LABEL } from "@/features/guided/session";
import { runDone, runFailed, runRunning } from "@/mocks/fixtures";
import { useScope } from "@/stores/scope";

import RunWatcher, { finishLink, finishWords, GUIDED_RUN_LABEL, MAX_WATCHED } from "./run-watcher";
import { addTracked, offerSeen, readTracked } from "./tracked";

const USER = "usr_local"; // the workspace outside the gate (component tests)
const SCOPE = "acme/growth";
const POLL = 40;

/** What `GET /v1/runs/{id}` answers, by run id; a function is asked on every request. */
const answers = new Map<string, Run | (() => Run | Response)>();
const requests: string[] = [];

const server = setupServer(
  http.get("*/v1/runs/:id", ({ params, request }) => {
    const id = String(params.id);
    requests.push(`${id}@${request.headers.get("X-Mapi-Project") ?? "-"}`);
    const a = answers.get(id);
    if (!a) return HttpResponse.json({ type: "urn:mapi:error:NOT_FOUND", title: "Not found", status: 404, code: "NOT_FOUND" }, { status: 404 });
    const r = typeof a === "function" ? a() : a;
    return r instanceof Response ? r : HttpResponse.json(r);
  }),
);

beforeAll(() => server.listen({ onUnhandledRequest: "bypass" }));
afterAll(() => server.close());

class FakeNotification {
  static permission: NotificationPermission = "default";
  static shown: { title: string; options: NotificationOptions | undefined }[] = [];
  static requestPermission = vi.fn(async () => {
    FakeNotification.permission = "granted";
    return FakeNotification.permission;
  });
  onclick: (() => void) | null = null;
  constructor(title: string, options?: NotificationOptions) {
    FakeNotification.shown.push({ title, options });
  }
}

function setHidden(hidden: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });
}

beforeEach(() => {
  localStorage.clear();
  answers.clear();
  requests.length = 0;
  FakeNotification.permission = "default";
  FakeNotification.shown = [];
  FakeNotification.requestPermission.mockClear();
  vi.stubGlobal("Notification", FakeNotification);
  setHidden(false);
  useScope.setState({ active: { tenantId: "acme", projectId: "growth" } });
});
afterEach(() => {
  server.resetHandlers();
  vi.unstubAllGlobals();
});

const fit = (id: string, over: Partial<Run> = {}): Run => ({ ...runRunning, id, kind: "fit", name: null, labels: {}, problem: null, ...over });

function renderWatcher() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRootRoute({ component: () => <RunWatcher pollMs={POLL} /> });
  const paths = ["/", "/runs/$runId", "/guided/$specId/$step", "/workflow-runs/$runId"];
  const router = createRouter({ routeTree: root.addChildren(paths.map((path) => createRoute({ getParentRoute: () => root, path }))), history: createMemoryHistory({ initialEntries: ["/"] }) });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  );
  return { queryClient, router, ...view };
}

const region = () => screen.findByRole("region", { name: "Finished runs" });
const pause = (ms: number) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

describe("RunWatcher", () => {
  it("does not ask the API for anything when no run is tracked", async () => {
    renderWatcher();
    await region();
    await pause(POLL * 4);
    expect(requests).toEqual([]);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("says that a run from before a reload is finished, with a link to it, then stops", async () => {
    addTracked(USER, { id: "run_a", scope: SCOPE, at: Date.now() - 60_000 });
    let polls = 0;
    answers.set("run_a", () => {
      polls += 1;
      return fit("run_a", polls < 3 ? {} : { state: "succeeded", name: "Weekly sales" });
    });
    renderWatcher();
    const notice = await within(await region()).findByRole("status");
    expect(notice).toHaveTextContent('Your fit "Weekly sales" is finished.');
    expect(within(notice).getByRole("link", { name: "See the result" })).toHaveAttribute("href", "/runs/run_a");
    // tracking stops with the end of the run: nothing in storage, no more requests
    expect(readTracked(USER)).toEqual([]);
    const seen = requests.length;
    expect(seen).toBe(3);
    await pause(POLL * 4);
    expect(requests.length).toBe(seen);
    expect(requests.every((r) => r === "run_a@-" || r === `run_a@${SCOPE}`)).toBe(true);
  });

  it("says that a run failed or was stopped, without the server's detail", async () => {
    addTracked(USER, { id: "run_f", scope: SCOPE, at: Date.now() - 1000 });
    addTracked(USER, { id: "run_c", scope: SCOPE, at: Date.now() - 900 });
    answers.set("run_f", { ...runFailed, id: "run_f", kind: "fit", name: null });
    answers.set("run_c", fit("run_c", { state: "cancelled", kind: "score" }));
    renderWatcher();
    const box = await region();
    await waitFor(() => expect(within(box).getAllByRole("status")).toHaveLength(2));
    const texts = within(box).getAllByRole("status").map((n) => n.textContent ?? "");
    expect(texts.some((t) => t.includes("Your fit did not finish."))).toBe(true);
    expect(texts.some((t) => t.includes("Your scoring run was stopped."))).toBe(true);
    // the kind of work and the outcome only: nothing of the problem
    expect(texts.join(" ")).not.toMatch(/exit 137|RESOURCE_EXHAUSTED|MemoryError|3\.2 GiB/);
    expect(within(box).getAllByRole("link", { name: "See what happened" }).map((a) => a.getAttribute("href")).sort()).toEqual(["/runs/run_c", "/runs/run_f"]);
  });

  it("links a Guided fit to its analysis and a workflow run to its monitor", async () => {
    addTracked(USER, { id: "run_g", scope: SCOPE, at: Date.now() - 1000 });
    addTracked(USER, { id: "run_w", scope: SCOPE, at: Date.now() - 900 });
    answers.set("run_g", fit("run_g", { state: "succeeded", spec_id: "spc_1", labels: { [GUIDED_LABEL]: "marketing-mix" } }));
    answers.set("run_w", fit("run_w", { state: "succeeded", kind: "workflow" }));
    renderWatcher();
    const box = await region();
    await waitFor(() => expect(within(box).getAllByRole("status")).toHaveLength(2));
    expect(within(box).getByRole("link", { name: "See the results" })).toHaveAttribute("href", "/guided/spc_1/report");
    expect(within(box).getByRole("link", { name: "Open the workflow run" })).toHaveAttribute("href", "/workflow-runs/run_w");
    expect(box).toHaveTextContent("Your workflow run is finished.");
    expect(GUIDED_RUN_LABEL).toBe(GUIDED_LABEL);
  });

  it("never follows a run of another project or of another user", async () => {
    addTracked(USER, { id: "run_other_project", scope: "acme/brand", at: Date.now() - 1000 });
    addTracked("usr_other", { id: "run_other_user", scope: SCOPE, at: Date.now() - 1000 });
    answers.set("run_other_project", fit("run_other_project", { state: "succeeded" }));
    answers.set("run_other_user", fit("run_other_user", { state: "succeeded" }));
    renderWatcher();
    await region();
    await pause(POLL * 4);
    expect(requests).toEqual([]);
    expect(screen.queryByRole("status")).toBeNull();
    // the other project's run waits for the user to go back to that project
    expect(readTracked(USER).map((e) => e.id)).toEqual(["run_other_project"]);
    expect(readTracked("usr_other").map((e) => e.id)).toEqual(["run_other_user"]);
  });

  it("drops a run that is gone or that the user cannot see now, without a notice", async () => {
    addTracked(USER, { id: "run_gone", scope: SCOPE, at: Date.now() - 1000 });
    renderWatcher();
    await region();
    await waitFor(() => expect(readTracked(USER)).toEqual([]));
    const seen = requests.length;
    await pause(POLL * 4);
    expect(requests.length).toBe(seen);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("follows the newest runs only, so many runs do not use up the request limit", async () => {
    for (let i = 0; i < MAX_WATCHED + 3; i += 1) {
      addTracked(USER, { id: `run_${i}`, scope: SCOPE, at: Date.now() - 10_000 + i });
      answers.set(`run_${i}`, fit(`run_${i}`));
    }
    renderWatcher();
    await region();
    await pause(POLL * 2);
    expect(new Set(requests.map((r) => r.split("@")[0])).size).toBe(MAX_WATCHED);
    expect(requests.some((r) => r.startsWith("run_0@"))).toBe(false);
  });

  it("registers a run when the API client starts one, and not when it cancels one", async () => {
    server.use(
      http.post("*/v1/runs", () => HttpResponse.json(fit("run_new", { state: "queued" }), { status: 201 })),
      http.post("*/v1/runs/:id", () => HttpResponse.json(fit("run_cancelled", { state: "cancelling" }), { status: 202 })),
    );
    answers.set("run_new", fit("run_new", { state: "succeeded" }));
    answers.set("run_cancelled", fit("run_cancelled", { state: "cancelled" }));
    renderWatcher();
    await region();
    await act(async () => {
      await unwrap(api.POST("/v1/runs/{run_id}:cancel", { params: { path: { run_id: "run_cancelled" } } }));
    });
    expect(readTracked(USER)).toEqual([]);
    await act(async () => {
      await unwrap(api.POST("/v1/runs", { params: { header: { "Idempotency-Key": "k1" } }, headers: { "X-Mapi-Project": SCOPE }, body: { kind: "fit", spec_id: "spc_1", revision: 1 } as never }));
    });
    expect(await within(await region()).findByText("Your fit is finished.")).toBeInTheDocument();
    expect(requests.some((r) => r.startsWith("run_cancelled@"))).toBe(false);
  });

  it("does not take a run that is resumed for finished because of its old state in the cache", async () => {
    const { queryClient } = renderWatcher();
    await region();
    // the page showed the partial run before the user resumed it
    queryClient.setQueryData(qk.run(SCOPE, "run_p"), fit("run_p", { state: "partial" }), { updatedAt: Date.now() - 5000 });
    let state: Run["state"] = "running";
    answers.set("run_p", () => fit("run_p", { state }));
    server.use(http.post("*/v1/runs/:id", () => HttpResponse.json(fit("run_p", { state: "queued" }), { status: 202 })));
    await act(async () => {
      await unwrap(api.POST("/v1/runs/{run_id}:resume", { params: { path: { run_id: "run_p" } }, headers: { "X-Mapi-Project": SCOPE } }));
    });
    await pause(POLL * 3);
    expect(screen.queryByRole("status")).toBeNull();
    expect(readTracked(USER).map((e) => e.id)).toEqual(["run_p"]);
    state = "succeeded";
    expect(await within(await region()).findByText("Your fit is finished.")).toBeInTheDocument();
  });

  it("removes a notice when the user dismisses it", async () => {
    addTracked(USER, { id: "run_a", scope: SCOPE, at: Date.now() - 1000 });
    answers.set("run_a", fit("run_a", { state: "succeeded" }));
    renderWatcher();
    const notice = await within(await region()).findByRole("status");
    await userEvent.click(within(notice).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("RunWatcher: browser notifications", () => {
  it("does not ask for permission and does not offer anything when the page loads", async () => {
    addTracked(USER, { id: "run_a", scope: SCOPE, at: Date.now() - 1000 });
    answers.set("run_a", fit("run_a"));
    renderWatcher();
    await region();
    await pause(POLL * 2);
    expect(FakeNotification.requestPermission).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Turn on browser notifications" })).toBeNull();
    expect(offerSeen()).toBe(false);
  });

  it("offers the opt-in one time, after the user starts a run, and asks the browser only after a click", async () => {
    server.use(http.post("*/v1/runs", () => HttpResponse.json(fit("run_new", { state: "queued" }), { status: 201 })));
    answers.set("run_new", fit("run_new"));
    const start = () =>
      act(async () => {
        await unwrap(api.POST("/v1/runs", { params: { header: { "Idempotency-Key": "k" } }, headers: { "X-Mapi-Project": SCOPE }, body: { kind: "fit" } as never }));
      });
    const first = renderWatcher();
    await region();
    await start();
    const button = await screen.findByRole("button", { name: "Turn on browser notifications" });
    expect(FakeNotification.requestPermission).not.toHaveBeenCalled();
    expect(offerSeen()).toBe(true);
    await userEvent.click(button);
    expect(FakeNotification.requestPermission).toHaveBeenCalledOnce();
    expect(await screen.findByText("Browser notifications are on.")).toBeInTheDocument();
    first.unmount();
    // a later run, also after a reload: the offer is not made a second time
    FakeNotification.permission = "default";
    renderWatcher();
    await region();
    await start();
    await pause(POLL * 2);
    expect(screen.queryByRole("button", { name: "Turn on browser notifications" })).toBeNull();
  });

  it("lets the user say no, and then works without browser notifications", async () => {
    server.use(http.post("*/v1/runs", () => HttpResponse.json(fit("run_new", { state: "queued" }), { status: 201 })));
    let state: Run["state"] = "running";
    answers.set("run_new", () => fit("run_new", { state }));
    renderWatcher();
    await region();
    await act(async () => {
      await unwrap(api.POST("/v1/runs", { params: { header: { "Idempotency-Key": "k" } }, headers: { "X-Mapi-Project": SCOPE }, body: { kind: "fit" } as never }));
    });
    await userEvent.click(await screen.findByRole("button", { name: "No, thank you" }));
    expect(screen.queryByRole("button", { name: "Turn on browser notifications" })).toBeNull();
    expect(FakeNotification.requestPermission).not.toHaveBeenCalled();
    setHidden(true);
    state = "succeeded";
    expect(await within(await region()).findByText("Your fit is finished.")).toBeInTheDocument();
    expect(FakeNotification.shown).toEqual([]);
  });

  it("keeps looking while the tab is in the background, and sends a browser notification when the user turned them on", async () => {
    FakeNotification.permission = "granted";
    setHidden(true);
    addTracked(USER, { id: "run_a", scope: SCOPE, at: Date.now() - 1000 });
    let polls = 0;
    answers.set("run_a", () => {
      polls += 1;
      return polls < 3 ? fit("run_a") : { ...runFailed, id: "run_a", kind: "fit", name: "Q3 plan" };
    });
    renderWatcher();
    await waitFor(() => expect(FakeNotification.shown).toHaveLength(1));
    expect(polls).toBe(3); // the interval kept running with the document hidden
    expect(FakeNotification.shown[0]!.title).toBe('Your fit "Q3 plan" did not finish.');
    // the kind of work, its name and its outcome: no values, no detail of the problem
    expect(JSON.stringify(FakeNotification.shown[0])).not.toMatch(/exit 137|RESOURCE_EXHAUSTED|MemoryError|GiB/);
    // the notice is in the app too, for when the user comes back
    expect(await within(await region()).findByText('Your fit "Q3 plan" did not finish.')).toBeInTheDocument();
  });

  it("sends no browser notification while the user looks at the app, or without permission", async () => {
    FakeNotification.permission = "granted";
    addTracked(USER, { id: "run_a", scope: SCOPE, at: Date.now() - 1000 });
    answers.set("run_a", fit("run_a", { state: "succeeded" }));
    const first = renderWatcher();
    expect(await within(await region()).findByText("Your fit is finished.")).toBeInTheDocument();
    expect(FakeNotification.shown).toEqual([]);
    first.unmount();
    FakeNotification.permission = "default";
    setHidden(true);
    addTracked(USER, { id: "run_b", scope: SCOPE, at: Date.now() - 1000 });
    answers.set("run_b", fit("run_b", { state: "succeeded" }));
    renderWatcher();
    expect(await within(await region()).findByText("Your fit is finished.")).toBeInTheDocument();
    expect(FakeNotification.shown).toEqual([]);
  });
});

describe("finishWords and finishLink", () => {
  it("names the kind of work, its name and its outcome, and nothing else", () => {
    expect(finishWords(fit("r", { state: "succeeded" }))).toBe("Your fit is finished.");
    expect(finishWords(fit("r", { state: "partial", name: "Geo test" }))).toBe('Your fit "Geo test" stopped before the end. You can continue it.');
    expect(finishWords(fit("r", { state: "rejected", kind: "backtest" }))).toBe("Your backtest did not start.");
    expect(finishWords(fit("r", { state: "failed", kind: "plugin_describe" }))).toBe("Your run did not finish.");
    expect(finishWords({ ...runDone, name: "x".repeat(200) }).length).toBeLessThan(140);
  });

  it("links a Guided fit that did not finish to the step that can start it again", () => {
    expect(finishLink(fit("r", { state: "failed", spec_id: "spc_1", labels: { [GUIDED_LABEL]: "t" } }))).toEqual({ kind: "guided", specId: "spc_1", step: "run", label: "Open the analysis" });
    expect(finishLink(fit("r", { state: "succeeded", labels: { [GUIDED_LABEL]: "t" }, spec_id: null }))).toEqual({ kind: "run", runId: "r", label: "See the result" });
  });
});
