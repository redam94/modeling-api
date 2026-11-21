/**
 * MSW emulation of the v0.23 report routes: `/v1/report-templates…` (upload ticket, signed
 * PUT, check, list, delete, sample report), `/v1/models/{id}/versions/{v}/reports` and
 * `/v1/reports/{id}` (export, state, the file).
 *
 * It is not the server. What it keeps of the real behaviour, because the pages rely on it:
 *
 * - an upload is a ticket, a PUT to the storage origin with the ticket's headers, then a POST
 *   that starts the check; the template is `checking` for `checkPolls` reads, then `ready`
 *   (or `refused`, when its name holds the word "macro");
 * - an editor uploads and deletes; a viewer reads, exports and downloads (403 otherwise);
 * - an export is `running` for `exportPolls` reads, then `ready`; an identical request
 *   returns the stored export (`reused`); a template that is not ready answers 409;
 * - a chart the platform cannot draw (a Plotly chart without an attached picture) is a note
 *   with its reason, never left out;
 * - a picture is for a Plotly chart that is in the report (the first 24 charts, in the order
 *   of `reportCharts`): a picture for any other id answers 422 with the id, as the server does;
 * - the two file routes answer with a small file and `Content-Disposition`;
 * - v0.24: an export takes a `narrative` (the route that plans one is in `mocks/assistant.ts`).
 *   It may name charts of the report only (422 otherwise), and the same request with other
 *   words is another export.
 *
 * Fixtures (project `acme/growth`): "Brand deck" (PowerPoint, ready, one layout found by its
 * placeholders and one fallback), "Old deck" (PowerPoint, refused, two problems) and
 * "Letterhead" (PDF, ready).
 */
import { http, HttpResponse, type HttpHandler } from "msw";

import { atLeast } from "@/api/access";
import type { PlotListItem, Problem, ProjectRole } from "@/api/types";
import { env } from "@/env";
import { reportCharts } from "@/features/reports/chart-images";
import {
  FORMAT_MIME,
  MAX_REPORT_ATTACHED_BYTES,
  MAX_REPORT_CHARTS,
  MAX_TEMPLATE_BYTES,
  type ReportExport,
  type ReportExportRequest,
  type ReportFormat,
  type ReportTemplate,
  type ReportTemplateUploadRequest,
  type ReportTemplateUploadTicket,
  type TemplateInspection,
} from "@/features/reports/types";

import { mockPersona, mockProjectRole } from "./tenancy";

const API = env.apiBase;
/** The storage origin of the mock (already in the app's CSP `connect-src`). */
export const MOCK_TEMPLATE_PUT = "http://127.0.0.1:4443/mock-report-template";
const PROJECT = "acme/growth";
const T0 = "2026-11-02T09:30:00Z";
const FAR = "2099-01-01T00:00:00Z";
const SHA = `sha256:${"ab".repeat(32)}`;
const MAX_TEMPLATES = 20;
/** `mapi_spec.reports.CHART_LEFT_OUT_MESSAGE`. */
const LEFT_OUT = "This chart was left out of the report by choice. Open the model in the app to see the chart.";
const NO_IMAGE = "This chart is interactive, and the export did not include a picture of it. Open the model in the app to see the chart.";

export const MOCK_TEMPLATE_IDS = {
  brand: "rtp_01jbz3q2x8m9v7k5h4g3f20001",
  refused: "rtp_01jbz3q2x8m9v7k5h4g3f20002",
  letterhead: "rtp_01jbz3q2x8m9v7k5h4g3f20003",
} as const;

interface MockTemplate {
  project: string;
  t: ReportTemplate;
  /** The file arrived at the storage origin. */
  arrived: boolean;
  /** Reads left before a `checking` template gets its result. */
  checksLeft: number;
  outcome: "ready" | "refused";
}

interface MockExport {
  project: string;
  key: string;
  r: ReportExport;
  /** Reads left before a `running` export is `ready`. */
  pollsLeft: number;
  done: Pick<ReportExport, "pages" | "size_bytes" | "charts" | "charts_left_out">;
}

export interface ReportsState {
  templates: Map<string, MockTemplate>;
  exports: Map<string, MockExport>;
  seq: number;
  /** How many reads a new template stays `checking`. */
  checkPolls: number;
  /** How many reads a new export stays `running`. */
  exportPolls: number;
}

function problem(status: number, code: Problem["code"], title: string, detail?: string) {
  return HttpResponse.json(
    { type: `urn:mapi:error:${code}`, title, status, code, detail: detail ?? null, errors: [] } satisfies Problem,
    { status, headers: { "content-type": "application/problem+json" } },
  );
}

