/**
 * Test harness of the assistant's screens: the mock API (MSW) with every request recorded
 * (URL, headers and body text), a signed-in persona, and a small router around the UI.
 *
 * {@link leaksOf} is the sweep of the key tests: every place a secret typed into the page
 * could stay or travel, searched for one recognisable text.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { render } from "@testing-library/react";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/overlays";
import { WorkspaceGate } from "@/features/auth/gate";
import { createHandlers, createState } from "@/mocks/handlers";
import { MOCK_GUIDED_LOCK_KEY, MOCK_SESSION_KEY } from "@/mocks/tenancy";
import { useAssistant } from "@/stores/assistant-context";
import { useAuth } from "@/stores/auth";
import { useScope } from "@/stores/scope";
import { useToasts } from "@/stores/toast";
import { useUi } from "@/stores/ui";

import { forgetProposalPhases } from "./proposal-phases";

export interface RecordedCall {
  method: string;
  url: string;
  path: string;
  headers: string;
  /** The body as text (`""` for none). */
  text: string;
  body: unknown;
}

export interface Harness {
  calls: RecordedCall[];
  state: ReturnType<typeof createState>;
  server: ReturnType<typeof setupServer>;
  /** Every `console` call of the test, as text. */
  consoleText: () => string;
}

const CONSOLE = ["log", "info", "warn", "error", "debug", "trace"] as const;

/** Start the mock API for a test file. `harness.state` is new for every test. */
export function startMockApi(): Harness {
  const harness = { calls: [], state: createState(), server: setupServer(...createHandlers(createState())), consoleText: () => "" } as Harness;
  const pending: Promise<unknown>[] = [];
  harness.server.events.on("request:start", ({ request }) => {
    const url = new URL(request.url);
    const call: RecordedCall = { method: request.method, url: request.url, path: url.pathname, headers: JSON.stringify([...request.headers.entries()]), text: "", body: null };
    harness.calls.push(call);
    if (request.method === "GET" || request.method === "HEAD") return;
    pending.push(
      request
        .clone()
        .text()
        .then((t) => {
          call.text = t;
          try {
            call.body = JSON.parse(t) as unknown;
          } catch {
            call.body = null;
          }
        })
        .catch(() => undefined),
    );
  });
  const spies: ReturnType<typeof vi.spyOn>[] = [];
  beforeAll(() => {
    harness.server.listen({ onUnhandledRequest: "bypass" });
    window.scrollTo = () => undefined;
  });
  beforeEach(() => {
    harness.state = createState();
    harness.server.resetHandlers(...createHandlers(harness.state));
    harness.calls.length = 0;
    forgetProposalPhases(); // the mock gives the same proposal ids in each test
    localStorage.clear();
    sessionStorage.clear();
    spies.length = 0;
    for (const name of CONSOLE) spies.push(vi.spyOn(console, name).mockImplementation(() => undefined));
    harness.consoleText = () => spies.flatMap((s) => s.mock.calls.map((args) => args.map((a) => (a instanceof Error ? `${a.message} ${a.stack ?? ""}` : typeof a === "string" ? a : safeJson(a))).join(" "))).join("\n");
  });
  afterEach(async () => {
    await Promise.all(pending.splice(0));
    for (const s of spies) s.mockRestore();
    harness.server.resetHandlers();
  });
  afterAll(() => harness.server.close());
  return harness;
}

function safeJson(v: unknown): string {
  try {
    return JSON.stringify(v) ?? String(v);
  } catch {
    return String(v);
  }
}

export interface Mounted {
  queryClient: QueryClient;
  router: ReturnType<typeof createRouter>;
  unmount: () => void;
}

