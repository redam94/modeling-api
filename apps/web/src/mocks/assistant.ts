/**
 * MSW emulation of the v0.24 assistant routes the settings cards and the export dialog use:
 * a person's own key (`GET | PUT | DELETE /v1/tenants/{t}/assistant/key`), availability in a
 * project (`GET /v1/assistant`) and the narrative of a report
 * (`POST /v1/models/{id}/versions/{v}/report-narrative`).
 *
 * It is not the server. What it keeps of the real behaviour, because the pages rely on it:
 *
 * - a key is never kept and never returned: the mock stores the last four characters, a
 *   status and a time, and no answer or error of it holds anything else of what was sent;
 * - a key is one per person and workspace; a client user and a person outside the workspace
 *   get 404;
 * - a malformed key answers 422 with the server's fixed words; a key the provider refuses
 *   answers 422 `ASSISTANT_KEY_INVALID` and is not stored (here: a key with the word
 *   "refused" in it); a key the provider could not check is stored as `unchecked` (a key
 *   with the word "unchecked" in it); any other key is `ok`;
 * - while the assistant is off (the state's `provider`, or the operator's kill switch) or the
 *   workspace's region is not served, `PUT` answers 503 `ASSISTANT_UNAVAILABLE` with the
 *   reason in `errors[0]` (pointer `/reason`) and takes no key; `GET` and `DELETE` still work;
 * - the narrative route always answers 200 with a narrative. `use_assistant: false` gives the
 *   template's. Otherwise the answer is the model's (`source: "assistant"`) when the caller
 *   has a key and the project sends at least summaries, and else the template's with a
 *   `fallback` that says why. `narrativeFallback` makes the next model answers fall back.
 *
 * v0.24, the panel: `POST /v1/assistant/turns` answers one turn of `explain`, `choose_model` or
 * `setup_analysis` in the shape of `mapi_spec.assistant.AssistantTurnResponse`:
 *
 * - a `reply` with a signature, the task's structured `result` and at most three `proposals`,
 *   or a `fallback`; always `usage`. Nothing a proposal names is ever run by the mock;
 * - the same order of reasons as the server: off, region, no key, a key that does not work,
 *   then the project's data level (`choose_model` needs none), then the day's allowance;
 * - the per-minute limit answers 429 with `Retry-After`, lost access answers 403, and an
 *   assistant turn that does not carry a signature this mock made, for this conversation and
 *   this place in it, answers 400 `CHAT_HISTORY_INVALID`;
 * - the body is not validated against the full contract: a context is read as `kind`, `id`
 *   and `version` and nothing else.
 *
 * What the mock's "model" says is fixed text per page kind. A test sets `state.turn`,
 * `state.replyText` or `state.proposals`; a browser test, which cannot reach the state, puts
 * one of the words of {@link TURN_WORDS} in the question (`mock:timeout`, `mock:rate`, …).
 * A question with "fit", "explor", "report" or "workflow" in it gets that proposal.
 */
import { http, HttpResponse, type HttpHandler } from "msw";

import type { components } from "@/api/schema";
import type { KillSwitches, PlotListItem, Problem } from "@/api/types";
import { env } from "@/env";
import {
  ASSISTANT_MODEL_FALLBACK,
  DATA_LEVELS,
  KEY_CHARACTERS_MESSAGE,
  KEY_LENGTH_MESSAGE,
  keyProblem,
  type AssistantAvailability,
  type AssistantData,
  type AssistantFallback,
  type AssistantFallbackKind,
  type AssistantKeyView,
  type AssistantTask,
} from "@/features/assistant/copy";
import { reportCharts } from "@/features/reports/chart-images";
import type { ReportNarrative, ReportNarrativePlan, ReportNarrativeRequest } from "@/features/reports/types";

import { mockPersonaId, mockProjectRole, PERSONAS } from "./tenancy";

const API = env.apiBase;
const PROJECT = "acme/growth";

