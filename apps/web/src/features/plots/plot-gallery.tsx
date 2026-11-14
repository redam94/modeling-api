import { Link } from "@tanstack/react-router";
import { BarChart3, Share2 } from "lucide-react";
import { Fragment, useState, type ReactNode } from "react";

import { usePlot, usePlots } from "@/api/queries";
import type { PlotListItem } from "@/api/types";
import { EmptyState, ErrorNotice, LoadingRows, QueryView } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

import { PlotFrame } from "./plot-frame";
import { useModelPlotData } from "./plot-data";

function PlotPanel({ modelId, version, item }: { modelId: string; version: number; item: PlotListItem }) {
  const spec = usePlot(modelId, version, item.id);
  const data = useModelPlotData(modelId, version, spec.data);
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{item.title}</CardTitle>
          {item.caption_plain ? <CardDescription>{item.caption_plain}</CardDescription> : null}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-1">
          <Badge variant="outline">{item.kind}</Badge>
          {item.recipe ? <Badge variant="secondary">{item.recipe}</Badge> : null}
          {item.recipe ? (
            // Platform recipes can be saved, downloaded as PNG/SVG/PDF and shared by link (Integrations).
            <Button variant="ghost" size="sm" asChild>
              <Link to="/integrations" search={{ tab: "sharing", model: modelId, version, plot: item.id }}>
                <Share2 /> Share
              </Link>
            </Button>
          ) : null}
        </div>
      </CardHeader>
      <CardContent>
        {spec.isError ? (
          <ErrorNotice error={spec.error} title="Cannot load the plot" />
        ) : data.isError ? (
          <ErrorNotice error={data.error} title="Cannot load the plot data" />
        ) : data.data ? (
          <PlotFrame
            kind={data.data.spec.kind}
            spec={data.data.body}
            datasets={data.data.datasets}
            title={item.title}
            exportName={item.id}
          />
        ) : (
          <LoadingRows rows={3} />
        )}
      </CardContent>
    </Card>
  );
}

/** A heading and the plots under it, for a grouped list. */
export interface PlotGalleryGroup {
  title: string;
  items: PlotListItem[];
}

export interface PlotGalleryProps {
  modelId: string;
  version: number;
  /** Keep only the plots this accepts (default: every plot of the version). */
  filter?: (item: PlotListItem) => boolean;
  /** Put the list under headings, in the order returned (default: one flat list). */
  groups?: (items: PlotListItem[]) => PlotGalleryGroup[];
  /** Shown when no plot is left (default: the "no plots" notice of the Plots tab). */
  empty?: ReactNode;
  /** The accessible name of the list. */
  label?: string;
}

/**
 * Plots of a model version: a list to pick from and the selected plot rendered in the sandbox.
 * The Plots tab shows every plot in one list; the Model Explorer asks for the plots of one
 * section (`filter`) and for headings (`groups`).
 */
export function PlotGallery({ modelId, version, filter, groups, empty, label = "Plots" }: PlotGalleryProps) {
  const plots = usePlots(modelId, version);
  const [selected, setSelected] = useState<string | null>(null);
  return (
    <QueryView query={plots}>
      {(page) => {
        const kept = filter ? page.items.filter(filter) : page.items;
        if (!kept.length) {
          if (empty !== undefined) return <>{empty}</>;
          return (
            <EmptyState icon={<BarChart3 />} title="This version has no plots">
              The fit run makes the plots from the recipes in the outputs of the spec.
            </EmptyState>
          );
        }
        const sections: { title: string | null; items: PlotListItem[] }[] = groups ? groups(kept) : [{ title: null, items: kept }];
        const listed = sections.flatMap((g) => g.items);
        const current = listed.find((p) => p.id === selected) ?? listed[0];
        return (
          <div className="grid gap-5 lg:grid-cols-[14rem_1fr]">
            <nav aria-label={label} className="grid content-start gap-0.5">
              {sections.map((g) => (
                <Fragment key={g.title ?? ""}>
                  {g.title ? <h3 className="px-3 pt-2 pb-1 kicker first:pt-0">{g.title}</h3> : null}
                  {g.items.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => setSelected(p.id)}
                      aria-current={current?.id === p.id ? "true" : undefined}
                      className={cn(
                        "rounded-md px-3 py-2 text-left text-sm hover:bg-accent",
                        current?.id === p.id && "bg-accent font-medium text-accent-foreground",
                      )}
                    >
                      {p.title}
                      <span className="block font-mono text-xs text-muted-foreground">{p.id}</span>
                    </button>
                  ))}
                </Fragment>
              ))}
            </nav>
            {current ? <PlotPanel key={current.id} modelId={modelId} version={version} item={current} /> : null}
          </div>
        );
      }}
    </QueryView>
  );
}
