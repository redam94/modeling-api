/**
 * The words of the report in the Export report dialog (v0.24), against the mock API (MSW):
 * the template's narrative on the first screen, the plan step (change the words, the order,
 * "leave this chart out"), the assistant's narrative and every way it falls back to the
 * template, and what the export request carries.
 *
 * The rule under test (S2): with no key and with the assistant off, the dialog works as in
 * v0.23, plus the template's words.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import type { PlotListItem } from "@/api/types";
import { env } from "@/env";
import { mount, startMockApi } from "@/features/assistant/test-harness";
import * as fx from "@/mocks/fixtures";
import { mockTemplateNarrative } from "@/mocks/assistant";

import { ExportReportDialog } from "./export-dialog";
import type { ReportExport, ReportNarrative, ReportNarrativePlan } from "./types";

const saved = vi.hoisted(() => ({ saveBytes: vi.fn() }));
vi.mock("@/lib/download", () => saved);

const h = startMockApi();
const API = env.apiBase;
const ANA = "acme:usr_01jaf3a9b8c7d6e5f4g3h2j1k0";
const NARRATIVE = `${API}/v1/models/:modelId/versions/:version/report-narrative`;
const REPORTS = `${API}/v1/models/:modelId/versions/:version/reports`;
const PLOTS = `${API}/v1/models/:modelId/versions/:version/plots`;
const V23_BODY = { format: "pptx", template: { kind: "builtin", name: "light" } };
const NO_USAGE = { input_tokens: 0, output_tokens: 0, thought_tokens: 0, total_tokens: 0 };

const TEMPLATE = mockTemplateNarrative(fx.model.name, 1, fx.plotItems);
const exportCalls = () => h.calls.filter((c) => c.method === "POST" && c.path.endsWith("/reports"));
const narrativeCalls = () => h.calls.filter((c) => c.method === "POST" && c.path.endsWith("/report-narrative"));
const notFound = () => HttpResponse.json({ type: "urn:mapi:error:NOT_FOUND", title: "Not found", status: 404, code: "NOT_FOUND", detail: null, errors: [] }, { status: 404 });

function giveKey() {
  h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "ok", checked_at: "2026-11-20T09:30:00Z" });
}

function plot(id: string, title: string): PlotListItem {
  return { id, title, kind: "vega-lite", persona: "both", recipe: `${id}@1.0.0`, caption_plain: null, href: `/v1/models/${fx.MODEL_ID}/versions/1/plots/${id}` };
}

function report(patch: Partial<ReportExport> = {}): ReportExport {
  return {
    id: "rpt_01jbz3q2x8m9v7k5h4g3f29999",
    state: "ready",
    format: "pptx",
    template: { kind: "builtin", name: "light" },
    model_id: fx.MODEL_ID,
    model_name: "eu-geo-mmm",
    version: 1,
    run_id: "run_01jbz3q2x8m9v7k5h4g3f2e1d2",
    reused: false,
    filename: "eu-geo-mmm-v1-report.pptx",
    pages: 9,
    size_bytes: 245_760,
    charts: [],
    charts_left_out: 0,
    problem: null,
    created_at: "2026-11-02T09:30:00Z",
    expires_at: "2026-12-02T09:30:00Z",
    ...patch,
  };
}

async function openDialog(persona = "ana") {
  const onOpenChange = vi.fn();
  mount(<ExportReportDialog modelId={fx.MODEL_ID} version={1} open onOpenChange={onOpenChange} pollMs={30} />, { persona, path: "/" });
  const dialog = await screen.findByRole("dialog", { name: "Export report" }, { timeout: 4000 });
  await within(dialog).findByRole("radio", { name: /Brand deck/ });
  return { dialog, onOpenChange, user: userEvent.setup() };
}

/** The first screen with the template's words on it. */
async function withWords(persona = "ana") {
  const view = await openDialog(persona);
  const words = within(view.dialog).getByTestId("report-words");
  await within(words).findByRole("button", { name: "Read and change the words" });
  return { ...view, words };
}

async function openPlan(persona = "ana") {
  const view = await withWords(persona);
  await view.user.click(within(view.words).getByRole("button", { name: "Read and change the words" }));
  await within(view.dialog).findByRole("textbox", { name: "Summary line 1" });
  return view;
}

