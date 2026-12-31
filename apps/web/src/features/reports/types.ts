/**
 * Report export (v0.23): the DTOs of `/v1/report-templates…`, `/v1/models/…/reports` and
 * `/v1/reports/…`, generated from the OpenAPI document, the limits the web keeps to
 * (`mapi_spec.reports`), and the plain words of the states.
 *
 * A template's `name`, a problem's `path` and a layout's name come from an uploaded file or
 * from a person: render them as React text only. A problem's and a warning's `message` are
 * sentences the platform wrote.
 *
 * This module holds types, constant tables and a few small pure helpers. It imports nothing
 * at run time, so every page of the feature can use it without weight.
 */
import type { components } from "@/api/schema";

/** openapi-fetch hands back `Readable<T>` data (tuples become arrays): the same mapping here. */
type Arrayify<T> = T extends (infer E)[] ? Arrayify<E>[] : T extends object ? { [K in keyof T]: Arrayify<T[K]> } : T;
type S = { [K in keyof components["schemas"]]: Arrayify<components["schemas"][K]> };

export type ReportTemplate = S["ReportTemplate"];
export type ReportTemplateUploadRequest = S["ReportTemplateUploadRequest"];
export type ReportTemplateUploadTicket = S["ReportTemplateUploadTicket"];
export type ReportExport = S["ReportExport"];
export type ReportExportRequest = S["ReportExportRequest"];
export type ReportChartImage = S["ReportChartImage"];
export type ReportChartOutcome = S["ReportChartOutcome"];
export type TemplateInspection = S["TemplateInspection"];
export type TemplateLayout = S["TemplateLayout"];
export type TemplateProblem = S["TemplateProblem"];
export type TemplateWarning = S["TemplateWarning"];
export type PdfOptions = S["PdfOptions"];
export type PdfMargins = S["PdfMargins"];
/** v0.24: the words of a report (`mapi_spec.reports.ReportNarrative`) and the route that plans them. */
export type ReportNarrative = S["ReportNarrative"];
export type ReportChartNote = S["ReportChartNote"];
export type ReportNarrativeRequest = S["ReportNarrativeRequest"];
export type ReportNarrativePlan = S["ReportNarrativePlan"];

export type ReportFormat = ReportExport["format"];
export type ReportTemplateState = ReportTemplate["state"];
export type ReportTemplateChoice = NonNullable<ReportExportRequest["template"]>;
export type TextTone = NonNullable<PdfOptions["text_tone"]>;
export type LayoutRole = TemplateLayout["role"];
export type MarginSide = keyof PdfMargins;

// ------------------------------------------------------------------------------ limits

const MIB = 1024 * 1024;

/** `MAX_REPORT_CHARTS`: the charts of one report, and the pictures of one request. */
export const MAX_REPORT_CHARTS = 24;
/** `MAX_REPORT_CHART_PNG_BYTES`: one picture as the report run takes it, decoded. */
export const MAX_REPORT_CHART_PNG_BYTES = 8 * MIB;
/** `MAX_REPORT_ATTACHED_BYTES`: all the pictures of one request, decoded (the body is at most 9 MiB). */
export const MAX_REPORT_ATTACHED_BYTES = 6 * MIB;
/** One attached picture, decoded: a picture can never be larger than a whole request's pictures. */
export const MAX_REPORT_PICTURE_BYTES = Math.min(MAX_REPORT_CHART_PNG_BYTES, MAX_REPORT_ATTACHED_BYTES);
/** `TemplateLimits.max_bytes`: one template file. */
export const MAX_TEMPLATE_BYTES = 20 * MIB;
/** `ReportTemplateUploadRequest.name`. */
export const MAX_TEMPLATE_NAME = 120;
/** `PdfMargins`: each margin, in percent of the page. */
export const MARGIN_MIN = 0;
export const MARGIN_MAX = 40;
export const MARGIN_DEFAULT = 10;
/** `ReportChartImage.plot_id`: letters, digits, `_`, `.` and `-`, at most this many. */
export const MAX_PLOT_ID = 128;
/** `MAX_REPORT_NARRATIVE_POINTS`: the lines of a summary, and the recommendations. */
export const MAX_NARRATIVE_POINTS = 5;
/** `_POINT_CHARS`: one summary line, one recommendation, one "so what". */
export const MAX_POINT_CHARS = 400;
/** `_FINDING_CHARS`: the finding of a chart (its title in the report). */
export const MAX_FINDING_CHARS = 200;