export interface AssistantState {
  /** `<tenant>:<user>` → what the server keeps in the clear of a key. Never the key. */
  keys: Map<string, AssistantKeyView>;
  /** `MAPI_ASSISTANT_PROVIDER`: `off` turns the assistant off for every workspace. */
  provider: "gemini" | "off";
  /** Workspaces whose data region the model provider does not serve. */
  residencyBlocked: Set<string>;
  /** `MAPI_ASSISTANT_DATA_DEFAULT`: the level of a project no admin chose one for. */
  dataDefault: AssistantData;
  model: string;
  /** The model works only with a paid-tier key (`needs_paid_key`). */
  paidTier: boolean;
  /** When set, a narrative the model would write falls back for this reason. */
  narrativeFallback: AssistantFallbackKind | null;
  /** Signatures this mock made: `sig` → `<conversation>|<index>|<text>`. */
  sigs: Map<string, string>;
  /** How the next turns end instead of an answer of the model (`null`: the model answers). */
  turn: MockTurn | null;
  /** The text of the next answers (`null`: the mock's own text). */
  replyText: string | null;
  /** The proposals of the next answers (`null`: by the words of the question). */
  proposals: Proposal[] | null;
  /** The `terms` of the next explanations (`null`: the mock's own). */
  terms: string[] | null;
  /** The `next` steps of the next explanations, unchecked (`null`: the mock's own). */
  next: string[] | null;
  /** The reasons of the next chooser and setup plans (`null`: the mock's own). */
  reasons: string[] | null;
  /** The person used the day's allowance. */
  budgetSpent: boolean;
  /** Model calls the turns made (0 for every turn that fell back before the model). */
  modelCalls: number;
  seq: number;
}

/** How a turn ends when it is not an answer of the model. */
export type MockTurn = { fallback: AssistantFallbackKind } | { status: 429; retryAfter: number | null } | { status: 403 } | { status: 400 } | { status: 500 };

type S = components["schemas"];
export type Proposal = S["Proposal"];
type TurnRequest = S["AssistantTurnRequest"];
type TurnResponse = S["AssistantTurnResponse"];

/** Words in a question that make the mock end the turn another way (for browser tests). */
export const TURN_WORDS: Readonly<Record<string, MockTurn>> = {
  "mock:timeout": { fallback: "timeout" },
  "mock:model_error": { fallback: "model_error" },
  "mock:invalid_output": { fallback: "invalid_output" },
  "mock:blocked": { fallback: "blocked" },
  "mock:budget": { fallback: "budget" },
  "mock:rate": { status: 429, retryAfter: 42 },
  "mock:forbidden": { status: 403 },
  "mock:history": { status: 400 },
};

/** A question with this word gets an answer whose text holds markup, a link, an image and a script. */
export const MARKUP_WORD = "mock:markup";
export const MARKUP_TEXT = 'Read <b>this</b> <img src="https://evil.example/x.png" onerror="alert(1)"> <script>alert(2)</script> [click here](https://evil.example/a) ![pic](https://evil.example/p.png) <a href="javascript:alert(3)">link</a>';

export function createAssistantState(): AssistantState {
  return {
    keys: new Map(),
    provider: "gemini",
    residencyBlocked: new Set(),
    dataDefault: "summaries",
    model: ASSISTANT_MODEL_FALLBACK,
    paidTier: true,
    narrativeFallback: null,
    sigs: new Map(),
    turn: null,
    replyText: null,
    proposals: null,
    terms: null,
    next: null,
    reasons: null,
    budgetSpent: false,
    modelCalls: 0,
    seq: 0,
  };
}

export interface AssistantDeps {
  killSwitches: () => KillSwitches;
  /** What an admin chose for `tenant/project`, or `null`. */
  projectData: (key: string) => AssistantData | null;
  /** The plots of a model version (the charts of its report). */
  plots: (modelId: string, version: number) => PlotListItem[];
  /** The name of a model, for the words of its report (`null`: the mock has no name for it). */
  modelName: (modelId: string) => string | null;
  /** v0.24, the panel. The state of a run (`null`: the mock has no such run). */
  runState?: (runId: string) => string | null;
  /** The catalog items that fit the answers of Help me choose, ranked by the mock's own chooser. */
  recommend?: (answers: Record<string, string[]>) => S["ChooserResult"];
  /** What a proposal names: a saved spec, a model, a dataset and a workflow of the mock. */
  things?: MockThings;
}

export interface MockThings {
  spec: { id: string; name: string; revision: number; yaml: string };
  model: { id: string; name: string; version: number };
  dataset: { id: string; name: string; ref: string; version: number };
  workflow: { id: string; name: string; revision: number } | null;
}

function problem(status: number, code: Problem["code"], title: string, detail?: string, errors: Problem["errors"] = []) {
  return HttpResponse.json(
    { type: `urn:mapi:error:${code}`, title, status, code, detail: detail ?? null, errors } satisfies Problem,
    { status, headers: { "content-type": "application/problem+json", "cache-control": "no-store" } },
  );
}

