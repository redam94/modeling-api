/**
 * Explorer data (M3.5): the views an ingest or a fit wrote (`…/artifacts/ui/explore/…`),
 * explore runs (`POST …/explore`, `POST /v1/models:compare`, `GET /v1/explorations/{run_id}`)
 * and the signed view links they hand out, merged into one list of sections. v0.23: the
 * explore runs a model version already has (`GET …/versions/{version}/explorations`) are part
 * of that list, so what was computed before shows without a new run.
 */
import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import type { JsonObject, PlotDatasets } from "@mapi/plot-sandbox/protocol";

import { ApiError, api, newIdempotencyKey, unwrap, unwrapWithStatus } from "@/api/client";
import type { components } from "@/api/schema";
import { datasetArtifactLink, modelArtifactLink, qk, useProjectScope, type ProjectScope } from "@/api/queries";
import type { ArtifactLink, PlotSpec } from "@/api/types";
import { fetchArtifactJson } from "@/lib/artifacts";

import { resolvePlotDatasets } from "@/features/plots/plot-data";

import { EXPLORE_INDEX, parseIndex, parseView, plotsName, skipReason, viewName, type ExplorerIndexView, type ExplorerSection, type SectionViews, type SkipReason } from "./views";

type Arrayify<T> = T extends (infer E)[] ? Arrayify<E>[] : T extends object ? { [K in keyof T]: Arrayify<T[K]> } : T;
type S = { [K in keyof components["schemas"]]: Arrayify<components["schemas"][K]> };

export type Exploration = S["Exploration"];
/**
 * `POST …/explore` of a dataset. v0.10: every one of the 21 sections, and `hints` that override
 * the structure detection.
 */
export type DataExploreRequest = S["DataExploreRequest"];
export type ModelExploreRequest = S["ModelExploreRequest"];
export type ModelCompareRequest = S["ModelCompareRequest"];
export type ModelValidation = S["ModelValidation"];
export type CheckResult = S["CheckResult"];
export type EvidenceItem = S["EvidenceItem"];
export type ValidationStatus = S["ValidationStatus"];
export type SplitPlan = NonNullable<ModelExploreRequest["backtest"]>;

/**
 * What an explorer looks at. M4: `node` is the node of a tree dataset (its ingest views are
 * under `ui/explore/nodes/<slug>/`, listed in `ui/explore/nodes/index.json`).
 */
export type ExplorerTarget = { kind: "dataset"; id: string; version: number; node?: string | null } | { kind: "model"; id: string; version: number };

export function targetKey(t: ExplorerTarget): string {
  const node = t.kind === "dataset" && t.node ? `#${t.node}` : "";
  return `${t.kind}:${t.id}@${t.version}${node}`;
}

/** M4: the node → explorer index map a tree ingest writes. */
export const EXPLORE_NODES_INDEX = "ui/explore/nodes/index.json";

/** The per-node index of `node` from `ui/explore/nodes/index.json` (`null`: not listed). */
export function nodeIndexName(raw: unknown, node: string): string | null {
  if (typeof raw !== "object" || raw === null) return null;
  const nodes = (raw as { nodes?: unknown }).nodes;
  if (typeof nodes !== "object" || nodes === null) return null;
  const entry = (nodes as Record<string, unknown>)[node];
  const index = typeof entry === "object" && entry !== null ? (entry as { index?: unknown }).index : null;
  // Only an index under ui/explore/nodes/ (the server serves nothing else there either).
  return typeof index === "string" && index.startsWith("ui/explore/nodes/") && index.endsWith(".json") && !index.includes("..") ? index : null;
}

export const exploreKeys = {
  index: (p: string, t: ExplorerTarget) => ["p", p, "explore", targetKey(t), "index"] as const,
  view: (p: string, t: ExplorerTarget, origin: string, section: string) => ["p", p, "explore", targetKey(t), origin, section] as const,
  plots: (p: string, t: ExplorerTarget, origin: string, section: string) => ["p", p, "explore", targetKey(t), origin, section, "plots"] as const,
  exploration: (p: string, runId: string) => ["p", p, "explorations", runId] as const,
  saved: (p: string, t: ExplorerTarget) => ["p", p, "explore", targetKey(t), "saved"] as const,
};

function artifactLink(t: ExplorerTarget, name: string): Promise<ArtifactLink> {
  return t.kind === "dataset" ? datasetArtifactLink(t.id, t.version, name) : modelArtifactLink(t.id, t.version, name);
}

/**
 * The index the ingest (datasets) or the fit (models) wrote; `null` when there is none (data
 * or models from before v0.5, or an ingest whose explorer step failed).
 */