const BUILTINS: ReportTemplate[] = [
  { id: "light", name: "Light", builtin: true, formats: ["pptx", "pdf"], state: "ready", description: "Dark text on a light grey ground, with fine blue and orange line art.", has_sample: false },
  { id: "midnight", name: "Midnight", builtin: true, formats: ["pptx", "pdf"], state: "ready", description: "Light text on a black ground, with fine orange and blue line art.", has_sample: false },
];

function pptxInspection(size: number): TemplateInspection {
  return {
    ok: true,
    format: "pptx",
    sha256: SHA,
    size_bytes: size,
    members: 42,
    uncompressed_bytes: size * 3,
    pages: 0,
    width_pt: 960,
    height_pt: 540,
    layouts: [
      { role: "cover", layout: "MAPI Cover", found_by: "name", placeholders: ["title", "subtitle", "date"] },
      { role: "section", layout: "Section Header", found_by: "placeholders", placeholders: ["title"] },
      { role: "content", layout: "MAPI Content", found_by: "name", placeholders: ["title", "body", "picture", "footer", "slide_number"] },
      { role: "closing", layout: null, found_by: "fallback", placeholders: [] },
    ],
    warnings: [
      { code: "layout_by_placeholders", message: 'The file has no layout with the name "MAPI Section". The report uses the layout "Section Header" for section titles.' },
      { code: "layout_fallback", message: "The file has no layout for the closing slide. The report puts the text at default positions." },
    ],
    problems: [],
    normalized: "template/normalized.pptx",
    normalized_sha256: SHA,
    sample: "template/sample.pptx",
  };
}

function pdfInspection(size: number): TemplateInspection {
  return {
    ok: true,
    format: "pdf",
    sha256: SHA,
    size_bytes: size,
    members: 0,
    uncompressed_bytes: 0,
    pages: 2,
    width_pt: 842,
    height_pt: 595,
    layouts: [],
    warnings: [],
    problems: [],
    normalized: "template/normalized.pdf",
    normalized_sha256: SHA,
    sample: "template/sample.pdf",
  };
}

function refusedInspection(format: ReportFormat, size: number): TemplateInspection {
  return {
    ok: false,
    format,
    sha256: SHA,
    size_bytes: size,
    members: 57,
    uncompressed_bytes: size * 3,
    pages: 0,
    layouts: [],
    warnings: [],
    problems: [
      { code: "macro_project", message: "The file holds macros. Save the file again as a PowerPoint presentation (.pptx) without macros. Then upload the file again.", path: "ppt/vbaProject.bin", detail: null },
      { code: "external_link", message: "The file links to a picture or a file outside the file. Put the picture into the file. Then upload the file again.", path: "ppt/slides/_rels/slide3.xml.rels", detail: "1 link" },
    ],
  };
}

function seed(id: string, name: string, format: ReportFormat, state: "ready" | "refused", size: number, minutesAgo: number): MockTemplate {
  const inspection = state === "refused" ? refusedInspection(format, size) : format === "pptx" ? pptxInspection(size) : pdfInspection(size);
  return {
    project: PROJECT,
    arrived: true,
    checksLeft: 0,
    outcome: state,
    t: {
      id,
      name,
      builtin: false,
      formats: [format],
      state,
      description: null,
      pdf: format === "pdf" ? { margins: { top: 12, right: 8, bottom: 12, left: 8 }, text_tone: "dark" } : null,
      size_bytes: size,
      check_run_id: "run_01jbz3q2x8m9v7k5h4g3f2e1d0",
      inspection,
      has_sample: state === "ready",
      created_by: "usr_01jaf3a9b8c7d6e5f4g3h2j1k0",
      created_at: new Date(Date.parse(T0) - minutesAgo * 60_000).toISOString(),
    },
  };
}

export function createReportsState(opts: { checkPolls?: number; exportPolls?: number } = {}): ReportsState {
  const templates = new Map<string, MockTemplate>();
  for (const m of [
    seed(MOCK_TEMPLATE_IDS.brand, "Brand deck", "pptx", "ready", 482_133, 10),
    seed(MOCK_TEMPLATE_IDS.refused, "Old deck", "pptx", "refused", 1_204_551, 60),
    seed(MOCK_TEMPLATE_IDS.letterhead, "Letterhead", "pdf", "ready", 88_410, 120),
  ]) {
    templates.set(m.t.id, m);
  }
  return { templates, exports: new Map(), seq: 10, checkPolls: opts.checkPolls ?? 2, exportPolls: opts.exportPolls ?? 1 };
}

