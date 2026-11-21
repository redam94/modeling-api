/**
 * The signed-in shell in v0.24: the assistant's button and panel, and what the shell leaves
 * running when it is gone.
 *
 * Teardown. When a test file ends, vitest removes jsdom's `window`; react-dom reads
 * `window.event` for every update, so an update that starts later throws `ReferenceError:
 * window is not defined` in a file that passed (v0.23 L23, L25). `watchUpdates` makes such an
 * update visible while `window` is still there. Two causes were found, and each test of them
 * fails on the v0.23 shell:
 *
 * - a page that still loads when the shell leaves: the router finishes the load later and asks
 *   its own `Transitioner` (gone with the shell) for a React transition. This is the stack of
 *   the intermittent error;
 * - the answer of a started run that the finish notice reads after the shell left.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { api } from "@/api/client";
import { env } from "@/env";
import { settle, watchUpdates } from "@/features/assistant/test-harness";
import { readTracked } from "@/features/notifications/tracked";
import { runRunning } from "@/mocks/fixtures";
import { createHandlers } from "@/mocks/handlers";
import { MOCK_GUIDED_LOCK_KEY } from "@/mocks/tenancy";
import { useAssistant } from "@/stores/assistant-context";
import { renderApp, type Persona } from "@/test/render-app";

const ANA = "usr_01jaf3a9b8c7d6e5f4g3h2j1k0";
const GROWTH = { tenantId: "acme", projectId: "growth" };
const server = setupServer(...createHandlers());
const T = { timeout: 10_000 };

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
beforeEach(() => {
  localStorage.setItem("mapi.noTour", "1");
  useAssistant.setState({ open: false, size: "normal", entries: [], clearedToken: null, request: null });
  server.resetHandlers(...createHandlers());
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

type View = ReturnType<typeof renderApp>;

/** The shell is there and nothing is on its way: no request, no page that still loads. */
async function quiet(view: View): Promise<void> {
  await screen.findByRole("navigation", { name: "Primary" }, T);
  await waitFor(() => {
    expect(view.queryClient.isFetching()).toBe(0);
    expect(view.router.state.status).toBe("idle");
  }, T);
  await settle();
}

