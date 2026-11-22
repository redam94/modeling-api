/**
 * The words of a report as the person edits them in the Export report dialog (v0.24, S4):
 * the summary lines, a finding and a "so what" for each chart, the order of the charts, the
 * charts to leave out and the recommendations.
 *
 * The dialog edits a {@link NarrativeDraft} (one row for each chart, in reading order) and
 * sends a `ReportNarrative` (`mapi_spec.reports.ReportNarrative`). This module turns one into
 * the other and keeps the rules of that DTO, so the server never refuses what the form made:
 * - a chart is in `order` or in `leave_out`, never in both, and each list names it once;
 * - a finding has 1 to 200 characters; an emptied finding means "no note for this chart"
 *   (the chart keeps its own title), and an emptied "so what" is left out, never sent as "";
 * - an emptied summary line or recommendation is left out;
 * - `audience`, `length` and `source` are never changed here: words a model wrote stay
 *   marked as a model's after the person edits them (decision D6).
 *
 * Pure functions and types only: no React, no request.
 */
import { MAX_FINDING_CHARS, MAX_NARRATIVE_POINTS, MAX_POINT_CHARS, type ReportNarrative } from "./types";

/** One chart of the report in the editor. */
export interface ChartRow {
  id: string;
  /** What the chart shows: its title in the report. */
  finding: string;
  /** What it means for the reader. */
  soWhat: string;
  leftOut: boolean;
}

export interface NarrativeDraft {
  summary: string[];
  /** The charts in reading order (the ones left out keep their row). */
  charts: ChartRow[];
  recommendations: string[];
}

/** The number of characters as the server counts them (code points, not UTF-16 units). */
export function charCount(text: string): number {
  let n = 0;
  for (const _ of text) n += 1;
  return n;
}

/**
 * The editor's rows for a narrative, in the order the file shows the charts. The charts the
 * narrative orders come first. Then come the report's other charts in the report's own order
 * (`reportIds`): a chart that `order` does not name keeps its place after the ordered ones,
 * with or without a note. A chart only the narrative knows comes next, and the charts it
 * leaves out are last.
 */
export function draftOf(narrative: ReportNarrative, reportIds: readonly string[] = []): NarrativeDraft {
  const notes = new Map((narrative.chart_notes ?? []).map((n) => [n.chart_id, n]));
  const out = new Set(narrative.leave_out ?? []);
  const seen = new Set<string>();
  const charts: ChartRow[] = [];
  const add = (id: string) => {
    if (seen.has(id)) return;
    seen.add(id);
    const note = notes.get(id);
    charts.push({ id, finding: note?.finding ?? "", soWhat: note?.so_what ?? "", leftOut: out.has(id) });
  };
  for (const id of narrative.order ?? []) if (!out.has(id)) add(id);
  for (const id of reportIds) if (!out.has(id)) add(id);
  for (const id of notes.keys()) if (!out.has(id)) add(id);
  for (const id of out) add(id);
  return { summary: [...(narrative.summary ?? [])], charts, recommendations: [...(narrative.recommendations ?? [])] };
}

const kept = (lines: readonly string[]) => lines.map((l) => l.trim()).filter((l) => l.length > 0);

/** The narrative of a draft. `base` gives what the form does not edit (audience, length, source). */
export function narrativeOf(draft: NarrativeDraft, base: ReportNarrative): ReportNarrative {
  const shown = draft.charts.filter((c) => !c.leftOut);
  return {
    audience: base.audience ?? "business",
    length: base.length ?? "full",
    summary: kept(draft.summary),
    chart_notes: shown
      .filter((c) => c.finding.trim().length > 0)
      .map((c) => ({ chart_id: c.id, finding: c.finding.trim(), ...(c.soWhat.trim() ? { so_what: c.soWhat.trim() } : {}) })),
    order: shown.map((c) => c.id),
    leave_out: draft.charts.filter((c) => c.leftOut).map((c) => c.id),
    recommendations: kept(draft.recommendations),
    source: base.source,
  };
}

/** Whether two values hold the same data (plain JSON values; key order does not count). */
export function sameJson(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a !== "object" || typeof b !== "object" || a === null || b === null) return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v, i) => sameJson(v, b[i]));
  const x = a as Record<string, unknown>;
  const y = b as Record<string, unknown>;
  const keys = new Set([...Object.keys(x), ...Object.keys(y)]);
  for (const k of keys) if (!sameJson(x[k] ?? null, y[k] ?? null)) return false;
  return true;
}

/**
 * The narrative an export request carries, or `null` to send none.
 *
 * `current` is what the dialog shows now; `template` is the template's narrative as the
 * server wrote it. While the person changed nothing and no model wrote the words, the request
 * is the same as before v0.24 (no `narrative`): the platform then writes the template's
 * narrative itself, and an earlier export of the same request is reused. To always send the
 * words the dialog shows, return `current` here.
 */
export function narrativeToSend(current: ReportNarrative | null, template: ReportNarrative | null): ReportNarrative | null {
  if (!current) return null;
  if (current.source === "template" && template !== null && sameJson(current, template)) return null;
  return current;
}

// ------------------------------------------------------------------------------ the limits, in plain words

export interface DraftProblems {
  summary: (string | null)[];
  charts: { finding: string | null; soWhat: string | null }[];
  recommendations: (string | null)[];
  /** How many texts have a problem. */
  count: number;
}

function tooLong(what: string, text: string, max: number): string | null {
  const n = charCount(text.trim());
  return n > max ? `${what} has ${n} characters. The maximum is ${max}. Make it shorter.` : null;
}

/** What the form must correct before the export: a text over its limit, or a "so what" without a finding. */
export function draftProblems(draft: NarrativeDraft): DraftProblems {
  const summary = draft.summary.map((l) => tooLong("This line", l, MAX_POINT_CHARS));
  const recommendations = draft.recommendations.map((l) => tooLong("This recommendation", l, MAX_POINT_CHARS));
  const charts = draft.charts.map((c) => {
    if (c.leftOut) return { finding: null, soWhat: null };
    const missing = c.finding.trim().length === 0 && c.soWhat.trim().length > 0;
    return {
      finding: missing ? "Write what this chart shows, or remove the text below it." : tooLong("This text", c.finding, MAX_FINDING_CHARS),
      soWhat: tooLong("This text", c.soWhat, MAX_POINT_CHARS),
    };
  });
  const count = [...summary, ...recommendations, ...charts.flatMap((c) => [c.finding, c.soWhat])].filter((p) => p !== null).length;
  return { summary, charts, recommendations, count };
}

/** Whether a list of lines can take one more (`MAX_REPORT_NARRATIVE_POINTS`). */
export function canAddLine(lines: readonly string[]): boolean {
  return lines.length < MAX_NARRATIVE_POINTS;
}

/** The rows with the row at `index` moved one place up (`-1`) or down (`+1`). */
export function moveRow<T>(rows: readonly T[], index: number, by: -1 | 1): T[] {
  const to = index + by;
  if (index < 0 || index >= rows.length || to < 0 || to >= rows.length) return [...rows];
  const next = [...rows];
  const [row] = next.splice(index, 1);
  next.splice(to, 0, row as T);
  return next;
}
