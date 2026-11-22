/**
 * The mock of the assistant routes (`mocks/assistant.ts`), through real requests: it never
 * gives a key back, it answers as the server does for each kind of key, and its narrative
 * route always answers with a narrative (the template's, the model's, or the template's with
 * the reason the model's is missing). Also: what the mock's export does with a narrative.
 *
 * The keys below are test text, not keys.
 */
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { env } from "@/env";
import * as fx from "@/mocks/fixtures";
import { createHandlers, createState } from "@/mocks/handlers";
import { mockCsrfToken, MOCK_SESSION_KEY, PERSONAS } from "@/mocks/tenancy";
import type { ReportExport, ReportNarrativePlan } from "@/features/reports/types";

import type { AssistantAvailability } from "./copy";

const API = env.apiBase.startsWith("http") ? env.apiBase : `http://localhost${env.apiBase}`;
const KEY_URL = `${API}/v1/tenants/acme/assistant/key`;
const NARRATIVE_URL = `${API}/v1/models/${fx.MODEL_ID}/versions/1/report-narrative`;
const REPORTS_URL = `${API}/v1/models/${fx.MODEL_ID}/versions/1/reports`;
const CANARY = "CANARY-not-a-real-key-7f3a91c2e5-Zq9X";

let state = createState();
const server = setupServer(...createHandlers(state));
const answers: string[] = [];

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
beforeEach(() => {
  state = createState();
  server.resetHandlers(...createHandlers(state));
  answers.length = 0;
  as("ana");
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

let persona = "ana";
function as(id: string) {
  persona = id;
  localStorage.setItem(MOCK_SESSION_KEY, id);
}

/** A request as the web app sends it; every answer's status line, headers and body are kept as text. */
async function call(method: string, url: string, body?: unknown, project: string | null = "acme/growth") {
  const res = await fetch(url, {
    method,
    headers: {
      ...(body !== undefined ? { "content-type": "application/json" } : {}),
      ...(project ? { "X-Mapi-Project": project } : {}),
      "X-CSRF-Token": mockCsrfToken(PERSONAS[persona]!),
      "Idempotency-Key": "00000000-0000-4000-8000-000000000001",
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });
  const text = await res.text();
  answers.push(`${res.status} ${JSON.stringify([...res.headers.entries()])} ${text}`);
  return { status: res.status, json: text ? (JSON.parse(text) as Record<string, unknown>) : null, headers: res.headers };
}

const putKey = (key: unknown) => call("PUT", KEY_URL, { key }, null);

describe("the key routes of the mock", () => {
  it("stores the last four characters, a status and a time, and never gives the key back", async () => {
    expect((await call("GET", KEY_URL, undefined, null)).json).toEqual({ status: "none" });
    const put = await putKey(CANARY);
    expect(put.status).toBe(200);
    expect(put.json).toEqual({ hint: "Zq9X", status: "ok", checked_at: expect.any(String) as string });
    expect(put.headers.get("cache-control")).toBe("no-store");
    expect((await call("GET", KEY_URL, undefined, null)).json).toEqual(put.json);
    expect(JSON.stringify([...state.assistant.keys.entries()])).not.toContain(CANARY);
    expect((await call("DELETE", KEY_URL, undefined, null)).status).toBe(204);
    expect((await call("DELETE", KEY_URL, undefined, null)).status).toBe(204);
    expect((await call("GET", KEY_URL, undefined, null)).json).toEqual({ status: "none" });
  });

  it("refuses, stores as unchecked, or turns away a key as the server does, with nothing of the key in any answer", async () => {
    const refused = await putKey(`${CANARY}-refused`);
    expect([refused.status, refused.json?.code]).toEqual([422, "ASSISTANT_KEY_INVALID"]);
    expect(state.assistant.keys.size).toBe(0);

    const short = await putKey("CANARY-short");
    expect([short.status, short.json?.code]).toEqual([422, "SCHEMA_INVALID"]);
    expect(short.json?.errors).toEqual([expect.objectContaining({ pointer: "/body/key", message: expect.stringContaining("between 20 and 256 characters") as string })]);
    const spaced = await putKey(`${CANARY} with a space`);
    expect((spaced.json?.errors as { message: string }[])[0]?.message).toContain("a space, a line break");
    expect((await putKey({ [CANARY]: 1 })).status).toBe(422);

    const unchecked = await putKey(`${CANARY}-unchecked-K4t2`);
    expect(unchecked.json).toEqual({ hint: "K4t2", status: "unchecked" });

    state.assistant.provider = "off";
    const off = await putKey(CANARY);
    expect([off.status, off.json?.code]).toEqual([503, "ASSISTANT_UNAVAILABLE"]);
    expect(off.json?.errors).toEqual([expect.objectContaining({ pointer: "/reason", message: "off" })]);
    // the key that was stored before stays, and can still be read and removed
    expect((await call("GET", KEY_URL, undefined, null)).json).toEqual({ hint: "K4t2", status: "unchecked" });

    state.assistant.provider = "gemini";
    state.tenancy.killSwitches.assistant_enabled = false;
    expect((await putKey(CANARY)).status).toBe(503);
    state.tenancy.killSwitches.assistant_enabled = true;
    state.assistant.residencyBlocked.add("acme");
    expect((await putKey(CANARY)).json?.errors).toEqual([expect.objectContaining({ pointer: "/reason", message: "residency" })]);

    expect(answers.filter((a) => a.includes("CANARY"))).toEqual([]);
  });

  it("keeps one key for each person, and gives a client user and a stranger nothing", async () => {
    await putKey(CANARY);
    as("vic");
    expect((await call("GET", KEY_URL, undefined, null)).json).toEqual({ status: "none" });
    await putKey("a-viewers-own-test-key-0000-Vv11");
    expect(state.assistant.keys.size).toBe(2);
    as("cleo");
    expect([403, 404]).toContain((await call("GET", KEY_URL, undefined, null)).status);
    expect([403, 404]).toContain((await putKey(CANARY)).status);
    as("rui");
    expect((await call("GET", `${API}/v1/tenants/globex/assistant/key`, undefined, null)).status).toBe(404);
    expect(state.assistant.keys.size).toBe(2);
  });
});

describe("GET /v1/assistant of the mock", () => {
  const availability = async () => (await call("GET", `${API}/v1/assistant`)).json as unknown as AssistantAvailability;

  it("says why the assistant is not available, and what a project's level allows", async () => {
    expect(await availability()).toEqual({ available: false, reason: "no_key", data: "summaries", key_status: "none", model: "gemini-4-neon", needs_paid_key: true, tasks: [] });
    await putKey(CANARY);
    expect(await availability()).toEqual({ available: true, data: "summaries", key_status: "ok", model: "gemini-4-neon", needs_paid_key: true, tasks: ["explain", "choose_model", "setup_analysis", "report_plan"] });

    // a project that sends nothing keeps the help that needs no project data
    state.tenancy.projects.set("acme/growth", { ...state.tenancy.projects.get("acme/growth")!, assistant_data: "off" });
    expect(await availability()).toMatchObject({ available: true, data: "off", tasks: ["choose_model"] });

    state.assistant.keys.set(`acme:${PERSONAS.ana!.id}`, { hint: "Zq9X", status: "invalid" });
    expect(await availability()).toMatchObject({ available: false, reason: "key_invalid", tasks: [] });
    state.assistant.provider = "off";
    // a server with the assistant off names no model
    expect(await availability()).toMatchObject({ available: false, reason: "off", model: null, needs_paid_key: false });
  });

  it("takes the project's level from the project, as an admin's PATCH set it", async () => {
    const patched = await call("PATCH", `${API}/v1/tenants/acme/projects/growth`, { assistant_data: "details" }, null);
    expect(patched.json).toMatchObject({ id: "growth", assistant_data: "details" });
    expect((await availability()).data).toBe("details");
    const listed = (await call("GET", `${API}/v1/tenants/acme/projects?limit=200`, undefined, null)).json as { items: { id: string; assistant_data?: string }[] };
    expect(listed.items.find((p) => p.id === "growth")?.assistant_data).toBe("details");
    expect(listed.items.find((p) => p.id === "retail")).not.toHaveProperty("assistant_data");
    as("rui");
    expect((await call("PATCH", `${API}/v1/tenants/acme/projects/growth`, { assistant_data: "off" }, null)).status).toBe(403);
  });
});

describe("the narrative route of the mock", () => {
  const plan = async (body: unknown, url = NARRATIVE_URL) => (await call("POST", url, body)).json as unknown as ReportNarrativePlan;

  it("gives the template's narrative for any model version, with no model call", async () => {
    const p = await plan({ use_assistant: false });
    expect(p.narrative.source).toBe("template");
    expect(p.fallback).toBeUndefined();
    expect(p.usage.total_tokens).toBe(0);
    expect(p.narrative.order).toEqual(["core.ppc_fan"]);
    expect(p.narrative.chart_notes).toEqual([{ chart_id: "core.ppc_fan", finding: "Posterior predictive fan", so_what: "The band is where the model expects 90% of weeks." }]);
    const other = await plan({ use_assistant: false }, `${API}/v1/models/mdl_01jaf3zzzzzzzzzzzzzzzzzzzz/versions/7/report-narrative`);
    expect(other.narrative.source).toBe("template");
    expect(other.narrative.summary?.[0]).toContain("version 7");
  });

  it("falls back to the template with the reason while the model path cannot be taken", async () => {
    const none = await plan({});
    expect(none.fallback).toEqual({ kind: "no_key", code: "ASSISTANT_NO_KEY" });
    expect(none.narrative).toEqual((await plan({ use_assistant: false })).narrative);

    await putKey(CANARY);
    state.assistant.narrativeFallback = "timeout";
    expect((await plan({})).fallback).toEqual({ kind: "timeout", code: "ASSISTANT_UNAVAILABLE" });
    state.assistant.narrativeFallback = null;
    state.tenancy.projects.set("acme/growth", { ...state.tenancy.projects.get("acme/growth")!, assistant_data: "off" });
    const off = await plan({});
    expect(off.fallback).toEqual({ kind: "project_data_off", code: "ASSISTANT_UNAVAILABLE" });
    expect(off.narrative.source).toBe("template");
  });

  it("gives the model's narrative when the caller has a key, for a viewer too", async () => {
    as("vic");
    await putKey("a-viewers-own-test-key-0000-Vv11");
    const p = await plan({ audience: "business" });
    expect(p.fallback).toBeUndefined();
    expect(p.narrative.source).toBe("assistant");
    expect(p.narrative.order).toEqual(["core.ppc_fan"]);
    expect(p.usage.total_tokens).toBeGreaterThan(0);
    expect(answers.filter((a) => a.includes("Vv11") && !a.includes('"hint"'))).toEqual([]);
  });
});

describe("the mock's export with a narrative", () => {
  const start = async (body: unknown) => {
    const res = await call("POST", REPORTS_URL, body);
    return { status: res.status, report: res.json as unknown as ReportExport & { detail?: string } };
  };
  const base = { format: "pptx", template: { kind: "builtin", name: "light" } };

  it("treats other words as another export, and the same words as the same one", async () => {
    const narrative = { source: "template", summary: ["My words."], order: ["core.ppc_fan"] };
    const plain = await start(base);
    expect((await start(base)).report).toMatchObject({ id: plain.report.id, reused: true });
    const worded = await start({ ...base, narrative });
    expect(worded.report.reused).toBe(false);
    expect(worded.report.id).not.toBe(plain.report.id);
    expect((await start({ ...base, narrative })).report).toMatchObject({ id: worded.report.id, reused: true });
  });

  it("gives a chart the narrative leaves out no page, and names it as left out by choice", async () => {
    state.reports.exportPolls = 0;
    const out = await start({ ...base, narrative: { source: "template", leave_out: ["core.ppc_fan"] } });
    expect(out.report.state).toBe("ready");
    expect(out.report.charts).toEqual([{ id: "core.ppc_fan", title: "Posterior predictive fan", drawn: false, reason: "left_out", message: "This chart was left out of the report by choice. Open the model in the app to see the chart." }]);
    expect(out.report.pages).toBe(7);
  });

  it("refuses a narrative that names a chart the report does not have, or one chart in both lists", async () => {
    const unknown = await start({ ...base, narrative: { source: "template", order: ["no.such_chart"] } });
    expect(unknown.status).toBe(422);
    expect(unknown.report.detail).toContain("no.such_chart");
    expect((await start({ ...base, narrative: { source: "template", order: ["core.ppc_fan"], leave_out: ["core.ppc_fan"] } })).status).toBe(422);
  });
});