/** `mapi_spec.assistant.ASSISTANT_TASK_DATA`: the least data level each task needs. */
const TASK_DATA: Readonly<Record<AssistantTask, AssistantData>> = { explain: "summaries", choose_model: "off", setup_analysis: "summaries", report_plan: "summaries" };
const TASKS: readonly AssistantTask[] = ["explain", "choose_model", "setup_analysis", "report_plan"];
const allows = (level: AssistantData, needed: AssistantData) => DATA_LEVELS.indexOf(level) >= DATA_LEVELS.indexOf(needed);

/** `mapi_spec.assistant.ASSISTANT_FALLBACK_CODES`. */
const FALLBACK_CODE: Readonly<Record<AssistantFallbackKind, AssistantFallback["code"]>> = {
  no_key: "ASSISTANT_NO_KEY",
  key_invalid: "ASSISTANT_KEY_INVALID",
  off: "ASSISTANT_UNAVAILABLE",
  project_data_off: "ASSISTANT_UNAVAILABLE",
  residency: "ASSISTANT_UNAVAILABLE",
  budget: "ASSISTANT_BUDGET_EXHAUSTED",
  timeout: "ASSISTANT_UNAVAILABLE",
  model_error: "ASSISTANT_UNAVAILABLE",
  invalid_output: "ASSISTANT_UNAVAILABLE",
  blocked: "ASSISTANT_UNAVAILABLE",
};

const NO_USAGE = { input_tokens: 0, output_tokens: 0, thought_tokens: 0, total_tokens: 0, model_calls: 0, tool_calls: 0 };

/** The signed-in member of `tenant` (viewer and up somewhere in it), or the 401/404 a caller gets. */
function member(tenant: string): { userId: string; slot: string } | Response {
  const id = mockPersonaId();
  const p = id ? PERSONAS[id] : null;
  if (!p) return problem(401, "UNAUTHENTICATED", "Authentication required", "sign in to continue");
  const roles = [p.tenants[tenant] ?? null, ...Object.entries(p.projects).filter(([key]) => key.startsWith(`${tenant}/`)).map(([, role]) => role)];
  if (!roles.some((r) => r !== null && r !== "client")) return problem(404, "NOT_FOUND", "Not found", "no such workspace");
  return { userId: p.id, slot: `${tenant}:${p.id}` };
}

/** Why the assistant is off for `tenant` as a whole, or `null`. */
function gate(state: AssistantState, deps: AssistantDeps, tenant: string): "off" | "residency" | null {
  if (state.provider === "off" || deps.killSwitches().assistant_enabled === false) return "off";
  return state.residencyBlocked.has(tenant) ? "residency" : null;
}

const UNAVAILABLE_TEXT = {
  off: "The assistant is turned off on this server, so no API key is taken now.",
  residency: "This workspace keeps its data in a region the model provider does not serve, so the assistant is not available here and no API key is taken.",
} as const;

/** The narrative the template writes for these charts: the same words for the same charts. */
export function mockTemplateNarrative(name: string, version: number, plots: readonly PlotListItem[], request: ReportNarrativeRequest = {}): ReportNarrative {
  const charts = reportCharts(plots);
  return {
    audience: request.audience ?? "business",
    length: request.length ?? "full",
    summary: [`This report shows the results of ${name}, version ${version}.`, "Read the checks before you plan with these numbers."],
    chart_notes: charts.map((c) => ({ chart_id: c.id, finding: c.title, ...(c.caption_plain ? { so_what: c.caption_plain } : {}) })),
    order: charts.map((c) => c.id),
    leave_out: [],
    recommendations: ["Compare these results with what you know about your business before you act on them."],
    source: "template",
  };
}

/** The narrative the mock's model writes: other words, the same charts, and no number. */
function mockAssistantNarrative(name: string, version: number, plots: readonly PlotListItem[], request: ReportNarrativeRequest): ReportNarrative {
  const template = mockTemplateNarrative(name, version, plots, request);
  return {
    ...template,
    summary: [`${name} explains your results well enough to plan with.`, "The model's checks passed. The charts below show where the results come from."],
    chart_notes: (template.chart_notes ?? []).map((n) => ({ ...n, finding: `What "${n.finding}" means for your plan` })),
    recommendations: ["Keep the plan that the results support, and test one change at a time."],
    source: "assistant",
  };
}

