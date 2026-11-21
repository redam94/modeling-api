/**
 * The pure model of what a tried case shows under its numbers (v0.22): the dashboard's own
 * panels as the case's readout carries them (the server resolves every panel of the dashboard
 * against the case's score run), with the observed data in the same chart as the case.
 *
 * Nothing is read here: the case's blocks come from the viewer's own readout and the observed
 * points from the Overview's readout, which the page already holds. Loaded with "Try a case".
 */
import type { PanelBlock, ReadoutSnapshot, SeriesBlock } from "../../types";

type Line = NonNullable<SeriesBlock["series"]>[number];
type Point = NonNullable<Line["points"]>[number];
type Blocks = Pick<ReadoutSnapshot, "panels">;

const isNum = (v: number | null | undefined): v is number => typeof v === "number" && Number.isFinite(v);

/**
 * Is a block drawn from the case's result? Not the ones a case cannot give: a panel the server
 * marked unavailable for this result, the analyst's note, a picture of the fit (the same for
 * every case) and the accuracy over the uploads sent before.
 */
export function drawnFromCase(block: PanelBlock): boolean {
  if (block.kind === "unavailable" || block.kind === "note" || block.kind === "picture") return false;
  return !(block.kind === "series" && block.intent === "accuracy_history");
}

/** A chart of one line over time: the kind that can carry the observed numbers next to the case. */
function isTimeLine(block: PanelBlock | undefined): block is SeriesBlock {
  return !!block && block.kind === "series" && block.intent !== "accuracy_history" && (block.x_kind ?? "time") === "time" && (block.series?.length ?? 0) === 1;
}

function pointsOf(block: SeriesBlock): Point[] {
  return block.series?.[0]?.points ?? [];
}

function hasObserved(block: SeriesBlock): boolean {
  return pointsOf(block).some((p) => isNum(p.actual));
}

const ISO_DAY = /^\d{4}-\d{2}-\d{2}/;

/** Oldest first when every period is an ISO date; else as given (what happened, then the case). */
function inTime(points: Point[]): Point[] {
  if (!points.every((p) => ISO_DAY.test(p.t))) return points;
  return points.map((p, i) => ({ p, i })).sort((a, b) => (a.p.t < b.p.t ? -1 : a.p.t > b.p.t ? 1 : a.i - b.i)).map((x) => x.p);
}

/**
 * The case's chart with the observed numbers the same panel of the Overview shows: the observed
 * number on a period both have, and the periods the case does not have as observed points (so
 * the reader sees what happened, then the case). The case's own numbers never change: where it
 * has an observed number (the server sends a forecast with the history of its fit), that one
 * stays. Period labels that are not dates cannot be ordered, so periods are added to them only
 * when the case has no observed numbers of its own (what happened comes first).
 */
export function withObserved(block: SeriesBlock, overview: PanelBlock | undefined): SeriesBlock {
  const line = block.series?.[0];
  if (!line || !isTimeLine(overview)) return block;
  const own = pointsOf(block);
  const seen = pointsOf(overview).filter((p) => isNum(p.actual));
  const mine = new Map(own.map((p) => [p.t, p]));
  const dated = [...own, ...seen].every((p) => ISO_DAY.test(p.t));
  const more: Point[] = dated || !hasObserved(block) ? seen.filter((p) => !mine.has(p.t)).map((p) => ({ t: p.t, actual: p.actual })) : [];
  const actualAt = new Map(seen.filter((p) => !isNum(mine.get(p.t)?.actual ?? null) && mine.has(p.t)).map((p) => [p.t, p.actual]));
  if (!more.length && !actualAt.size) return block;
  const points = inTime([...more, ...own.map((p) => (actualAt.has(p.t) ? { ...p, actual: actualAt.get(p.t) } : p))]);
  const start = own.find((p) => isNum(p.mean))?.t ?? null;
  return { ...block, series: [{ ...line, points }], split_at: block.split_at ?? (more.length ? start : null) };
}

export interface CaseView {
  /** The case's panels in the analyst's order, the observed numbers in its time charts. */
  panels: PanelBlock[];
  /** The Overview's chart of the observed numbers, when no chart of the case can carry them. */
  observed: SeriesBlock | null;
  /** Does anything on the page show the observed numbers with the case? */
  hasObserved: boolean;
}

/**
 * What a tried case shows under its numbers. `result`: the case's own readout; `overview`: the
 * dashboard's latest readout (`null` when it has none).
 */
export function caseView(result: Blocks, overview: Blocks | null): CaseView {
  const shown = overview?.panels ?? [];
  const byId = new Map(shown.map((b) => [b.panel_id, b]));
  const panels = (result.panels ?? []).filter(drawnFromCase).map((b) => (isTimeLine(b) ? withObserved(b, byId.get(b.panel_id)) : b));
  if (panels.some((b) => isTimeLine(b) && hasObserved(b))) return { panels, observed: null, hasObserved: true };
  const observed = shown.find((b): b is SeriesBlock => isTimeLine(b) && hasObserved(b)) ?? null;
  return { panels, observed, hasObserved: observed !== null };
}