// ------------------------------------------------------------------------------ plain words

export const FORMATS: readonly ReportFormat[] = ["pptx", "pdf"];

export const FORMAT_LABEL: Readonly<Record<ReportFormat, string>> = { pptx: "PowerPoint", pdf: "PDF" };

export const FORMAT_MIME: Readonly<Record<ReportFormat, string>> = {
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  pdf: "application/pdf",
};

export const TEMPLATE_STATE_LABEL: Readonly<Record<ReportTemplateState, string>> = {
  uploading: "Upload not complete",
  checking: "Checking",
  ready: "Ready",
  refused: "Refused",
  failed: "Check failed",
};

/** What each state means, for the line below a template's name. */
export const TEMPLATE_STATE_HELP: Readonly<Record<ReportTemplateState, string>> = {
  uploading: "The file did not arrive. Delete this template and upload the file again.",
  checking: "The platform does a check of the file. This can take about one minute.",
  ready: "You can export reports with this template.",
  refused: "The platform cannot use this file. Correct the problems below, then upload the file again.",
  failed: "The check did not complete. Upload the file again.",
};

export const LAYOUT_ROLES: readonly LayoutRole[] = ["cover", "section", "content", "closing"];

export const LAYOUT_ROLE_LABEL: Readonly<Record<LayoutRole, string>> = {
  cover: "Cover",
  section: "Section title",
  content: "Content",
  closing: "Closing",
};

/** `mapi_spec.reports.LAYOUT_NAMES`: the layout names a PowerPoint template is found by first. */
export const LAYOUT_NAMES: Readonly<Record<LayoutRole, string>> = {
  cover: "MAPI Cover",
  section: "MAPI Section",
  content: "MAPI Content",
  closing: "MAPI Closing",
};

export const TEXT_TONE_LABEL: Readonly<Record<TextTone, string>> = {
  dark: "Dark text (for a light background)",
  light: "Light text (for a dark background)",
};

export const MARGIN_SIDES: readonly MarginSide[] = ["top", "right", "bottom", "left"];

export const MARGIN_LABEL: Readonly<Record<MarginSide, string>> = { top: "Top", right: "Right", bottom: "Bottom", left: "Left" };

/** The format of a file from the end of its name (`.pptx`, `.pdf`), or `null` for any other file. */
export function formatOfFile(name: string): ReportFormat | null {
  const lower = name.toLowerCase();
  if (lower.endsWith(".pptx")) return "pptx";
  if (lower.endsWith(".pdf")) return "pdf";
  return null;
}

/** The request's template choice for a listed template. */
export function templateChoice(t: Pick<ReportTemplate, "id" | "builtin">): ReportTemplateChoice {
  return t.builtin ? { kind: "builtin", name: t.id as "light" | "midnight" } : { kind: "uploaded", template_id: t.id };
}

/** "1 chart", "3 charts". */
export function countOf(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * The file name of a template's sample report: `<template name>-sample.<format>`, with letters,
 * digits, `.`, `_` and `-` only (the name is a person's text). The web makes this name itself:
 * it does not read the file name the API sends.
 */
export function sampleFileName(name: string, format: ReportFormat): string {
  const safe = name
    .replace(/[^A-Za-z0-9._-]+/g, "-")
    .replace(/^-+/, "")
    .replace(/-+$/, "");
  return `${safe || "template"}-sample.${format}`;
}

/** The guide "Report templates" on the documentation site (`env.docsUrl`), or `null` without one. */
export function guideHref(docsBase: string | null): string | null {
  return docsBase ? `${docsBase}guides/report-templates/` : null;
}
