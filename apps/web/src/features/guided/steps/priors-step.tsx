/**
 * Step 3, "What you believe": ROI or share ranges per channel, optional experiment results, and
 * a sandboxed preview of what the beliefs mean before anything is fitted (a `translate_priors`
 * run: prior ROI / share distributions and a KPI fan, drawn in the plot sandbox).
 */
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { ArrowRight, Eye, FlaskConical, Plus, Trash2 } from "lucide-react";
import { useId, useMemo, useState, type ReactNode } from "react";
import { stringify } from "yaml";

import { can } from "@/api/access";
import { api, errorMessage, newIdempotencyKey, unwrap } from "@/api/client";
import { qk, useProjectScope } from "@/api/queries";
import { ErrorNotice, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Checkbox, SegmentedControl } from "@/components/ui/overlays";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, Input, Label, NativeSelect } from "@/components/ui/primitives";
import { useGrants } from "@/features/auth/workspace";
import { PlotFrame } from "@/features/plots/plot-frame";

import { usePriorTranslation, useStartPriorTranslation } from "../api";
import { StepActions } from "../frame";
import { band, listWords, ratio, share } from "../plain";
import { distributionPlot, fanPlot } from "../plots";
import {
  beliefProblems,
  beliefsKey,
  coverageSentence,
  CREDIBILITY_CHOICES,
  formFromCalibration,
  LIFT_PLACEHOLDERS,
  liftSummary,
  newLiftRow,
  previewGroups,
  ROI_LIMITS,
  SHARE_LIMITS,
  toBusinessPriors,
  toLiftTests,
  withCalibration,
  withMode,
  type BeliefMode,
  type ChannelBeliefForm,
  type LiftTestRow,
  type PriorsForm,
} from "../priors";
import { datasetWideOf, GUIDED_MESSAGE, priorsSections, valueAt } from "../session";
import type { PriorTranslationResult } from "../types";
import { RangeSlider } from "../ui";
import type { GuidedSession } from "../use-session";
import { IngestStatus } from "./data-summary";

function coordValues(session: GuidedSession, dim: string): string[] {
  const c = session.datasetVersion?.summary?.coords?.[dim];
  return (c?.values ?? []).map(String);
}

/**
 * The categorical dim of the data other than the channel dim (markets). A stored dataset can
 * hold dims that the analysis does not use: a dim that the spec binds (`data.bind.dims`) comes
 * before one that it does not.
 */
function geoDim(session: GuidedSession, wideDim: string | null): string | null {
  const dims = session.datasetVersion?.data_schema?.dims ?? {};
  const labels = Object.entries(dims)
    .filter(([name, d]) => name !== wideDim && d.kind === "categorical")
    .map(([name]) => name);
  const bound = valueAt(session.document, "/data/bind/dims");
  const used = new Set(typeof bound === "object" && bound !== null ? Object.values(bound) : []);
  return labels.find((name) => used.has(name)) ?? labels[0] ?? null;
}

function fmt(mode: BeliefMode) {
  return mode === "roi" ? (v: number) => ratio(v) : (v: number) => share(v);
}

/**
 * The prior's baseline share in words. Without a stated baseline the prior allows shares
 * below 0% or above 100% (results the media would have to take away, or more than all of
 * them): say that the model has no view yet instead of printing "between -164% and 271%".
 */
export function baselineSentence(b: readonly [number, number] | null, mean: number): string {
  if (!b) return `about ${share(mean)}.`;
  if (b[0] < 0 || b[1] > 1) return "any value from none to all of your results. The model has no view yet. If you have a view, give it in \u201cResults without any media\u201d.";
  return `between ${share(b[0])} and ${share(b[1])}.`;
}

