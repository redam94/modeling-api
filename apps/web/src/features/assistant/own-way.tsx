/**
 * Each task's own way, with no model (v0.24, S2): what the panel shows when the assistant
 * cannot answer, and what it offers beside an answer.
 *
 * - Explain: the app's plain words for the problem of a run (`explainProblem`), the checks of
 *   a model that did not pass with what to do (the scorecard's suggested actions), the
 *   glossary entry of a name, or the page that explains the thing.
 * - Choose a model: Help me choose.
 * - Set up an analysis: Guided.
 * - Write a report: the export dialog, where the template writes the words.
 *
 * Everything here reads the app's own data with the person's own requests. Nothing here asks
 * the model, and every link is one of the app's routes.
 */
import { Link } from "@tanstack/react-router";
import { lazy, Suspense, useState } from "react";

import { useModelVersion, useRun, useSpec } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { termFor, type ModelTerm } from "@/features/models/terms";
import { GLOSSARY } from "@/lib/glossary";
import { explainProblem } from "@/lib/problems";
import { isTerminal } from "@/lib/run-state";
import type { PageContext } from "@/stores/assistant-context";

import type { AssistantTask } from "./copy";

/** The export dialog (its own lazy chunk): the one place where the words of a report are edited. */
const ExportReportDialog = lazy(() => import("@/features/reports/export-dialog").then((m) => ({ default: m.ExportReportDialog })));

const LINK = "link w-fit text-sm";
const BOX = "grid gap-2 rounded-xl border bg-card p-3 text-sm";

/**
 * The app's definition of a name: a metric or check name of the model pages, or a word of a
 * dashboard. `null` when the app has none (the name is then not shown as help).
 */
export function termEntry(key: string | null | undefined): ModelTerm | null {
  const k = (key ?? "").trim().toLowerCase();
  if (!k) return null;
  const own = termFor(k);
  if (own) return own;
  if (!Object.prototype.hasOwnProperty.call(GLOSSARY, k)) return null;
  const label = k.replace(/_/g, " ");
  return { label: label.charAt(0).toUpperCase() + label.slice(1), text: GLOSSARY[k as keyof typeof GLOSSARY] };
}

function RunOwnWay({ runId, locked }: { runId: string; locked: boolean }) {
  const run = useRun(runId, { poll: false });
  const r = run.data;
  const words = r?.problem ? explainProblem(r.problem) : null;
  return (
    <div className={BOX} data-testid="own-way-run">
      {words ? (
        <>
          <p className="font-semibold">{words.title}</p>
          <p className="text-muted-foreground">{words.message}</p>
          <p>{words.next}</p>
        </>
      ) : r && !isTerminal(r.state) ? (
        <p>This run is not finished yet. Its page shows its progress.</p>
      ) : r ? (
        <p>This run ended without a problem. Its page shows what it made.</p>
      ) : (
        <p>The page of the run says what happened and what to do next.</p>
      )}
      {locked ? null : (
        <Link to="/runs/$runId" params={{ runId }} className={LINK}>
          Open the run
        </Link>
      )}
    </div>
  );
}

function ModelOwnWay({ modelId, version, locked }: { modelId: string; version: number | undefined; locked: boolean }) {
  const mv = useModelVersion(modelId, version);
  const items = (mv.data?.scorecard?.items ?? []).filter((i) => i.status !== "pass");
  return (
    <div className={BOX} data-testid="own-way-model">
      {items.length ? (
        <>
          <p className="font-semibold">{items.length === 1 ? "1 check of this model did not pass" : `${items.length} checks of this model did not pass`}</p>
          <ul className="grid gap-2">
            {items.slice(0, 6).map((i) => (
              <li key={i.code} className="grid gap-0.5">
                <span className="font-medium">{i.title}</span>
                <span className="text-muted-foreground">{i.message_plain}</span>
                {i.suggested_action ? <span>{i.suggested_action}</span> : null}
              </li>
            ))}
          </ul>
        </>
      ) : mv.data?.scorecard ? (
        <p>All the checks of this model passed. The scorecard shows each check and its value.</p>
      ) : (
        <p>The page of the model shows its checks, its numbers and its charts. The help beside each name says what the name means.</p>
      )}
      {locked ? null : version !== undefined ? (
        <Link to="/models/$modelId/versions/$version" params={{ modelId, version: String(version) }} className={LINK}>
          Open the scorecard
        </Link>
      ) : (
        <Link to="/models/$modelId" params={{ modelId }} className={LINK}>
          Open the model
        </Link>
      )}
    </div>
  );
}

function SpecOwnWay({ specId, locked, guided }: { specId: string; locked: boolean; guided: boolean }) {
  const spec = useSpec(specId);
  const problems = (spec.data?.latest?.issues ?? []).filter((i) => (i.severity ?? "error") === "error").length;
  return (
    <div className={BOX} data-testid="own-way-spec">
      <p>
        {problems
          ? `The app found ${problems === 1 ? "1 problem" : `${problems} problems`} in this spec. Its page lists each problem in plain words, with what to do.`
          : "The page of this spec checks it while you work and lists each problem in plain words, with what to do."}
      </p>
      {guided || locked ? (
        <Link to="/guided/$specId" params={{ specId }} className={LINK}>
          Open the analysis in Guided
        </Link>
      ) : (
        <Link to="/build/$specId" params={{ specId }} className={LINK}>
          Open the spec
        </Link>
      )}
    </div>
  );
}

