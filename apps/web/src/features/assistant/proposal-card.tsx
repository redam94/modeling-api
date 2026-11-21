/**
 * The confirmation card (v0.24, design section 3): an action the model proposed, shown to the
 * person before anything runs.
 *
 * What the card shows comes from the proposal only: the action and its target as the server
 * wrote them (`summary`), the settings of `summary`, and the simple fields of the `body` that
 * the server validated with the operation's own request. It never reads the model's answer
 * text, so words in an answer cannot change what the card says the action is.
 *
 * Nothing runs when the card renders. Start runs the operation one time; the card is then
 * used (also after a refusal, and after "Not now"). An operation this build does not know, a
 * proposal without valid ids, and an Expert-only action in a project locked to Guided mode
 * have no Start at all.
 */
import { useMutation } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Download } from "lucide-react";
import { useId, useRef, useState } from "react";

import { useProjectScope } from "@/api/queries";
import { ErrorNotice, ProblemNotice, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { blobBytes, fetchReportFile, useReport } from "@/features/reports/api";
import { FORMAT_MIME } from "@/features/reports/types";
import { saveBytes } from "@/lib/download";

import { bodyFields, operationInfo, proposalPath, specText } from "./operations";
import { CARD } from "./panel-copy";
import type { Proposal } from "./turns";
import { useProposalRunner, type Outcome, type OutcomeLink } from "./use-confirm";
import { useLive } from "./use-live";

type Phase = { at: "idle" } | { at: "running" } | { at: "done"; outcome: Outcome } | { at: "refused"; error: unknown } | { at: "dismissed" };

const LINK = "link text-sm";

function OutcomeLinkView({ link }: { link: OutcomeLink }) {
  switch (link.kind) {
    case "run":
      return (
        <Link to="/runs/$runId" params={{ runId: link.runId }} className={LINK}>
          {link.label}
        </Link>
      );
    case "workflow-run":
      return (
        <Link to="/workflow-runs/$runId" params={{ runId: link.runId }} className={LINK}>
          {link.label}
        </Link>
      );
    case "spec":
      return (
        <Link to="/build/$specId" params={{ specId: link.specId }} className={LINK}>
          {link.label}
        </Link>
      );
    case "guided-analysis":
      return (
        <Link to="/guided/$specId" params={{ specId: link.specId }} className={LINK}>
          {link.label}
        </Link>
      );
    case "model-explorer":
      return (
        <Link to="/models/$modelId/versions/$version/explore" params={{ modelId: link.modelId, version: link.version }} search={{ run: link.runId }} className={LINK}>
          {link.label}
        </Link>
      );
    case "data-explorer":
      return (
        <Link to="/datasets/$datasetId/versions/$version/explore" params={{ datasetId: link.datasetId, version: link.version }} search={{ run: link.runId }} className={LINK}>
          {link.label}
        </Link>
      );
  }
}

/** The file of a report export: a Download button when the report run made it. */
function ReportFile({ reportId }: { reportId: string }) {
  const scope = useProjectScope();
  const report = useReport(reportId);
  const download = useMutation({
    mutationFn: async () => {
      const r = report.data;
      if (!r) return;
      saveBytes(await blobBytes(await fetchReportFile(scope, r.id)), r.filename, FORMAT_MIME[r.format]);
    },
  });
  const r = report.data;
  if (!r || r.state === "running") {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Spinner className="size-3" /> The report is not ready yet.
      </p>
    );
  }
  if (r.state === "ready") {
    return (
      <div className="grid gap-2">
        <div>
          <Button size="sm" variant="outline" disabled={download.isPending} onClick={() => download.mutate()}>
            <Download /> Download the report
          </Button>
        </div>
        {download.isError ? <ErrorNotice error={download.error} title="The app could not download the report" /> : null}
      </div>
    );
  }
  return r.problem ? <ProblemNotice problem={r.problem} title="The app could not make the report" /> : <p className="text-sm text-muted-foreground">The report is not available now.</p>;
}