export function useBaseIndex(t: ExplorerTarget | null) {
  const s = useProjectScope();
  return useQuery({
    queryKey: t ? exploreKeys.index(s.key, t) : ["p", s.key, "explore", "none"],
    enabled: t !== null,
    staleTime: 5 * 60_000,
    queryFn: async ({ signal }): Promise<ExplorerIndexView | null> => {
      if (!t) return null;
      try {
        if (t.kind === "dataset" && t.node) {
          const nodes = await fetchArtifactJson(await artifactLink(t, EXPLORE_NODES_INDEX), { signal });
          const name = nodeIndexName(nodes, t.node);
          if (!name) return null;
          return parseIndex(await fetchArtifactJson(await artifactLink(t, name), { signal }));
        }
        const link = await artifactLink(t, EXPLORE_INDEX);
        return parseIndex(await fetchArtifactJson(link, { signal }));
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      }
    },
  });
}

function explorationQuery(s: ProjectScope, runId: string) {
  return {
    queryKey: exploreKeys.exploration(s.key, runId),
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      unwrap(api.GET("/v1/explorations/{run_id}", { params: { path: { run_id: runId } }, headers: s.headers, ...(signal ? { signal } : {}) })) as Promise<Exploration>,
  };
}

/** An explore run, polled until it is done (its view links are signed for 15 minutes). */
export function useExploration(runId: string | null | undefined) {
  const s = useProjectScope();
  return useQuery({
    ...explorationQuery(s, runId ?? ""),
    enabled: Boolean(runId),
    staleTime: 60_000,
    refetchInterval: (q) => (q.state.data && !q.state.data.done ? 1500 : false),
  });
}

/** Fresh view links of a finished exploration (refetched when they are about to expire). */
async function explorationLinks(qc: QueryClient, s: ProjectScope, runId: string): Promise<ArtifactLink[]> {
  const ex = await qc.fetchQuery({ ...explorationQuery(s, runId), staleTime: 60_000 });
  return ex.views ?? [];
}

/**
 * v0.23: the finished explore runs of a model version, newest first, each with its index (no
 * view links: `GET /v1/explorations/{run_id}` gives those when a section opens). `[]` for a
 * dataset, and for a server that does not list them (the Explorer then works as before).
 *
 * `current` is the run in the URL: when it finishes while the page is open, the list is read
 * again, so the result stays on the page after the run leaves the URL.
 */
export function useSavedExplorations(t: ExplorerTarget | null, current?: Exploration | null) {
  const s = useProjectScope();
  const qc = useQueryClient();
  const modelId = t?.kind === "model" ? t.id : null;
  const version = t?.kind === "model" ? t.version : 0;
  const model = useMemo((): ExplorerTarget | null => (modelId ? { kind: "model", id: modelId, version } : null), [modelId, version]);
  const going = useRef<string | null>(null);
  const runId = current?.run.id ?? null;
  const done = current?.done ?? false;
  useEffect(() => {
    if (!runId || !model) return;
    if (!done) going.current = runId;
    else if (going.current === runId) {
      going.current = null;
      void qc.invalidateQueries({ queryKey: exploreKeys.saved(s.key, model) });
    }
  }, [runId, done, qc, s.key, model]);
  return useQuery({
    queryKey: model ? exploreKeys.saved(s.key, model) : ["p", s.key, "explore", "none", "saved"],
    enabled: model !== null,
    staleTime: 60_000,
    // A run can finish while the page is closed: each visit reads the list again.
    refetchOnMount: "always",
    queryFn: async ({ signal }): Promise<Exploration[]> => {
      if (!model) return [];
      try {
        const page = await unwrap(api.GET("/v1/models/{model_id}/versions/{version}/explorations", { params: { path: { model_id: model.id, version: model.version } }, headers: s.headers, signal }));
        return page.items;
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return [];
        throw err;
      }
    },
  });
}

export interface StartResult {
  exploration: Exploration;
  /** `true` when the server answered from an earlier run with the same request (200). */
  cached: boolean;
}

export function useStartExploration(t: ExplorerTarget) {
  const s = useProjectScope();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: DataExploreRequest | ModelExploreRequest): Promise<StartResult> => {
      const key = newIdempotencyKey();
      const res =
        t.kind === "dataset"
          ? await unwrapWithStatus(
              api.POST("/v1/datasets/{dataset_id}/versions/{version}/explore", {
                params: { path: { dataset_id: t.id, version: t.version }, header: { "Idempotency-Key": key } },
                headers: s.headers,
                body: body as DataExploreRequest,
              }),
            )
          : await unwrapWithStatus(
              api.POST("/v1/models/{model_id}/versions/{version}/explore", {
                params: { path: { model_id: t.id, version: t.version }, header: { "Idempotency-Key": key } },
                headers: s.headers,
                body: body as ModelExploreRequest,
              }),
            );
      return { exploration: res.data, cached: res.status === 200 };
    },
    onSuccess: (r) => {
      qc.setQueryData(exploreKeys.exploration(s.key, r.exploration.run.id), r.exploration);
      void qc.invalidateQueries({ queryKey: qk.runLists(s.key) });
    },
  });
}

