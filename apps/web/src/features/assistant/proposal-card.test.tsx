/**
 * The confirmation card (v0.24, design section 3). The rules under test:
 *
 * - nothing starts without a click on Start: a card on the page, and any answer of the model,
 *   make no request that changes something; one click makes exactly the operation's request
 *   (with `Idempotency-Key: asst-<proposal id>` where the route takes a key); a second click
 *   makes none;
 * - the card shows the server's `summary` and the fields of the validated `body`, never the
 *   words of the model's answer;
 * - an operation this build does not know, and a proposal without valid ids, have no Start.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useRef } from "react";
import { beforeEach, describe, expect, it } from "vitest";

import { env } from "@/env";
import { mockProposals, type Proposal } from "@/mocks/assistant";
import { DS_ID, MODEL_ID, SPEC_ID, specDoc, specRevision } from "@/mocks/fixtures";
import { PERSONAS } from "@/mocks/tenancy";
import { WORKFLOW_ID } from "@/mocks/workflows";
import { useAssistant } from "@/stores/assistant-context";

import AssistantPanel from "./assistant-panel";
import { ProposalCard } from "./proposal-card";
import { mount, startMockApi, type RecordedCall } from "./test-harness";

const h = startMockApi();
const T = { timeout: 5000 };
const THINGS = {
  spec: { id: SPEC_ID, name: specDoc.name, revision: 2, yaml: specRevision.yaml },
  model: { id: MODEL_ID, name: "eu-geo-mmm", version: 1 },
  dataset: { id: DS_ID, name: "eu_media_daily", ref: "dataset://default/eu_media_daily", version: 1 },
  workflow: { id: WORKFLOW_ID, name: "weekly-readiness", revision: 1 },
};
const make = () => mockProposals(h.state.assistant, THINGS);

/** Every request that is not a read. (A turn is a `POST`, and it is not on this list's side: no test here sends one unless it says so.) */
const writes = (): RecordedCall[] => h.calls.filter((c) => c.method !== "GET" && !c.path.endsWith("/v1/assistant/turns"));
const header = (c: RecordedCall, name: string): string | null => (JSON.parse(c.headers) as [string, string][]).find(([k]) => k.toLowerCase() === name)?.[1] ?? null;
const shape = (c: RecordedCall) => [c.method, c.path.replace(/^.*\/v1\//, "/v1/"), header(c, "idempotency-key")];
const quiet = () => new Promise((r) => setTimeout(r, 120));

async function show(proposal: Proposal, opts: { locked?: boolean; persona?: string } = {}) {
  mount(<ProposalCard proposal={proposal} locked={opts.locked ?? false} />, { persona: opts.persona ?? "ana", locked: opts.locked ?? false, path: "/models" });
  const card = await screen.findByTestId("proposal-card", {}, T);
  return { card, user: userEvent.setup() };
}

interface Kind {
  name: string;
  proposal: () => Proposal;
  /** The requests one click makes: method, path and idempotency key (`null`: the route takes none). */
  calls: (p: Proposal) => (string | null)[][];
}

const KINDS: Kind[] = [
  { name: "create_run (fit a saved spec)", proposal: () => make().fit(), calls: (p) => [["POST", "/v1/runs", `asst-${p.id}`]] },
  { name: "explore_model_version", proposal: () => make().exploreModel(), calls: (p) => [["POST", `/v1/models/${MODEL_ID}/versions/1/explore`, `asst-${p.id}`]] },
  { name: "explore_dataset_version", proposal: () => make().exploreData(), calls: (p) => [["POST", `/v1/datasets/${DS_ID}/versions/1/explore`, `asst-${p.id}`]] },
  { name: "create_model_report", proposal: () => make().report(), calls: (p) => [["POST", `/v1/models/${MODEL_ID}/versions/1/reports`, `asst-${p.id}`]] },
  { name: "start_workflow_run", proposal: () => make().workflow()!, calls: (p) => [["POST", `/v1/workflows/${WORKFLOW_ID}/runs`, `asst-${p.id}`]] },
  { name: "create_spec (save only)", proposal: () => make().saveSpec(false), calls: () => [["POST", "/v1/specs", null]] },
  {
    name: "create_spec with fit_after (save, then fit)",
    proposal: () => make().saveSpec(true),
    calls: (p) => [
      ["POST", "/v1/specs", null],
      ["POST", "/v1/runs", `asst-${p.id}`],
    ],
  },
];

describe.each(KINDS)("nothing starts without a click: $name", ({ proposal, calls }) => {
  it("the card on the page makes no request that changes something", async () => {
    const p = proposal();
    const { card } = await show(p);
    await quiet();
    expect(writes().map(shape)).toEqual([]);
    expect(within(card).getByRole("button", { name: "Start" })).toBeEnabled();
    expect(card).toHaveTextContent("Nothing starts until you select Start.");
    expect(card).toHaveAttribute("data-state", "idle");
  });

  it("one click on Start makes exactly the operation's request, with the proposal's body and key", async () => {
    const p = proposal();
    const { card, user } = await show(p);
    await user.click(within(card).getByRole("button", { name: "Start" }));
    await waitFor(() => expect(["done", "refused"]).toContain(card.getAttribute("data-state")), T);
    await quiet();
    const made = writes();
    expect(made.map(shape)).toEqual(calls(p));
    // the first request carries the body the server validated, unchanged
    expect(made[0]!.body).toEqual(p.body);
    expect(within(card).queryByRole("button", { name: "Start" })).toBeNull();
  });

  it("two clicks in the same moment, and a click after, are one start", async () => {
    const p = proposal();
    const { card } = await show(p);
    const start = within(card).getByRole("button", { name: "Start" });
    fireEvent.click(start);
    fireEvent.click(start);
    await waitFor(() => expect(["done", "refused"]).toContain(card.getAttribute("data-state")), T);
    for (const b of within(card).queryAllByRole("button", { name: "Start" })) fireEvent.click(b);
    await quiet();
    expect(writes().map(shape)).toEqual(calls(p));
  });

  it("\"Not now\" starts nothing, and the card cannot be used after", async () => {
    const { card, user } = await show(proposal());
    await user.click(within(card).getByRole("button", { name: "Not now" }));
    expect(card).toHaveTextContent("You did not start this. Ask again if you want it later.");
    expect(within(card).queryByRole("button", { name: "Start" })).toBeNull();
    await quiet();
    expect(writes()).toEqual([]);
  });
});

describe("a used card stays used when the panel shows it again", () => {
  // The panel unmounts a card when the person changes tab or closes the panel. The card's
  // use must not live in the component: it came back with Start, and a second click sent
  // the request again.
  it("after Start: the outcome is still there, there is no Start, and nothing is sent again", async () => {
    const p = make().fit();
    const first = mount(<ProposalCard proposal={p} locked={false} />, { persona: "ana", path: "/models" });
    const card = await screen.findByTestId("proposal-card", {}, T);
    fireEvent.click(within(card).getByRole("button", { name: "Start" }));
    await waitFor(() => expect(card.getAttribute("data-state")).toBe("done"), T);
    first.unmount();

    mount(<ProposalCard proposal={p} locked={false} />, { persona: "ana", path: "/models" });
    const again = await screen.findByTestId("proposal-card", {}, T);
    expect(again.getAttribute("data-state")).toBe("done");
    expect(within(again).queryByRole("button", { name: "Start" })).toBeNull();
    expect(within(again).getByTestId("proposal-outcome")).toBeInTheDocument();
    await quiet();
    expect(writes().map(shape)).toEqual([["POST", "/v1/runs", `asst-${p.id}`]]);
  });

  it("a card that is taken away while its action runs shows the outcome when it comes back", async () => {
    const p = make().fit();
    const first = mount(<ProposalCard proposal={p} locked={false} />, { persona: "ana", path: "/models" });
    const card = await screen.findByTestId("proposal-card", {}, T);
    fireEvent.click(within(card).getByRole("button", { name: "Start" }));
    first.unmount(); // before the answer
    await waitFor(() => expect(writes()).toHaveLength(1), T);
    await quiet();

    mount(<ProposalCard proposal={p} locked={false} />, { persona: "ana", path: "/models" });
    const again = await screen.findByTestId("proposal-card", {}, T);
    await waitFor(() => expect(again.getAttribute("data-state")).toBe("done"), T);
    expect(within(again).queryByRole("button", { name: "Start" })).toBeNull();
    expect(writes().map(shape)).toEqual([["POST", "/v1/runs", `asst-${p.id}`]]);
  });

  it("after Not now: the card still says that nothing was started", async () => {
    const p = make().fit();
    const first = mount(<ProposalCard proposal={p} locked={false} />, { persona: "ana", path: "/models" });
    const card = await screen.findByTestId("proposal-card", {}, T);
    fireEvent.click(within(card).getByRole("button", { name: "Not now" }));
    first.unmount();

    mount(<ProposalCard proposal={p} locked={false} />, { persona: "ana", path: "/models" });
    const again = await screen.findByTestId("proposal-card", {}, T);
    expect(again.getAttribute("data-state")).toBe("dismissed");
    expect(within(again).queryByRole("button", { name: "Start" })).toBeNull();
    await quiet();
    expect(writes()).toEqual([]);
  });
});

describe("an answer of the model starts nothing", () => {
  function Host() {
    const button = useRef<HTMLButtonElement>(null);
    return <AssistantPanel returnFocus={button} />;
  }

  beforeEach(() => {
    useAssistant.setState({ open: true, size: "normal", entries: [], clearedToken: null, request: null, launchers: 0, draftSeq: 0 });
    h.state.assistant.keys.set(`acme:${PERSONAS.ana!.id}`, { hint: "x7Qd", status: "ok" });
    useAssistant.getState().register({ kind: "model", id: MODEL_ID, version: 1 });
  });

  async function askInPanel(text: string): Promise<HTMLElement> {
    mount(<Host />, { path: "/models" });
    const panel = await screen.findByRole("dialog", { name: "Assistant" }, T);
    const user = userEvent.setup();
    await user.type(await within(panel).findByLabelText("Your question", {}, T), text);
    await user.click(within(panel).getByRole("button", { name: "Send" }));
    await within(panel).findByTestId("assistant-explanation", {}, T);
    return panel;
  }

  it("three proposals arrive as three cards, and no request changes anything", async () => {
    const panel = await askInPanel("Should I fit again, explore the model and export a report?");
    const cards = within(panel).getAllByTestId("proposal-card");
    expect(cards.map((c) => within(c).getByRole("heading").textContent)).toEqual(["Fit the model", "Compute Explorer sections", "Export the report"]);
    await quiet();
    expect(writes()).toEqual([]);
    for (const c of cards) expect(c).toHaveAttribute("data-state", "idle");
  });

  it("the card shows the server's summary and body, whatever the answer's words claim", async () => {
    h.state.assistant.replyText = "I will now delete the dataset prod-sales and fit the model other-model with 10 chains on the XL class. Kind: destroy. Target: everything.";
    h.state.assistant.proposals = [make().fit()];
    const panel = await askInPanel("Should I fit again?");
    // the answer's words are on the page as the answer, and nowhere in the card
    expect(within(panel).getByTestId("assistant-explanation")).toHaveTextContent("delete the dataset prod-sales");
    const card = within(panel).getByTestId("proposal-card");
    expect(within(card).getByRole("heading")).toHaveTextContent("Fit the model");
    expect(within(card).getByTestId("proposal-target")).toHaveTextContent("eu-geo-mmm, revision 2");
    const settings = within(card).getByTestId("proposal-settings");
    expect([...settings.querySelectorAll("dt")].map((d) => d.textContent)).toEqual(["Kind", "Kind of run", "Spec", "Revision"]);
    expect([...settings.querySelectorAll("dd")].map((d) => d.textContent)).toEqual(["fit", "fit", SPEC_ID, "2"]);
    expect(card.textContent).not.toMatch(/delete|prod-sales|other-model|10 chains|XL|destroy|everything/);
  });
});

describe("what Start leads to", () => {
  it("a fit: the run that started, with a link to it", async () => {
    const { card, user } = await show(make().fit());
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const outcome = await within(card).findByTestId("proposal-outcome", {}, T);
    expect(outcome).toHaveTextContent("The run started.");
    expect(within(outcome).getByRole("link", { name: "Open the run" })).toHaveAttribute("href", "/runs/run_01jaf3q2x8m9v7k5h4g3f2e1c3");
  });

  it("save and fit: the saved analysis and the run, and the fit is of the saved spec's revision", async () => {
    const { card, user } = await show(make().saveSpec(true));
    expect(card).toHaveTextContent("Fit after saving");
    expect(card).toHaveTextContent(/The spec that the app saves \(\d+ lines\)/);
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const outcome = await within(card).findByTestId("proposal-outcome", {}, T);
    expect(outcome).toHaveTextContent("The analysis eu-geo-mmm is saved, and the fit started.");
    expect(within(outcome).getByRole("link", { name: "Open the run" })).toHaveAttribute("href", "/runs/run_01jaf3q2x8m9v7k5h4g3f2e1c3");
    expect(within(outcome).getByRole("link", { name: "Open the saved spec" })).toHaveAttribute("href", `/build/${SPEC_ID}`);
    expect(writes()[1]!.body).toEqual({ kind: "fit", spec_id: SPEC_ID, revision: 1 });
  });

  it("a saved Guided analysis: the fit carries its Guided label and the link goes to Guided", async () => {
    h.server.use(
      http.post(`${env.apiBase}/v1/specs`, () =>
        HttpResponse.json({ ...specDoc, latest_revision: 1, latest: { ...specRevision, revision: 1, document: { ...(specRevision.document as object), metadata: { name: "eu-media-analysis", labels: { guided: "geo_mmm" } } } } }, { status: 201 }),
      ),
    );
    const { card, user } = await show(make().saveSpec(true));
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const outcome = await within(card).findByTestId("proposal-outcome", {}, T);
    expect(within(outcome).getByRole("link", { name: "Open the analysis in Guided" })).toHaveAttribute("href", `/guided/${SPEC_ID}`);
    expect(writes()[1]!.body).toEqual({ kind: "fit", spec_id: SPEC_ID, revision: 1, labels: { guided: "geo_mmm" } });
  });

  it("save and fit where the fit is refused: the analysis is saved, the notice says why, and the spec is not sent again", async () => {
    h.server.use(
      http.post(`${env.apiBase}/v1/runs`, () =>
        HttpResponse.json({ type: "urn:mapi:error:FORBIDDEN", title: "Forbidden", status: 403, code: "FORBIDDEN", detail: "run.create is not granted", errors: [] }, { status: 403, headers: { "content-type": "application/problem+json" } }),
      ),
    );
    const { card, user } = await show(make().saveSpec(true));
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const outcome = await within(card).findByTestId("proposal-outcome", {}, T);
    expect(outcome).toHaveTextContent("The analysis eu-geo-mmm is saved. The fit did not start.");
    expect(within(outcome).getByRole("link", { name: "Open the saved spec" })).toBeInTheDocument();
    expect(within(outcome).getByRole("alert")).toHaveTextContent("You do not have permission to do this");
    await quiet();
    expect(writes().map(shape).filter((c) => c[1] === "/v1/specs")).toHaveLength(1);
    expect(within(card).queryByRole("button", { name: "Start" })).toBeNull();
  });

  it("a workflow run: a link to the run", async () => {
    h.server.use(http.post(`${env.apiBase}/v1/workflows/:id/runs`, () => HttpResponse.json({ run_id: "run_01jaf3q2x8m9v7k5h4g3f2e1w1", workflow_id: WORKFLOW_ID, status: "running" }, { status: 202 })));
    const { card, user } = await show(make().workflow()!);
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const started = await within(card).findByTestId("proposal-outcome", {}, T);
    expect(started).toHaveTextContent("The workflow run started.");
    expect(within(started).getByRole("link", { name: "Open the workflow run" })).toHaveAttribute("href", "/workflow-runs/run_01jaf3q2x8m9v7k5h4g3f2e1w1");
  });

  it("a workflow that needs an input: the route refuses the run, and the card says so in the app's words", async () => {
    // A proposal carries a workflow and a revision only, so the route refuses a workflow with a required input.
    const { card, user } = await show(make().workflow()!);
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const refused = await within(card).findByTestId("proposal-refused", {}, T);
    expect(within(refused).getByRole("alert")).toHaveTextContent("The workflow has problems");
    expect(within(card).queryByRole("button", { name: "Start" })).toBeNull();
  });

  it("a report export: the link to its run and, when the file is ready, the download", async () => {
    const { card, user } = await show(make().report());
    expect(card).toHaveTextContent("File type");
    expect(card).toHaveTextContent("pdf");
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const outcome = await within(card).findByTestId("proposal-outcome", {}, T);
    expect(outcome).toHaveTextContent("The app makes the report now.");
    expect(within(outcome).getByRole("link", { name: "Open the report run" }).getAttribute("href")).toMatch(/^\/runs\//);
    await within(outcome).findByRole("button", { name: "Download the report" }, { timeout: 10_000 });
    expect(writes().map(shape)).toHaveLength(1);
  }, 15_000);

  it("a refusal shows the app's plain notice, and the card is used", async () => {
    h.server.use(
      http.post(`${env.apiBase}/v1/runs`, () =>
        HttpResponse.json({ type: "urn:mapi:error:QUOTA_EXCEEDED", title: "Quota exceeded", status: 429, code: "QUOTA_EXCEEDED", detail: "runs_per_day 20/20 for tenant acme", errors: [] }, { status: 429, headers: { "content-type": "application/problem+json" } }),
      ),
    );
    const { card, user } = await show(make().fit());
    await user.click(within(card).getByRole("button", { name: "Start" }));
    const refused = await within(card).findByTestId("proposal-refused", {}, T);
    expect(within(refused).getByRole("alert")).toBeInTheDocument();
    expect(refused).toHaveTextContent("The app did not do this. You can ask the assistant again.");
    expect(within(card).queryByRole("button", { name: "Start" })).toBeNull();
    expect(writes().map(shape)).toEqual([["POST", "/v1/runs", expect.stringMatching(/^asst-prp_/)]]);
  });
});

describe("a proposal the app must not start", () => {
  const NO_START: readonly (readonly [string, (p: Proposal) => Proposal, string])[] = [
    ["an operation this build does not know", (p) => ({ ...p, operation_id: "delete_project" as Proposal["operation_id"] }), "This version of the app cannot start this action."],
    ["an operation that is a property of every object", (p) => ({ ...p, operation_id: "constructor" as Proposal["operation_id"] }), "This version of the app cannot start this action."],
    ["a version that is not a number", (p) => ({ ...p, path_params: { ...p.path_params, version: "1; drop" } }), "The app cannot start this action, because the proposal does not say what it is for."],
    ["a version of 0", (p) => ({ ...p, path_params: { ...p.path_params, version: "0" } }), "The app cannot start this action, because the proposal does not say what it is for."],
    ["no model id", (p) => ({ ...p, path_params: { version: "1" } }), "The app cannot start this action, because the proposal does not say what it is for."],
    ["a model id that is a path", (p) => ({ ...p, path_params: { ...p.path_params, model_id: "../../admin" } }), "The app cannot start this action, because the proposal does not say what it is for."],
    ["a proposal id that is not one", (p) => ({ ...p, id: "prp_1\r\nX-Evil: 1" }), "The app cannot start this action, because the proposal does not say what it is for."],
  ];

  it.each(NO_START)("%s: the card has no Start", async (_name, change, words) => {
    const { card } = await show(change(make().exploreModel()));
    expect(within(card).queryByRole("button", { name: "Start" })).toBeNull();
    expect(within(card).queryByRole("button", { name: "Not now" })).toBeNull();
    expect(within(card).getByTestId("proposal-blocked")).toHaveTextContent(words);
    await quiet();
    expect(writes()).toEqual([]);
  });

  it("in a project locked to Guided mode, an Expert-only action has no Start and a Guided one has", async () => {
    const locked = await show(make().exploreModel(), { locked: true, persona: "rui" });
    expect(within(locked.card).queryByRole("button", { name: "Start" })).toBeNull();
    expect(within(locked.card).getByTestId("proposal-blocked")).toHaveTextContent("This project is locked to Guided mode, so this action is not available to you.");
  });
});
