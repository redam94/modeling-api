/**
 * TanStack Query hooks and calls of report export (v0.23): the report templates of a project
 * (list, upload, delete, the sample report) and the export of a model version's report
 * (start, state, the file).
 *
 * Every route acts in the selected project (`X-Mapi-Project`, from the same render as the
 * key). A template file goes straight to the signed PUT URL of its ticket, with the headers
 * the ticket names (`putToSignedUrl`, as a dataset upload): the API never sees the bytes and
 * the web never reads them. The two file routes answer with the file itself, which the app
 * saves through a Blob (`lib/download`).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, newIdempotencyKey, unwrap, unwrapVoid, unwrapWithStatus } from "@/api/client";
import { useProjectScope, type ProjectScope } from "@/api/queries";
import { putToSignedUrl, type UploadProgress } from "@/api/upload";

import type { PdfOptions, ReportExport, ReportExportRequest, ReportFormat, ReportNarrativePlan, ReportNarrativeRequest, ReportTemplate } from "./types";

/** How often the templates page asks again while a check runs. */
export const CHECK_POLL_MS = 2000;
/** How often the export dialog asks again while the report run works. */
export const REPORT_POLL_MS = 1500;
/** How long the export request waits for the report before it answers 202 (seconds). */
export const REPORT_WAIT_SECONDS = 20;

export const rk = {
  templates: (p: string) => ["p", p, "report-templates"] as const,
  report: (p: string, id: string) => ["p", p, "reports", id] as const,
  /** v0.24: the narrative the template writes for a model version, and the version's plots. */
  templateNarrative: (p: string, modelId: string, version: number) => ["p", p, "report-narrative", modelId, version, "template"] as const,
  versionPlots: (p: string, modelId: string, version: number) => ["p", p, "report-plots", modelId, version] as const,
};

// ------------------------------------------------------------------------------ templates

/** The built-in templates and the project's uploaded templates. It asks again while a check runs. */
export function useReportTemplates(enabled = true, pollMs: number = CHECK_POLL_MS) {
  const s = useProjectScope();
  return useQuery({
    queryKey: rk.templates(s.key),
    queryFn: ({ signal }): Promise<ReportTemplate[]> => unwrap(api.GET("/v1/report-templates", { headers: s.headers, signal })),
    enabled,
    refetchInterval: (q) => (q.state.data?.some((t) => t.state === "checking") ? pollMs : false),
  });
}

export interface TemplateUpload {
  file: File;
  name: string;
  format: ReportFormat;
  /** How a report is placed on a PDF template (a PowerPoint template does not use it). */
  pdf?: PdfOptions | undefined;
  onProgress?: ((p: UploadProgress) => void) | undefined;
}

/** Upload one template: ticket, signed PUT, then the request that starts the check. */
export function useUploadReportTemplate() {
  const s = useProjectScope();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ file, name, format, pdf, onProgress }: TemplateUpload): Promise<ReportTemplate> => {
      const ticket = await unwrap(
        api.POST("/v1/report-templates/uploads", {
          headers: s.headers,
          body: { name, format, size_bytes: file.size, ...(format === "pdf" && pdf ? { pdf } : {}) },
        }),
      );
      await putToSignedUrl({ upload: ticket.upload, size_bytes: file.size }, file, onProgress);
      return unwrap(
        api.POST("/v1/report-templates", {
          params: { header: { "Idempotency-Key": newIdempotencyKey() } },
          headers: s.headers,
          body: { template_id: ticket.template_id },
        }),
      );
    },
    // Also after a failure: the ticket made a template row that the list must show.
    onSettled: () => qc.invalidateQueries({ queryKey: rk.templates(s.key) }),
  });
}

export function useDeleteReportTemplate() {
  const s = useProjectScope();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => unwrapVoid(api.DELETE("/v1/report-templates/{template_id}", { params: { path: { template_id: id } }, headers: s.headers })),
    onSettled: () => qc.invalidateQueries({ queryKey: rk.templates(s.key) }),
  });
}

const FILE_ACCEPT = "application/octet-stream, application/pdf, application/vnd.openxmlformats-officedocument.presentationml.presentation, application/problem+json";