function ChannelRow({ row, mode, onChange, error }: { row: ChannelBeliefForm; mode: BeliefMode; onChange: (r: ChannelBeliefForm) => void; error: string | null }) {
  const id = useId();
  const limits = mode === "roi" ? ROI_LIMITS : SHARE_LIMITS;
  const f = fmt(mode);
  const scale = mode === "roi" ? 1 : 100;
  return (
    <li className="grid gap-3 rounded-lg border p-4 md:grid-cols-[10rem_minmax(0,1fr)_auto] md:items-center" data-channel={row.channel}>
      <div className="flex items-center gap-2">
        <Checkbox id={`${id}-on`} checked={row.enabled} onCheckedChange={(v) => onChange({ ...row, enabled: v === true })} />
        <Label htmlFor={`${id}-on`} className="font-semibold">
          {row.channel}
        </Label>
      </div>
      {row.enabled ? (
        <>
          <div className="grid gap-1.5">
            <RangeSlider
              label={mode === "roi" ? `ROI range for ${row.channel}` : `Share range for ${row.channel}`}
              value={[row.low, row.high]}
              min={limits.min}
              max={limits.max}
              step={limits.step}
              format={f}
              onValueChange={([low, high]) => onChange({ ...row, low, high })}
            />
            <p className="text-xs text-muted-foreground" aria-live="polite">
              {mode === "roi" ? `Every 1 spent brings back between ${f(row.low)} and ${f(row.high)}.` : `Between ${f(row.low)} and ${f(row.high)} of your results come from ${row.channel}.`}
            </p>
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <div className="grid gap-1">
              <Label htmlFor={`${id}-lo`} className="text-xs font-normal text-muted-foreground">
                From{mode === "share" ? " (%)" : ""}
              </Label>
              <Input
                id={`${id}-lo`}
                type="number"
                inputMode="decimal"
                step={limits.step * scale}
                value={Math.round(row.low * scale * 100) / 100}
                onChange={(e) => onChange({ ...row, low: Number(e.target.value) / scale })}
                className="h-8 w-20"
              />
            </div>
            <div className="grid gap-1">
              <Label htmlFor={`${id}-hi`} className="text-xs font-normal text-muted-foreground">
                To{mode === "share" ? " (%)" : ""}
              </Label>
              <Input
                id={`${id}-hi`}
                type="number"
                inputMode="decimal"
                step={limits.step * scale}
                value={Math.round(row.high * scale * 100) / 100}
                onChange={(e) => onChange({ ...row, high: Number(e.target.value) / scale })}
                className="h-8 w-20"
              />
            </div>
            <div className="grid gap-1">
              <Label htmlFor={`${id}-cred`} className="text-xs font-normal text-muted-foreground">
                How sure?
              </Label>
              <NativeSelect id={`${id}-cred`} value={row.credibility} onChange={(e) => onChange({ ...row, credibility: Number(e.target.value) })} className="h-8 w-44">
                {CREDIBILITY_CHOICES.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </NativeSelect>
            </div>
          </div>
        </>
      ) : (
        <p className="text-sm text-muted-foreground md:col-span-2">You have no view on this channel. The model learns it from the data only. To give a range, select the channel.</p>
      )}
      {error ? (
        <p role="alert" className="text-xs font-medium text-destructive md:col-span-3">
          {error}
        </p>
      ) : null}
    </li>
  );
}

function LiftRow({
  row,
  n,
  channels,
  geos,
  onChange,
  onRemove,
  errors: allErrors,
}: {
  row: LiftTestRow;
  n: number;
  channels: string[];
  geos: string[];
  onChange: (r: LiftTestRow) => void;
  onRemove: () => void;
  errors: Record<string, string>;
}) {
  const id = useId();
  // A field's message waits until the field was left: a new row is not a wall of errors (the
  // summary beside the actions says what is still missing).
  const [touched, setTouched] = useState<ReadonlySet<string>>(() => new Set());
  const errors = Object.fromEntries(Object.entries(allErrors).filter(([k]) => touched.has(k)));
  const field = (key: keyof LiftTestRow, label: string, input: ReactNode) => (
    <div className="grid gap-1" onBlur={() => setTouched((t) => (t.has(key) ? t : new Set([...t, key])))}>
      <Label htmlFor={`${id}-${key}`} className="text-xs font-normal text-muted-foreground">
        {label}
      </Label>
      {input}
      {errors[key] ? (
        <p role="alert" className="text-xs text-destructive">
          {errors[key]}
        </p>
      ) : null}
    </div>
  );
  const text = (key: "spendDelta" | "kpiDelta" | "se", placeholder: string) => (
    <Input id={`${id}-${key}`} inputMode="decimal" value={row[key]} placeholder={placeholder} onChange={(e) => onChange({ ...row, [key]: e.target.value })} className="h-8" aria-invalid={errors[key] ? true : undefined} />
  );
  return (
    <li className="grid gap-3 rounded-lg border p-4" aria-label={`Experiment ${n}`}>
      <div className="flex items-center justify-between">
        <p className="text-sm font-semibold">Experiment {n}</p>
        <Button variant="ghost" size="sm" onClick={onRemove} aria-label={`Remove experiment ${n}`}>
          <Trash2 /> Remove
        </Button>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {field(
          "channel",
          "Channel tested",
          <NativeSelect id={`${id}-channel`} value={row.channel} onChange={(e) => onChange({ ...row, channel: e.target.value })} className="h-8" aria-invalid={errors.channel ? true : undefined}>
            <option value="">Select…</option>
            {channels.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </NativeSelect>,
        )}
        {field(
          "geo",
          "Market",
          <NativeSelect id={`${id}-geo`} value={row.geo} onChange={(e) => onChange({ ...row, geo: e.target.value })} className="h-8">
            <option value="">All markets</option>
            {geos.map((g) => (
              <option key={g} value={g}>
                {g}
              </option>
            ))}
          </NativeSelect>,
        )}
        {field("start", "First day", <Input id={`${id}-start`} type="date" value={row.start} onChange={(e) => onChange({ ...row, start: e.target.value })} className="h-8" aria-invalid={errors.start ? true : undefined} />)}
        {field("end", "Last day", <Input id={`${id}-end`} type="date" value={row.end} onChange={(e) => onChange({ ...row, end: e.target.value })} className="h-8" aria-invalid={errors.end ? true : undefined} />)}
        {field("spendDelta", "Spend change", text("spendDelta", LIFT_PLACEHOLDERS.spendDelta))}
        {field("kpiDelta", "Measured change in results", text("kpiDelta", LIFT_PLACEHOLDERS.kpiDelta))}
        {field("se", "± uncertainty (standard error)", text("se", LIFT_PLACEHOLDERS.se))}
      </div>
    </li>
  );
}

function PreviewPanel({ result, form }: { result: PriorTranslationResult; form: PriorsForm }) {
  const preview = result.preview ?? {};
  // Only the channels with a stated belief: the others sit at the model's wide default.
  const { roi: roiItems, share: shareItems, unstated } = previewGroups(preview, form);
  const roiPlot = useMemo(() => (roiItems.length ? distributionPlot(roiItems, { axisTitle: "Return per 1 spent", format: ".2~f" }) : null), [result]); // eslint-disable-line react-hooks/exhaustive-deps
  const sharePlot = useMemo(() => (shareItems.length ? distributionPlot(shareItems, { axisTitle: "Share of results", format: ".0%" }) : null), [result]); // eslint-disable-line react-hooks/exhaustive-deps
  const fan = useMemo(() => (preview.kpi_fan ? fanPlot(preview.kpi_fan, { title: "Results the model expects" }) : null), [result]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <section aria-labelledby="preview-h" className="grid gap-4">
      <div className="grid gap-1">
        <h2 id="preview-h" className="text-lg font-semibold tracking-tight">
          What your beliefs mean before the model sees the data
        </h2>
        <p className="text-sm text-muted-foreground">
          The charts show the channels that you have a view on. The shaded bar is the range that you gave. The line shows where 90% of the belief of the model is. The thick
          part shows the middle half.
        </p>
      </div>
      <ul className="grid gap-1 text-sm">
        {form.channels
          .filter((c) => c.enabled)
          .map((c) => {
            const s = coverageSentence(result.coverage?.[c.channel], c.credibility);
            return s ? (
              <li key={c.channel}>
                <span className="font-medium">{c.channel}:</span> {s}
              </li>
            ) : null;
          })}
      </ul>
      <div className="grid gap-4 xl:grid-cols-2">
        {roiPlot ? <PlotFrame kind="vega-lite" spec={roiPlot.spec} datasets={roiPlot.datasets} title="Prior return on spend per channel" height={60 + roiItems.length * 36} exportName="prior-roi" /> : null}
        {sharePlot ? <PlotFrame kind="vega-lite" spec={sharePlot.spec} datasets={sharePlot.datasets} title="Prior share of results per channel" height={60 + shareItems.length * 36} exportName="prior-share" /> : null}
        {fan ? (
          <figure className="grid gap-1 xl:col-span-2">
            <PlotFrame kind="vega-lite" spec={fan.spec} datasets={fan.datasets} title="Results the model expects before fitting" height={300} exportName="prior-kpi-fan" />
            <figcaption className="text-xs text-muted-foreground">If the band is far from your usual results, a belief can be wrong. The fit then lets the data correct it.</figcaption>
          </figure>
        ) : null}
      </div>
      {unstated.length ? (
        <p className="text-sm text-muted-foreground" data-testid="unstated-channels">
          You have no view on {listWords(unstated)}. The model starts from a wide default for {unstated.length === 1 ? "it" : "them"} and learns{" "}
          {unstated.length === 1 ? "it" : "them"} from the data. These charts do not show {unstated.length === 1 ? "it" : "them"}.
        </p>
      ) : null}
      {preview.baseline_share ? (
        <p className="text-sm text-muted-foreground">
          Results without any media: {baselineSentence(band(preview.baseline_share.quantiles), preview.baseline_share.mean)}
        </p>
      ) : null}
    </section>
  );
}

export function PriorsStep({ session }: { session: GuidedSession }) {
  // the channel dim as this dataset names it (an analysis on a stored dataset can bind
  // `channel` to `media_channel`): the channels and the markets are read from the dataset
  const wide = datasetWideOf(session.template, session.document);
  const channels = wide ? coordValues(session, wide.dim) : [];
  if (session.datasetVersion?.status !== "ready" || !channels.length) {
    return (
      <div className="grid gap-5">
        <IngestStatus version={session.datasetVersion} />
        {session.datasetVersion?.status === "ready" ? <p className="text-sm text-muted-foreground">This dataset has no channels that you can give beliefs about.</p> : null}
      </div>
    );
  }
  return <BeliefsEditor key={`${session.latest.revision}:${channels.join(",")}`} session={session} channels={channels} geos={coordValues(session, geoDim(session, wide?.dim ?? null) ?? "")} />;
}

function BeliefsEditor({ session, channels, geos }: { session: GuidedSession; channels: string[]; geos: string[] }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const scope = useProjectScope();
  const grants = useGrants();
  const calibration = valueAt(session.document, "/calibration");
  const [form, setForm] = useState<PriorsForm>(() => formFromCalibration(calibration, channels));
  const savedRun = typeof (calibration as { prior_translation_run?: unknown } | undefined)?.prior_translation_run === "string" ? (calibration as { prior_translation_run: string }).prior_translation_run : null;
  const [runId, setRunId] = useState<string | null>(savedRun);
  const [previewKey, setPreviewKey] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const start = useStartPriorTranslation();
  const translation = usePriorTranslation(runId);
  // a model without business priors (mmm.nested) refuses them: no beliefs card, no preview
  const { beliefs, lifts } = priorsSections(session.template);

  const bp = beliefs ? toBusinessPriors(form, { kpi: null, spend: null }) : null;
  const problems = beliefs ? beliefProblems(form) : [];
  const lift = toLiftTests(form.liftTests, channels);
  const key = beliefsKey(bp, lift.tests);
  const translationFits = translation.data?.done && translation.data.result && (previewKey === key || (previewKey === null && runId === savedRun));
  const blocking = problems.length > 0 || lift.problems.length > 0;
  // Why Preview and Save are disabled, beside them.
  const blockedBy = [...(problems.length ? ["Correct the beliefs that show in red above."] : []), ...liftSummary(lift.problems, form.liftTests)];
  const canSave = can(grants, "update", "spec");
  const canPreview = can(grants, "create", "run");

  const update = (i: number, r: ChannelBeliefForm) => setForm((f) => ({ ...f, channels: f.channels.map((c, j) => (j === i ? r : c)) }));
  const updateLift = (k: string, r: LiftTestRow) => setForm((f) => ({ ...f, liftTests: f.liftTests.map((x) => (x.key === k ? r : x)) }));

  const preview = async () => {
    if (!bp) return;
    setError(null);
    try {
      const res = await start.mutateAsync({
        key: newIdempotencyKey(),
        body: { spec_id: session.spec.id, revision: session.latest.revision, business_priors: bp, lift_tests: lift.tests, draws: 500 },
      });
      setPreviewKey(key);
      setRunId(res.run.id);
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const translated = translationFits && translation.data?.result && runId ? { result: translation.data.result, runId } : null;
      const doc = withCalibration(session.document, bp, lift.tests, translated);
      const changed = JSON.stringify(doc) !== JSON.stringify(session.document);
      if (changed) {
        await unwrap(
          api.POST("/v1/specs/{spec_id}/revisions", {
            params: { path: { spec_id: session.spec.id } },
            body: { yaml: stringify(doc), parent_revision: session.latest.revision, message: `${GUIDED_MESSAGE} ${bp ? "business priors" : "no business priors"}${lift.tests.length ? ` and ${lift.tests.length} lift test${lift.tests.length === 1 ? "" : "s"}` : ""}` },
            headers: scope.headers,
          }),
        );
        await Promise.all([qc.invalidateQueries({ queryKey: qk.spec(scope.key, session.spec.id) }), qc.invalidateQueries({ queryKey: qk.specRevisions(scope.key, session.spec.id) })]);
      }
      void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: "run" } });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  const channelError = (c: string) => problems.find((p) => p.where === `channels/${c}`)?.message ?? null;
  const liftErrors = (k: string) =>
    Object.fromEntries(lift.problems.filter((p) => p.where.startsWith(`lift/${k}/`)).map((p) => [p.where.split("/")[2] ?? "", p.message.replace(/^Experiment \d+: /, "").replace(/^./, (c) => c.toUpperCase())]));

  return (
    <div className="grid gap-6">
      {beliefs ? (
        <Card>
          <CardHeader>
            <div className="grid gap-1">
              <CardTitle>Your channels</CardTitle>
              <CardDescription>
                Tell the model what you already believe. Give a range that you are fairly sure of. If you have no view on a channel, do not select it. Then the data alone decides. All the fields here are optional.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="grid gap-4">
            <div className="grid gap-1.5">
              <span className="text-sm font-medium">Describe each channel by</span>
              <SegmentedControl<BeliefMode>
                label="Describe each channel by"
                value={form.mode}
                onValueChange={(m) => setForm((f) => withMode(f, m))}
                options={[
                  { value: "roi", label: "Return on spend" },
                  { value: "share", label: "Share of results" },
                ]}
                className="justify-self-start"
              />
            </div>
            <ul className="grid gap-3" aria-label="Beliefs per channel">
              {form.channels.map((row, i) => (
                <ChannelRow key={row.channel} row={row} mode={form.mode} onChange={(r) => update(i, r)} error={channelError(row.channel)} />
              ))}
            </ul>
            <details className="rounded-lg border px-4 py-3" open={form.baseline.enabled}>
              <summary className="cursor-pointer text-sm font-medium">Results without any media (optional)</summary>
              <div className="grid gap-3 pt-3">
                <div className="flex items-center gap-2">
                  <Checkbox id="baseline-on" checked={form.baseline.enabled} onCheckedChange={(v) => setForm((f) => ({ ...f, baseline: { ...f.baseline, enabled: v === true } }))} />
                  <Label htmlFor="baseline-on">I have a view on the share of results that happen without any media</Label>
                </div>
                {form.baseline.enabled ? (
                  <div className="grid gap-1.5">
                    <RangeSlider label="Baseline share" value={[form.baseline.low, form.baseline.high]} min={0} max={1} step={0.01} format={(v) => share(v)} onValueChange={([low, high]) => setForm((f) => ({ ...f, baseline: { ...f.baseline, low, high } }))} />
                    <p className="text-xs text-muted-foreground">
                      Between {share(form.baseline.low)} and {share(form.baseline.high)} of the results occur without media.
                    </p>
                    {problems.find((p) => p.where === "baseline") ? (
                      <p role="alert" className="text-xs font-medium text-destructive">
                        {problems.find((p) => p.where === "baseline")?.message}
                      </p>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </details>
            {problems.filter((p) => p.where === "").map((p) => (
              <p key={p.message} role="alert" className="text-sm font-medium text-destructive">
                {p.message}
              </p>
            ))}
          </CardContent>
        </Card>
      ) : null}

      {lifts ? (
        <Card>
          <CardHeader>
            <div className="grid gap-1">
              <CardTitle>
                <span className="inline-flex items-center gap-2">
                  <FlaskConical aria-hidden className="size-4 text-muted-foreground" /> Experiments that you did (optional)
                </span>
              </CardTitle>
              <CardDescription>
                A lift test or a geo holdout measures what a channel really adds. For example, you stop TV in one market for four weeks. The model uses each result as more evidence.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="grid gap-3">
            {form.liftTests.length ? (
              <ul className="grid gap-3">
                {form.liftTests.map((r, i) => (
                  <LiftRow
                    key={r.key}
                    row={r}
                    n={i + 1}
                    channels={channels}
                    geos={geos}
                    errors={liftErrors(r.key)}
                    onChange={(x) => updateLift(r.key, x)}
                    onRemove={() => setForm((f) => ({ ...f, liftTests: f.liftTests.filter((x) => x.key !== r.key) }))}
                  />
                ))}
              </ul>
            ) : null}
            <Button variant="outline" size="sm" className="justify-self-start" onClick={() => setForm((f) => ({ ...f, liftTests: [...f.liftTests, newLiftRow(channels[0] ?? "")] }))}>
              <Plus /> Add an experiment
            </Button>
          </CardContent>
        </Card>
      ) : null}

      {beliefs ? (
        <Card>
          <CardContent className="grid gap-4 pt-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="max-w-[60ch] text-sm text-muted-foreground">
                See what your beliefs mean before the fit. A quick, secure simulation shows the results that they predict.
              </p>
              <Button variant="outline" onClick={() => void preview()} disabled={!bp || blocking || start.isPending || !canPreview}>
                {start.isPending || (translation.data && !translation.data.done) ? <Spinner /> : <Eye />} Preview what this means
              </Button>
            </div>
            {translation.data && !translation.data.done ? (
              <p className="flex items-center gap-2 text-sm" aria-live="polite">
                <Spinner /> The app simulates the results of your beliefs…
              </p>
            ) : null}
            {translation.isError ? <ErrorNotice error={translation.error} title="The app could not load the preview" /> : null}
            {translation.data?.done && translation.data.run.state !== "succeeded" ? (
              <ErrorNotice error={new Error(translation.data.run.problem?.detail ?? "The preview run did not finish.")} title="The preview did not work" />
            ) : null}
            {translation.data?.done && translation.data.result ? (
              <>
                {!translationFits ? <p className="text-xs text-warning">You changed your beliefs after this preview. Click Preview what this means again to see the new beliefs.</p> : null}
                <PreviewPanel result={translation.data.result} form={form} />
              </>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      <StepActions>
        <Button variant="ghost" onClick={() => void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: "data" } })}>
          Back
        </Button>
        <div className="flex flex-wrap items-center gap-3">
          {!canSave ? <span className="text-xs text-muted-foreground">Your role cannot change this analysis.</span> : null}
          {blockedBy.length ? (
            <div role="status" data-testid="beliefs-blocking" className="grid max-w-[52ch] gap-0.5 text-xs text-muted-foreground">
              {blockedBy.map((s) => (
                <span key={s}>{s}</span>
              ))}
            </div>
          ) : null}
          <Button onClick={() => void save()} disabled={blocking || saving || !canSave}>
            {saving ? <Spinner /> : <ArrowRight />} {bp || lift.tests.length ? "Save and continue" : "Continue without beliefs"}
          </Button>
        </div>
      </StepActions>
    </div>
  );
}
