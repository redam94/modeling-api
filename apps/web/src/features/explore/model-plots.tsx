/**
 * The stored plots and the diagnostics table of a model version inside the Model Explorer
 * (v0.22). They are what the model page's Plots and Diagnostics tabs show, drawn by the same
 * components (`PlotGallery`, `YourCharts`, `DiagnosticsTable`), so the Explorer needs no new
 * fit-time artifact: a version fitted before v0.22 shows them too.
 *
 * - "Model plots" lists every plot of the version under reader-facing groups, then the team's
 *   charts ("Your charts": signed-in pages only, as on the Plots tab).
 * - A section shows the stored plots that belong to it (`features/plots/plot-groups.ts`): the
 *   diagnostics page its sampling, predictive-check, classification and training plots; the
 *   response-curve, fit, residual, contribution and parameter pages theirs.
 */
import { lazy, Suspense, useCallback, useMemo } from "react";

import { useCatalog, usePlots } from "@/api/queries";
import type { ModelVersion, PlotListItem } from "@/api/types";
import { DiagnosticsTable } from "@/features/models/inspect";
import { PlotGallery, type PlotGalleryGroup } from "@/features/plots/plot-gallery";
import { groupPlots, plotGroup, recipeId, type PlotSection, type TagsOf } from "@/features/plots/plot-groups";

import { SectionCard, Statistics } from "./ui";

// The library code (chart templates) loads with the first open of "Model plots", as on the Plots tab.
const YourCharts = lazy(() => import("@/features/library/your-charts").then((m) => ({ default: m.YourCharts })));

/** The Explorer sections whose page also shows stored plots. */
export const PLOT_SECTIONS: readonly PlotSection[] = ["params", "decomposition", "response_curves", "diagnostics", "fit", "residuals"];

export function isPlotSection(section: string): section is PlotSection {
  return (PLOT_SECTIONS as readonly string[]).includes(section);
}

export interface ModelPlotIndex {
  /** Every stored plot of the version (empty while the list loads or when it fails). */
  items: readonly PlotListItem[];
  /** The catalog tags of a plot's recipe (a recipe the app does not know is grouped by them). */
  tagsOf: TagsOf;
  /** The Explorer sections that have one or more stored plots. */
  sections: ReadonlySet<PlotSection>;
}

/** The stored plots of a version and the Explorer sections they belong to. */
export function useModelPlotIndex(modelId: string, version: number): ModelPlotIndex {
  const plots = usePlots(modelId, version);
  const catalog = useCatalog();
  const tags = useMemo(() => new Map((catalog.data?.plots ?? []).map((p) => [p.id, p.tags ?? []])), [catalog.data]);
  const tagsOf = useCallback<TagsOf>((item) => tags.get(recipeId(item)), [tags]);
  const items = plots.data?.items;
  return useMemo(() => {
    const sections = new Set<PlotSection>();
    for (const item of items ?? []) {
      const section = plotGroup(item, tagsOf(item)).section;
      if (section) sections.add(section);
    }
    return { items: items ?? [], tagsOf, sections };
  }, [items, tagsOf]);
}

function galleryGroups(tagsOf: TagsOf) {
  return (items: PlotListItem[]): PlotGalleryGroup[] => groupPlots(items, tagsOf).map((g) => ({ title: g.group.title, items: g.items }));
}

/** Every plot of the version, in groups, and "Your charts": the Plots tab inside the Explorer. */
export function ModelPlotsPanel({ modelId, version, index }: { modelId: string; version: number; index: ModelPlotIndex }) {
  return (
    <SectionCard title="Model plots" description="Which plots did the fit make?" id="section-plots">
      <p className="text-sm text-muted-foreground">These are the plots of the Plots tab of this version. A plot that belongs to a view (for example the sampling checks) is also on the page of that view.</p>
      <PlotGallery modelId={modelId} version={version} groups={galleryGroups(index.tagsOf)} label="Plots of this version" />
      <Suspense fallback={null}>
        <YourCharts modelId={modelId} version={version} />
      </Suspense>
    </SectionCard>
  );
}

/** The stored plots that belong to one Explorer section (nothing when the fit made none). */
export function SectionModelPlots({ modelId, version, section, index }: { modelId: string; version: number; section: PlotSection; index: ModelPlotIndex }) {
  if (!index.sections.has(section)) return null;
  // Only the diagnostics page has more than one group: one heading there would be noise.
  const groups = section === "diagnostics" ? { groups: galleryGroups(index.tagsOf) } : {};
  return (
    <section className="grid gap-3" aria-label="Plots of the fit" data-testid="section-model-plots">
      <div className="grid gap-0.5">
        <h3 className="text-sm font-semibold">{section === "diagnostics" ? "Diagnostic plots" : "Plots of the fit"}</h3>
        <p className="text-xs text-muted-foreground">The fit of this version made {section === "diagnostics" ? "these checks. Each group answers one question about the fit." : "these plots for this view."}</p>
      </div>
      <PlotGallery modelId={modelId} version={version} filter={(item) => plotGroup(item, index.tagsOf(item)).section === section} {...groups} empty={null} label="Plots of the fit for this view" />
    </section>
  );
}

/**
 * The diagnostics table of the version (the model page's Diagnostics tab): open for experts,
 * one click away in Guided mode. Nothing when the fit reported no diagnostics.
 */
export function VersionDiagnostics({ mv, expert }: { mv: ModelVersion; expert: boolean }) {
  const rows = mv.diagnostics ?? [];
  if (!rows.length) return null;
  return (
    <section className="grid gap-3" aria-label="Diagnostics of the version">
      <div className="grid gap-0.5">
        <h3 className="text-sm font-semibold">What the fit reported</h3>
        <p className="text-xs text-muted-foreground">One row for each check of each variable, with its value and its limit.</p>
      </div>
      <Statistics expert={expert} label="Show the diagnostics table">
        <DiagnosticsTable diagnostics={rows} capabilities={mv.capabilities} />
      </Statistics>
    </section>
  );
}