function nextId(state: ReportsState, prefix: "rtp" | "rpt"): string {
  state.seq += 1;
  return `${prefix}_01jbz3q2x8m9v7k5h4g3f2${String(state.seq).padStart(4, "0")}`;
}

interface Caller {
  key: string;
  role: ProjectRole;
  userId: string;
}

function caller(request: Request): Caller | Response {
  const p = mockPersona();
  if (!p) return problem(401, "UNAUTHENTICATED", "Authentication required", "sign in to continue");
  const key = request.headers.get("X-Mapi-Project") ?? PROJECT;
  const role = mockProjectRole(key);
  if (!role || role === "client") return problem(404, "NOT_FOUND", "Not found", "no such project");
  return { key, role, userId: p.id };
}

function needEditor(c: Caller, what: string): Response | null {
  return atLeast(c.role, "editor") ? null : problem(403, "FORBIDDEN", "Not allowed", `${what} needs the editor role`);
}

/** One read of a template: a `checking` template gets its result after `checksLeft` reads. */
function advance(m: MockTemplate): ReportTemplate {
  if (m.t.state !== "checking") return m.t;
  if (m.checksLeft > 0) {
    m.checksLeft -= 1;
    return m.t;
  }
  const format = m.t.formats[0] ?? "pptx";
  const size = m.t.size_bytes ?? 0;
  m.t =
    m.outcome === "refused"
      ? { ...m.t, state: "refused", inspection: refusedInspection(format, size), has_sample: false }
      : { ...m.t, state: "ready", inspection: format === "pptx" ? pptxInspection(size) : pdfInspection(size), has_sample: true };
  return m.t;
}

function listOf(state: ReportsState, key: string): ReportTemplate[] {
  const own = [...state.templates.values()].filter((m) => m.project === key).map(advance);
  own.sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
  return [...BUILTINS, ...own];
}

function file(format: ReportFormat, filename: string, what: string): Response {
  const text = format === "pdf" ? `%PDF-1.4\n% mock ${what}\n%%EOF\n` : `PK mock ${what}`;
  return new HttpResponse(new TextEncoder().encode(text), {
    headers: { "content-type": FORMAT_MIME[format], "content-disposition": `attachment; filename="${filename}"` },
  });
}

export interface ReportsDeps {
  /** The plots of a model version (the charts of its report, in order). */
  plots: (modelId: string, version: number) => PlotListItem[];
  /** The name of a model, for the file name. */
  modelName: (modelId: string) => string | null;
}

