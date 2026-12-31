/**
 * What the pages tell the assistant (v0.24), through the whole app: each page that registers
 * a context, and what then leaves the browser in a turn. The rule: the `context` of a request
 * holds a kind, an id and a version, and nothing else. No name, no text of the page, no value.
 *
 * Also here, because they need the shell: the ways into the panel from a page, and the finish
 * notice following a run that a confirmation card started.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import type { GuidedSession } from "@/features/guided/use-session";
import { readTracked } from "@/features/notifications/tracked";
import { DS_ID, MODEL_ID, RUN_FAILED, SPEC_ID } from "@/mocks/fixtures";
import { createHandlers, createState } from "@/mocks/handlers";
import { PERSONAS } from "@/mocks/tenancy";
import { GuidedAssistantContext } from "@/routes/guided";
import { currentContext, useAssistant } from "@/stores/assistant-context";
import { renderApp } from "@/test/render-app";

const ANA = PERSONAS.ana!.id;
const GROWTH = { tenantId: "acme", projectId: "growth" };
const T = { timeout: 10_000 };
const server = setupServer();
let turns: { text: string; body: Record<string, unknown> }[] = [];
let writes: string[] = [];

server.events.on("request:start", ({ request }) => {
  const path = new URL(request.url).pathname;
  if (request.method === "GET") return;
  if (!path.endsWith("/v1/assistant/turns")) {
    writes.push(`${request.method} ${path.replace(/^.*\/v1\//, "/v1/")}`);
    return;
  }
  void request
    .clone()
    .text()
    .then((text) => turns.push({ text, body: JSON.parse(text) as Record<string, unknown> }));
});

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
beforeEach(() => {
  turns = [];
  writes = [];
  localStorage.setItem("mapi.noTour", "1");
  useAssistant.setState({ open: false, size: "normal", entries: [], clearedToken: null, request: null, draftSeq: 0 });
  const state = createState();
  state.assistant.keys.set(`acme:${ANA}`, { hint: "x7Qd", status: "ok" });
  server.resetHandlers(...createHandlers(state));
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

async function panelOn(url: string) {
  const user = userEvent.setup();
  const view = renderApp(url, "ana", GROWTH);
  await user.click(await screen.findByRole("button", { name: "Assistant" }, T));
  const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
  return { user, view, panel };
}

async function ask(panel: HTMLElement, user: ReturnType<typeof userEvent.setup>, text: string): Promise<Record<string, unknown>> {
  const n = turns.length;
  await user.type(await within(panel).findByLabelText("Your question", {}, T), text);
  await user.click(within(panel).getByRole("button", { name: "Send" }));
  await waitFor(() => expect(turns.length).toBe(n + 1), T);
  return turns[n]!.body;
}

/** Every page that registers a context, what it registers, and words of the page that must not travel. */
const PAGES: readonly (readonly [string, string, unknown, string, readonly string[]])[] = [
  ["a model", `/models/${MODEL_ID}`, { kind: "model", id: MODEL_ID }, "the model eu-geo-mmm", ["eu-geo-mmm", "model://"]],
  ["a model version", `/models/${MODEL_ID}/versions/1`, { kind: "model", id: MODEL_ID, version: 1 }, "the model eu-geo-mmm, version 1", ["eu-geo-mmm", "Holdout error", "0.14", "nutpie"]],
  ["the Model Explorer", `/models/${MODEL_ID}/versions/1/explore`, { kind: "model", id: MODEL_ID, version: 1 }, "the model eu-geo-mmm, version 1", ["eu-geo-mmm"]],
  ["a run that failed", `/runs/${RUN_FAILED}`, { kind: "run", id: RUN_FAILED }, "the run", ["exit 137", "MemoryError", "RESOURCE_EXHAUSTED", "failed"]],
  ["a dataset", `/datasets/${DS_ID}`, { kind: "dataset", id: DS_ID, version: 1 }, "the dataset eu_media_daily, version 1", ["eu_media_daily", "revenue_local", "Daily spend"]],
  ["the Data Explorer", `/datasets/${DS_ID}/versions/1/explore`, { kind: "dataset", id: DS_ID, version: 1 }, "the dataset eu_media_daily, version 1", ["eu_media_daily", "revenue_local"]],
  ["the spec editor", `/build/${SPEC_ID}`, { kind: "spec", id: SPEC_ID, version: 2 }, "the spec eu-geo-mmm, revision 2", ["eu-geo-mmm", "apiVersion", "spec://"]],
];

describe("the context a page gives the assistant", () => {
  it.each(PAGES)("%s: a turn carries its kind, id and version, and nothing else of the page", async (_name, url, expected, about, pageWords) => {
    const { user, panel } = await panelOn(url);
    await waitFor(() => expect(within(panel).getByTestId("assistant-context")).toHaveTextContent(`About: ${about}`), T);
    const body = await ask(panel, user, "What is this?");
    expect(body.context).toEqual(expected);
    expect(Object.keys(body.context as object).filter((k) => !["kind", "id", "version"].includes(k))).toEqual([]);
    expect(Object.keys(body).sort()).toEqual(["context", "messages", "task"]);
    expect(body.messages).toEqual([{ role: "user", text: "What is this?" }]);
    // the request is the task, the typed ids and the person's own words: no word of the page
    for (const word of pageWords) expect(turns[0]!.text).not.toContain(word);
  });

  it.each([
    ["Help me choose", "/choose"],
    ["the Guided start page", "/guided"],
    ["Settings", "/settings"],
  ])("%s registers nothing: a turn has no context", async (_name, url) => {
    const { user, panel } = await panelOn(url);
    expect(within(panel).getByTestId("assistant-context")).toHaveTextContent("About: nothing on this page.");
    const body = await ask(panel, user, "What can I do first?");
    expect(body).not.toHaveProperty("context");
  });

  it("leaving a page clears its context", async () => {
    const { user, panel, view } = await panelOn(`/models/${MODEL_ID}/versions/1`);
    await waitFor(() => expect(currentContext(useAssistant.getState())).toEqual({ kind: "model", id: MODEL_ID, version: 1 }), T);
    await view.router.navigate({ to: "/settings" });
    await waitFor(() => expect(useAssistant.getState().entries).toEqual([]), T);
    expect(within(panel).getByTestId("assistant-context")).toHaveTextContent("About: nothing on this page.");
    const body = await ask(panel, user, "What can I do first?");
    expect(body).not.toHaveProperty("context");
  });
});

