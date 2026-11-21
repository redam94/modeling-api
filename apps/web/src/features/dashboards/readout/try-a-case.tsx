/**
 * Try a case (v0.17 scenario rows, plan §3.2): the viewer sets the inputs the analyst exposed,
 * within the analyst's ranges, and the model scores the cases. Native form controls only
 * (number, select, date, checkbox): no values grid and no JSON-schema form, so the share app
 * stays small.
 *
 * The browser checks each value as the server does (`dashboard_inputs.check_value`), so a value
 * out of range is marked at the field before anything is sent. The server checks everything
 * again; a refused value comes back with a `/rows/<i>/<name>` pointer and is shown at its
 * field. The result is private to the viewer; a signed-in viewer can keep it for the analyst
 * to review.
 *
 * The result (v0.22) is the case's own readout, drawn as the Overview is: its numbers, then the
 * dashboard's panels as the server resolved them for the case (the same panel components), with
 * the observed numbers in the same chart as the case. It reads the case's readout and the
 * Overview's readout the page already holds, nothing else, on every surface. The form and the
 * result stack at every width: a chart and a row of tiles need the full width.
 */
import { Plus, RotateCcw, Trash2 } from "lucide-react";
import { lazy, useEffect, useId, useMemo, useState } from "react";
import type * as React from "react";

import { InlineMessage } from "@/components/ods";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect, Skeleton } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

import { dashboardErrorMessage, problemOf, useKeepReadout, usePredict, useReadout } from "../client";
import { TERMINAL_READOUT, type ClientDashboard, type DashboardClientV2, type Readout, type ReadoutSnapshot, type ScenarioForm, type ScenarioInputDef, type ScenarioRow } from "../types";
import { LazyPart } from "./load-boundary";
import { sentCases } from "./panel-model";
import { PanelBlocks, PanelBlockView } from "./panels/blocks";
import { caseView } from "./panels/case-model";
import { checkRows, defaultRow, fieldValue, g, horizonKey, issuesByPointer, reconcileRows } from "./panels/inputs-model";
import { ReadoutState, Section } from "./parts";

// The numbers of a result load with the heavy panels (`readout-extra`), which the charts and
// tables of the case need anyway: the form itself stays a small chunk.
const PredictionView = lazy(() => import("./panels/readout-extra").then((m) => ({ default: m.PredictionView })));

function rangeHint(def: ScenarioInputDef): string | null {
  if (def.type === "number" || def.type === "integer") {
    if (def.min === null || def.min === undefined || def.max === null || def.max === undefined) return null;
    return `From ${g(def.min)} to ${g(def.max)}${def.step ? `, in steps of ${g(def.step)}` : ""}.`;
  }
  if (def.type === "date" && def.date_min && def.date_max) return `From ${def.date_min} to ${def.date_max}.`;
  return null;
}

function text(v: string | number | boolean | null | undefined): string {
  return v === null || v === undefined ? "" : String(v);
}