/** The first frames of each update that started, without the long paths. */
const frames = (hits: string[]) => hits.map((h) => h.split("\n").slice(2, 7).map((l) => l.trim().replace(/\(.*node_modules\//, "(")).join(" < "));

describe("what the shell leaves running when it is gone", () => {
  it("a page that still loads when the shell leaves makes no update when it arrives", async () => {
    const view = renderApp("/datasets", "ana", GROWTH);
    await quiet(view);
    // a page whose chunk is not loaded yet: the router is still at work when the shell leaves
    void view.router.navigate({ to: "/usage" }).catch(() => undefined);
    const watch = watchUpdates();
    view.unmount();
    await settle(900);
    watch.stop();
    // React's own work for the unmount is not the router's: only an update that the router asked for counts
    expect(watch.hits.filter((h) => /Transitioner|router-core|react-router/.test(h)).map((h) => frames([h])[0])).toEqual([]);
    // the load itself finished, in the router's own state
    expect(view.router.state.status).toBe("idle");
    expect(view.router.state.location.pathname).toBe("/usage");
  });

  it("the answer of a started run that is read after the shell left: the run is kept, with no update", async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((r) => {
      release = r;
    });
    const id = "run_01jaf3q2x8m9v7k5h4g3f2e1zz";
    server.use(
      http.post(`${env.apiBase}/v1/runs`, () => {
        const enc = new TextEncoder();
        const text = JSON.stringify({ ...runRunning, id, state: "queued" });
        // the status and the first bytes arrive; the rest of the body arrives after the shell left
        const body = new ReadableStream<Uint8Array>({
          async start(c) {
            c.enqueue(enc.encode(text.slice(0, 10)));
            await gate;
            c.enqueue(enc.encode(text.slice(10)));
            c.close();
          },
        });
        return new HttpResponse(body, { status: 201, headers: { "content-type": "application/json" } });
      }),
    );
    const view = renderApp("/datasets", "ana", GROWTH);
    await screen.findByRole("region", { name: "Finished runs" }, T);
    await quiet(view);
    const sent = api.POST("/v1/runs", { params: { header: { "Idempotency-Key": "shell-test-1" } }, headers: { "X-Mapi-Project": "acme/growth" }, body: { kind: "fit" } });
    await settle();
    view.unmount();
    await settle(30);
    const watch = watchUpdates();
    release();
    await sent;
    await settle();
    watch.stop();
    expect(frames(watch.hits)).toEqual([]);
    // the run is still followed after the next load of the app
    expect(readTracked(ANA).map((r) => r.id)).toEqual([id]);
  });

  it("mounted and unmounted ten times: no update, no request, no observer and no page load is left", async () => {
    const routes = ["/datasets", "/models", "/settings", "/guided", "/runs"];
    for (let i = 0; i < 10; i += 1) {
      // every second time the assistant's panel is open, so its chunk mounts too
      useAssistant.setState({ open: i % 2 === 1 });
      const view = renderApp(routes[i % routes.length]!, i % 2 === 0 ? "ana" : "rui", GROWTH);
      await quiet(view);
      await screen.findByRole("button", { name: "Assistant" }, T);
      if (i % 2 === 1) await screen.findByRole("dialog", { name: "Assistant" }, T);
      await quiet(view);
      view.unmount();
      await settle(30);
      const watch = watchUpdates();
      await settle(120);
      watch.stop();
      expect([i, frames(watch.hits)]).toEqual([i, []]);
      expect([i, view.queryClient.isFetching(), view.queryClient.isMutating()]).toEqual([i, 0, 0]);
      expect([i, view.queryClient.getQueryCache().getAll().filter((q) => q.getObserversCount() > 0).map((q) => q.queryKey)]).toEqual([i, []]);
      expect([i, view.router.state.status]).toEqual([i, "idle"]);
      expect(useAssistant.getState().launchers).toBe(0);
      expect(useAssistant.getState().entries).toEqual([]);
      localStorage.setItem("mapi.noTour", "1");
    }
  }, 60_000);

  it("while the shell is there, a page change still goes through the router's own transition", async () => {
    const view = renderApp("/datasets", "ana", GROWTH);
    await quiet(view);
    const own = view.router.startTransition;
    await view.router.navigate({ to: "/models" });
    await waitFor(() => expect(view.router.state.location.pathname).toBe("/models"), T);
    await screen.findByRole("heading", { name: "Models" }, T);
    expect(view.router.startTransition).toBe(own);
  });
});

describe("the assistant's button in the shell", () => {
  it("is in the header for a signed-in member, and loads nothing of the panel before it is used", async () => {
    const view = renderApp("/datasets", "ana", GROWTH);
    await quiet(view);
    const button = screen.getByRole("button", { name: "Assistant" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveAttribute("aria-haspopup", "dialog");
    expect(button.closest("header")).toBe(screen.getByRole("button", { name: "Search" }).closest("header"));
    expect(screen.queryByRole("dialog", { name: "Assistant" })).toBeNull();
    // the button asks the server nothing: whether the assistant can answer is the panel's question
    expect(view.queryClient.getQueryCache().getAll().filter((q) => q.queryKey[0] === "assistant")).toEqual([]);
  });

  it("opens the panel with focus inside it; Escape closes it and focus returns to the button", async () => {
    const user = userEvent.setup();
    const view = renderApp("/datasets", "ana", GROWTH);
    await quiet(view);
    const button = screen.getByRole("button", { name: "Assistant" });
    await user.click(button);
    const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
    expect(button).toHaveAttribute("aria-expanded", "true");
    await waitFor(() => expect(panel.contains(document.activeElement)).toBe(true));
    // not modal: the page behind is not hidden from assistive technology and can still be used
    expect(panel).not.toHaveAttribute("aria-modal", "true");
    expect(screen.getByRole("main")).not.toHaveAttribute("aria-hidden");
    expect(screen.getByRole("navigation", { name: "Primary" })).toBeVisible();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Assistant" })).toBeNull());
    expect(document.activeElement).toBe(button);
    expect(button).toHaveAttribute("aria-expanded", "false");
  });

  it("keeps the panel open while the person works on the page behind it", async () => {
    const user = userEvent.setup();
    const view = renderApp("/datasets", "ana", GROWTH);
    await quiet(view);
    await user.click(screen.getByRole("button", { name: "Assistant" }));
    await screen.findByRole("dialog", { name: "Assistant" }, T);
    await user.click(within(screen.getByRole("navigation", { name: "Primary" })).getByRole("link", { name: "Models" }));
    await waitFor(() => expect(view.router.state.location.pathname).toBe("/models"), T);
    expect(screen.getByRole("dialog", { name: "Assistant" })).toBeInTheDocument();
  });

  it("remembers only that the panel was open and its size", async () => {
    const user = userEvent.setup();
    const view = renderApp("/datasets", "ana", GROWTH);
    await quiet(view);
    await user.click(screen.getByRole("button", { name: "Assistant" }));
    const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
    await user.click(within(panel).getByRole("button", { name: "Make the panel wider" }));
    expect(JSON.parse(localStorage.getItem("mapi.assistant") ?? "{}")).toEqual({ state: { open: true, size: "wide" }, version: 1 });
  });

  it("is there for a person in a project locked to Guided mode", async () => {
    localStorage.setItem(MOCK_GUIDED_LOCK_KEY, "acme/growth");
    const user = userEvent.setup();
    const view = renderApp("/guided", "vic", GROWTH);
    await quiet(view);
    await user.click(await screen.findByRole("button", { name: "Assistant" }, T));
    const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
    expect(within(panel).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Explain", "Choose a model", "Set up an analysis", "Write a report"]);
  });

  it("is not there for a visitor who is not signed in, and not in the client portal", async () => {
    const out = renderApp("/datasets", "signed-out");
    await settle(600);
    expect(screen.queryByRole("button", { name: "Assistant" })).toBeNull();
    out.unmount();
    renderApp("/", "cleo" as Persona);
    await screen.findByText(/dashboard/i, {}, T);
    await settle(300);
    expect(screen.queryByRole("button", { name: "Assistant" })).toBeNull();
    expect(useAssistant.getState().launchers).toBe(0);
  });
});
