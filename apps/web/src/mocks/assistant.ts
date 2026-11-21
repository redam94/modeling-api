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
 */
import { http, HttpResponse, type HttpHandler } from "msw";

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
}

export function createAssistantState(): AssistantState {
  return { keys: new Map(), provider: "gemini", residencyBlocked: new Set(), dataDefault: "summaries", model: ASSISTANT_MODEL_FALLBACK, paidTier: true, narrativeFallback: null };
}

export interface AssistantDeps {
  killSwitches: () => KillSwitches;
  /** What an admin chose for `tenant/project`, or `null`. */
  projectData: (key: string) => AssistantData | null;
  /** The plots of a model version (the charts of its report). */
  plots: (modelId: string, version: number) => PlotListItem[];
  /** The name of a model, for the words of its report (`null`: the mock has no name for it). */
  modelName: (modelId: string) => string | null;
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
