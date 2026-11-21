import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { GUIDED_MORE_NAV, navForMode, RECIPES_NAV, WORKFLOWS_NAV, type NavMode } from "@/components/shell/nav";
import { env } from "@/env";
import { createHandlers } from "@/mocks/handlers";
import { MOCK_GUIDED_LOCK_KEY } from "@/mocks/tenancy";
import { CANONICAL_RUN_ID, WORKFLOW_ID } from "@/mocks/workflows";
import { useUi } from "@/stores/ui";
import { renderApp } from "@/test/render-app";

const server = setupServer(...createHandlers());
const seen: { method: string; path: string; body: unknown; headers: Headers }[] = [];

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  server.events.on("request:start", ({ request }) => {
    const clone = request.clone();
    void clone.text().then((text) => {
      let body: unknown = null;
      try {
        body = text ? JSON.parse(text) : null;
      } catch {
        body = text;
      }
      seen.push({ method: request.method, path: new URL(request.url).pathname, body, headers: request.headers });
    });
  });
  window.scrollTo = () => undefined;
});
beforeEach(() => {
  seen.length = 0;
  localStorage.setItem("mapi.noTour", "1");
  useUi.setState({ persona: null, personas: {} });
  server.resetHandlers(...createHandlers());
});
afterEach(() => {
  localStorage.removeItem("mapi.noTour");
  localStorage.removeItem(MOCK_GUIDED_LOCK_KEY);
  server.resetHandlers();
});
afterAll(() => server.close());