/** Render `ui` for a signed-in persona in `acme/growth` (`locked`: the project is locked to Guided mode). */
export function mount(ui: React.ReactNode, opts: { persona?: string; locked?: boolean; path?: string } = {}): Mounted {
  localStorage.setItem(MOCK_SESSION_KEY, opts.persona ?? "ana");
  if (opts.locked) localStorage.setItem(MOCK_GUIDED_LOCK_KEY, "acme/growth");
  useAuth.setState({ mode: "unknown", expired: false, dismissed: false });
  useScope.setState({ active: null, preferred: { tenantId: "acme", projectId: "growth" }, recent: [] });
  const root = createRootRoute({ component: () => <>{ui}</> });
  const other = createRoute({ getParentRoute: () => root, path: "$", component: () => null });
  const router = createRouter({ routeTree: root.addChildren([other]), history: createMemoryHistory({ initialEntries: [opts.path ?? "/settings"] }) });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <WorkspaceGate>
          <RouterProvider router={router} />
        </WorkspaceGate>
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return { queryClient, router: router as unknown as ReturnType<typeof createRouter>, unmount: view.unmount };
}

function storageText(s: Storage): string {
  const out: string[] = [];
  for (let i = 0; i < s.length; i += 1) {
    const k = s.key(i) ?? "";
    out.push(k, s.getItem(k) ?? "");
  }
  return out.join("\n");
}

/**
 * The places where `secret` is found, by name (an empty list: it is nowhere). `allow` names
 * the one request that may carry it: every other request is searched (URL, headers, body).
 */
export function leaksOf(secret: string, h: Harness, m: Mounted, allow: (call: RecordedCall) => boolean = () => false): string[] {
  const found: string[] = [];
  const has = (where: string, text: string) => {
    if (text.includes(secret)) found.push(where);
  };
  // The page as markup (attributes included), without the HTML accessors the lint rule keeps out of the app.
  has("the page (HTML)", new XMLSerializer().serializeToString(document.documentElement));
  for (const el of document.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>("input, textarea")) has(`the value of <${el.tagName.toLowerCase()} id="${el.id}">`, el.value);
  has("localStorage", storageText(localStorage));
  has("sessionStorage", storageText(sessionStorage));
  has("document.cookie", document.cookie);
  has("the URL", `${window.location.href} ${m.router.state.location.href} ${safeJson(m.router.state.location.state)}`);
  for (const q of m.queryClient.getQueryCache().getAll()) has(`the query cache (${safeJson(q.queryKey)})`, `${safeJson(q.queryKey)} ${safeJson(q.state.data)} ${safeJson(q.state.error)} ${String(q.state.error?.message ?? "")}`);
  for (const mu of m.queryClient.getMutationCache().getAll()) has("the mutation cache", `${safeJson(mu.options.mutationKey)} ${safeJson(mu.state.variables)} ${safeJson(mu.state.data)} ${safeJson(mu.state.error)} ${safeJson(mu.state.context)}`);
  for (const [name, store] of [["auth", useAuth], ["scope", useScope], ["toast", useToasts], ["ui", useUi], ["assistant", useAssistant]] as const) has(`the ${name} store`, safeJson(store.getState()));
  for (const call of h.calls) {
    if (allow(call)) continue;
    has(`the request ${call.method} ${call.path}`, `${call.url} ${call.headers} ${call.text}`);
  }
  for (const call of h.calls) has(`the URL or headers of ${call.method} ${call.path}`, `${call.url} ${call.headers}`);
  has("console output", h.consoleText());
  return found;
}

/**
 * Every update that React starts from now on, as the stack that made it (v0.24, the teardown
 * tests). react-dom reads `window.event` to choose the priority of an update. When a test file
 * ends, vitest removes jsdom's `window`, so an update that starts after that throws
 * `ReferenceError: window is not defined` in a file that passed (v0.23 L23, L25). This makes
 * the read visible while `window` is still there: after a tree is unmounted and React finished
 * its own work for that, any hit is an update that could have thrown at teardown.
 */
export function watchUpdates(): { hits: string[]; stop: () => void } {
  const hits: string[] = [];
  Object.defineProperty(window, "event", {
    configurable: true,
    get() {
      hits.push(new Error("React started an update").stack ?? "update");
      return undefined;
    },
  });
  return { hits, stop: () => void delete (window as unknown as Record<string, unknown>).event };
}

/** Let timers, answers and React's own scheduled work run. */
export async function settle(ms = 60): Promise<void> {
  for (let i = 0; i < 3; i += 1) await new Promise((r) => setTimeout(r, ms / 3));
}
