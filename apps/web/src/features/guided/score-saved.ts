/**
 * Guided score results that the page keeps (v0.23): the last result of each card of the
 * "What if…" step ("Run exact", a scenario, a forecast), with the request it answers.
 *
 * - An identical request is answered from the kept result: nothing is sent.
 * - After a reload the result is on the page again, with what the user asked for.
 *
 * The results live in `sessionStorage` (as the local Guided drafts do): they stay for the tab,
 * through reloads, and go when the tab closes, so model results are not left in the browser.
 * A kept result is never the reason to start a run: reading it sends nothing. On another device
 * or in a new tab the same question is sent again, and the server answers it from the earlier
 * run of the identical request instead of computing it again.
 */
import type { Run } from "@/api/types";

import type { GuidedCompileBody } from "./types";
import { parseCounterfactualView, parseForecastView, type CounterfactualView, type ForecastView } from "./views";

/** The card a result belongs to ("Run exact" and the scenarios read the same kind of view). */
export type ScoreSlot = "forecast" | "whatif" | "scenario";

export interface SavedScore {
  /** The Guided request that the result answers. */
  body: GuidedCompileBody;
  run: Run;
  forecast: ForecastView | null;
  counterfactual: CounterfactualView | null;
  savedAt: string;
}

const VERSION = 1;
const KEY = (scopeKey: string, modelVersionId: string, slot: ScoreSlot) => `mapi.guided.score.${scopeKey}.${modelVersionId}.${slot}`;

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function sorted(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(sorted);
  if (!isRecord(v)) return v;
  return Object.fromEntries(
    Object.keys(v)
      .sort()
      .map((k) => [k, sorted(v[k])]),
  );
}

/** The same text for equal requests, whatever the order of their keys. */
export function requestFingerprint(body: unknown): string {
  return JSON.stringify(sorted(body));
}

export function loadSavedScore(scopeKey: string, modelVersionId: string, slot: ScoreSlot): SavedScore | null {
  try {
    const raw = sessionStorage.getItem(KEY(scopeKey, modelVersionId, slot));
    if (!raw) return null;
    const v = JSON.parse(raw) as unknown;
    if (!isRecord(v) || v.v !== VERSION || !isRecord(v.body) || typeof v.body.kind !== "string") return null;
    if (!isRecord(v.run) || typeof v.run.id !== "string" || v.run.state !== "succeeded") return null;
    // The views are checked again as they were when they arrived: a kept result of another shape is dropped.
    const forecast = v.forecast == null ? null : parseForecastView(v.forecast);
    const counterfactual = v.counterfactual == null ? null : parseCounterfactualView(v.counterfactual);
    if (!forecast && !counterfactual) return null;
    return { body: v.body as GuidedCompileBody, run: v.run as unknown as Run, forecast, counterfactual, savedAt: typeof v.savedAt === "string" ? v.savedAt : "" };
  } catch {
    return null;
  }
}

export function storeSavedScore(scopeKey: string, modelVersionId: string, slot: ScoreSlot, saved: SavedScore): void {
  try {
    sessionStorage.setItem(KEY(scopeKey, modelVersionId, slot), JSON.stringify({ v: VERSION, ...saved }));
  } catch {
    // storage unavailable or full: the result lives as long as the page
  }
}

export function clearSavedScore(scopeKey: string, modelVersionId: string, slot: ScoreSlot): void {
  try {
    sessionStorage.removeItem(KEY(scopeKey, modelVersionId, slot));
  } catch {
    // ignore
  }
}

// ----------------------------------------------------------------------------- what the user asked

/** The slider positions of a kept "Run exact" result, for the channels the page has (`null`: none). */
export function savedMultipliers(saved: SavedScore | null | undefined, channels: readonly string[]): Record<string, number> | null {
  const body = saved?.body;
  if (!body || body.kind !== "whatif" || !isRecord(body.scenario)) return null;
  const m = isRecord(body.scenario.multipliers) ? body.scenario.multipliers : {};
  return Object.fromEntries(channels.map((c) => [c, typeof m[c] === "number" && Number.isFinite(m[c]) ? m[c] : 1]));
}

export type SavedPreset = { kind: "channel_off"; channel: string } | { kind: "budget_scale"; k: number; channel: string | null };

/** The scenario of a kept result (`channel` of a budget change: the one product or channel it names). */
export function savedPreset(saved: SavedScore | null | undefined): SavedPreset | null {
  const body = saved?.body;
  if (!body || body.kind !== "counterfactual" || !isRecord(body.preset)) return null;
  const p = body.preset as Record<string, unknown>;
  if (p.kind === "channel_off" && typeof p.channel === "string") return { kind: "channel_off", channel: p.channel };
  if (p.kind === "budget_scale" && typeof p.k === "number") {
    const first: unknown = Array.isArray(p.channels) ? p.channels[0] : null;
    return { kind: "budget_scale", k: p.k, channel: typeof first === "string" ? first : null };
  }
  return null;
}

/** The horizon of a kept forecast, when the model still forecasts that far. */
export function savedPeriods(saved: SavedScore | null | undefined, max: number): number | null {
  const body = saved?.body;
  if (!body || body.kind !== "forecast") return null;
  return Number.isInteger(body.periods) && body.periods >= 1 && body.periods <= max ? body.periods : null;
}
