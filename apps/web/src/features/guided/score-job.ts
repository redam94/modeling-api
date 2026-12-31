/**
 * "Run exact", forecasts and scenario presets: compile the Guided request into a ScoreRequest
 * (`POST /v1/guided/requests:compile`), submit it (`Prefer: wait`), follow a run that outlives the
 * wait, collect the outputs by replaying the same Idempotency-Key, and read the Guided view the
 * score run wrote.
 *
 * v0.23: the result is kept (`score-saved.ts`). An identical request is answered from the kept
 * result and nothing is sent; after a reload the result is on the page again. A request that
 * does go out carries the `guided` label, and the server answers an identical one from its
 * earlier run instead of computing it again.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { api, newIdempotencyKey, unwrap } from "@/api/client";
import { useProjectScope } from "@/api/queries";
import type { ModelVersion, Run } from "@/api/types";
import { isTerminal } from "@/lib/run-state";

import { compileGuided, fetchScoreView, submitScore, type ScoreViewKind } from "./api";
import { clearSavedScore, loadSavedScore, requestFingerprint, storeSavedScore, type SavedScore, type ScoreSlot } from "./score-saved";
import type { GuidedCompileBody } from "./types";
import type { CounterfactualView, ForecastView } from "./views";

export type ScoreJob =
  | { status: "idle" }
  | { status: "running"; run: Run | null }
  | { status: "done"; run: Run; forecast: ForecastView | null; counterfactual: CounterfactualView | null }
  | { status: "error"; error: unknown };

const POLL_MS = 1500;

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const t = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(t);
      reject(new DOMException("aborted", "AbortError"));
    });
  });
}

const shown = (saved: SavedScore | null): ScoreJob => (saved ? { status: "done", run: saved.run, forecast: saved.forecast, counterfactual: saved.counterfactual } : { status: "idle" });

/**
 * One card's score job. `slot` names the card whose result is kept ("Run exact" and the
 * scenarios both read a counterfactual view, so the kind alone does not tell them apart).
 * `saved` is the kept result with the request it answers: the card restores its inputs from it.
 */
export function useScoreJob(mv: ModelVersion | null | undefined, kind: ScoreViewKind, slot: ScoreSlot = kind === "forecast" ? "forecast" : "scenario") {
  const scope = useProjectScope();
  const mvId = mv?.id ?? null;
  const [saved, setSaved] = useState<SavedScore | null>(() => (mvId ? loadSavedScore(scope.key, mvId, slot) : null));
  const [job, setJob] = useState<ScoreJob>(() => shown(saved));
  const ctrl = useRef<AbortController | null>(null);
  useEffect(() => () => ctrl.current?.abort(), []);
  // Another model version or project: its own kept result (none: an empty card).
  const place = `${scope.key}|${mvId ?? ""}|${slot}`;
  const read = useRef(place);
  useEffect(() => {
    if (read.current === place) return;
    read.current = place;
    ctrl.current?.abort();
    const kept = mvId ? loadSavedScore(scope.key, mvId, slot) : null;
    setSaved(kept);
    setJob(shown(kept));
  }, [place, scope.key, mvId, slot]);

  const run = useCallback(
    async (body: GuidedCompileBody, labels: Record<string, string> = {}) => {
      if (!mv) return;
      ctrl.current?.abort();
      // The same question as the kept result: the answer is already here.
      const kept = loadSavedScore(scope.key, mv.id, slot);
      if (kept && requestFingerprint(kept.body) === requestFingerprint(body)) {
        setSaved(kept);
        setJob(shown(kept));
        return;
      }
      const c = new AbortController();
      ctrl.current = c;
      setJob({ status: "running", run: null });
      try {
        const request = await compileGuided(body, scope.headers, c.signal);
        const key = newIdempotencyKey();
        let { result } = await submitScore(mv, request, { key, wait: 30, headers: scope.headers, labels });
        while (!result.done) {
          setJob({ status: "running", run: result.run });
          await sleep(POLL_MS, c.signal);
          const r = await unwrap(api.GET("/v1/runs/{run_id}", { params: { path: { run_id: result.run.id } }, headers: scope.headers, signal: c.signal }));
          if (isTerminal(r.state)) {
            if (r.state !== "succeeded") {
              result = { done: true, run: r, outputs: [] };
              break;
            }
            ({ result } = await submitScore(mv, request, { key, wait: 0, headers: scope.headers, labels }));
          }
        }
        if (result.run.state !== "succeeded") throw new Error(result.run.problem?.detail ?? result.run.problem?.title ?? "The run did not finish.");
        const view = await fetchScoreView(result.outputs ?? [], kind, c.signal);
        const done: SavedScore = {
          body,
          run: result.run,
          forecast: view.kind === "forecast" ? view.view : null,
          counterfactual: view.kind === "counterfactual" ? view.view : null,
          savedAt: new Date().toISOString(),
        };
        storeSavedScore(scope.key, mv.id, slot, done);
        setSaved(done);
        setJob(shown(done));
      } catch (e) {
        if (e instanceof DOMException && e.name === "AbortError") return;
        setJob({ status: "error", error: e });
      }
    },
    [mv, scope.headers, scope.key, kind, slot],
  );

  const reset = useCallback(() => {
    ctrl.current?.abort();
    if (mvId) clearSavedScore(scope.key, mvId, slot);
    setSaved(null);
    setJob({ status: "idle" });
  }, [scope.key, mvId, slot]);

  return { job, run, reset, saved };
}