/** The sample report of a ready template, as a file. */
export function fetchTemplateSample(s: ProjectScope, id: string): Promise<Blob> {
  return unwrap(
    api.GET("/v1/report-templates/{template_id}/preview", {
      params: { path: { template_id: id } },
      headers: { ...s.headers, Accept: FILE_ACCEPT },
      parseAs: "blob",
    }),
  );
}

// ------------------------------------------------------------------------------ exports

/** Start the export of a model version's report (200: done or failed, 202: the run works). */
export async function startReport(
  s: ProjectScope,
  modelId: string,
  version: number,
  body: ReportExportRequest,
  opts: { key: string; waitSeconds?: number; signal?: AbortSignal },
): Promise<ReportExport> {
  const { data } = await unwrapWithStatus(
    api.POST("/v1/models/{model_id}/versions/{version}/reports", {
      params: {
        path: { model_id: modelId, version },
        header: { "Idempotency-Key": opts.key, Prefer: `wait=${opts.waitSeconds ?? REPORT_WAIT_SECONDS}` },
      },
      headers: s.headers,
      body,
      ...(opts.signal ? { signal: opts.signal } : {}),
    }),
  );
  return data;
}

/** One export. It asks again every `pollMs` while the report run works. */
export function useReport(id: string | null, pollMs: number = REPORT_POLL_MS) {
  const s = useProjectScope();
  return useQuery({
    queryKey: rk.report(s.key, id ?? ""),
    queryFn: ({ signal }): Promise<ReportExport> => unwrap(api.GET("/v1/reports/{report_id}", { params: { path: { report_id: id ?? "" } }, headers: s.headers, signal })),
    enabled: Boolean(id),
    // The dialog seeds the answer of the export request: only a running export is read again.
    staleTime: Infinity,
    refetchInterval: (q) => (q.state.data?.state === "running" ? pollMs : false),
  });
}

/** The exported file. */
export function fetchReportFile(s: ProjectScope, id: string): Promise<Blob> {
  return unwrap(
    api.GET("/v1/reports/{report_id}/download", {
      params: { path: { report_id: id } },
      headers: { ...s.headers, Accept: FILE_ACCEPT },
      parseAs: "blob",
    }),
  );
}

/** The plots of a model version (id, title, kind, persona), for the pictures of an export. */
export async function fetchVersionPlots(s: ProjectScope, modelId: string, version: number, signal?: AbortSignal) {
  const page = await unwrap(
    api.GET("/v1/models/{model_id}/versions/{version}/plots", {
      params: { path: { model_id: modelId, version }, query: { limit: 200 } },
      headers: s.headers,
      ...(signal ? { signal } : {}),
    }),
  );
  return page.items;
}

// ------------------------------------------------------------------------------ the narrative (v0.24)

/**
 * Plan the narrative of a model version's report. `use_assistant: false` asks for the
 * template's narrative (no model call). The answer always holds a narrative: when the model
 * path was not taken or did not finish, it is the template's, with a `fallback` that says why.
 */
export function planNarrative(s: ProjectScope, modelId: string, version: number, body: ReportNarrativeRequest, signal?: AbortSignal): Promise<ReportNarrativePlan> {
  return unwrap(
    api.POST("/v1/models/{model_id}/versions/{version}/report-narrative", {
      params: { path: { model_id: modelId, version } },
      headers: s.headers,
      body,
      ...(signal ? { signal } : {}),
    }),
  );
}

/** The narrative the template writes for a model version. One model version always gives the same one. */
export function useTemplateNarrative(modelId: string, version: number, enabled = true) {
  const s = useProjectScope();
  return useQuery({
    queryKey: rk.templateNarrative(s.key, modelId, version),
    queryFn: ({ signal }) => planNarrative(s, modelId, version, { use_assistant: false }, signal),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** The plots of a model version, for the titles and the order of the charts in the plan step. */
export function useVersionPlots(modelId: string, version: number, enabled = true) {
  const s = useProjectScope();
  return useQuery({
    queryKey: rk.versionPlots(s.key, modelId, version),
    queryFn: ({ signal }) => fetchVersionPlots(s, modelId, version, signal),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/** The bytes of a file the API sent (`Blob.arrayBuffer` is not in every test environment). */
export async function blobBytes(blob: Blob): Promise<Uint8Array> {
  if (typeof blob.arrayBuffer === "function") return new Uint8Array(await blob.arrayBuffer());
  return new Uint8Array(await new Response(blob).arrayBuffer());
}