// ------------------------------------------------------------------------------ the panel's turns

const pad26 = (n: number) => n.toString(36).padStart(26, "0");
const SIG_RE = /^[A-Za-z0-9_-]{43}$/;

/** The proposals of the mock, in the shapes of `mapi_spec.assistant_tools` (`Propose…Args.request`). */
export function mockProposals(state: Pick<AssistantState, "seq">, things: MockThings) {
  const id = () => `prp_${pad26(++state.seq)}`;
  return {
    fit: (): Proposal => ({
      id: id(),
      operation_id: "create_run",
      path_params: {},
      body: { kind: "fit", spec_id: things.spec.id, revision: things.spec.revision },
      summary: { action: "Fit the model", target: `${things.spec.name}, revision ${things.spec.revision}`, settings: [{ label: "Kind", value: "fit" }] },
      fit_after: false,
    }),
    exploreModel: (): Proposal => ({
      id: id(),
      operation_id: "explore_model_version",
      path_params: { model_id: things.model.id, version: String(things.model.version) },
      body: { sections: ["summary", "residuals"] },
      summary: { action: "Compute Explorer sections", target: `${things.model.name}, version ${things.model.version}`, settings: [{ label: "Sections", value: "summary, residuals" }] },
      fit_after: false,
    }),
    exploreData: (): Proposal => ({
      id: id(),
      operation_id: "explore_dataset_version",
      path_params: { dataset_id: things.dataset.id, version: String(things.dataset.version) },
      body: {},
      summary: { action: "Compute Explorer sections", target: `${things.dataset.name}, version ${things.dataset.version}`, settings: [{ label: "Sections", value: "all" }] },
      fit_after: false,
    }),
    report: (): Proposal => ({
      id: id(),
      operation_id: "create_model_report",
      path_params: { model_id: things.model.id, version: String(things.model.version) },
      body: { format: "pdf", template: { kind: "builtin", name: "light" } },
      summary: { action: "Export the report", target: `${things.model.name}, version ${things.model.version}`, settings: [{ label: "Format", value: "pdf" }, { label: "Template", value: "light" }] },
      fit_after: false,
    }),
    workflow: (): Proposal | null =>
      things.workflow
        ? {
            id: id(),
            operation_id: "start_workflow_run",
            path_params: { workflow_id: things.workflow.id },
            body: {},
            summary: { action: "Run the workflow", target: `${things.workflow.name}, revision ${things.workflow.revision}`, settings: [] },
            fit_after: false,
          }
        : null,
    saveSpec: (fitAfter = true): Proposal => ({
      id: id(),
      operation_id: "create_spec",
      path_params: {},
      body: { yaml: things.spec.yaml },
      summary: { action: fitAfter ? "Save the analysis and fit the model" : "Save the analysis", target: "A new Guided analysis", settings: [
          { label: "Fit after saving", value: fitAfter ? "yes" : "no" },
          // as the server writes them: the template's own question, up to 80 characters
          { label: "Which column holds the number that you want to explain, such as sales?", value: "revenue_local" },
          { label: "Which columns hold the money that you spent on each channel?", value: "spend_local" },
        ],
      },
      fit_after: fitAfter,
    }),
  };
}

/** The answers of Help me choose that the mock's "model" reads from the person's words. */
function chooserAnswersFrom(text: string): S["ChooserAnswer"][] {
  const t = text.toLowerCase();
  const goal = /forecast|next (?:quarter|month|year)/.test(t) ? "forecast" : /budget/.test(t) ? "plan_budget" : /marketing|media|spend|tv|ads?\b/.test(t) ? "explain_marketing" : "explain_drivers";
  const out: S["ChooserAnswer"][] = [{ question_id: "goal", values: [goal] }];
  const freq = /daily|each day/.test(t) ? "daily" : /weekly|each week/.test(t) ? "weekly" : /monthly|each month/.test(t) ? "monthly" : null;
  if (freq) out.push({ question_id: "frequency", values: [freq] });
  return out;
}

const GOAL_REASON: Readonly<Record<string, string>> = {
  forecast: "You want to know a future number, so a forecast fits.",
  plan_budget: "You want to plan a budget, so a model that separates each channel fits.",
  explain_marketing: "You want to know what your marketing adds to the result.",
  explain_drivers: "You want to know what moves your result.",
};

