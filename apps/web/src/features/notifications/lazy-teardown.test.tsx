/**
 * The shell's lazy chunks at teardown (v0.24): a chunk that arrives after the shell is gone
 * must not make React do anything, and must not mount.
 *
 * `watchUpdates` (the assistant's test harness) says why that matters and how it is seen. The
 * two chunks are replaced by gates here, so each test decides when a chunk arrives: after the
 * app was unmounted with nothing else on its way.
 *
 * This is a guard, not the fix of the intermittent error after teardown: on the shell of
 * v0.23 (`React.lazy` for the finish notice) the test of the finish notice passes too. The
 * causes that were found, each with a test that fails without its fix, are in
 * `components/shell/shell.test.tsx`: a page that still loads when the shell leaves, and the
 * answer of a started run that is read after the shell left.
 */
import { screen, waitFor } from "@testing-library/react";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { settle, watchUpdates } from "@/features/assistant/test-harness";
import { createHandlers } from "@/mocks/handlers";
import { renderApp } from "@/test/render-app";

const gates = vi.hoisted(() => {
  const gate = () => {
    let open: () => void = () => undefined;
    const promise = new Promise<void>((resolve) => {
      open = resolve;
    });
    return { promise, open, mounted: 0 };
  };
  return { watcher: gate(), panel: gate() };
});

vi.mock("@/features/notifications/run-watcher", async () => {
  await gates.watcher.promise;
  return {
    default: function GatedWatcher() {
      gates.watcher.mounted += 1;
      return <div data-testid="gated-watcher" />;
    },
  };
});

vi.mock("@/features/assistant/assistant-panel", async () => {
  await gates.panel.promise;
  return {
    default: function GatedPanel() {
      gates.panel.mounted += 1;
      return <div data-testid="gated-panel" />;
    },
  };
});

const server = setupServer(...createHandlers());
const T = { timeout: 10_000 };

/**
 * Unmount the app when nothing else is on its way (no request, no page that still loads), and
 * let React finish its own work for the unmount. What happens after this is the chunk alone.
 */
async function unmountQuiet(view: ReturnType<typeof renderApp>): Promise<void> {
  await waitFor(() => {
    expect(view.queryClient.isFetching()).toBe(0);
    expect(view.router.state.status).toBe("idle");
  }, T);
  await settle();
  view.unmount();
  await settle();
}

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
beforeEach(() => {
  localStorage.setItem("mapi.noTour", "1");
  server.resetHandlers(...createHandlers());
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

describe("a lazy chunk of the shell that arrives after the shell is gone", () => {
  it("the detector sees an update of a mounted tree (so a silent pass means no update)", async () => {
    const view = renderApp("/datasets", "ana", { tenantId: "acme", projectId: "growth" });
    await screen.findByRole("navigation", { name: "Primary" }, T);
    const watch = watchUpdates();
    view.router.navigate({ to: "/settings" }).catch(() => undefined);
    await settle(200);
    watch.stop();
    expect(watch.hits.length).toBeGreaterThan(0);
    view.unmount();
    await settle();
  });

  it("the finish notice: nothing renders and React starts no update", async () => {
    const view = renderApp("/datasets", "ana", { tenantId: "acme", projectId: "growth" });
    await screen.findByRole("navigation", { name: "Primary" }, T);
    expect(screen.queryByTestId("gated-watcher")).toBeNull();
    await unmountQuiet(view);
    const watch = watchUpdates();
    gates.watcher.open();
    await gates.watcher.promise;
    await settle();
    watch.stop();
    expect(watch.hits).toEqual([]);
    expect(gates.watcher.mounted).toBe(0);
  });

  it("the assistant panel: nothing renders and React starts no update", async () => {
    localStorage.setItem("mapi.assistant", JSON.stringify({ state: { open: true, size: "normal" }, version: 1 }));
    const { useAssistant } = await import("@/stores/assistant-context");
    useAssistant.setState({ open: true });
    const view = renderApp("/datasets", "ana", { tenantId: "acme", projectId: "growth" });
    await screen.findByRole("navigation", { name: "Primary" }, T);
    await screen.findByRole("button", { name: "Assistant" }, T);
    expect(screen.queryByTestId("gated-panel")).toBeNull();
    await unmountQuiet(view);
    const watch = watchUpdates();
    gates.panel.open();
    await gates.panel.promise;
    await settle();
    watch.stop();
    expect(watch.hits).toEqual([]);
    expect(gates.panel.mounted).toBe(0);
    useAssistant.setState({ open: false });
  });

  it("a chunk that arrives while the shell is there still mounts (the gates are open now)", async () => {
    renderApp("/datasets", "ana", { tenantId: "acme", projectId: "growth" });
    await screen.findByTestId("gated-watcher", {}, T);
    expect(gates.watcher.mounted).toBeGreaterThan(0);
  });
});