function DatasetOwnWay({ datasetId, version, locked }: { datasetId: string; version: number | undefined; locked: boolean }) {
  return (
    <div className={BOX} data-testid="own-way-dataset">
      <p>The Data Explorer shows what is in the data: each column, missing values, unusual values and how the columns move together.</p>
      {locked ? null : version !== undefined ? (
        <Link to="/datasets/$datasetId/versions/$version/explore" params={{ datasetId, version: String(version) }} className={LINK}>
          Open the Data Explorer
        </Link>
      ) : (
        <Link to="/datasets/$datasetId" params={{ datasetId }} className={LINK}>
          Open the dataset
        </Link>
      )}
    </div>
  );
}

/** The app's own explanation of a name, or of what the page shows. */
export function ExplainOwnWay({ context, term, locked, guided }: { context: PageContext | null; term: string | null; locked: boolean; guided: boolean }) {
  const entry = termEntry(term);
  return (
    <div className="grid gap-2" data-testid="own-way-explain">
      {entry ? (
        <div className={BOX} data-testid="own-way-term">
          <p className="font-semibold">{entry.label}</p>
          <p>{entry.text}</p>
        </div>
      ) : null}
      {context?.kind === "run" ? <RunOwnWay runId={context.id} locked={locked} /> : null}
      {context?.kind === "model" ? <ModelOwnWay modelId={context.id} version={context.version} locked={locked} /> : null}
      {context?.kind === "spec" ? <SpecOwnWay specId={context.id} locked={locked} guided={guided} /> : null}
      {context?.kind === "dataset" ? <DatasetOwnWay datasetId={context.id} version={context.version} locked={locked} /> : null}
      {!entry && !["run", "model", "spec", "dataset"].includes(context?.kind ?? "") ? (
        <div className={BOX}>
          <p>Open a model, a run or a dataset. The page says what happened in plain words, and the help beside each name says what the name means.</p>
          {locked ? (
            <Link to="/guided" className={LINK}>
              Open Guided
            </Link>
          ) : (
            <Link to="/models" className={LINK}>
              Open the models
            </Link>
          )}
        </div>
      ) : null}
    </div>
  );
}

/**
 * "Write the words of the report": opens the export dialog of the model version. The dialog
 * shows the words (the template writes them, or the assistant when the person asks there) and
 * is the one place where they are changed. Opening it exports nothing.
 */
export function ReportEntry({ context, label = "Write the words of the report" }: { context: PageContext | null; label?: string }) {
  const [open, setOpen] = useState(false);
  if (context?.kind !== "model") {
    return (
      <div className={BOX} data-testid="own-way-report">
        <p>A report is about one version of a model. Open a model version, then select this task again.</p>
        <Link to="/models" className={LINK}>
          Open the models
        </Link>
      </div>
    );
  }
  if (context.version === undefined) {
    return (
      <div className={BOX} data-testid="own-way-report">
        <p>A report is about one version of a model. Open a version of this model, then select this task again.</p>
        <Link to="/models/$modelId" params={{ modelId: context.id }} className={LINK}>
          Open the versions of this model
        </Link>
      </div>
    );
  }
  return (
    <div className="grid gap-2" data-testid="own-way-report">
      <div>
        <Button size="sm" onClick={() => setOpen(true)}>
          {label}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">This opens the export of the report. There you select "Read and change the words". Nothing is exported until you select Export report.</p>
      {open ? (
        <Suspense fallback={null}>
          <ExportReportDialog modelId={context.id} version={context.version} open onOpenChange={setOpen} />
        </Suspense>
      ) : null}
    </div>
  );
}

/** The one-click way of a task that needs no model. */
export function OwnWay({ task, context, term, locked, guided }: { task: AssistantTask; context: PageContext | null; term: string | null; locked: boolean; guided: boolean }) {
  switch (task) {
    case "explain":
      return <ExplainOwnWay context={context} term={term} locked={locked} guided={guided} />;
    case "choose_model":
      return (
        <div className={BOX} data-testid="own-way-choose">
          <p>Help me choose asks what you want to know and what data you have. Then it ranks the models and analyses that fit, with the reasons.</p>
          <Button asChild size="sm" className="w-fit">
            <Link to="/choose">Open Help me choose</Link>
          </Button>
        </div>
      );
    case "setup_analysis":
      return (
        <div className={BOX} data-testid="own-way-setup">
          <p>Guided asks what each column of your data contains. Then it sets up the analysis and fits the model.</p>
          <Button asChild size="sm" className="w-fit">
            <Link to="/guided">Start in Guided</Link>
          </Button>
        </div>
      );
    case "report_plan":
      return <ReportEntry context={context} label="Open the words of the report" />;
  }
}