export function createAssistantHandlers(state: AssistantState, deps: AssistantDeps): HttpHandler[] {
  const KEY = `${API}/v1/tenants/:tenant/assistant/key`;
  const noStore = { headers: { "cache-control": "no-store" } };

  /** Why a task of the model cannot run for the caller in `key`, in the server's order, or `null`. */
  const unavailable = (tenant: string, slot: string): "off" | "residency" | "no_key" | "key_invalid" | null => {
    const off = gate(state, deps, tenant);
    if (off) return off;
    const status = state.keys.get(slot)?.status ?? "none";
    return status === "none" ? "no_key" : status === "invalid" ? "key_invalid" : null;
  };

  return [
    http.get(KEY, ({ params }) => {
      const m = member(String(params.tenant));
      if (m instanceof Response) return m;
      return HttpResponse.json(state.keys.get(m.slot) ?? ({ status: "none" } satisfies AssistantKeyView), noStore);
    }),
    http.put(KEY, async ({ params, request }) => {
      const tenant = String(params.tenant);
      const m = member(tenant);
      if (m instanceof Response) return m;
      const off = gate(state, deps, tenant);
      if (off) return problem(503, "ASSISTANT_UNAVAILABLE", "The assistant is not available", UNAVAILABLE_TEXT[off], [{ code: "ASSISTANT_UNAVAILABLE", pointer: "/reason", message: off, severity: "error" }]);
      // Nothing of the body leaves this handler but four characters, and nothing of it is in any error.
      const body = (await request.json().catch(() => null)) as { key?: unknown } | null;
      const key = typeof body?.key === "string" ? body.key.trim() : "";
      const wrong = keyProblem(key);
      if (wrong) {
        const message = wrong === KEY_CHARACTERS_MESSAGE ? KEY_CHARACTERS_MESSAGE : KEY_LENGTH_MESSAGE;
        return problem(422, "SCHEMA_INVALID", "Invalid request", "The request is not valid.", [{ code: "SCHEMA_INVALID", pointer: "/body/key", message, severity: "error" }]);
      }
      if (key.includes("refused")) {
        return problem(422, "ASSISTANT_KEY_INVALID", "The model provider refused the API key", "The model provider refused this API key. The key was not stored.");
      }
      const unchecked = key.includes("unchecked");
      const view: AssistantKeyView = unchecked ? { hint: key.slice(-4), status: "unchecked" } : { hint: key.slice(-4), status: "ok", checked_at: new Date().toISOString() };
      state.keys.set(m.slot, view);
      return HttpResponse.json(view, noStore);
    }),
    http.delete(KEY, ({ params }) => {
      const m = member(String(params.tenant));
      if (m instanceof Response) return m;
      state.keys.delete(m.slot);
      return new HttpResponse(null, { status: 204, headers: { "cache-control": "no-store" } });
    }),

    http.get(`${API}/v1/assistant`, ({ request }) => {
      const key = request.headers.get("X-Mapi-Project") ?? PROJECT;
      const tenant = key.split("/")[0] ?? "";
      const m = member(tenant);
      if (m instanceof Response) return m;
      if (!mockProjectRole(key)) return problem(404, "NOT_FOUND", "Not found", "no such project");
      const data = deps.projectData(key) ?? state.dataDefault;
      const reason = unavailable(tenant, m.slot);
      const body: AssistantAvailability = {
        available: reason === null,
        ...(reason ? { reason } : {}),
        data,
        key_status: state.keys.get(m.slot)?.status ?? "none",
        // the model is named whenever the assistant is set up, also to a person with no key yet
        model: state.provider === "off" ? null : state.model,
        needs_paid_key: state.provider !== "off" && state.paidTier,
        tasks: reason === null ? TASKS.filter((t) => allows(data, TASK_DATA[t])) : [],
      };
      return HttpResponse.json(body);
    }),

    http.post(`${API}/v1/assistant/turns`, async ({ request }) => {
      const key = request.headers.get("X-Mapi-Project") ?? PROJECT;
      const tenant = key.split("/")[0] ?? "";
      const m = member(tenant);
      if (m instanceof Response) return m;
      if (!mockProjectRole(key)) return problem(404, "NOT_FOUND", "Not found", "no such project");
      const body = (await request.json().catch(() => null)) as TurnRequest | null;
      const messages = body?.messages ?? [];
      const last = messages.at(-1);
      const task = body?.task;
      if (!body || (task !== "explain" && task !== "choose_model" && task !== "setup_analysis") || !last || last.role !== "user" || messages[0]?.role !== "user" || messages.some((x, i) => i > 0 && x.role === messages[i - 1]?.role)) {
        return problem(422, "SCHEMA_INVALID", "Invalid request", "The request is not valid.");
      }
      const refused = () => problem(400, "CHAT_HISTORY_INVALID", "The conversation history is not valid", "The history does not carry this server's signatures.");
      // every assistant turn carries the signature this mock made for this conversation and this place
      for (const [i, x] of messages.entries()) {
        if (x.role !== "assistant") continue;
        if (!x.sig || !SIG_RE.test(x.sig) || !body.conversation_id || state.sigs.get(x.sig) !== `${body.conversation_id}|${i}|${x.text}`) return refused();
      }
      const question = last.text;
      const word = Object.keys(TURN_WORDS).find((w) => question.includes(w));
      const how: MockTurn | null = state.turn ?? (word ? TURN_WORDS[word]! : null);
      if (how && "status" in how) {
        if (how.status === 429) {
          return HttpResponse.json(
            { type: "urn:mapi:error:RATE_LIMITED", title: "Too many requests", status: 429, code: "RATE_LIMITED", detail: "too many turns in a minute", errors: [] } satisfies Problem,
            { status: 429, headers: { "content-type": "application/problem+json", ...(how.retryAfter !== null ? { "retry-after": String(how.retryAfter) } : {}) } },
          );
        }
        if (how.status === 403) return problem(403, "FORBIDDEN", "Forbidden", "you have no access to this project");
        if (how.status === 400) return refused();
        return problem(500, "INTERNAL_ERROR", "Internal error", "the mock was told to fail");
      }
      const conversation = body.conversation_id ?? `acv_${pad26(++state.seq)}`;
      const data = deps.projectData(key) ?? state.dataDefault;
      const kind: AssistantFallbackKind | null =
        unavailable(tenant, m.slot) ?? (allows(data, TASK_DATA[task]) ? (state.budgetSpent ? "budget" : how ? how.fallback : null) : "project_data_off");
      if (kind) {
        // a turn that the model started and did not finish counts its call; the others made none
        const called = kind === "timeout" || kind === "model_error" || kind === "blocked" ? 1 : kind === "invalid_output" ? 2 : 0;
        state.modelCalls += called;
        return HttpResponse.json({ conversation_id: conversation, task, fallback: { kind, code: FALLBACK_CODE[kind] }, usage: { ...NO_USAGE, model_calls: called } } satisfies TurnResponse, noStore);
      }
      state.modelCalls += 1;
      const things = deps.things;
      const make = things ? mockProposals(state, things) : null;
      // the page context, read as three fields and nothing else
      const ctx = body.context ? { kind: String(body.context.kind), id: String(body.context.id), version: body.context.version ?? null } : null;
      const q = question.toLowerCase();
      let text: string;
      let result: NonNullable<TurnResponse["result"]>;
      let proposals: Proposal[] = [];
      if (task === "explain") {
        let terms: string[] = [];
        let next: string[] = ["help_me_choose", "open_guided"];
        text = "Tell me what you want to learn from your data. Help me choose shows the models that fit, and Guided sets one up with you.";
        if (ctx?.kind === "model") {
          text = "This model passed its checks, so you can plan with its results. The chains of the fit agree, and the error on the data that the model did not see is small.";
          terms = ["rhat", "mape"];
          next = ["open_scorecard", "open_explorer", "export_report"];
        } else if (ctx?.kind === "run") {
          const failed = deps.runState?.(ctx.id) === "failed";
          text = failed ? "This run stopped because the work was too large for the resources that it had. Your data and your settings are not wrong." : "This run finished without a problem. Its page shows what it made.";
          next = failed ? ["fit_again", "check_data"] : ["fit_again"];
        } else if (ctx?.kind === "dataset") {
          text = "This dataset has one result and the spend per channel for each market and day. It is ready for a marketing mix model.";
          next = ["open_explorer", "open_guided"];
        } else if (ctx?.kind === "spec") {
          text = "This spec describes a marketing mix model of the revenue per market. The app found no problem in its latest revision.";
          next = ["fit_again", "fix_spec"];
        }
        if (make) {
          if (/\bfit\b/.test(q)) proposals.push(make.fit());
          if (/explor/.test(q)) proposals.push(ctx?.kind === "dataset" ? make.exploreData() : make.exploreModel());
          if (/report/.test(q)) proposals.push(make.report());
          const wf = /workflow/.test(q) ? make.workflow() : null;
          if (wf) proposals.push(wf);
        }
        result = { kind: "explanation", text, terms: state.terms ?? terms, next: (state.next ?? next) as NonNullable<S["Explanation"]["next"]> };
      } else if (task === "choose_model") {
        const answers = chooserAnswersFrom(question);
        const goal = answers[0]?.values[0] ?? "explain_drivers";
        text = "I answered the questions of Help me choose from your words. The app ranked these items for you.";
        const ranking = deps.recommend?.(Object.fromEntries(answers.map((a) => [a.question_id, a.values]))) ?? null;
        const why = GOAL_REASON[goal] ?? "This fits your words best.";
        const top = ranking?.items?.[0]?.title;
        result = {
          kind: "chooser",
          answers,
          // as the server: a reason is about one ranked item and starts with that item's title
          reasons: state.reasons ?? [top ? `${top}: ${why}` : why],
          recommendations: ranking,
        };
      } else {
        const ds = things?.dataset;
        text = "I looked at the dataset and propose a marketing mix model for each market. Check the answers in Guided before you save.";
        result = {
          kind: "setup",
          answers: {
            template_id: "geo_mmm",
            name: "eu-media-analysis",
            stored_dataset: ds ? `${ds.ref}@v${ds.version}` : "dataset://default/eu_media_daily@v1",
            answers: { kpi: "revenue_local", date: "date", geo: "market", spend: ["spend_local"], frequency: "daily", holdout_periods: 8 },
          },
          reasons: state.reasons ?? ["The data has one result and the spend per channel, for each market and day."],
        };
        if (make) proposals.push(make.saveSpec(true));
      }
      if (state.proposals) proposals = state.proposals;
      if (state.replyText !== null) text = state.replyText;
      else if (question.includes(MARKUP_WORD)) text = MARKUP_TEXT;
      if (result.kind === "explanation") result = { ...result, text };
      const index = messages.length;
      const sig = `mock${(++state.seq).toString(36)}`.padEnd(43, "A").slice(0, 43);
      state.sigs.set(sig, `${conversation}|${index}|${text}`);
      const response: TurnResponse = {
        conversation_id: conversation,
        task,
        reply: { role: "assistant", text, sig },
        result,
        proposals: proposals.slice(0, 3),
        usage: { input_tokens: 2522, output_tokens: 96, thought_tokens: 598, total_tokens: 3216, model_calls: 1, tool_calls: proposals.length, model: state.model },
      };
      return HttpResponse.json(response, noStore);
    }),

    http.post(`${API}/v1/models/:modelId/versions/:version/report-narrative`, async ({ request, params }) => {
      const key = request.headers.get("X-Mapi-Project") ?? PROJECT;
      const tenant = key.split("/")[0] ?? "";
      const m = member(tenant);
      if (m instanceof Response) return m;
      const modelId = String(params.modelId);
      const version = Number(params.version);
      // As the mock's export: any model version of the project has a report.
      const name = deps.modelName(modelId) ?? "model";
      if (!mockProjectRole(key)) return problem(404, "NOT_FOUND", "Not found", "no such model version");
      const body = ((await request.json().catch(() => null)) ?? {}) as ReportNarrativeRequest;
      const plots = deps.plots(modelId, version);
      const template = mockTemplateNarrative(name, version, plots, body);
      if (body.use_assistant === false) return HttpResponse.json({ narrative: template, usage: NO_USAGE } satisfies ReportNarrativePlan);
      const data = deps.projectData(key) ?? state.dataDefault;
      const kind: AssistantFallbackKind | null = unavailable(tenant, m.slot) ?? (allows(data, TASK_DATA.report_plan) ? state.narrativeFallback : "project_data_off");
      if (kind) return HttpResponse.json({ narrative: template, fallback: { kind, code: FALLBACK_CODE[kind] }, usage: NO_USAGE } satisfies ReportNarrativePlan);
      const plan: ReportNarrativePlan = {
        narrative: mockAssistantNarrative(name, version, plots, body),
        usage: { input_tokens: 3120, output_tokens: 212, thought_tokens: 480, total_tokens: 3812, model_calls: 3, tool_calls: 2, model: state.model },
      };
      return HttpResponse.json(plan);
    }),
  ];
}