function InputField({
  def,
  value,
  error,
  disabled,
  onChange,
  idBase,
}: {
  def: ScenarioInputDef;
  value: ScenarioRow[string] | undefined;
  error: string | undefined;
  disabled: boolean;
  onChange: (v: ScenarioRow[string]) => void;
  idBase: string;
}) {
  const id = `${idBase}-${def.name}`;
  const hint = [def.help, rangeHint(def)].filter(Boolean).join(" ");
  const describedBy = [hint ? `${id}-hint` : null, error ? `${id}-error` : null].filter(Boolean).join(" ") || undefined;
  const common = { id, disabled, "aria-invalid": error ? true : undefined, "aria-describedby": describedBy } as const;
  let control: React.ReactNode;
  if (def.type === "toggle") {
    control = (
      <div className="flex items-center gap-2">
        <input type="checkbox" {...common} checked={value === true} onChange={(e) => onChange(e.target.checked)} className="size-4 accent-primary" />
        <Label htmlFor={id}>{def.label}</Label>
      </div>
    );
  } else if (def.type === "choice") {
    control = (
      <NativeSelect {...common} value={text(value)} onChange={(e) => onChange(e.target.value)}>
        {(def.choices ?? []).map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </NativeSelect>
    );
  } else if (def.type === "date") {
    control = <Input type="date" {...common} value={text(value)} min={def.date_min ?? undefined} max={def.date_max ?? undefined} onChange={(e) => onChange(e.target.value || null)} />;
  } else {
    control = (
      <Input
        type="number"
        // the decimal pad of phones has no minus key: only for inputs that cannot be negative
        inputMode={def.min !== null && def.min !== undefined && def.min >= 0 ? "decimal" : undefined}
        {...common}
        value={text(value)}
        min={def.min ?? undefined}
        max={def.max ?? undefined}
        step={def.step ?? (def.type === "integer" ? 1 : "any")}
        onChange={(e) => onChange(fieldValue(e.target.value, def))}
        className="tabular"
      />
    );
  }
  return (
    <div className="grid content-start gap-1" data-input={def.name}>
      {def.type === "toggle" ? null : <Label htmlFor={id}>{def.label}</Label>}
      {control}
      {hint ? (
        <p id={`${id}-hint`} className="text-xs text-hint">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={`${id}-error`} className="text-xs font-medium text-destructive">
          {error}.
        </p>
      ) : null}
    </div>
  );
}

const RESULT_TITLE = "The result";
const RESULT_PRIVATE = "Only you can see these results.";

/** The card of the result's numbers and states (the charts of the case follow it as cards of their own). */
function ResultCard({ children }: { children: React.ReactNode }) {
  return (
    <Section title={RESULT_TITLE} description={RESULT_PRIVATE} data-result="card">
      {children}
    </Section>
  );
}

/** While a case is sent and calculated: the shape of what comes (the numbers, then a chart). */
function ResultSkeleton() {
  return (
    <div role="status" aria-label="Calculating your case" className="grid gap-4" data-result="waiting">
      <p className="text-sm text-muted-foreground">Calculating your case…</p>
      <div aria-hidden className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Skeleton className="h-28" />
        <Skeleton className="h-28 max-sm:hidden" />
      </div>
      <Skeleton className="h-64" />
    </div>
  );
}

/**
 * The dashboard's panels for the case: the KPI tiles, then a card per chart or table, drawn by
 * the Overview's own components. The observed numbers come from the case's readout and from the
 * dashboard's latest readout (the one the Overview shows), which the page already holds.
 */
function CasePanels({ client, dashboard, snapshot, cases }: { client: DashboardClientV2; dashboard: ClientDashboard; snapshot: ReadoutSnapshot; cases: number }) {
  const latest = dashboard.latest_readout;
  const view = useMemo(() => caseView(snapshot, latest?.status === "ready" ? (latest.snapshot ?? null) : null), [snapshot, latest]);
  const several = cases > 1;
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-6" data-readout="case-panels">
      {view.panels.length ? (
        <>
          <p className="max-w-[72ch] text-sm text-muted-foreground">
            The numbers and charts of this dashboard, for your {several ? "cases" : "case"}.{view.hasObserved && !view.observed ? " A chart over time shows the observed numbers with it." : ""}
          </p>
          <PanelBlocks client={client} dashboard={dashboard} snapshot={{ panels: view.panels }} label={`Key numbers of your ${several ? "cases" : "case"}`} />
        </>
      ) : null}
      {view.observed ? (
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3" data-observed="overview">
          <p className="max-w-[72ch] text-sm text-muted-foreground">The observed numbers, as the Overview shows them without your {several ? "cases" : "case"}:</p>
          <PanelBlockView client={client} dashboard={dashboard} block={view.observed} />
        </div>
      ) : null}
      {view.hasObserved ? null : (
        <p className="text-sm text-muted-foreground" data-observed="none">
          This dashboard has no observed data to show with the case.
        </p>
      )}
    </div>
  );
}