async function exportAndWait(dialog: HTMLElement, user: ReturnType<typeof userEvent.setup>) {
  await user.click(within(dialog).getByRole("button", { name: "Export report" }));
  await within(dialog).findByRole("button", { name: /Download/ }, { timeout: 4000 });
  await waitFor(() => expect(exportCalls()[0]?.body).not.toBeNull());
  return exportCalls()[0]!.body as { narrative?: ReportNarrative };
}

async function retype(user: ReturnType<typeof userEvent.setup>, field: HTMLElement, text: string) {
  await user.clear(field);
  if (text) await user.type(field, text);
}

describe("Export report: the words on the first screen", () => {
  it("shows the summary the template wrote and who wrote it, with no key at all", async () => {
    const { words } = await withWords();
    expect(words).toHaveTextContent("The template wrote these words from the results of the model.");
    const lines = within(within(words).getByRole("list", { name: "Summary of the report" })).getAllByRole("listitem");
    expect(lines.map((l) => l.textContent)).toEqual(TEMPLATE.summary);
    // the template's words need no model call
    await waitFor(() => expect(narrativeCalls()[0]?.body).toEqual({ use_assistant: false }));
    expect(narrativeCalls()).toHaveLength(1);
    expect(within(words).queryByTestId("narrative-ai-label")).toBeNull();
  });

  it("exports with the untouched template words exactly as v0.23 did: no narrative in the request", async () => {
    const { dialog, user } = await withWords();
    const body = await exportAndWait(dialog, user);
    expect(body).toEqual(V23_BODY);
    expect(exportCalls()).toHaveLength(1);
    expect(exportCalls()[0]?.headers).toContain("idempotency-key");
  });

  it("exports as v0.23 when the words cannot be read (a server without the route), and says so", async () => {
    h.server.use(http.post(NARRATIVE, notFound));
    const { dialog, user } = await openDialog();
    const words = within(dialog).getByTestId("report-words");
    expect(await within(words).findByText(/The app could not load the words of the report.*You can still export the report\./)).toBeInTheDocument();
    expect(within(words).queryByRole("button", { name: "Read and change the words" })).toBeNull();
    const body = await exportAndWait(dialog, user);
    expect(body).toEqual(V23_BODY);
    await user.click(within(dialog).getByRole("button", { name: /Download/ }));
    await waitFor(() => expect(saved.saveBytes).toHaveBeenCalled());
  });

  it("gives a viewer the words and the plan step", async () => {
    const { dialog, user } = await openPlan("vic");
    await retype(user, within(dialog).getByRole("textbox", { name: "Summary line 1" }), "A viewer's words.");
    const body = await exportAndWait(dialog, user);
    expect(body.narrative?.summary?.[0]).toBe("A viewer's words.");
  });
});