export function createReportHandlers(state: ReportsState, deps: ReportsDeps): HttpHandler[] {
  const T = `${API}/v1/report-templates`;
  return [
    http.post(`${T}/uploads`, async ({ request }) => {
      const c = caller(request);
      if (c instanceof Response) return c;
      const denied = needEditor(c, "An upload");
      if (denied) return denied;
      const body = (await request.json()) as ReportTemplateUploadRequest;
      if (body.size_bytes > MAX_TEMPLATE_BYTES) return problem(413, "PAYLOAD_TOO_LARGE", "The file is too large", "A template file can have a maximum size of 20 MB.");
      const count = [...state.templates.values()].filter((m) => m.project === c.key).length;
      if (count >= MAX_TEMPLATES) return problem(429, "QUOTA_EXCEEDED", "Quota exceeded", `A project can have a maximum of ${MAX_TEMPLATES} report templates. Delete a template, then upload the file again.`);
      const id = nextId(state, "rtp");
      state.templates.set(id, {
        project: c.key,
        arrived: false,
        checksLeft: state.checkPolls,
        outcome: body.name.toLowerCase().includes("macro") ? "refused" : "ready",
        t: {
          id,
          name: body.name,
          builtin: false,
          formats: [body.format],
          state: "uploading",
          description: null,
          pdf: body.format === "pdf" ? (body.pdf ?? { margins: { top: 10, right: 10, bottom: 10, left: 10 }, text_tone: "dark" }) : null,
          size_bytes: body.size_bytes,
          check_run_id: null,
          inspection: null,
          has_sample: false,
          created_by: c.userId,
          created_at: new Date().toISOString(),
        },
      });
      const ticket: ReportTemplateUploadTicket = {
        template_id: id,
        upload: {
          method: "PUT",
          url: `${MOCK_TEMPLATE_PUT}/${id}`,
          name: `t/${c.key.split("/")[0]}/report-templates/${id}`,
          expires_at: FAR,
          headers: { "content-type": FORMAT_MIME[body.format], "x-goog-if-generation-match": "0" },
          max_bytes: body.size_bytes,
        },
        expires_at: FAR,
      };
      return HttpResponse.json(ticket, { status: 201 });
    }),
    http.put(`${MOCK_TEMPLATE_PUT}/:id`, async ({ request, params }) => {
      const m = state.templates.get(String(params.id));
      if (!m) return new HttpResponse(null, { status: 404 });
      if (request.headers.get("x-goog-if-generation-match") !== "0") return new HttpResponse(null, { status: 412 });
      await request.arrayBuffer();
      m.arrived = true;
      return HttpResponse.json({ generation: "1" });
    }),
    http.post(T, async ({ request }) => {
      const c = caller(request);
      if (c instanceof Response) return c;
      const denied = needEditor(c, "An upload");
      if (denied) return denied;
      const body = (await request.json()) as { template_id: string };
      const m = state.templates.get(body.template_id);
      if (!m || m.project !== c.key) return problem(404, "NOT_FOUND", "Not found", "no such template");
      if (!m.arrived) return problem(409, "CONFLICT", "Conflict", "The file did not arrive. Upload the file, then try again.");
      if (m.t.state === "uploading") m.t = { ...m.t, state: "checking", check_run_id: "run_01jbz3q2x8m9v7k5h4g3f2e1d1" };
      return HttpResponse.json(m.t, { status: 202 });
    }),
    http.get(T, ({ request }) => {
      const c = caller(request);
      return c instanceof Response ? c : HttpResponse.json(listOf(state, c.key));
    }),
    http.get(`${T}/:id/preview`, ({ request, params }) => {
      const c = caller(request);
      if (c instanceof Response) return c;
      const m = state.templates.get(String(params.id));
      if (!m || m.project !== c.key) return problem(404, "NOT_FOUND", "Not found", "no such template");
      if (m.t.state !== "ready" || !m.t.has_sample) return problem(409, "CONFLICT", "Conflict", "This template is not ready. It has no sample report.");
      const format = m.t.formats[0] ?? "pptx";
      return file(format, `sample-report.${format}`, "sample report");
    }),
    http.get(`${T}/:id`, ({ request, params }) => {
      const c = caller(request);
      if (c instanceof Response) return c;
      const builtin = BUILTINS.find((b) => b.id === params.id);
      if (builtin) return HttpResponse.json(builtin);
      const m = state.templates.get(String(params.id));
      return m && m.project === c.key ? HttpResponse.json(advance(m)) : problem(404, "NOT_FOUND", "Not found", "no such template");
    }),
    http.delete(`${T}/:id`, ({ request, params }) => {
      const c = caller(request);
      if (c instanceof Response) return c;
      const denied = needEditor(c, "To delete a template");
      if (denied) return denied;
      const m = state.templates.get(String(params.id));
      if (!m || m.project !== c.key) return problem(404, "NOT_FOUND", "Not found", "no such template");
      state.templates.delete(m.t.id);
      return new HttpResponse(null, { status: 204 });
    }),

    http.post(`${API}/v1/models/:modelId/versions/:version/reports`, async ({ request, params }) => {
      const c = caller(request);
      if (c instanceof Response) return c;
      const body = (await request.json()) as ReportExportRequest;
      const modelId = String(params.modelId);
      const version = Number(params.version);
      const template = body.template ?? { kind: "builtin", name: "light" };
      if (template.kind === "uploaded") {
        const m = state.templates.get(template.template_id);
        if (!m || m.project !== c.key) return problem(404, "NOT_FOUND", "Not found", "no such template");
        if (m.t.state !== "ready") return problem(409, "CONFLICT", "Conflict", "This template is not ready. Select a different template.");
        if (!m.t.formats.includes(body.format)) return problem(409, "CONFLICT", "Conflict", "This template is for a different type of file.");
      }
      const images = body.images ?? [];
      if (images.length > MAX_REPORT_CHARTS || new Set(images.map((i) => i.plot_id)).size !== images.length) {
        return problem(422, "SCHEMA_INVALID", "Invalid request", "attach at most one picture for each chart");
      }
      if (images.reduce((n, i) => n + Math.floor((i.png_base64.length * 3) / 4), 0) > MAX_REPORT_ATTACHED_BYTES) {
        return problem(422, "SCHEMA_INVALID", "Invalid request", "the attached pictures are too large");
      }
      const plots = deps.plots(modelId, version);
      const inReport = reportCharts(plots);
      for (const image of images) {
        const plot = plots.find((p) => p.id === image.plot_id);
        const why = !plot
          ? `"${image.plot_id}" is not a chart of this model version.`
          : plot.kind === "vega-lite"
            ? `The platform draws the chart "${image.plot_id}" itself. Attach pictures only for interactive charts.`
            : !inReport.includes(plot)
              ? `A report holds only the first ${MAX_REPORT_CHARTS} charts of the model version, and "${image.plot_id}" is not one of them.`
              : null;
        if (why) return problem(422, "SCHEMA_INVALID", "Invalid request", `The picture for "${image.plot_id}" cannot be used. ${why}`);
      }
      // v0.24: a narrative names charts of the report only (422 otherwise, as the server), and
      // it is part of the request: other words are another export, never a reused one.
      const narrative = body.narrative ?? null;
      if (narrative) {
        const named = [...(narrative.chart_notes ?? []).map((n) => n.chart_id), ...(narrative.order ?? []), ...(narrative.leave_out ?? [])];
        const unknown = named.find((id) => !inReport.some((p) => p.id === id));
        if (unknown !== undefined) return problem(422, "SCHEMA_INVALID", "Invalid request", `The narrative names "${unknown}", which is not a chart of this report.`);
        if ((narrative.order ?? []).some((id) => (narrative.leave_out ?? []).includes(id))) return problem(422, "SCHEMA_INVALID", "Invalid request", "a chart is in 'order' or in 'leave_out', not in both");
      }
      const key = JSON.stringify([c.key, modelId, version, body.format, template, images.map((i) => [i.plot_id, i.png_base64.length]), narrative]);
      const stored = [...state.exports.values()].find((x) => x.key === key && x.r.state !== "failed");
      if (stored) return HttpResponse.json({ ...stored.r, reused: true }, { status: stored.r.state === "running" ? 202 : 200 });

      const attached = new Set(images.map((i) => i.plot_id));
      const leftOut = new Set(narrative?.leave_out ?? []);
      const charts = inReport.map((p) => {
        // v0.24: a chart the narrative leaves out has no page; the result names it as left out by choice.
        if (leftOut.has(p.id)) return { id: p.id, title: p.title, drawn: false, reason: "left_out" as never, message: LEFT_OUT };
        const drawn = p.kind === "vega-lite" || attached.has(p.id);
        return drawn ? { id: p.id, title: p.title, drawn: true } : { id: p.id, title: p.title, drawn: false, reason: "no_image" as const, message: NO_IMAGE };
      });
      const name = deps.modelName(modelId) ?? "model";
      const id = nextId(state, "rpt");
      const r: ReportExport = {
        id,
        state: "running",
        format: body.format,
        template,
        model_id: modelId,
        model_name: name,
        version,
        run_id: "run_01jbz3q2x8m9v7k5h4g3f2e1d2",
        reused: false,
        filename: `${name}-v${version}-report.${body.format}`,
        pages: null,
        size_bytes: null,
        charts: [],
        charts_left_out: 0,
        problem: null,
        created_by: c.userId,
        created_at: new Date().toISOString(),
        expires_at: FAR,
      };
      const x: MockExport = { project: c.key, key, r, pollsLeft: state.exportPolls, done: { pages: 7 + charts.filter((ch) => !leftOut.has(ch.id)).length, size_bytes: 184_320 + 61_440 * charts.length, charts, charts_left_out: Math.max(0, plots.length - MAX_REPORT_CHARTS) } };
      state.exports.set(id, x);
      if (x.pollsLeft <= 0) x.r = { ...x.r, state: "ready", ...x.done };
      return HttpResponse.json(x.r, { status: x.r.state === "running" ? 202 : 200 });
    }),
    http.get(`${API}/v1/reports/:id/download`, ({ request, params }) => {
      const c = caller(request);
      if (c instanceof Response) return c;
      const x = state.exports.get(String(params.id));
      if (!x || x.project !== c.key) return problem(404, "NOT_FOUND", "Not found", "no such report");
      if (x.r.state !== "ready") return problem(409, "CONFLICT", "Conflict", "The report is not ready.");
      return file(x.r.format, x.r.filename, "report");
    }),
    http.get(`${API}/v1/reports/:id`, ({ request, params }) => {
      const c = caller(request);
      if (c instanceof Response) return c;
      const x = state.exports.get(String(params.id));
      if (!x || x.project !== c.key) return problem(404, "NOT_FOUND", "Not found", "no such report");
      if (x.r.state === "running") {
        if (x.pollsLeft > 0) x.pollsLeft -= 1;
        if (x.pollsLeft <= 0) x.r = { ...x.r, state: "ready", ...x.done };
      }
      return HttpResponse.json(x.r);
    }),
  ];
}
