/**
 * Export report (v0.23, S6/S8): the report of one model version as a PowerPoint or a PDF file.
 *
 * 1. The user picks the file type and a template: Light, Midnight or one of the project's
 *    uploaded templates of that type. Only a template that is ready can be picked.
 * 2. The app draws the model version's Plotly charts in the plot sandbox and attaches the
 *    pictures (`chart-images.ts`, loaded with the renderer only when there is such a chart).
 *    The platform draws the Vega-Lite charts itself. A chart with no picture is a note in the
 *    file: that never stops the export.
 * 3. The export request waits for the file (`Prefer: wait`), then the dialog asks for the
 *    state until the report run is done.
 * 4. The Download button gets the file from the API and saves it under the export's file name.
 *    Below it, the dialog says how many charts are notes in the file and why.
 *
 * v0.24 (S2, S4): the dialog also shows the words of the report (`use-narrative.ts`). The
 * template writes them, and that is the default: the first screen shows the summary, and
 * "Export report" works as before. "Read and change the words" opens the plan step
 * (`narrative-editor.tsx`), where the person changes the words and can ask the assistant to
 * write them. The request carries a `narrative` only when the words are not the untouched
 * template's (`narrativeToSend`). When the words cannot be read at all, the export is the
 * request of v0.23.
 *
 * This module is a lazy chunk: `export-button.tsx` loads it when the dialog opens.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Download, FileDown, Pencil } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { newIdempotencyKey } from "@/api/client";
import { useProjectScope } from "@/api/queries";
import { ErrorNotice, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "@/components/ui/overlays";
import { saveBytes } from "@/lib/download";
import { formatBytes } from "@/lib/format";

import { blobBytes, fetchReportFile, fetchVersionPlots, REPORT_POLL_MS, rk, startReport, useReport, useReportTemplates } from "./api";
import { prepareChartImages } from "./chart-images";
import { NarrativeStep, WrittenBy } from "./narrative-editor";
import {
  countOf,
  FORMAT_LABEL,
  FORMAT_MIME,
  FORMATS,
  MAX_REPORT_CHARTS,
  TEMPLATE_STATE_LABEL,
  templateChoice,
  type ReportChartOutcome,
  type ReportExport,
  type ReportFormat,
  type ReportNarrative,
  type ReportTemplate,
} from "./types";
import { useReportWords, type ReportWords } from "./use-narrative";

export interface ExportReportDialogProps {
  modelId: string;
  version: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** How often the dialog asks for the state of the export (tests make it short). */
  pollMs?: number;
}

/** The templates every project has, for the time before the list arrives (or when it cannot). */
const BUILTIN_TEMPLATES: ReportTemplate[] = [
  { id: "light", name: "Light", builtin: true, formats: ["pptx", "pdf"], state: "ready", description: "Dark text on a light background." },
  { id: "midnight", name: "Midnight", builtin: true, formats: ["pptx", "pdf"], state: "ready", description: "Light text on a dark background." },
];

const CARD = "flex cursor-pointer items-start gap-3 rounded-xl border bg-card p-3 text-sm transition-colors has-[:checked]:border-foreground has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60";
const RADIO = "mt-0.5 size-4 shrink-0 accent-foreground";

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

/**
 * v0.24: the narrative left the chart out by choice (`reason: "left_out"`). It has no page in
 * the file, so it is not one of the charts of the report, and it is not a note with a problem.
 */
function leftOutByChoice(c: ReportChartOutcome): boolean {
  return (c.reason as string | null | undefined) === "left_out";
}

