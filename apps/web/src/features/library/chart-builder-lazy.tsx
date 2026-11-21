/**
 * The chart template builder, loaded when someone opens a chart template: the starting
 * points, the restyle controls and the Plotly rules stay out of the Make your own page
 * chunk (library-* budget).
 */
import { lazy, Suspense } from "react";

import { LoadingRows } from "@/components/common";

import type { ChartBuilderProps } from "./chart-builder";

const ChartBuilderChunk = lazy(() => import("./chart-builder").then((m) => ({ default: m.ChartBuilder })));

export function LazyChartBuilder(props: ChartBuilderProps) {
  return (
    <Suspense fallback={<LoadingRows rows={6} />}>
      <ChartBuilderChunk {...props} />
    </Suspense>
  );
}