/** `POST /v1/models:compare`. */
export function useCompareModels() {
  const s = useProjectScope();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: ModelCompareRequest): Promise<StartResult> => {
      const res = await unwrapWithStatus(
        api.POST("/v1/models:compare", { params: { header: { "Idempotency-Key": newIdempotencyKey() } }, headers: s.headers, body }),
      );
      return { exploration: res.data, cached: res.status === 200 };
    },
    onSuccess: (r) => qc.setQueryData(exploreKeys.exploration(s.key, r.exploration.run.id), r.exploration),
  });
}

// ------------------------------------------------------------------------------ sections

export type SectionStatus = "ok" | "skipped" | "error" | "missing";

export interface SectionState<T extends ExplorerSection = ExplorerSection> {
  section: T;
  status: SectionStatus;
  /** Why a section is skipped or failed, in plain words. */
  message: string | null;
  /** v0.10: why a section is skipped (`null`: unknown, e.g. an index from before v0.10). */
  reason?: SkipReason | null;
  /** Where the view lives: written by the ingest/fit, or by an explore run. */
  origin: "base" | "run";
  /** v0.23: the explore run the view lives in (`origin: "run"`); each section has its own. */
  runId?: string | undefined;
  hasPlots: boolean;
  /** The view's object name (M4: under `ui/explore/nodes/<slug>/` for a node of a tree). */
  view?: string | undefined;
  /** The plots' object name, when `hasPlots`. */
  plots?: string | undefined;
}

const VIEW_NAME_RE = /^ui\/explore\/[A-Za-z0-9_.~\-/]{1,240}\.json$/;
const safeView = (v: unknown): string | undefined => (typeof v === "string" && VIEW_NAME_RE.test(v) && !v.includes("..") ? v : undefined);

type SectionRef = NonNullable<NonNullable<Exploration["index"]>["sections"]>[number];
const isGood = (ref: { status?: string | null | undefined }) => (ref.status ?? "ok") === "ok";

/**
 * One state per section, in `order`. The newest good result wins: the run in the URL (`run`,
 * the same section asked again, perhaps with other options), then the saved runs of the
 * target newest first (`saved`, v0.23), then the base index of the ingest or fit. A skipped or
 * failed result never hides a good one, whichever is newer; with no good result, the newest
 * answer says why. Sections that nothing computed are `missing` (they need an explore run).
 */
export function mergeSections<T extends ExplorerSection>(
  order: readonly T[],
  base: ExplorerIndexView | null | undefined,
  run: Exploration | null | undefined,
  saved?: readonly Exploration[] | null,
): SectionState<T>[] {
  // The run in the URL first; it may also be in the saved list.
  const urlRun = run?.run?.id;
  const runs = [run, ...(saved ?? []).filter((e) => !urlRun || e.run?.id !== urlRun)].flatMap((e) =>
    e?.done ? [{ id: e.run?.id, sections: new Map((e.index?.sections ?? []).map((s) => [s.section, s])) }] : [],
  );
  const fromBase = new Map((base?.sections ?? []).map((s) => [s.section, s]));
  return order.map((section): SectionState<T> => {
    const results = runs.flatMap((r) => {
      const ref: SectionRef | undefined = r.sections.get(section);
      return ref ? [{ ref, runId: r.id }] : [];
    });
    const b = fromBase.get(section);
    // A skipped or failed run result does not hide a good view from an earlier run, the ingest or the fit.
    const hit = results.find((r) => isGood(r.ref)) ?? (b && isGood(b) ? null : (results[0] ?? null));
    const ref = hit?.ref ?? b;
    if (!ref) return { section, status: "missing", message: null, origin: "base", hasPlots: false };
    const status = ref.status ?? "ok";
    const plots = safeView((ref as Record<string, unknown>).plots);
    return {
      section,
      status,
      message: ref.message_plain ?? null,
      reason: status === "skipped" ? skipReason(ref) : null,
      origin: hit ? "run" : "base",
      ...(hit ? { runId: hit.runId } : {}),
      hasPlots: typeof (ref as Record<string, unknown>).plots === "string",
      view: safeView(ref.view),
      plots,
    };
  });
}