describe("Export report: the plan step", () => {
  it("shows every text of the template's narrative in a field, and goes back to the choices", async () => {
    const { dialog, user } = await openPlan();
    expect(within(dialog).getByRole("textbox", { name: "Summary line 1" })).toHaveValue(TEMPLATE.summary?.[0]);
    expect(within(dialog).getByRole("textbox", { name: "Summary line 2" })).toHaveValue(TEMPLATE.summary?.[1]);
    const chart = within(dialog).getByTestId("narrative-chart");
    expect(chart).toHaveTextContent("Posterior predictive fan");
    expect(within(chart).getByRole("textbox", { name: /What this chart shows/ })).toHaveValue("Posterior predictive fan");
    expect(within(chart).getByRole("textbox", { name: "What it means for the reader" })).toHaveValue("The band is where the model expects 90% of weeks.");
    expect(within(dialog).getByRole("textbox", { name: "Recommendation 1" })).toHaveValue(TEMPLATE.recommendations?.[0]);
    expect(within(dialog).getByRole("button", { name: "Start again from the template" })).toBeDisabled();

    await user.click(within(dialog).getByRole("button", { name: "Back to the choices" }));
    expect(within(dialog).getByRole("radio", { name: "PowerPoint" })).toBeChecked();
  });

  it("sends the changed words as the narrative of the export request", async () => {
    const { dialog, user } = await openPlan();
    await retype(user, within(dialog).getByRole("textbox", { name: "Summary line 1" }), "Sales follow the forecast.");
    await user.click(within(dialog).getByRole("button", { name: "Remove summary line 2" }));
    const chart = within(dialog).getByTestId("narrative-chart");
    await retype(user, within(chart).getByRole("textbox", { name: /What this chart shows/ }), "The forecast holds");
    await retype(user, within(chart).getByRole("textbox", { name: "What it means for the reader" }), "");
    await user.click(within(dialog).getByRole("button", { name: "Add a recommendation" }));
    await user.type(within(dialog).getByRole("textbox", { name: "Recommendation 2" }), "Plan the next quarter with it.");
    expect(dialog).toHaveTextContent("The template wrote these words, and you changed them.");

    const body = await exportAndWait(dialog, user);
    expect(body).toEqual({
      ...V23_BODY,
      narrative: {
        audience: "business",
        length: "full",
        summary: ["Sales follow the forecast."],
        chart_notes: [{ chart_id: "core.ppc_fan", finding: "The forecast holds" }],
        order: ["core.ppc_fan"],
        leave_out: [],
        recommendations: [TEMPLATE.recommendations?.[0], "Plan the next quarter with it."],
        source: "template",
      },
    });
  });

  it("keeps the changes when the person goes back to the choices and exports from there", async () => {
    const { dialog, user } = await openPlan();
    await retype(user, within(dialog).getByRole("textbox", { name: "Summary line 1" }), "My summary.");
    await user.click(within(dialog).getByRole("button", { name: "Back to the choices" }));
    const words = within(dialog).getByTestId("report-words");
    expect(within(words).getAllByRole("listitem")[0]).toHaveTextContent("My summary.");
    await user.click(within(dialog).getByRole("radio", { name: "PDF" }));
    const body = await exportAndWait(dialog, user);
    expect(body).toMatchObject({ format: "pdf", narrative: { summary: ["My summary.", TEMPLATE.summary?.[1]], source: "template" } });
  });

  it("restores the template's words with 'Start again from the template', and then sends no narrative", async () => {
    const { dialog, user } = await openPlan();
    await retype(user, within(dialog).getByRole("textbox", { name: "Summary line 1" }), "Changed.");
    const again = within(dialog).getByRole("button", { name: "Start again from the template" });
    expect(again).toBeEnabled();
    await user.click(again);
    expect(within(dialog).getByRole("textbox", { name: "Summary line 1" })).toHaveValue(TEMPLATE.summary?.[0]);
    expect(again).toBeDisabled();
    expect(await exportAndWait(dialog, user)).toEqual(V23_BODY);
  });

  it("sends no narrative when the person typed the template's words back", async () => {
    const { dialog, user } = await openPlan();
    const line = within(dialog).getByRole("textbox", { name: "Summary line 1" });
    await retype(user, line, "Changed.");
    await retype(user, line, TEMPLATE.summary?.[0] ?? "");
    expect(await exportAndWait(dialog, user)).toEqual(V23_BODY);
  });

  it("moves charts up and down, leaves a chart out, and lists the charts the narrative did not name", async () => {
    // The model version has three charts; the mock's narrative names the fixture's one chart only.
    h.server.use(
      http.get(PLOTS, () => HttpResponse.json({ items: [plot("core.ppc_fan", "Posterior predictive fan"), plot("b.contribution", "Contribution by channel"), plot("c.response", "Response curves")], next_cursor: null })),
      http.post(REPORTS, () => HttpResponse.json(report())),
    );
    const { dialog, user } = await openPlan();
    const rows = () => within(dialog).getAllByTestId("narrative-chart").map((r) => r.getAttribute("data-chart-id"));
    await waitFor(() => expect(rows()).toEqual(["core.ppc_fan", "b.contribution", "c.response"]));
    expect(within(dialog).getByRole("button", { name: "Move Posterior predictive fan up" })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Move Response curves down" })).toBeDisabled();

    await user.click(within(dialog).getByRole("button", { name: "Move Response curves up" }));
    await user.click(within(dialog).getByRole("button", { name: "Move Response curves up" }));
    expect(rows()).toEqual(["c.response", "core.ppc_fan", "b.contribution"]);
    await user.click(within(dialog).getByRole("button", { name: "Move Response curves down" }));
    expect(rows()).toEqual(["core.ppc_fan", "c.response", "b.contribution"]);

    const first = within(dialog).getAllByTestId("narrative-chart")[0]!;
    await user.click(within(first).getByRole("checkbox", { name: "Leave this chart out" }));
    expect(first).toHaveTextContent("The file does not show this chart.");
    expect(within(first).queryByRole("textbox")).toBeNull();
    const second = within(dialog).getAllByTestId("narrative-chart")[1]!;
    await user.type(within(second).getByRole("textbox", { name: /What this chart shows/ }), "More spend adds less each time");

    const body = await exportAndWait(dialog, user);
    expect(body.narrative?.order).toEqual(["c.response", "b.contribution"]);
    expect(body.narrative?.leave_out).toEqual(["core.ppc_fan"]);
    expect(body.narrative?.chart_notes).toEqual([{ chart_id: "c.response", finding: "More spend adds less each time" }]);
  });

  it("says after the export which chart the person left out, and does not call it a problem", async () => {
    const { dialog, user } = await openPlan();
    await user.click(within(within(dialog).getByTestId("narrative-chart")).getByRole("checkbox", { name: "Leave this chart out" }));
    const body = await exportAndWait(dialog, user);
    expect(body.narrative).toMatchObject({ order: [], leave_out: ["core.ppc_fan"], chart_notes: [] });
    expect(within(dialog).getByTestId("report-left-out")).toHaveTextContent("You left 1 chart out of the report: Posterior predictive fan.");
    expect(within(dialog).queryByTestId("report-notes")).toBeNull();
    expect(dialog).not.toHaveTextContent("is a note in the file");
  });

  it("keeps to the limits of a narrative with plain messages, and exports only when the texts fit", async () => {
    const { dialog, user } = await openPlan();
    const chart = within(dialog).getByTestId("narrative-chart");
    const finding = within(chart).getByRole("textbox", { name: /What this chart shows/ });
    await user.clear(finding);
    await user.click(finding);
    await user.paste("f".repeat(201));
    expect(await within(chart).findByText("This text has 201 characters. The maximum is 200. Make it shorter.")).toBeInTheDocument();
    expect(finding).toHaveAttribute("aria-invalid", "true");
    expect(within(dialog).getByRole("button", { name: "Export report" })).toBeDisabled();
    expect(dialog).toHaveTextContent("1 text above needs a correction. Correct it, then export the report.");
    // the first screen says so too
    await user.click(within(dialog).getByRole("button", { name: "Back to the choices" }));
    expect(within(dialog).getByRole("button", { name: "Export report" })).toBeDisabled();
    expect(dialog).toHaveTextContent("Some of the words of the report need a correction.");
    await user.click(within(dialog).getByRole("button", { name: "Read and change the words" }));

    const again = within(within(dialog).getByTestId("narrative-chart")).getByRole("textbox", { name: /What this chart shows/ });
    await user.clear(again);
    // a "so what" needs a finding
    expect(await within(dialog).findByText("Write what this chart shows, or remove the text below it.")).toBeInTheDocument();
    await user.click(again);
    await user.paste("f".repeat(200));
    expect(within(dialog).getByRole("button", { name: "Export report" })).toBeEnabled();
    expect(within(dialog).getByText("200 of 200 characters")).toBeInTheDocument();

    const line = within(dialog).getByRole("textbox", { name: "Summary line 1" });
    await user.clear(line);
    await user.click(line);
    await user.paste("s".repeat(401));
    expect(await within(dialog).findByText("This line has 401 characters. The maximum is 400. Make it shorter.")).toBeInTheDocument();
    await user.clear(line);
    expect(within(dialog).getByRole("button", { name: "Export report" })).toBeEnabled();

    // five summary lines at most
    const add = within(dialog).getByRole("button", { name: "Add a summary line" });
    await user.click(add);
    await user.click(add);
    await user.click(add);
    expect(add).toBeDisabled();
    expect(within(dialog).getAllByRole("textbox", { name: /^Summary line/ })).toHaveLength(5);
    expect(dialog).toHaveTextContent("A report holds a maximum of 5 of these.");
    expect(exportCalls()).toHaveLength(0);
  });

  it("shows markup in a narrative as text: nothing of it becomes an element", async () => {
    const hostile: ReportNarrative = {
      ...TEMPLATE,
      summary: ['<img src=x onerror="alert(1)"> <b>Sales</b> grew', "<script>alert(2)</script>"],
      chart_notes: [{ chart_id: "core.ppc_fan", finding: "<i>TV</i> <a href='javascript:alert(3)'>adds</a> the most", so_what: "<iframe src=//evil.example></iframe>" }],
      recommendations: ["<svg onload=alert(4)>"],
    };
    h.server.use(
      http.post(NARRATIVE, () => HttpResponse.json({ narrative: hostile, usage: NO_USAGE } satisfies ReportNarrativePlan)),
      http.get(PLOTS, () => HttpResponse.json({ items: [plot("core.ppc_fan", "<u>Fan</u> <img src=y>")], next_cursor: null })),
    );
    const { dialog, user, words } = await withWords();
    const lines = within(words).getAllByRole("listitem");
    expect(lines[0]).toHaveTextContent('<img src=x onerror="alert(1)"> <b>Sales</b> grew');
    expect(lines[1]).toHaveTextContent("<script>alert(2)</script>");
    const noElements = () => expect(dialog.querySelectorAll("img, script, iframe, b, i, u, a[href^='javascript'], svg[onload], [onerror], [onload]")).toHaveLength(0);
    noElements();

    await user.click(within(words).getByRole("button", { name: "Read and change the words" }));
    const chart = await within(dialog).findByTestId("narrative-chart");
    await waitFor(() => expect(chart).toHaveTextContent("<u>Fan</u> <img src=y>"));
    expect(within(chart).getByRole("textbox", { name: /What this chart shows/ })).toHaveValue("<i>TV</i> <a href='javascript:alert(3)'>adds</a> the most");
    expect(within(chart).getByRole("textbox", { name: "What it means for the reader" })).toHaveValue("<iframe src=//evil.example></iframe>");
    expect(within(dialog).getByRole("textbox", { name: "Recommendation 1" })).toHaveValue("<svg onload=alert(4)>");
    expect(within(dialog).getByRole("button", { name: "Move <u>Fan</u> <img src=y> up" })).toBeInTheDocument();
    noElements();
  });
});

describe("Export report: the assistant's words, and the template as the fallback", () => {
  it("with no key: says so in one sentence with a link to the key card, and shows the template's words", async () => {
    const { dialog, user, onOpenChange } = await openPlan();
    const note = await within(dialog).findByTestId("narrative-fallback");
    expect(note).toHaveTextContent("You have not added a Gemini API key, so the template wrote these words.");
    const link = within(note).getByRole("link", { name: "Add your key in Settings" });
    expect(link).toHaveAttribute("href", "/settings#assistant-key");
    expect(within(dialog).queryByRole("button", { name: "Write it for a business reader" })).toBeNull();
    expect(within(dialog).getByRole("textbox", { name: "Summary line 1" })).toHaveValue(TEMPLATE.summary?.[0]);
    // nothing asked the model
    expect(narrativeCalls().every((c) => (c.body as { use_assistant?: boolean }).use_assistant === false)).toBe(true);
    expect(await exportAndWait(dialog, user)).toEqual(V23_BODY);
    expect(onOpenChange).not.toHaveBeenCalled();
  });

  it("with the assistant turned off: says so, and the export works as before", async () => {
    giveKey();
    h.state.assistant.provider = "off";
    const { dialog, user } = await openPlan();
    expect(await within(dialog).findByTestId("narrative-fallback")).toHaveTextContent("The assistant is turned off for this workspace, so the template wrote these words.");
    expect(within(dialog).queryByRole("button", { name: "Write it for a business reader" })).toBeNull();
    expect(await exportAndWait(dialog, user)).toEqual(V23_BODY);
  });

  it("in a project that sends nothing about its data: says so, with a link to the project's level", async () => {
    giveKey();
    h.state.tenancy.projects.set("acme/growth", { ...h.state.tenancy.projects.get("acme/growth")!, assistant_data: "off" });
    const { dialog } = await openPlan();
    const note = await within(dialog).findByTestId("narrative-fallback");
    expect(note).toHaveTextContent("This project sends nothing about its data to Google, so the template wrote these words.");
    expect(within(note).getByRole("link")).toHaveAttribute("href", "/settings#assistant-data");
    expect(within(dialog).queryByRole("button", { name: "Write it for a business reader" })).toBeNull();
  });

  it("with a key: 'Write it for a business reader' asks the assistant, labels its words and sends them as they are", async () => {
    giveKey();
    const { dialog, user } = await openPlan();
    expect(within(dialog).queryByTestId("narrative-fallback")).toBeNull();
    await user.click(await within(dialog).findByRole("button", { name: "Write it for a business reader" }));
    expect(await within(dialog).findByTestId("narrative-ai-label")).toHaveTextContent("Written with an AI model. Check the numbers.");
    const asked = narrativeCalls().filter((c) => (c.body as { use_assistant?: boolean }).use_assistant !== false);
    expect(asked).toHaveLength(1);
    expect(asked[0]?.body).toEqual({ audience: "business", use_assistant: true });
    expect(within(dialog).getByRole("textbox", { name: "Summary line 1" })).toHaveValue("eu-geo-mmm explains your results well enough to plan with.");

    // the first screen carries the label too
    await user.click(within(dialog).getByRole("button", { name: "Back to the choices" }));
    expect(within(within(dialog).getByTestId("report-words")).getByTestId("narrative-ai-label")).toBeInTheDocument();

    const body = await exportAndWait(dialog, user);
    expect(body.narrative).toEqual({
      ...TEMPLATE,
      summary: ["eu-geo-mmm explains your results well enough to plan with.", "The model's checks passed. The charts below show where the results come from."],
      chart_notes: [{ chart_id: "core.ppc_fan", finding: 'What "Posterior predictive fan" means for your plan', so_what: "The band is where the model expects 90% of weeks." }],
      recommendations: ["Keep the plan that the results support, and test one change at a time."],
      source: "assistant",
    });
  });

  it("keeps the label and the source after the person changes a model's words, and the template comes back on request", async () => {
    giveKey();
    const { dialog, user } = await openPlan();
    await user.click(await within(dialog).findByRole("button", { name: "Write it for a business reader" }));
    await within(dialog).findByTestId("narrative-ai-label");
    await retype(user, within(dialog).getByRole("textbox", { name: "Summary line 1" }), "My own first line.");
    expect(within(dialog).getByTestId("narrative-ai-label")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Start again from the template" }));
    expect(within(dialog).queryByTestId("narrative-ai-label")).toBeNull();
    expect(within(dialog).getByRole("textbox", { name: "Summary line 1" })).toHaveValue(TEMPLATE.summary?.[0]);

    await user.click(within(dialog).getByRole("button", { name: "Write it for a business reader" }));
    await within(dialog).findByTestId("narrative-ai-label");
    await retype(user, within(dialog).getByRole("textbox", { name: "Summary line 1" }), "My own first line.");
    const body = await exportAndWait(dialog, user);
    expect(body.narrative?.source).toBe("assistant");
    expect(body.narrative?.summary?.[0]).toBe("My own first line.");
  });

  it("when the model's answer fails: says why, keeps the words and the person's changes, and lets them try again", async () => {
    giveKey();
    h.state.assistant.narrativeFallback = "invalid_output";
    const { dialog, user } = await openPlan();
    await retype(user, within(dialog).getByRole("textbox", { name: "Summary line 1" }), "My words stay.");
    await user.click(await within(dialog).findByRole("button", { name: "Write it for a business reader" }));
    const note = await within(dialog).findByTestId("narrative-fallback");
    expect(note).toHaveTextContent("The answer of the AI model did not pass the app's checks, so the template wrote these words.");
    expect(within(note).getByRole("link")).toHaveAttribute("href", "/settings#assistant-key");
    expect(within(dialog).queryByTestId("narrative-ai-label")).toBeNull();
    expect(within(dialog).getByRole("textbox", { name: "Summary line 1" })).toHaveValue("My words stay.");
    expect(within(dialog).getByRole("button", { name: "Write it for a business reader" })).toBeEnabled();

    // a second try that works takes the note away
    h.state.assistant.narrativeFallback = null;
    await user.click(within(dialog).getByRole("button", { name: "Write it for a business reader" }));
    await within(dialog).findByTestId("narrative-ai-label");
    expect(within(dialog).queryByTestId("narrative-fallback")).toBeNull();
  });

  it("when the app cannot read the assistant's state: the button asks, and the route's fallback says why", async () => {
    h.server.use(http.get(`${API}/v1/assistant`, notFound));
    const { dialog, user } = await openPlan();
    await user.click(await within(dialog).findByRole("button", { name: "Write it for a business reader" }));
    expect(await within(dialog).findByTestId("narrative-fallback")).toHaveTextContent("You have not added a Gemini API key, so the template wrote these words.");
    expect(await exportAndWait(dialog, user)).toEqual(V23_BODY);
  });

  it("when the request to the assistant fails: says so with the shared notice, and the template's words stay", async () => {
    giveKey();
    const { dialog, user } = await openPlan();
    h.server.use(http.post(NARRATIVE, () => HttpResponse.json({ type: "urn:mapi:error:RATE_LIMITED", title: "Too many requests", status: 429, code: "RATE_LIMITED", detail: null, errors: [] }, { status: 429, headers: { "Retry-After": "20" } })));
    await user.click(await within(dialog).findByRole("button", { name: "Write it for a business reader" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Too many requests");
    expect(within(dialog).getByRole("textbox", { name: "Summary line 1" })).toHaveValue(TEMPLATE.summary?.[0]);
    expect(await exportAndWait(dialog, user)).toEqual(V23_BODY);
  });
});