function ChartNotes({ report }: { report: ReportExport }) {
  const all: ReportChartOutcome[] = report.charts ?? [];
  const chosenOut = all.filter(leftOutByChoice);
  const charts = all.filter((c) => !leftOutByChoice(c));
  const notes = charts.filter((c) => !c.drawn);
  const leftOut = report.charts_left_out ?? 0;
  return (
    <div className="grid gap-2 text-sm">
      {chosenOut.length ? (
        <p data-testid="report-left-out" className="text-muted-foreground">
          {chosenOut.length === 1 ? "You left 1 chart out of the report: " : `You left ${chosenOut.length} charts out of the report: `}
          <span className="[overflow-wrap:anywhere]">{chosenOut.map((c) => c.title).join("; ")}</span>.
        </p>
      ) : null}
      {charts.length && !notes.length ? (
        <p className="text-muted-foreground">{charts.length === 1 ? "The 1 chart of the report is a picture in the file." : `The ${charts.length} charts of the report are pictures in the file.`}</p>
      ) : null}
      {notes.length ? (
        <div data-testid="report-notes" className="grid gap-2 rounded-xl border border-warning/40 bg-warning/8 p-3">
          <p className="font-medium">
            {notes.length} of the {countOf(charts.length, "chart")} {notes.length === 1 ? "is a note in the file, not a picture." : "are notes in the file, not pictures."}
          </p>
          <ul className="grid list-disc gap-1.5 pl-5">
            {notes.map((c) => (
              <li key={c.id}>
                <span className="font-medium [overflow-wrap:anywhere]">{c.title}</span>
                <span className="text-muted-foreground">: {c.message ?? "The platform gave no reason."}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {leftOut > 0 ? (
        <p className="text-muted-foreground">
          A report holds a maximum of {MAX_REPORT_CHARTS} charts. {countOf(leftOut, "chart")} of this model {leftOut === 1 ? "is" : "are"} not in the file.
        </p>
      ) : null}
    </div>
  );
}

/**
 * A failed export. The reason is `problem.detail`: one plain sentence the platform wrote, which
 * ends with what to do ("Export the report again."). The code is behind "Details".
 */
function FailedNotice({ report }: { report: ReportExport }) {
  const problem = report.problem ?? null;
  return (
    <div role="alert" className="grid gap-2 rounded-xl border border-destructive/35 bg-destructive/6 p-4 text-sm">
      <p className="font-semibold">The report was not made</p>
      <p data-testid="report-failed-reason">{problem?.detail ?? "The platform could not make the report. Export the report again."}</p>
      {problem ? (
        <details className="text-xs text-muted-foreground">
          <summary className="focus-ring w-fit cursor-pointer rounded-sm">Details</summary>
          <p className="mt-1.5 font-mono">{problem.code}</p>
        </details>
      ) : null}
    </div>
  );
}

/** The first screen's part about the words: who wrote them, the summary, and the way to the plan step. */
function WordsOfTheReport({ words, onOpenPlan }: { words: ReportWords; onOpenPlan: () => void }) {
  const narrative = words.current;
  const summary = narrative?.summary ?? [];
  return (
    <section data-testid="report-words" aria-label="The words of the report" className="grid gap-2">
      <h3 className="text-sm font-semibold">The words of the report</h3>
      {words.state === "loading" ? <p className="text-xs text-muted-foreground">The app loads the words of the report.</p> : null}
      {words.state === "unavailable" ? (
        <p className="text-xs text-muted-foreground">The app could not load the words of the report, so you cannot change them now. You can still export the report.</p>
      ) : null}
      {narrative ? (
        <div className="grid gap-2 rounded-xl border bg-card p-3">
          <WrittenBy narrative={narrative} edited={words.edited} />
          {summary.length ? (
            <ul aria-label="Summary of the report" className="grid list-disc gap-1 pl-5 text-sm">
              {summary.map((line, i) => (
                <li key={i} className="[overflow-wrap:anywhere]">
                  {line}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">The report has no summary.</p>
          )}
          <div>
            <Button variant="outline" size="sm" onClick={onOpenPlan}>
              <Pencil /> Read and change the words
            </Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}

export function ExportReportDialog({ modelId, version, open, onOpenChange, pollMs = REPORT_POLL_MS }: ExportReportDialogProps) {
  const s = useProjectScope();
  const qc = useQueryClient();
  const ids = useId();
  const templates = useReportTemplates(open);
  const [format, setFormat] = useState<ReportFormat>("pptx");
  const [picked, setPicked] = useState("light");
  const [reportId, setReportId] = useState<string | null>(null);
  const [drawing, setDrawing] = useState<{ done: number; total: number } | null>(null);
  const [step, setStep] = useState<"choices" | "words">("choices");
  const words = useReportWords(modelId, version, open);
  const abortRef = useRef<AbortController | null>(null);
  // Closing the dialog stops the pictures and the request (the report run itself goes on).
  useEffect(() => () => abortRef.current?.abort(), []);

  // A template whose file never arrived is not a template yet: the page for templates shows it.
  const options = (templates.data ?? BUILTIN_TEMPLATES).filter((t) => t.formats.includes(format) && t.state !== "uploading");
  const ready = options.filter((t) => t.state === "ready");
  const chosen = ready.find((t) => t.id === picked) ?? ready[0] ?? null;

  const changeFormat = (next: ReportFormat) => {
    setFormat(next);
    const still = (templates.data ?? BUILTIN_TEMPLATES).some((t) => t.id === picked && t.state === "ready" && t.formats.includes(next));
    if (!still) setPicked("light");
  };

  const start = useMutation({
    mutationFn: async ({ template, narrative }: { template: ReportTemplate; narrative: ReportNarrative | null }): Promise<ReportExport> => {
      abortRef.current?.abort();
      const abort = new AbortController();
      abortRef.current = abort;
      setDrawing(null);
      const images = await prepareChartImages({
        listPlots: () => fetchVersionPlots(s, modelId, version, abort.signal),
        openRenderer: async () => {
          const m = await import("./chart-renderer");
          return m.openChartRenderer({ load: m.modelPlotLoader(s, modelId, version) });
        },
        signal: abort.signal,
        onProgress: (done, total) => setDrawing({ done, total }),
      });
      if (abort.signal.aborted) throw new DOMException("The export stopped.", "AbortError");
      setDrawing(null);
      return startReport(
        s,
        modelId,
        version,
        { format, template: templateChoice(template), ...(images.length ? { images } : {}), ...(narrative ? { narrative } : {}) },
        { key: newIdempotencyKey(), signal: abort.signal },
      );
    },
    onSuccess: (r) => {
      qc.setQueryData(rk.report(s.key, r.id), r);
      setReportId(r.id);
    },
  });
  const report = useReport(reportId, pollMs);
  const r = report.data ?? null;

  const download = useMutation({
    mutationFn: async (rep: ReportExport) => {
      const blob = await fetchReportFile(s, rep.id);
      saveBytes(await blobBytes(blob), rep.filename, FORMAT_MIME[rep.format]);
    },
  });

  const reset = () => {
    setStep("choices");
    setReportId(null);
    setDrawing(null);
    start.reset();
    download.reset();
  };

  const working = start.isPending || r?.state === "running";
  // A text over its limit (the plan step marks it) stops the export: the server would refuse it.
  const wordProblems = words.problems?.count ?? 0;
  const canExport = Boolean(chosen) && wordProblems === 0;
  const exportNow = () => {
    if (chosen && canExport) start.mutate({ template: chosen, narrative: words.toSend });
  };
  const openPlan = () => {
    words.openPlan();
    setStep("words");
  };
  const choosing = !working && r?.state !== "ready" && r?.state !== "failed" && r?.state !== "expired";
  const picturesLeft = drawing && drawing.done < drawing.total ? drawing : null;

  let body: React.ReactNode;
  let footer: React.ReactNode;
  if (r?.state === "ready") {
    body = (
      <div className="grid gap-4">
        <div className="grid gap-1">
          <p className="font-semibold">The report is ready.</p>
          <p className="text-sm text-muted-foreground [overflow-wrap:anywhere]">
            {r.filename}
            {r.pages ? ` · ${countOf(r.pages, r.format === "pdf" ? "page" : "slide")}` : ""}
            {r.size_bytes ? ` · ${formatBytes(r.size_bytes)}` : ""}
          </p>
          {r.reused ? <p className="text-sm text-muted-foreground">This report was made before. Nothing ran again.</p> : null}
        </div>
        <div>
          <Button onClick={() => download.mutate(r)} disabled={download.isPending}>
            {download.isPending ? <Spinner /> : <Download />} Download the {FORMAT_LABEL[r.format]} file
          </Button>
        </div>
        {download.isError ? <ErrorNotice error={download.error} title="The app could not download the file" onRetry={() => download.mutate(r)} /> : null}
        <ChartNotes report={r} />
      </div>
    );
    footer = (
      <>
        <Button variant="ghost" onClick={reset}>
          Export a different report
        </Button>
        <Button variant="outline" onClick={() => onOpenChange(false)}>
          Close
        </Button>
      </>
    );
  } else if (r?.state === "failed" || r?.state === "expired") {
    body =
      r.state === "expired" ? (
        <p role="alert" className="rounded-xl border border-warning/40 bg-warning/8 p-4 text-sm">
          The platform does not keep this file any more. Export the report again.
        </p>
      ) : (
        <FailedNotice report={r} />
      );
    footer = (
      <>
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Close
        </Button>
        <Button onClick={reset}>Back to the choices</Button>
      </>
    );
  } else if (working) {
    body = (
      <div className="grid gap-3">
        <div role="status" className="flex items-start gap-3 rounded-xl border bg-card p-4 text-sm">
          <Spinner className="mt-0.5 shrink-0" />
          <div className="grid gap-1">
            {picturesLeft ? (
              <p className="font-medium">
                The app draws the interactive charts ({picturesLeft.done + 1} of {picturesLeft.total}).
              </p>
            ) : start.isPending && !drawing ? (
              <p className="font-medium">The app prepares the export.</p>
            ) : (
              <p className="font-medium">The platform makes the file. This can take about one minute.</p>
            )}
            <p className="text-muted-foreground">Keep this window open until the file is ready.</p>
          </div>
        </div>
        {report.isError ? <ErrorNotice error={report.error} title="The app could not read the state of the export" onRetry={() => void report.refetch()} /> : null}
      </div>
    );
    footer = (
      <Button variant="ghost" onClick={() => onOpenChange(false)}>
        Close
      </Button>
    );
  } else if (step === "words" && words.current) {
    body = (
      <div className="grid gap-4">
        <NarrativeStep words={words} onLeave={() => onOpenChange(false)} />
        {wordProblems > 0 ? (
          <p role="status" className="text-sm text-destructive">
            {wordProblems === 1 ? "1 text above needs a correction." : `${wordProblems} texts above need a correction.`} Correct {wordProblems === 1 ? "it" : "them"}, then export the report.
          </p>
        ) : null}
        {start.isError && !isAbort(start.error) ? <ErrorNotice error={start.error} title="The export did not start" /> : null}
      </div>
    );
    footer = (
      <>
        <Button variant="ghost" onClick={() => setStep("choices")}>
          Back to the choices
        </Button>
        <Button disabled={!canExport} onClick={exportNow}>
          <FileDown /> Export report
        </Button>
      </>
    );
  } else {
    body = (
      <div className="grid gap-5">
        <fieldset className="grid gap-2">
          <legend className="mb-2 text-sm font-semibold">File type</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {FORMATS.map((f) => (
              <label key={f} className={CARD}>
                <input type="radio" name={`${ids}-format`} className={RADIO} checked={format === f} onChange={() => changeFormat(f)} />
                <span className="font-medium">{FORMAT_LABEL[f]}</span>
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset className="grid gap-2">
          <legend className="mb-2 text-sm font-semibold">Template</legend>
          {options.map((t) => (
            <label key={t.id} className={CARD}>
              <input type="radio" name={`${ids}-template`} className={RADIO} checked={chosen?.id === t.id} disabled={t.state !== "ready"} onChange={() => setPicked(t.id)} />
              <span className="grid min-w-0 gap-0.5">
                <span className="font-medium [overflow-wrap:anywhere]">{t.name}</span>
                <span className="text-xs text-muted-foreground">
                  {t.builtin ? (t.description ?? "Built-in template") : "Template of your project"}
                  {t.state !== "ready" ? ` · ${TEMPLATE_STATE_LABEL[t.state]}` : ""}
                </span>
              </span>
            </label>
          ))}
          {templates.isPending ? <p className="text-xs text-muted-foreground">The app loads the templates of your project.</p> : null}
          {templates.isError ? <p className="text-xs text-muted-foreground">The app could not load the templates of your project. You can use the built-in templates.</p> : null}
          <p className="text-sm">
            <Link to="/library/report-templates" className="font-medium underline underline-offset-4" onClick={() => onOpenChange(false)}>
              Manage report templates
            </Link>
          </p>
        </fieldset>
        <WordsOfTheReport words={words} onOpenPlan={openPlan} />
        {wordProblems > 0 ? (
          <p role="status" className="text-sm text-destructive">
            Some of the words of the report need a correction. Select "Read and change the words" and correct them. Then export the report.
          </p>
        ) : null}
        {start.isError && !isAbort(start.error) ? <ErrorNotice error={start.error} title="The export did not start" /> : null}
      </div>
    );
    footer = (
      <>
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button disabled={!canExport} onClick={exportNow}>
          <FileDown /> Export report
        </Button>
      </>
    );
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="export-report-dialog" wide={choosing && step === "words" && Boolean(words.current)}>
        <DialogTitle>Export report</DialogTitle>
        <DialogDescription>
          {choosing && step === "words" && words.current
            ? "Read the words of the report and change what you want. Then export the report."
            : "Make a file with the results of this model version: the key numbers, the checks and the charts."}
        </DialogDescription>
        {body}
        <DialogFooter>{footer}</DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