export function ProposalCard({ proposal, locked }: { proposal: Proposal; locked: boolean }) {
  const [phase, setPhase] = useState<Phase>({ at: "idle" });
  const titleId = useId();
  const live = useLive();
  const info = operationInfo(proposal.operation_id);
  const path = proposalPath(proposal);
  const run = useProposalRunner(path?.workflow_id ?? "");
  const blocked = !info ? CARD.unknown : !path ? CARD.notReady : locked && !info.guided ? CARD.locked : null;
  const summary = proposal.summary;
  const fields = bodyFields(proposal);
  const yaml = specText(proposal);

  /** The card was used. A ref, so two clicks in one moment (before the next render) are still one use. */
  const used = useRef(false);
  const start = () => {
    if (used.current || blocked) return;
    used.current = true;
    setPhase({ at: "running" });
    run(proposal).then(
      (outcome) => {
        if (live.current) setPhase({ at: "done", outcome });
      },
      (error: unknown) => {
        if (live.current) setPhase({ at: "refused", error });
      },
    );
  };

  return (
    <section data-testid="proposal-card" data-proposal={proposal.id} data-state={phase.at} aria-labelledby={titleId} className="grid gap-3 rounded-2xl border bg-card p-4 text-sm">
      <div className="grid gap-0.5">
        <p className="text-xs font-medium text-muted-foreground">The assistant proposes</p>
        <h3 id={titleId} className="font-semibold tracking-tight [overflow-wrap:anywhere]">
          {summary.action}
        </h3>
        <p className="text-muted-foreground [overflow-wrap:anywhere]" data-testid="proposal-target">
          {summary.target}
        </p>
      </div>
      {(summary.settings ?? []).length || fields.length ? (
        <dl data-testid="proposal-settings" className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
          {(summary.settings ?? []).map((s, i) => (
            <div key={`s${i}`} className="contents">
              <dt className="text-muted-foreground">{s.label}</dt>
              <dd className="[overflow-wrap:anywhere]">{s.value}</dd>
            </div>
          ))}
          {fields.map((f) => (
            <div key={f.key} className="contents">
              <dt className="text-muted-foreground">{f.label}</dt>
              <dd className="[overflow-wrap:anywhere]">{f.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {yaml ? (
        <details>
          <summary className="focus-ring w-fit cursor-pointer rounded-sm text-xs text-muted-foreground">The spec that the app saves ({yaml.split("\n").length} lines)</summary>
          <pre className="mt-2 max-h-56 overflow-auto rounded-lg bg-muted p-3 font-mono text-xs whitespace-pre-wrap">{yaml}</pre>
        </details>
      ) : null}

      {blocked ? (
        <p data-testid="proposal-blocked" className="text-muted-foreground">
          {blocked}
        </p>
      ) : phase.at === "idle" || phase.at === "running" ? (
        <div className="grid gap-2">
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={phase.at === "running"} onClick={start}>
              {phase.at === "running" ? <Spinner className="size-3" /> : null} {CARD.start}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={phase.at === "running"}
              onClick={() => {
                if (used.current) return;
                used.current = true;
                setPhase({ at: "dismissed" });
              }}
            >
              {CARD.notNow}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground" role={phase.at === "running" ? "status" : undefined}>
            {phase.at === "running" ? CARD.running : CARD.nothingRan}
          </p>
        </div>
      ) : phase.at === "dismissed" ? (
        <p className="text-muted-foreground">{CARD.dismissed}</p>
      ) : phase.at === "refused" ? (
        <div className="grid gap-2" data-testid="proposal-refused">
          <ErrorNotice error={phase.error} />
          <p className="text-xs text-muted-foreground">{CARD.refused}</p>
        </div>
      ) : (
        <div className="grid gap-2" data-testid="proposal-outcome" role="status">
          <p className="font-medium [overflow-wrap:anywhere]">{phase.outcome.text}</p>
          <ul className="flex flex-wrap gap-x-4 gap-y-1">
            {phase.outcome.links.map((l) => (
              <li key={`${l.kind}:${l.label}`}>
                <OutcomeLinkView link={l} />
              </li>
            ))}
          </ul>
          {phase.outcome.reportId ? <ReportFile reportId={phase.outcome.reportId} /> : null}
          {phase.outcome.problem ? <ErrorNotice error={phase.outcome.problem} /> : null}
        </div>
      )}
    </section>
  );
}