function Result({ client, dashboard, seq, labels }: { client: DashboardClientV2; dashboard: ClientDashboard; seq: number; labels: Record<string, string> }) {
  const q = useReadout(client, seq);
  const keep = useKeepReadout(client);
  const r: Readout | undefined = q.data;
  if (q.isError) {
    return (
      <ResultCard>
        <InlineMessage tone="error">{dashboardErrorMessage(q.error)}</InlineMessage>
      </ResultCard>
    );
  }
  if (!r || !TERMINAL_READOUT.has(r.status)) {
    return (
      <ResultCard>
        <ResultSkeleton />
      </ResultCard>
    );
  }
  const pending = r.visibility === "pending_review";
  const snap = r.status === "ready" ? (r.snapshot ?? null) : null;
  const cases = snap ? (sentCases(snap) ?? snap.prediction?.rows?.length ?? 1) : 1;
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-6" data-readout="tried">
      <ResultCard>
        <ReadoutState readout={r} />
        {snap ? (
          <p className="max-w-[72ch] text-base text-foreground" data-result="lead">
            {snap.lead}
          </p>
        ) : null}
        {snap?.prediction ? (
          <LazyPart label="The numbers of your case" fallback={<Skeleton className="h-28" />}>
            <PredictionView dashboard={dashboard} result={snap.prediction} labels={labels} sent={sentCases(snap)} />
          </LazyPart>
        ) : null}
        {client.keep && snap ? (
          <div className="grid gap-1">
            <div>
              <Button variant="secondary" size="sm" disabled={pending || keep.isPending} onClick={() => keep.mutate(r.seq)}>
                Keep this case
              </Button>
            </div>
            <p className="text-xs text-hint">{pending ? "Kept. The analyst checks it before other people see it." : "Only you can see this result. Keep it to show it to the analyst."}</p>
            {keep.isError ? <InlineMessage tone="error">{dashboardErrorMessage(keep.error)}</InlineMessage> : null}
          </div>
        ) : null}
      </ResultCard>
      {snap ? <CasePanels client={client} dashboard={dashboard} snapshot={snap} cases={cases} /> : null}
    </div>
  );
}

export function TryACase({ client, dashboard, preview = false }: { client: DashboardClientV2; dashboard: ClientDashboard; preview?: boolean }) {
  const form = dashboard.scenario_form;
  if (!form || !(form.inputs?.length || form.horizon)) return <InlineMessage tone="info">This dashboard has no inputs to try.</InlineMessage>;
  return <TryForm client={client} dashboard={dashboard} form={form} preview={preview} />;
}