/** The plots object of an explore run's section (`ui/explore/plots/<section>.json`), if it wrote one. */
export function explorationPlotsName(exploration: Exploration | null | undefined, section: ExplorerSection): string | undefined {
  const ref = exploration?.done ? exploration.index?.sections?.find((s) => s.section === section) : undefined;
  return ref && (ref.status ?? "ok") === "ok" ? safeView((ref as Record<string, unknown>).plots) : undefined;
}

async function resolveLink(qc: QueryClient, s: ProjectScope, t: ExplorerTarget, origin: "base" | "run", runId: string | null, name: string): Promise<ArtifactLink> {
  if (origin === "run" && runId) {
    const link = (await explorationLinks(qc, s, runId)).find((l) => l.name === name);
    if (link) return link;
  }
  return artifactLink(t, name);
}

/**
 * A section's view (fetched through its signed link, checked against its format). The view of
 * an explore run is read from the run of the section's own state (v0.23: sections can come
 * from different runs); `runId`, the run in the URL, is the fallback for a state without one.
 */
export function useSectionView<K extends ExplorerSection>(t: ExplorerTarget, state: SectionState | undefined, runId: string | null, section: K) {
  const s = useProjectScope();
  const qc = useQueryClient();
  const origin = state?.origin ?? "base";
  const from = state?.runId ?? runId;
  return useQuery({
    queryKey: exploreKeys.view(s.key, t, origin === "run" ? `run:${from ?? ""}` : "base", section),
    enabled: state?.status === "ok",
    staleTime: 10 * 60_000,
    queryFn: async ({ signal }): Promise<SectionViews[K]> => {
      const link = await resolveLink(qc, s, t, origin, from, state?.view ?? viewName(section));
      return parseView(section, await fetchArtifactJson(link, { signal }));
    },
  });
}

/** A recipe plot ready for the sandbox: its kind, body and datasets (decoded in the app). */
export interface RecipePlot {
  plot: PlotSpec;
  kind: "vega-lite" | "plotly";
  datasets: PlotDatasets;
}

const refuseLinkedData = (): Promise<never> => Promise.reject(new Error("an explorer plot must carry its data inline"));

/**
 * The recipe plots of a plots document: Vega-Lite and, since v0.10, Plotly (the runner's
 * `sci.*`/`net.*` recipes). Data comes inline: in the spec, or as named `inline_arrow` datasets
 * that the app decodes (a recipe PlotSpec such as `core.model_comparison`; a dataset at a path
 * is refused). Other kinds and plots whose data does not decode are left out.
 */
export async function recipePlots(raw: unknown): Promise<RecipePlot[]> {
  if (!Array.isArray(raw)) return [];
  const out: RecipePlot[] = [];
  for (const p of raw) {
    if (typeof p !== "object" || p === null || typeof (p as { spec?: unknown }).spec !== "object") continue;
    const plot = p as PlotSpec;
    const kind = (p as { kind?: unknown }).kind;
    if (kind !== "vega-lite" && kind !== "plotly") continue;
    // A Vega-Lite plot without named datasets carries its rows in the spec.
    if (kind === "vega-lite" && !Object.keys(plot.datasets ?? {}).length) {
      out.push({ plot, kind, datasets: {} });
      continue;
    }
    try {
      out.push({ plot, kind, datasets: await resolvePlotDatasets(plot, refuseLinkedData) });
    } catch {
      // a plot whose data the app cannot decode is left out; the others still show
    }
  }
  return out;
}

/** The section's platform plots (`ui/explore/plots/<section>.json`, mapi_plots.explorer recipes). */
export function useSectionPlots(t: ExplorerTarget, state: SectionState | undefined, runId: string | null, enabled: boolean) {
  const s = useProjectScope();
  const qc = useQueryClient();
  const origin = state?.origin ?? "base";
  const from = state?.runId ?? runId;
  const section = state?.section ?? "overview";
  return useQuery({
    queryKey: exploreKeys.plots(s.key, t, origin === "run" ? `run:${from ?? ""}` : "base", section),
    enabled: enabled && state?.status === "ok" && state.hasPlots,
    staleTime: 10 * 60_000,
    queryFn: async ({ signal }): Promise<RecipePlot[]> => {
      const link = await resolveLink(qc, s, t, origin, from, state?.plots ?? plotsName(section));
      return recipePlots(await fetchArtifactJson(link, { signal }));
    },
  });
}

/** The body of a recipe PlotSpec for the sandbox (named datasets travel next to it). */
export function recipeBody(plot: PlotSpec): JsonObject {
  return plot.spec as JsonObject;
}