describe("Workflows", () => {
  it("lists the project's workflows and the gallery with About cards", async () => {
    const user = userEvent.setup();
    renderApp("/workflows");
    // Generous timeouts: the first render loads the lazy route under a busy full-suite run.
    expect(await screen.findByRole("heading", { name: "Workflows" }, { timeout: 3000 })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "weekly-readiness" }, { timeout: 3000 })).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Templates" }));
    const gallery = await screen.findByTestId("template-gallery", undefined, { timeout: 3000 });
    const cards = within(gallery).getAllByTestId("about-card");
    expect(cards).toHaveLength(11);
    expect(gallery).toHaveTextContent("Time-series readiness to ARIMAX");
    expect(gallery).toHaveTextContent("Geo-lift test to a calibrated marketing mix");
    expect(gallery).toHaveTextContent("Disease map: which spatial model?");
    expect(gallery).toHaveTextContent("Bayesian workflow audit");
    expect(within(cards[0]!).getByText("Use it when")).toBeInTheDocument();
    expect(within(gallery).getAllByRole("link", { name: "Use this template" })[0]).toHaveAttribute("href", expect.stringContaining("/workflows/new?template="));
  });

  it("creates a workflow from a template with its defaults and data bound", async () => {
    const user = userEvent.setup();
    const { router } = renderApp("/workflows/new?template=ts_readiness_arimax");
    const name = await screen.findByLabelText("Workflow name");
    // The template's own name is taken by nobody yet, but pick another one.
    await user.clear(name);
    await user.type(name, "sales-readiness");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.type(await screen.findByLabelText("Max p"), "2");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.selectOptions(await screen.findByLabelText("Your data"), "dataset://default/eu_media_daily");
    await user.click(screen.getByRole("button", { name: "Create workflow" }));
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/workflows\/wf_/));
    const post = seen.find((r) => r.method === "POST" && r.path === "/v1/workflows");
    const doc = (post?.body as { document: { metadata: { name: string; labels: Record<string, string> }; params: Record<string, { default: unknown }>; inputs: Record<string, { default: string }> } }).document;
    expect(doc.metadata.name).toBe("sales-readiness");
    expect(doc.metadata.labels["workflow-template"]).toBe("ts_readiness_arimax");
    expect(doc.params.max_p!.default).toBe(2);
    expect(doc.inputs.data!.default).toBe("dataset://default/eu_media_daily@latest");
  });

  it("starts a run with an idempotency key and the bound data", async () => {
    const user = userEvent.setup();
    const { router } = renderApp(`/workflows/${WORKFLOW_ID}?tab=runs`);
    await user.click(await screen.findByRole("button", { name: "Run workflow" }));
    const dialog = await screen.findByRole("dialog", { name: "Run revision 2" });
    await user.click(within(dialog).getByRole("button", { name: "Start run" }));
    expect(await within(dialog).findByText("Still needed: data. Give a value for each item.")).toBeInTheDocument();
    await user.selectOptions(within(dialog).getByLabelText("Your data"), "dataset://default/eu_media_daily");
    await user.click(within(dialog).getByRole("button", { name: "Start run" }));
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/workflow-runs\/run_/));
    const post = seen.find((r) => r.method === "POST" && r.path === `/v1/workflows/${WORKFLOW_ID}/runs`);
    expect(post?.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(post?.body).toMatchObject({ revision: 2, inputs: { data: "dataset://default/eu_media_daily@latest" }, use_cache: true });
  });

  it("shows a finished run's steps, verdicts and decisions", async () => {
    const user = userEvent.setup();
    renderApp(`/workflow-runs/${CANONICAL_RUN_ID}`);
    const monitor = await screen.findByTestId("run-monitor");
    expect(within(monitor).getByTestId("run-status")).toHaveTextContent("Succeeded");
    const summary = within(monitor).getByTestId("run-summary");
    // the seasonal decision comes first, so this one continues the sentence
    expect(summary).toHaveTextContent(/the tests found that the series wanders and does not return to a steady level/i);
    expect(summary).toHaveTextContent("ARIMAX has the best average error");
    expect(summary).not.toHaveTextContent(/-> (then|else)/);
    await user.click(screen.getByRole("tab", { name: "Steps" }));
    const steps = screen.getByRole("table", { name: "Steps" });
    // Branches and skipped steps say what the path means; the comparison names the model.
    const row = (id: string) => steps.querySelector<HTMLElement>(`[data-node="${id}"]`)!;
    expect(row("wanders")).toHaveTextContent("The tests found that the series wanders");
    expect(row("sdiff")).toHaveTextContent("Not needed: the series has no strong seasonal pattern, so the workflow did not apply a seasonal difference.");
    expect(row("compare")).toHaveTextContent("Best: ARIMAX");
    expect(row("select")).toHaveTextContent("ARIMAX has the best average error");
    expect(steps).not.toHaveTextContent(/\b(then|else) (arm|path)\b/);
    await user.click(within(steps).getByRole("button", { name: /Does it wander\? \(ADF\)/ }));
    const drawer = await screen.findByTestId("node-drawer");
    expect(within(drawer).getByTestId("test-verdict")).toHaveTextContent("The series does not return to a stable level. Use the differences of the series.");
    expect(within(drawer).getByText("unit root")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("tab", { name: /Decisions/ }));
    // the seasonal decision comes first (the unit-root tests run after it, M3.5 review)
    const decision = screen.getAllByTestId("branch-decision").find((d) => d.textContent?.includes("nodes.kpss.reject"))!;
    expect(decision).toHaveTextContent("The tests found that the series wanders and does not return to a steady level");
    expect(decision).toHaveTextContent("The condition was met. Ran: Change from the previous period.");
    // what decided it: the tests the condition read, in their own plain verdicts
    const evidence = within(decision).getByRole("list", { name: "What decided it" });
    expect(evidence).toHaveTextContent("The series does not return to a stable level. Use the differences of the series.");
    // the expression and the raw values stay, under "For experts"
    const experts = within(decision).getByText("For experts: the condition").closest("details")!;
    expect(experts).toHaveTextContent("nodes.kpss.reject");
    expect(within(decision).getByText(/^The tests found/).closest("details")).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Outputs" }));
    expect(await screen.findByTestId("workflow-report")).toHaveTextContent("Time-series readiness and ARIMAX");
  });

  it("previews a schedule and refuses one that fires too often", async () => {
    const user = userEvent.setup();
    renderApp(`/workflows/${WORKFLOW_ID}?tab=automation`);
    await user.click(await screen.findByRole("button", { name: "Schedule" }));
    const form = screen.getByRole("form", { name: "New schedule" });
    const cron = within(form).getByLabelText("Cron expression");
    await user.clear(cron);
    await user.type(cron, "*/5 * * * *");
    expect(within(form).getByText("a schedule can run at most one time every 15 minutes")).toBeInTheDocument();
    expect(within(form).getByRole("button", { name: "Add schedule" })).toBeDisabled();
    await user.click(within(form).getByRole("button", { name: "Every Monday at 06:00" }));
    const tz = within(form).getByLabelText("Time zone");
    await user.clear(tz);
    await user.type(tz, "UTC");
    expect(within(form).getByTestId("cron-preview")).toHaveTextContent("Every Monday at 06:00 (UTC)");
    await user.click(within(form).getByRole("button", { name: "Add schedule" }));
    await waitFor(() => expect(seen.some((r) => r.method === "POST" && r.path.endsWith("/schedules"))).toBe(true));
    expect(seen.find((r) => r.method === "POST" && r.path.endsWith("/schedules"))?.body).toMatchObject({ cron: "0 6 * * 1", timezone: "UTC" });
  });
});

