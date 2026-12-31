/**
 * Guided score results are kept (v0.23): an identical request is answered from the result the
 * page already has, and the result is on the page again after a reload.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ModelVersion, Run } from "@/api/types";

import { compileGuided, fetchScoreView, submitScore } from "./api";
import { useScoreJob } from "./score-job";
import { loadSavedScore, requestFingerprint, savedMultipliers, savedPeriods, savedPreset, storeSavedScore, type SavedScore } from "./score-saved";
import type { GuidedCompileBody } from "./types";
import type { CounterfactualView, ForecastView } from "./views";

vi.mock("./api", () => ({ compileGuided: vi.fn(), submitScore: vi.fn(), fetchScoreView: vi.fn() }));

const MV = { id: "mv_1", model_id: "mdl_1", version: 1, ref: "model://default/sales@v1" } as ModelVersion;
const MV2 = { ...MV, id: "mv_2", version: 2, ref: "model://default/sales@v2" };
const RUN = { id: "run_1", kind: "score", state: "succeeded", problem: null } as unknown as Run;
// as the view parsers return them, so a kept view reads back equal
const DIST = { mean: 10, sd: 1, quantiles: { "0.05": 8, "0.5": 10, "0.95": 12 }, units: null };
const FORECAST = {
  format: "mapi.forecast/v1",
  kpi: "sales",
  units: "EUR",
  kind: "expected",
  dim: "week",
  history: 2,
  split_at: "2026-01-19",
  summed_over: [],
  fan: { dim: "week", coords: ["2026-01-05", "2026-01-12", "2026-01-19"], quantiles: [0.05, 0.5, 0.95], values: [[1, 2, 3], [2, 3, 4], [3, 4, 5]], observed: [2, 3, null], units: "EUR" },
  total: DIST,
} as unknown as ForecastView;
const COUNTERFACTUAL = {
  format: "mapi.counterfactual/v1",
  kpi: "sales",
  units: "EUR",
  kind: "expected",
  dim: null,
  summed_over: [],
  interventions: [],
  scenario_total: DIST,
  baseline_total: DIST,
  delta_total: DIST,
  delta_share: null,
  delta_fan: null,
} as unknown as CounterfactualView;

const forecast = (periods: number): GuidedCompileBody => ({ kind: "forecast", model: MV.ref, periods, dim: "week", future_covariates: "carry_last" });
const whatif = (multipliers: Record<string, number>): GuidedCompileBody => ({ kind: "whatif", model: MV.ref, spend_var: "spend", channel_dim: "channel", scenario: { multipliers, label: "Guided what-if" } });
const preset = (p: Record<string, unknown>): GuidedCompileBody => ({ kind: "counterfactual", model: MV.ref, spend_var: "spend", channel_dim: "channel", preset: p }) as GuidedCompileBody;

beforeEach(() => {
  sessionStorage.clear();
  vi.mocked(compileGuided).mockReset().mockResolvedValue({ kind: "ScoreRequest" } as never);
  vi.mocked(submitScore).mockReset().mockResolvedValue({ result: { done: true, run: RUN, outputs: [] }, status: 200, key: "k" });
  vi.mocked(fetchScoreView)
    .mockReset()
    .mockImplementation((_outputs, kind) => Promise.resolve(kind === "forecast" ? { kind, view: FORECAST } : { kind, view: COUNTERFACTUAL }));
});

async function ask(hook: { current: ReturnType<typeof useScoreJob> }, body: GuidedCompileBody) {
  await act(() => hook.current.run(body, { guided: "forecast" }));
  await waitFor(() => expect(hook.current.job.status).toBe("done"));
}

describe("useScoreJob keeps its results", () => {
  it("does not send an identical request again", async () => {
    const { result } = renderHook(() => useScoreJob(MV, "forecast"));
    expect(result.current.job.status).toBe("idle");
    await ask(result, forecast(13));
    expect(submitScore).toHaveBeenCalledTimes(1);
    // the same question again (the same content, a new object, the keys in another order)
    await ask(result, { future_covariates: "carry_last", dim: "week", periods: 13, model: MV.ref, kind: "forecast" });
    expect(submitScore).toHaveBeenCalledTimes(1);
    expect(compileGuided).toHaveBeenCalledTimes(1);
    expect(result.current.job).toMatchObject({ status: "done", run: { id: "run_1" }, forecast: { kpi: "sales" } });
    // another question is a new run
    await ask(result, forecast(26));
    expect(submitScore).toHaveBeenCalledTimes(2);
  });

  it("shows the result again after a reload, without a request", async () => {
    const first = renderHook(() => useScoreJob(MV, "forecast"));
    await ask(first.result, forecast(13));
    first.unmount();
    vi.mocked(submitScore).mockClear();
    vi.mocked(compileGuided).mockClear();

    const again = renderHook(() => useScoreJob(MV, "forecast"));
    expect(again.result.current.job).toMatchObject({ status: "done", run: { id: "run_1" } });
    expect(again.result.current.job.status === "done" ? again.result.current.job.forecast : null).toEqual(FORECAST);
    expect(again.result.current.saved?.body).toEqual(forecast(13));
    expect(submitScore).not.toHaveBeenCalled();
    expect(compileGuided).not.toHaveBeenCalled();
    // and the same question is still not sent
    await ask(again.result, forecast(13));
    expect(submitScore).not.toHaveBeenCalled();
  });

  it("keeps the results of each card, model version and project apart", async () => {
    const exact = renderHook(() => useScoreJob(MV, "counterfactual", "whatif"));
    await ask(exact.result, whatif({ tv: 1.2 }));
    // the scenario card reads the same kind of view but is another card
    expect(renderHook(() => useScoreJob(MV, "counterfactual", "scenario")).result.current.job.status).toBe("idle");
    expect(renderHook(() => useScoreJob(MV, "forecast")).result.current.job.status).toBe("idle");
    expect(renderHook(() => useScoreJob(MV2, "counterfactual", "whatif")).result.current.job.status).toBe("idle");
    expect(renderHook(() => useScoreJob(MV, "counterfactual", "whatif")).result.current.job.status).toBe("done");
    expect(loadSavedScore("-", MV.id, "whatif")?.counterfactual).toEqual(COUNTERFACTUAL);
    expect(loadSavedScore("acme/other", MV.id, "whatif")).toBeNull();
  });

  it("keeps nothing of a run that did not work, and forgets on reset", async () => {
    vi.mocked(submitScore).mockResolvedValueOnce({ result: { done: true, run: { ...RUN, state: "failed", problem: { detail: "no" } }, outputs: [] }, status: 200, key: "k" } as never);
    const { result } = renderHook(() => useScoreJob(MV, "forecast"));
    await act(() => result.current.run(forecast(13)));
    await waitFor(() => expect(result.current.job.status).toBe("error"));
    expect(loadSavedScore("-", MV.id, "forecast")).toBeNull();
    // the same question is asked again after a failure
    await ask(result, forecast(13));
    expect(submitScore).toHaveBeenCalledTimes(2);
    expect(loadSavedScore("-", MV.id, "forecast")).not.toBeNull();
    act(() => result.current.reset());
    expect(result.current.job.status).toBe("idle");
    expect(loadSavedScore("-", MV.id, "forecast")).toBeNull();
  });
});

describe("saved Guided results", () => {
  const entry = (body: GuidedCompileBody): SavedScore => ({ body, run: RUN, forecast: null, counterfactual: COUNTERFACTUAL, savedAt: "2026-11-21T00:00:00Z" });

  it("reads back only what it wrote", () => {
    storeSavedScore("-", "mv_1", "forecast", { body: forecast(13), run: RUN, forecast: FORECAST, counterfactual: null, savedAt: "2026-11-21T00:00:00Z" });
    expect(loadSavedScore("-", "mv_1", "forecast")).toMatchObject({ body: { periods: 13 }, run: { id: "run_1" }, forecast: { kpi: "sales" } });
    for (const junk of ["not json", "{}", JSON.stringify({ v: 1, body: forecast(13), run: { id: "run_1", state: "failed" }, forecast: FORECAST }), JSON.stringify({ v: 1, body: forecast(13), run: RUN, forecast: { format: "other" } })]) {
      sessionStorage.setItem("mapi.guided.score.-.mv_1.forecast", junk);
      expect(loadSavedScore("-", "mv_1", "forecast")).toBeNull();
    }
  });

  it("gives equal requests the same fingerprint", () => {
    expect(requestFingerprint({ a: 1, b: { d: [1, 2], c: null } })).toBe(requestFingerprint({ b: { c: null, d: [1, 2] }, a: 1 }));
    expect(requestFingerprint(forecast(13))).not.toBe(requestFingerprint(forecast(14)));
    expect(requestFingerprint(whatif({ tv: 1.2, radio: 1 }))).not.toBe(requestFingerprint(whatif({ tv: 1, radio: 1.2 })));
  });

  it("restores what the user asked for on each card", () => {
    // the sliders of the exact run, for the channels the page has now
    expect(savedMultipliers(entry(whatif({ tv: 1.2, radio: 0.5, gone: 2 })), ["tv", "radio", "search"])).toEqual({ tv: 1.2, radio: 0.5, search: 1 });
    expect(savedMultipliers(entry(forecast(13)), ["tv"])).toBeNull();
    expect(savedMultipliers(null, ["tv"])).toBeNull();
    // the scenario that was asked
    expect(savedPreset(entry(preset({ kind: "channel_off", channel: "tv" })))).toEqual({ kind: "channel_off", channel: "tv" });
    expect(savedPreset(entry(preset({ kind: "budget_scale", k: 1.5 })))).toEqual({ kind: "budget_scale", k: 1.5, channel: null });
    expect(savedPreset(entry(preset({ kind: "budget_scale", k: 0.9, channels: ["cola"] })))).toEqual({ kind: "budget_scale", k: 0.9, channel: "cola" });
    expect(savedPreset(entry(whatif({ tv: 1.2 })))).toBeNull();
    // the horizon of the forecast, when the model still forecasts that far
    expect(savedPeriods(entry(forecast(13)), 52)).toBe(13);
    expect(savedPeriods(entry(forecast(60)), 52)).toBeNull();
    expect(savedPeriods(entry(whatif({ tv: 1.2 })), 52)).toBeNull();
  });
});
