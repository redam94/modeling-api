/**
 * Chart data for the chart template builder, with the Arrow decoder loaded on first use (the
 * `library-*` chunk must not pull Apache Arrow in statically). The example query shares its
 * key and its result shape with `features/plots/plot-example.tsx`, so a page that already drew
 * the example does not fetch it twice.
 */
import type { PlotDatasets } from "@mapi/plot-sandbox/protocol";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useCallback } from "react";

import { ApiError, api, unwrap } from "@/api/client";
import type { PlotSpec } from "@/api/types";
import type { ResolvedPlot } from "@/features/plots/plot-data";
import type { JsonObject } from "@mapi/plot-sandbox/protocol";

/** The datasets of a plot whose data is inline (a catalog example or a preview). */
export async function decodeInline(plot: Pick<PlotSpec, "datasets">, signal?: AbortSignal): Promise<PlotDatasets> {
  const { resolvePlotDatasets } = await import("@/features/plots/plot-data");
  return resolvePlotDatasets(plot, () => Promise.reject(new Error("an example or a preview embeds its datasets")), signal);
}

/** The query of the catalog example of `id@version`, decoded; `null` when the chart type has none. */
function exampleQuery(id: string, version: string, enabled: boolean) {
  return {
    queryKey: ["catalog", "plots", id, version, "example"] as const,
    enabled: enabled && Boolean(id),
    staleTime: Infinity,
    retry: (n: number, e: unknown) => !(e instanceof ApiError && e.status === 404) && n < 2,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<ResolvedPlot | null> => {
      let spec: PlotSpec;
      try {
        spec = await unwrap(api.GET("/v1/catalog/plots/{plot_id}/{version}/example", { params: { path: { plot_id: id, version } }, signal }));
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }
      return { spec, body: spec.spec as JsonObject, datasets: await decodeInline(spec, signal) };
    },
  };
}

/** The catalog example of `id@version`, decoded; `null` when the chart type has none. */
export function useChartExample(id: string, version: string, enabled = true) {
  return useQuery(exampleQuery(id, version, enabled));
}

/**
 * The catalog examples of several chart types (the tables a template reads come from them),
 * by chart type id: the example, `null` when the chart type has none, and no entry while it
 * loads. The same queries as {@link useChartExample}, so nothing is fetched twice.
 */
export function useChartExamples(types: readonly { id: string; version: string }[]): Map<string, ResolvedPlot | null> {
  const unique = types.filter((t, i) => t.id && types.findIndex((o) => o.id === t.id) === i);
  const ids = unique.map((t) => t.id).join("\n");
  // One function for the same chart types: the map is then the same object until an example arrives.
  const combine = useCallback(
    (results: { data: ResolvedPlot | null | undefined }[]) => {
      const out = new Map<string, ResolvedPlot | null>();
      ids.split("\n").forEach((id, i) => {
        const data = results[i]?.data;
        if (id && data !== undefined) out.set(id, data);
      });
      return out;
    },
    [ids],
  );
  return useQueries({ queries: unique.map((t) => exampleQuery(t.id, t.version, true)), combine });
}