describe("a step of a saved Guided analysis", () => {
  const session = (over: Partial<GuidedSession>): GuidedSession =>
    ({ spec: { id: SPEC_ID, name: "Q3 revenue plan" }, latest: { revision: 3, yaml: "secret: yaml" }, currentFit: null, modelVersion: null, ...over }) as unknown as GuidedSession;

  it("registers the analysis's spec before a fit", () => {
    render(<GuidedAssistantContext session={session({})} step="data" />);
    expect(currentContext(useAssistant.getState())).toEqual({ kind: "spec", id: SPEC_ID, version: 3 });
  });

  it("after a fit, registers the model above the spec", () => {
    const view = render(<GuidedAssistantContext session={session({ modelVersion: { model_id: MODEL_ID, version: 4, metrics: { mape: 14 } } as never })} step="report" />);
    expect(currentContext(useAssistant.getState())).toEqual({ kind: "model", id: MODEL_ID, version: 4 });
    expect(useAssistant.getState().entries.map((e) => e.context)).toEqual([
      { kind: "spec", id: SPEC_ID, version: 3 },
      { kind: "model", id: MODEL_ID, version: 4 },
    ]);
    view.unmount();
    expect(useAssistant.getState().entries).toEqual([]);
  });

  it("on the fit step, a fit that failed is what the assistant looks at", () => {
    render(<GuidedAssistantContext session={session({ currentFit: { id: RUN_FAILED, state: "failed", problem: { detail: "exit 137" } } as never, modelVersion: { model_id: MODEL_ID, version: 4 } as never })} step="run" />);
    expect(currentContext(useAssistant.getState())).toEqual({ kind: "run", id: RUN_FAILED });
    expect(JSON.stringify(useAssistant.getState().entries)).not.toMatch(/Q3 revenue|secret|exit 137|mape/);
  });
});

describe("the ways into the panel from a page", () => {
  it("a dataset: \"Set up an analysis\" opens the panel on that task", async () => {
    const user = userEvent.setup();
    renderApp(`/datasets/${DS_ID}`, "ana", GROWTH);
    await user.click(await screen.findByRole("button", { name: "Set up an analysis" }, T));
    const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
    expect(within(panel).getByRole("tab", { name: "Set up an analysis" })).toHaveAttribute("aria-selected", "true");
    expect(turns).toEqual([]);
  });

  it("the help beside a metric: \"Explain this\" asks the assistant about that name on this page", async () => {
    const user = userEvent.setup();
    renderApp(`/models/${MODEL_ID}/versions/1`, "ana", GROWTH);
    await user.click((await screen.findAllByRole("button", { name: "What does MAPE mean?" }, T))[0]!);
    await user.click(await screen.findByRole("button", { name: "Explain this" }, T));
    const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
    await within(panel).findByTestId("assistant-explanation", {}, T);
    expect(turns).toHaveLength(1);
    expect(turns[0]!.body).toEqual({ task: "explain", context: { kind: "model", id: MODEL_ID, version: 1 }, messages: [{ role: "user", text: 'What does "MAPE" mean on this page?' }] });
  });

  it("Help me choose: \"Say it in your own words\" opens the panel on Choose a model", async () => {
    const user = userEvent.setup();
    renderApp("/choose", "ana", GROWTH);
    await user.click(await screen.findByRole("button", { name: "Say it in your own words" }, T));
    const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
    expect(within(panel).getByRole("tab", { name: "Choose a model" })).toHaveAttribute("aria-selected", "true");
  });

  it("the first step of a new Guided analysis: \"Set up with the assistant\"", async () => {
    const user = userEvent.setup();
    renderApp("/guided/new/geo_mmm", "ana", GROWTH);
    await user.click(await screen.findByRole("button", { name: "Set up with the assistant" }, T));
    const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
    expect(within(panel).getByRole("tab", { name: "Set up an analysis" })).toHaveAttribute("aria-selected", "true");
  });
});

describe("a run that a confirmation card started", () => {
  it("is followed by the finish notice, like every run that the app starts", async () => {
    const { user, panel } = await panelOn(`/models/${MODEL_ID}/versions/1`);
    await screen.findByRole("region", { name: "Finished runs" }, T);
    await ask(panel, user, "Should I fit again?");
    const card = await within(panel).findByTestId("proposal-card", {}, T);
    expect(writes).toEqual([]);
    expect(readTracked(ANA)).toEqual([]);
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const outcome = await within(card).findByTestId("proposal-outcome", {}, T);
    expect(within(outcome).getByRole("link", { name: "Open the run" })).toHaveAttribute("href", "/runs/run_01jaf3q2x8m9v7k5h4g3f2e1c3");
    expect(writes).toEqual(["POST /v1/runs"]);
    await waitFor(() => expect(readTracked(ANA).map((r) => [r.id, r.scope])).toEqual([["run_01jaf3q2x8m9v7k5h4g3f2e1c3", "acme/growth"]]), T);
  });
});