function TryForm({ client, dashboard, form, preview }: { client: DashboardClientV2; dashboard: ClientDashboard; form: ScenarioForm; preview: boolean }) {
  const idBase = useId();
  const [rows, setRows] = useState<ScenarioRow[]>(() => [defaultRow(form)]);
  const [seq, setSeq] = useState<number | null>(null);
  const [idemKey, setIdemKey] = useState(() => crypto.randomUUID());
  const predict = usePredict(client);
  const paused = dashboard.live_inputs === "paused";
  const local = useMemo(() => checkRows(rows, form), [rows, form]);
  const server = issuesByPointer(predict.isError ? (problemOf(predict.error)?.problem?.errors ?? undefined) : undefined);
  const hkey = horizonKey(form);
  const names = [...(form.inputs ?? []).map((i) => i.name), hkey ?? ""].join("\u0000");
  useEffect(() => {
    // a new revision changed the inputs while the page was open: keep the rows in step with it
    setRows((rs) => reconcileRows(rs, form));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the inputs themselves change
  }, [names]);
  const labels = Object.fromEntries((form.inputs ?? []).map((i) => [i.name, i.label]));
  if (hkey) labels[hkey] = "Periods ahead";

  const changed = (next: ScenarioRow[]) => {
    setRows(next);
    setSeq(null);
    predict.reset();
    setIdemKey(crypto.randomUUID());
  };
  const set = (i: number, name: string, v: ScenarioRow[string]) => changed(rows.map((r, k) => (k === i ? { ...r, [name]: v } : r)));
  const send = () => predict.mutate({ body: { rows }, idemKey }, { onSuccess: (r) => setSeq(r.seq) });
  const rowsError = local.get("/rows") ?? server.get("/rows");
  const otherServer = predict.isError && server.size === 0;

  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-6" data-tab="try">
      <Section
        title={rows.length > 1 ? "Your cases" : "Your case"}
        description={`Set the values, then calculate. Up to ${form.max_rows} ${form.max_rows === 1 ? "case" : "cases"}. Values outside the ranges the analyst set are not accepted.`}
        action={
          <Button variant="ghost" size="sm" disabled={preview} onClick={() => changed([defaultRow(form)])}>
            <RotateCcw /> Reset
          </Button>
        }
      >
        {paused ? <InlineMessage tone="warning">Trying cases is paused on this dashboard. Your analyst is checking it.</InlineMessage> : null}
        {rows.map((row, i) => (
          <fieldset key={i} className={cn("grid gap-4 rounded-lg border p-4", rows.length === 1 && "border-0 p-0")} data-row={i}>
            {rows.length > 1 ? (
              <legend className="flex w-full items-center justify-between gap-2 px-1 text-sm font-semibold text-foreground">
                Case {i + 1}
                <Button variant="ghost" size="icon-sm" aria-label={`Remove case ${i + 1}`} disabled={preview} onClick={() => changed(rows.filter((_, k) => k !== i))}>
                  <Trash2 />
                </Button>
              </legend>
            ) : (
              <legend className="sr-only">Case 1</legend>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              {(form.inputs ?? []).map((def) => (
                <InputField
                  key={def.name}
                  def={def}
                  idBase={`${idBase}-${i}`}
                  value={row[def.name]}
                  error={local.get(`/rows/${i}/${def.name}`) ?? server.get(`/rows/${i}/${def.name}`)}
                  disabled={preview}
                  onChange={(v) => set(i, def.name, v)}
                />
              ))}
              {hkey && form.horizon ? (
                <InputField
                  def={{ name: hkey, label: "Periods ahead", type: "integer", min: form.horizon.min ?? 1, max: form.horizon.max, step: 1, default: form.horizon.default, bind: { dim: form.horizon.dim } }}
                  idBase={`${idBase}-${i}`}
                  value={row[hkey]}
                  error={local.get(`/rows/${i}/${hkey}`) ?? server.get(`/rows/${i}/${hkey}`)}
                  disabled={preview}
                  onChange={(v) => set(i, hkey, v)}
                />
              ) : null}
            </div>
          </fieldset>
        ))}
        {rowsError ? <InlineMessage tone="error">{rowsError}.</InlineMessage> : null}
        <div className="flex flex-wrap gap-2">
          <Button onClick={send} disabled={preview || paused || local.size > 0 || predict.isPending || seq !== null}>
            Calculate
          </Button>
          <Button variant="action" disabled={preview || rows.length >= form.max_rows} onClick={() => changed([...rows, defaultRow(form)])}>
            <Plus /> Add a case
          </Button>
        </div>
        {preview ? <p className="text-xs text-hint">Inputs are off in the preview.</p> : null}
        {local.size > 0 ? <p className="text-xs text-hint">Correct the values marked in red to calculate.</p> : null}
      </Section>
      {seq !== null ? (
        <Result client={client} dashboard={dashboard} seq={seq} labels={labels} />
      ) : (
        <ResultCard>
          {predict.isPending ? <ResultSkeleton /> : null}
          {otherServer ? <InlineMessage tone="error">{dashboardErrorMessage(predict.error)}</InlineMessage> : null}
          {predict.isError && server.size > 0 ? <InlineMessage tone="error">The model did not accept some values. They are marked at their fields.</InlineMessage> : null}
          {predict.isPending ? null : (
            <p className="rounded-xl border border-dashed border-border-strong p-6 text-sm text-muted-foreground" data-result="empty">
              Set the values and select Calculate. The numbers of your case show here, then the charts of this dashboard drawn for your case with the observed data.
            </p>
          )}
        </ResultCard>
      )}
    </div>
  );
}
