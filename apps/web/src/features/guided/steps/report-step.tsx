/**
 * Step 5, "Results": the headline numbers (return on spend and share of results per channel,
 * each with its 90% range; how well the model fits) and the sanity scorecard, grouped by
 * question, each check with what it means and what to do.
 */
import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ArrowRight, Microscope, RefreshCw } from "lucide-react";
import { useEffect, useId, useState, type ReactNode } from "react";
import { stringify } from "yaml";

import { useModelPlots, type ModelPlot } from "../model-plots";
import { can } from "@/api/access";
import { api, errorMessage, unwrap } from "@/api/client";
import { qk, usePlot, useProjectScope, useRunMetrics, useRunParams, useSpecRevision } from "@/api/queries";
import type { ModelVersion, Scorecard } from "@/api/types";
import { CopyButton, EmptyState, ErrorNotice, LoadingRows, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/overlays";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, Skeleton } from "@/components/ui/primitives";
import { useGrants } from "@/features/auth/workspace";
import { PlotFrame } from "@/features/plots/plot-frame";
import { ExportReportButton } from "@/features/reports/export-button";
import { useModelPlotData } from "@/features/plots/plot-data";
import { emitOnboarding } from "@/lib/onboarding-events";
import { cn } from "@/lib/utils";

import { useResponseGrid } from "../api";
import { buildLiftTest, treatedUnits } from "../lift-test";
import { StepActions } from "../frame";
import { amount, holdoutFraction, ratio, share } from "../plain";
import { useGuidedLock } from "../persona";
import { canFitMoreCarefully, withCarefulFit } from "../refit";
import { GUIDED_MESSAGE, exploreTitle, hasExplore } from "../session";
import { StatusBadge, type CheckStatus } from "../ui";
import type { GuidedSession } from "../use-session";
import { baselineShare, channelHeadlines, type ChannelHeadline, type ResponseGrid } from "../whatif";

const CATEGORIES: { id: string; title: string; question: string }[] = [
  { id: "convergence", title: "Did the model settle?", question: "These checks show if the estimates are sufficiently stable to use." },
  { id: "holdout", title: "Does it forecast well?", question: "These checks show how well the model did on the weeks that it did not see." },
  { id: "plausibility", title: "Are the numbers believable?", question: "These checks find returns and shares that are not usual." },
  { id: "data", title: "Is the data good enough?", question: "These checks examine the gaps, the history and the variation in your data." },
];

const OVERALL: Record<CheckStatus, { title: string; body: string }> = {
  pass: { title: "All checks passed", body: "You can trust these numbers and share them." },
  warn: { title: "Most checks passed. Examine the other checks.", body: "Read the checks with the status 'Check' before you use the numbers." },
  fail: { title: "Some checks failed", body: "Correct the problems that the failed checks show before you use these numbers." },
};

/**
 * The convergence checks' remedy as one button: Guided screens hide the fit settings, so
 * "run more tuning and draws" or "raise target_accept" would otherwise be a dead end.
 */
function FitMoreCarefully({ session, failed }: { session: GuidedSession; failed: boolean }) {
  const scope = useProjectScope();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const grants = useGrants();
  const lock = useGuidedLock();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fit = (session.document.model as Record<string, unknown> | undefined)?.fit;
  if (!canFitMoreCarefully(fit)) return null;
  const allowed = can(grants, "update", "spec") && !lock.locked;
  const refit = async () => {
    setBusy(true);
    setError(null);
    try {
      const doc = withCarefulFit(session.document as Record<string, unknown>);
      await unwrap(
        api.POST("/v1/specs/{spec_id}/revisions", {
          params: { path: { spec_id: session.spec.id } },
          body: { yaml: stringify(doc), parent_revision: session.latest.revision, message: `${GUIDED_MESSAGE} fit again, more carefully` },
          headers: scope.headers,
        }),
      );
      await Promise.all([qc.invalidateQueries({ queryKey: qk.spec(scope.key, session.spec.id) }), qc.invalidateQueries({ queryKey: qk.specRevisions(scope.key, session.spec.id) })]);
      void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: "run" } });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="grid gap-2 rounded-lg border p-4" data-testid="fit-more-carefully">
      <p className="font-medium">{failed ? "The model is not stable yet" : "The model can become more stable"}</p>
      <p className="text-sm text-muted-foreground">
        A new fit with longer, more careful sampling usually corrects the checks under &ldquo;Did the model settle?&rdquo;. Your data and beliefs do not change. The fit takes about two times as long.
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={() => void refit()} disabled={!allowed || busy}>
          {busy ? <Spinner /> : <RefreshCw />} Fit again, more carefully
        </Button>
        {!allowed ? <span className="text-xs text-muted-foreground">Ask a project admin to fit it again.</span> : null}
      </div>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function ScorecardView({ scorecard, mv, session }: { scorecard: Scorecard; mv: ModelVersion; session: GuidedSession }) {
  const items = scorecard.items ?? [];
  const known = new Set(CATEGORIES.map((c) => c.id));
  const groups = [
    ...CATEGORIES.map((c) => ({ ...c, items: items.filter((i) => i.category === c.id) })),
    { id: "other", title: "Other checks", question: "", items: items.filter((i) => !i.category || !known.has(i.category)) },
  ].filter((g) => g.items.length);
  const counts = { pass: 0, warn: 0, fail: 0 };
  for (const i of items) counts[i.status] += 1;
  return (
    <section aria-labelledby="scorecard-h" className="grid gap-4" data-tour="guided.report.scorecard">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid gap-1">
          <h2 id="scorecard-h" className="text-[17px] font-semibold tracking-tight">
            Sanity scorecard
          </h2>
          <p className="text-sm text-muted-foreground">
            {counts.pass} passed · {counts.warn} to check · {counts.fail} failed
          </p>
        </div>
        <Button asChild variant="outline" size="sm">
          <Link to="/models/$modelId/versions/$version" params={{ modelId: mv.model_id, version: String(mv.version) }} search={{ tab: "diagnostics" }}>
            <Microscope /> Inspect in Expert mode
          </Link>
        </Button>
      </div>
      <div className={cn("flex items-start gap-3 rounded-lg border p-4", scorecard.overall === "pass" ? "border-success/30 bg-success/6" : scorecard.overall === "warn" ? "border-warning/35 bg-warning/8" : "border-destructive/30 bg-destructive/6")}>
        <StatusBadge status={scorecard.overall} />
        <div>
          <p className="font-medium">{OVERALL[scorecard.overall].title}</p>
          <p className="text-sm text-muted-foreground">{OVERALL[scorecard.overall].body}</p>
        </div>
      </div>
      {items.some((i) => i.category === "convergence" && i.status !== "pass") ? (
        <FitMoreCarefully session={session} failed={items.some((i) => i.category === "convergence" && i.status === "fail")} />
      ) : null}
      <div className="grid gap-4 lg:grid-cols-2">
        {groups.map((g) => (
          <Card key={g.id}>
            <CardHeader className="pb-2">
              <div className="grid gap-0.5">
                <CardTitle>{g.title}</CardTitle>
                {g.question ? <CardDescription>{g.question}</CardDescription> : null}
              </div>
            </CardHeader>
            <CardContent>
              <ul className="grid divide-y">
                {g.items.map((item) => (
                  <li key={item.check ?? item.code} className="grid gap-1.5 py-3 first:pt-0 last:pb-0" data-check={item.check ?? item.code}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="font-medium">{item.title}</p>
                      <StatusBadge status={item.status} />
                    </div>
                    <p className="text-sm text-muted-foreground">{item.message_plain}</p>
                    {item.status !== "pass" && item.suggested_action ? (
                      <p className="text-sm">
                        <span className="font-medium">What to do: </span>
                        {item.suggested_action}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
        ))}
      </div>
      {Object.keys(scorecard.skipped ?? {}).length ? (
        <details className="rounded-lg border px-4 py-3 text-sm">
          <summary className="cursor-pointer font-medium">Checks that could not run ({Object.keys(scorecard.skipped ?? {}).length})</summary>
          <ul className="grid gap-1 pt-2 text-muted-foreground">
            {Object.entries(scorecard.skipped ?? {}).map(([k, why]) => (
              <li key={k}>
                <span className="font-mono text-[12px]">{k}</span>: {why}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}

function IntervalCell({ lo, mid, hi, max, fmt }: { lo: number; mid: number; hi: number; max: number; fmt: (v: number) => string }) {
  const x = (v: number) => `${Math.max(0, Math.min(100, (v / (max || 1)) * 100))}%`;
  return (
    <div className="grid gap-1">
      <p className="tabular">
        <span className="font-semibold">{fmt(mid)}</span> <span className="text-xs text-muted-foreground">({fmt(lo)} to {fmt(hi)})</span>
      </p>
      <div aria-hidden className="relative h-1.5 rounded-full bg-muted">
        <div className="absolute inset-y-0 rounded-full bg-primary/35" style={{ left: x(lo), width: `calc(${x(hi)} - ${x(lo)})` }} />
        <div className="absolute -top-0.5 h-2.5 w-1 -translate-x-1/2 rounded-full bg-primary" style={{ left: x(mid) }} />
      </div>
    </div>
  );
}

function ChannelTable({ rows, grid }: { rows: ChannelHeadline[]; grid: ResponseGrid }) {
  const maxRoi = Math.max(...rows.map((r) => r.roi?.quantiles[2] ?? 0));
  const maxShare = Math.max(...rows.map((r) => r.share?.quantiles[2] ?? 0));
  const units = grid.spend_units;
  return (
    <div className="overflow-x-auto rounded-lg border [contain:inline-size]">
      <table className="w-full min-w-[34rem] text-sm">
        <caption className="sr-only">Return on spend and share of results per channel, with 90% ranges</caption>
        <thead>
          <tr className="border-b text-xs text-muted-foreground">
            <th scope="col" className="px-3 py-2 text-left font-medium">
              Channel
            </th>
            <th scope="col" className="px-3 py-2 text-left font-medium">
              Spent
            </th>
            <th scope="col" className="px-3 py-2 text-left font-medium">
              Return per 1 spent
            </th>
            <th scope="col" className="px-3 py-2 text-left font-medium">
              Share of results
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.channel} className="border-b last:border-0 align-top">
              <th scope="row" className="px-3 py-2.5 text-left font-semibold">
                {r.channel}
              </th>
              <td className="px-3 py-2.5 tabular">{amount(r.spend, units)}</td>
              <td className="w-[32%] px-3 py-2.5">{r.roi ? <IntervalCell lo={r.roi.quantiles[0]!} mid={r.roi.mean} hi={r.roi.quantiles[2]!} max={maxRoi} fmt={ratio} /> : "—"}</td>
              <td className="w-[32%] px-3 py-2.5">{r.share ? <IntervalCell lo={r.share.quantiles[0]!} mid={r.share.mean} hi={r.share.quantiles[2]!} max={maxShare} fmt={(v) => share(v, 1)} /> : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ModelPlotFigure({ mv, plot }: { mv: ModelVersion; plot: ModelPlot }) {
  const spec = usePlot(mv.model_id, mv.version, plot.id);
  const data = useModelPlotData(mv.model_id, mv.version, spec.data);
  if (spec.isError || data.isError) return <ErrorNotice error={spec.error ?? data.error} title={`The app could not load "${plot.title}"`} />;
  if (!data.data) return <Skeleton className="h-64" />;
  return (
    <figure className="grid gap-1.5">
      <figcaption className="text-sm font-medium">{plot.title}</figcaption>
      <PlotFrame kind={data.data.spec.kind} spec={data.data.body} datasets={data.data.datasets} title={plot.title} height={280} exportName={plot.id} />
      {plot.caption_plain ? <p className="text-xs text-muted-foreground">{plot.caption_plain}</p> : null}
    </figure>
  );
}

/**
 * The geo-lift result as a lift test for the marketing mix: the effect that the fit logged, plus
 * the channel and the spend change that only the user knows, as a `calibration.lift_tests` entry.
 * The treated markets come from the revision that the fit used: the results can be older than
 * the latest changes, and the effect and its market must come from the same fit.
 */
export function LiftTestCard({ session }: { session: GuidedSession }) {
  const id = useId();
  const runId = session.lastGoodFit?.id;
  const metrics = useRunMetrics(runId);
  const params = useRunParams(runId);
  const fitRevision = session.lastGoodFit?.spec_revision;
  const stale = typeof fitRevision === "number" && fitRevision !== session.latest.revision;
  const fitted = useSpecRevision(session.spec.id, stale ? fitRevision : undefined);
  const fittedDocument = stale ? fitted.data?.document : session.document;
  const treated = treatedUnits(fittedDocument);
  const [channel, setChannel] = useState("");
  const [spend, setSpend] = useState("");
  const [useGeo, setUseGeo] = useState(true);
  const loading = metrics.isPending || params.isPending || (stale && fitted.isPending);
  const result =
    metrics.data && params.data && fittedDocument
      ? buildLiftTest({ metrics: metrics.data.items, params: params.data.items, treated }, { channel, spend, useGeo })
      : null;
  return (
    <Card aria-labelledby={`${id}-title`}>
      <CardHeader className="pb-2">
        <div className="grid gap-0.5">
          <CardTitle id={`${id}-title`}>Lift test for your marketing mix</CardTitle>
          <CardDescription>Use this result as a lift test in a marketing mix model. The model then agrees with what the test measured.</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="grid gap-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Channel" htmlFor={`${id}-channel`} hint="Type the name of the channel in your marketing mix data, for example tv.">
            <Input id={`${id}-channel`} value={channel} onChange={(e) => setChannel(e.target.value)} className="font-mono" maxLength={128} />
          </Field>
          <Field label="Spend change in the test" htmlFor={`${id}-spend`} hint="Type the extra spend in the test markets during the test. For a holdout, type a negative number.">
            <Input id={`${id}-spend`} value={spend} onChange={(e) => setSpend(e.target.value)} inputMode="decimal" className="font-mono" />
          </Field>
        </div>
        {stale && fittedDocument ? <p className="text-sm text-muted-foreground">The lift test uses the markets of the last fit, not your latest changes.</p> : null}
        {treated.length === 1 ? (
          <label htmlFor={`${id}-geo`} className="flex items-center gap-2 text-sm">
            <Checkbox id={`${id}-geo`} checked={useGeo} onCheckedChange={(c) => setUseGeo(c === true)} />
            The marketing mix model has markets. Use the market {treated[0]} for the test.
          </label>
        ) : treated.length > 1 ? (
          <p className="text-sm text-muted-foreground">The test has {treated.length} markets, so the lift test is for the whole country.</p>
        ) : null}
        {loading && runId ? (
          <Skeleton className="h-24" />
        ) : metrics.isError || params.isError || (stale && fitted.isError) ? (
          <ErrorNotice error={metrics.error ?? params.error ?? fitted.error} title="The app could not load the results of the fit" />
        ) : result?.ok ? (
          <div className="grid gap-1.5">
            <div className="flex items-center justify-between gap-2">
              <p className="text-sm font-medium">Add this to the spec of your marketing mix model</p>
              <CopyButton value={result.yaml} label="Copy the lift test" />
            </div>
            <pre className="overflow-x-auto rounded-md border bg-muted/40 p-3 font-mono text-[12px]" data-testid="lift-test-yaml">
              {result.yaml}
            </pre>
          </div>
        ) : result ? (
          <ul className="grid gap-1 text-sm text-muted-foreground">
            {result.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        ) : null}
      </CardContent>
    </Card>
  );
}

/** One number tile inside the headline block: the value first, then what it means. */
function KpiTile({ label, value, detail }: { label: string; value: ReactNode; detail?: string }) {
  return (
    <div className="grid content-start gap-1 rounded-lg bg-block-raised px-4 py-3.5">
      <p className="font-display text-2xl leading-tight font-semibold tracking-[-0.02em] tabular [overflow-wrap:anywhere]">{value}</p>
      <p className="text-xs font-semibold text-block-foreground">{label}</p>
      {detail ? <p className="text-xs text-block-muted">{detail}</p> : null}
    </div>
  );
}

/**
 * The report's one ink block (v0.18): the short answer as a big claim with the key number
 * on the highlighter, the range in plain words, and the supporting numbers as tiles.
 */
function HeadlineBlock({
  base,
  best,
  mape,
  coverage,
  scorecard,
}: {
  base: ReturnType<typeof baselineShare>;
  best: ChannelHeadline | undefined;
  mape: number | null | undefined;
  coverage: number | null | undefined;
  scorecard: Scorecard | null;
}) {
  const hl = "rounded-[10px] bg-highlight px-[0.12em] text-highlight-foreground [box-decoration-break:clone] [-webkit-box-decoration-break:clone]";
  const checks = scorecard?.items ?? [];
  const passed = checks.filter((i) => i.status === "pass").length;
  const toRead = checks.length - passed;
  const why: string[] = [];
  // "Results driven by media": the claim holds the best estimate, the sentence its 90% range.
  if (base) why.push(`The model is 90% sure that the true share is between ${share(1 - base.quantiles[2]!)} and ${share(1 - base.quantiles[0]!)}.`);
  if (best?.roi) why.push(`${best.channel} gave the most back for each 1 spent.`);
  return (
    <div data-tour="guided.report.headline" className="grid gap-7 rounded-3xl bg-block p-[clamp(1.5rem,4vw,2.5rem)] text-block-foreground lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
      <div className="min-w-0">
        <h2 id="headline-h" className="display-title text-[clamp(2.25rem,5vw,3.75rem)] leading-none text-balance [overflow-wrap:anywhere]">
          {base ? (
            <>
              Media drove <span className={hl}>{share(1 - base.mean)}</span> of your results.
            </>
          ) : best?.roi ? (
            <>
              <span className={hl}>{best.channel}</span> gave the best return.
            </>
          ) : (
            <>Your results are ready.</>
          )}
        </h2>
        {why.length ? <p className="mt-4 max-w-[48ch] text-base text-block-muted">{why.join(" ")}</p> : null}
      </div>
      <div className="grid content-start gap-2.5 sm:grid-cols-2">
        {best?.roi ? <KpiTile label="Best return on spend" value={best.channel} detail={`${ratio(best.roi.mean)} back per 1 spent`} /> : null}
        {mape != null ? <KpiTile label="Forecast error on held-back weeks" value={share(mape)} detail="on average, lower is better" /> : null}
        {coverage != null ? <KpiTile label="Weeks inside the 90% range" value={share(coverage)} detail="a value near 90% shows that the ranges are correct" /> : null}
        {checks.length ? (
          <KpiTile label="Health checks passed" value={`${passed} of ${checks.length}`} detail={toRead ? `${toRead} to read below` : "nothing to read"} />
        ) : null}
      </div>
    </div>
  );
}

/** The charts on the results page, in this order: the causal effect, then ROI, response curves, then the fit; two at most. */
const REPORT_FIRST = [
  "causal.impact",
  "causal.event_study",
  "causal.donor_weights",
  "causal.pre_fit",
  "mmm.roi",
  "mmm.response_curves",
  "core.ppc_fan",
  "core.fit_vs_actual",
];

export function reportPlots<T extends { id: string }>(plots: readonly T[]): T[] {
  return plots
    .filter((p) => REPORT_FIRST.includes(p.id))
    .sort((a, b) => REPORT_FIRST.indexOf(a.id) - REPORT_FIRST.indexOf(b.id))
    .slice(0, 2);
}

export function ReportStep({ session }: { session: GuidedSession }) {
  const navigate = useNavigate();
  const mv = session.modelVersion;
  const grid = useResponseGrid(mv);
  const plots = useModelPlots(mv);
  const explore = hasExplore(session.template);
  const viewed = session.lastGoodFit && mv ? mv.id : null;
  useEffect(() => {
    // v0.18 D25: reading a finished report ticks "See what drove sales".
    if (viewed) emitOnboarding("report_viewed", { model_version: viewed, template: session.template.id });
  }, [viewed, session.template.id]);
  if (!session.lastGoodFit) {
    return (
      <EmptyState title="No results yet" action={<Button onClick={() => void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: "run" } })}>Fit the model</Button>}>
        This analysis has no results. Fit the model to see the results here.
      </EmptyState>
    );
  }
  if (!mv) return <LoadingRows rows={5} />;
  const rows = grid.data ? channelHeadlines(grid.data) : [];
  const base = grid.data ? baselineShare(grid.data) : null;
  const best = [...rows].sort((a, b) => (b.roi?.mean ?? -Infinity) - (a.roi?.mean ?? -Infinity))[0];
  const mape = holdoutFraction(mv, "mape");
  const coverage = holdoutFraction(mv, "coverage_90") ?? holdoutFraction(mv, "coverage_80");
  const shown = reportPlots(plots.data ?? []);
  const stale = session.lastGoodFit.spec_revision !== session.latest.revision;
  return (
    <div className="grid gap-8">
      {stale ? <p className="rounded-2xl border border-info/35 bg-info/8 px-4 py-2.5 text-sm">These results are older than your latest changes. Fit the model again to update them.</p> : null}
      <section aria-labelledby="headline-h" className="grid gap-4">
        <HeadlineBlock base={base} best={best} mape={mape} coverage={coverage} scorecard={mv.scorecard ?? null} />
        {grid.isPending ? <Skeleton className="h-40" /> : rows.length ? <ChannelTable rows={rows} grid={grid.data!} /> : null}
        {rows.length ? <p className="text-xs text-muted-foreground">Each number is the best estimate of the model. The range in brackets contains the true value with 90% probability.</p> : null}
      </section>
      {shown.length ? (
        <section aria-label="Charts" className="grid gap-6 xl:grid-cols-2" data-tour="guided.report.plots">
          {shown.map((p) => (
            <ModelPlotFigure key={p.id} mv={mv} plot={p} />
          ))}
        </section>
      ) : null}
      {session.template.id === "geo_lift" ? <LiftTestCard session={session} /> : null}
      {mv.scorecard ? <ScorecardView scorecard={mv.scorecard} mv={mv} session={session} /> : <p className="text-sm text-muted-foreground">This model has no scorecard.</p>}
      <StepActions>
        <Button variant="ghost" onClick={() => void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: "run" } })}>
          Back
        </Button>
        <div className="flex flex-wrap items-center gap-2">
          {/* v0.23: these results as a PowerPoint or PDF file (the dialog loads on click) */}
          <ExportReportButton modelId={mv.model_id} version={mv.version} />
          <Button onClick={() => void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: explore ? "explore" : "share" } })}>
            {explore ? exploreTitle(session.template) : "Share"} <ArrowRight />
          </Button>
        </div>
      </StepActions>
    </div>
  );
}