/**
 * v0.23 (S4): the way to make a workflow is on the page for each person who may make one.
 * Rui is a runner of acme/growth (an editor may create a workflow), so the role is the same in
 * each test: only the mode and the Guided lock change.
 */
describe("Workflows: making your own", () => {
  const T = { timeout: 5000 };

  it("gives an Expert user New workflow, blank or from a template", async () => {
    renderApp("/workflows", "rui");
    expect(await screen.findByRole("heading", { name: "Workflows" }, T)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New workflow" })).toHaveAttribute("href", "/workflows/new");
    expect(screen.getByRole("link", { name: "Start from a template" })).toHaveAttribute("href", "/workflows?tab=templates");
  });

  it("gives a Guided user who is not locked the same way in, beside the recipes", async () => {
    useUi.setState({ persona: "guided", personas: {} });
    renderApp("/workflows", "rui");
    expect(await screen.findByRole("heading", { name: "Workflows" }, T)).toBeInTheDocument();
    // the page still opens on the ready-made recipes, under their own label
    expect(screen.getByRole("tab", { name: "Recipes" })).toHaveAttribute("aria-selected", "true");
    // it shows once the project has said that it is not locked to Guided mode
    expect(await screen.findByRole("link", { name: "New workflow" }, T)).toHaveAttribute("href", "/workflows/new");
    const gallery = await screen.findByTestId("template-gallery", undefined, T);
    expect(within(gallery).getAllByRole("link", { name: "Run on my data" }).length).toBeGreaterThan(0);
    expect(within(gallery).getAllByRole("link", { name: "Use this template" })[0]).toHaveAttribute("href", expect.stringContaining("/workflows/new?template="));
  });

  it("gives a user under the Guided lock no New workflow", async () => {
    localStorage.setItem(MOCK_GUIDED_LOCK_KEY, "acme/growth");
    server.resetHandlers(...createHandlers());
    // Expert is what Rui chose: only the lock keeps the builder away.
    useUi.setState({ persona: "expert", personas: {} });
    renderApp("/workflows", "rui");
    expect(await screen.findByRole("heading", { name: "Workflows" }, T)).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Primary" });
    await waitFor(() => expect(within(nav).queryByRole("link", { name: "Datasets" })).toBeNull(), T);
    const gallery = await screen.findByTestId("template-gallery", undefined, T);
    expect(within(gallery).getAllByRole("link", { name: "Run on my data" }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("link", { name: "New workflow" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Start from a template" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Use this template" })).toBeNull();
  });

  it("never shows a locked Guided user the way to make a workflow, not even while the project loads", async () => {
    localStorage.setItem(MOCK_GUIDED_LOCK_KEY, "acme/growth");
    server.resetHandlers(...createHandlers());
    useUi.setState({ persona: "guided", personas: {} });
    // every link to the builder that is on the page at any moment, from the first render on
    const shown = new Set<string>();
    const look = () => document.querySelectorAll('a[href^="/workflows/new"]').forEach((a) => shown.add(`${a.textContent} → ${a.getAttribute("href")}`));
    const watch = new MutationObserver(look);
    watch.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["href"] });
    try {
      renderApp("/workflows", "rui");
      expect(await screen.findByRole("heading", { name: "Workflows" }, T)).toBeInTheDocument();
      const nav = screen.getByRole("navigation", { name: "Primary" });
      await waitFor(() => expect(within(nav).queryByRole("link", { name: "Datasets" })).toBeNull(), T);
      look();
    } finally {
      watch.disconnect();
    }
    expect([...shown]).toEqual([]);
  });

  it("says what a workflow is for when the project has none", async () => {
    server.use(http.get(`${env.apiBase}/v1/workflows`, () => HttpResponse.json({ items: [], next_cursor: null })));
    renderApp("/workflows", "rui");
    const title = await screen.findByText("No workflows yet", undefined, T);
    const empty = title.closest<HTMLElement>('[data-slot="empty-state"]')!;
    expect(empty).toHaveTextContent("A workflow does the same steps on your data each time");
    expect(within(empty).getByRole("link", { name: "New workflow" })).toHaveAttribute("href", "/workflows/new");
    expect(within(empty).getByRole("link", { name: "Start from a template" })).toHaveAttribute("href", "/workflows?tab=templates");
  });

  it("offers a viewer the templates to read, and no New workflow", async () => {
    server.use(http.get(`${env.apiBase}/v1/workflows`, () => HttpResponse.json({ items: [], next_cursor: null })));
    renderApp("/workflows", "vic");
    expect(await screen.findByText("No workflows yet", undefined, T)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Browse the templates" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "New workflow" })).toBeNull();
  });
});

/**
 * v0.23 (S4): one name. Guided mode and a Guided-locked project called the nav item "Recipes"
 * while the page said "Workflows". (These checks are here and not in `shell/nav.test.tsx`: a
 * `nav.test.ts` beside that file takes it out of the TypeScript project.)
 */
describe("Workflows: one name for the nav item and the page", () => {
  const MODES: NavMode[] = ["expert", "guided", "locked"];

  it.each(MODES)("calls the nav item Workflows in %s navigation", (mode) => {
    expect(navForMode(mode).filter((n) => n.to === "/workflows").map((n) => n.label)).toEqual(["Workflows"]);
    expect(navForMode(mode).map((n) => n.label)).not.toContain("Recipes");
  });

  it("keeps the address, the shortcut and the place of the item in Guided mode", () => {
    expect(RECIPES_NAV).toMatchObject({ to: "/workflows", chord: "w" });
    expect(WORKFLOWS_NAV).toMatchObject({ to: "/workflows", chord: "w", label: "Workflows" });
    expect(navForMode("guided").map((n) => n.to).slice(0, 3)).toEqual(["/guided", "/choose", "/workflows"]);
    // one entry only: the Expert item does not come back behind "More"
    expect(GUIDED_MORE_NAV.some((n) => n.to === "/workflows")).toBe(false);
    // the Guided description says what the page holds for them
    expect(RECIPES_NAV.description).toMatch(/recipes/i);
    expect(RECIPES_NAV.description).toMatch(/your own/i);
  });

  it("shows a Guided user the same name in the sidebar and on the page", async () => {
    useUi.setState({ persona: "guided", personas: {} });
    renderApp("/workflows", "rui");
    expect(await screen.findByRole("heading", { name: "Workflows", level: 1 }, { timeout: 5000 })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Primary" });
    expect(within(nav).getByRole("link", { name: "Workflows" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).queryByRole("link", { name: "Recipes" })).toBeNull();
    // the ready-made recipes are a labelled part of the page
    expect(screen.getByRole("tab", { name: "Recipes" })).toBeInTheDocument();
  });
});
