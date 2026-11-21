/**
 * Step 4, "Fit the model": start the fit and follow it in plain words (live over SSE): what is
 * happening now, about how long is left, and a way to stop it.
 */
import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { ArrowRight, Check, CircleStop, Play, RotateCcw } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { can } from "@/api/access";
import { newIdempotencyKey } from "@/api/client";
import { qk, useCancelRun, useCreateRun, useProjectScope, useRun } from "@/api/queries";
import type { Run } from "@/api/types";
import { ErrorNotice, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent, Progress } from "@/components/ui/primitives";
import { useGrants } from "@/features/auth/workspace";
import { useRunEvents } from "@/hooks/use-run-events";
import { adviseProblem, explainProblem } from "@/lib/problems";
import { formatMicros } from "@/lib/cost";
import { emitOnboarding } from "@/lib/onboarding-events";
import { isTerminal } from "@/lib/run-state";
import { cn } from "@/lib/utils";

import { StepActions } from "../frame";
import { etaText, PHASE_ORDER, phaseSlot, phaseText, stateText } from "../plain";
import { GUIDED_LABEL } from "../session";
import type { GuidedSession } from "../use-session";
import { IngestStatus } from "./data-summary";

function PhaseChecklist({ phase, done }: { phase: string | null; done: boolean }) {
  const slot = done ? PHASE_ORDER.length : phaseSlot(phase);
  return (
    <ol className="grid gap-2 sm:grid-cols-2" aria-label="What happens during the fit" data-tour="guided.run.chains">
      {PHASE_ORDER.map((p, i) => {
        const state = i < slot ? "done" : i === slot ? "now" : "later";
        return (
          <li key={p} className={cn("flex items-center gap-2 text-sm", state === "later" && "text-muted-foreground")}>
            <span
              aria-hidden
              className={cn(
                "flex size-5 shrink-0 items-center justify-center rounded-full border",
                state === "done" && "border-success/40 bg-success/12 text-success",
                state === "now" && "border-primary text-primary",
              )}
            >
              {state === "done" ? <Check className="size-3" /> : state === "now" ? <Spinner className="size-3" /> : null}
            </span>
            <span>
              {phaseText(p).title}
              <span className="sr-only">{state === "done" ? " (done)" : state === "now" ? " (in progress)" : ""}</span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/**
 * v0.23: why a fit did not finish and what to do next, in plain words. The server's code, title
 * and detail are behind "Details" (the run page, one link below, has the rest).
 */
function FitProblem({ run }: { run: Run }) {
  const problem = run.problem;
  if (!problem) {
    return (
      <p className="max-w-[60ch] text-sm text-muted-foreground">
        {run.state === "cancelled" ? "The fit was cancelled before it finished. Start it again when you are ready." : "You can start it again."}
      </p>
    );
  }
  // sign-in, permission, rate and quota problems keep their fuller advice
  const advice = adviseProblem(problem);
  // the step shows no list of items: they are in Details, and the next step says so
  const words = explainProblem({ code: problem.code });
  const next = advice ? (advice.steps[0] ?? null) : words.next;
  return (
    <div data-testid="fit-problem" className="grid max-w-[60ch] gap-1 text-sm">
      <p className="text-muted-foreground">{advice ? `${advice.title}. ${advice.message}` : words.message}</p>
      {next ? <p>{next}</p> : null}
      <details className="text-xs text-muted-foreground">
        <summary className="focus-ring w-fit cursor-pointer rounded-sm">Details</summary>
        <div className="mt-1 grid gap-1">
          <p className="font-mono">{problem.code}</p>
          <p>{problem.title}</p>
          {problem.detail ? <p className="[overflow-wrap:anywhere]">{problem.detail}</p> : null}
          {(problem.errors ?? []).map((issue, i) => (
            <p key={`${issue.code}-${issue.pointer ?? ""}-${i}`} className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-mono font-semibold">{issue.code}</span>
              {issue.pointer ? <span className="font-mono [overflow-wrap:anywhere]">{issue.pointer}</span> : null}
              <span>{issue.message}</span>
            </p>
          ))}
        </div>
      </details>
    </div>
  );
}

function LiveRun({ run, session }: { run: Run; session: GuidedSession }) {
  const live = useRun(run.id);
  const current = live.data ?? run;
  const stream = useRunEvents(current);
  const cancel = useCancelRun();
  const grants = useGrants();
  const navigate = useNavigate();
  const p = stream.progress ?? current.progress ?? null;
  const terminal = isTerminal(current.state);
  const text = phaseText(p?.phase);
  const eta = etaText(p?.eta_seconds);
  const succeeded = current.state === "succeeded" ? current.id : null;
  useEffect(() => {
    // v0.18 D25: a finished fit ticks "Fit a model" (the sample's fit counts too).
    if (succeeded) emitOnboarding("fit_succeeded", { run: succeeded, source: "guided" });
  }, [succeeded]);

  if (current.state === "succeeded") {
    return (
      <Card data-tour="guided.run.progress">
        <CardContent className="grid gap-4 pt-5">
          <div className="flex items-start gap-3">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-success/12 text-success">
              <Check aria-hidden className="size-5" />
            </span>
            <div className="grid gap-1">
              <h2 className="text-[17px] font-semibold tracking-tight">Your model is ready</h2>
              <p className="text-sm text-muted-foreground">
                It learned from your data. Then it did a test on the weeks that it held back.
                {current.cost?.amount_micros != null ? ` This fit cost ${formatMicros(current.cost.amount_micros, current.cost.currency)}.` : ""}
              </p>
            </div>
          </div>
          <PhaseChecklist phase={null} done />
          <Button className="justify-self-start" onClick={() => void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: "report" } })}>
            See the results <ArrowRight />
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card data-tour="guided.run.progress">
      <CardContent className="grid gap-5 pt-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="grid gap-1" aria-live="polite">
            <p className="text-xs font-medium text-muted-foreground">{stateText(current.state, p !== null)}</p>
            <h2 className="text-[17px] font-semibold tracking-tight">{terminal ? (current.state === "cancelled" ? "The fit was stopped" : "The fit did not finish") : text.title}</h2>
            {terminal ? <FitProblem run={current} /> : <p className="max-w-[60ch] text-sm text-muted-foreground">{text.body}</p>}
          </div>
          {!terminal ? (
            <Button variant="outline" size="sm" disabled={current.state === "cancelling" || cancel.isPending || !can(grants, "cancel", "run")} onClick={() => cancel.mutate(current.id)}>
              <CircleStop /> {current.state === "cancelling" ? "Stopping…" : "Cancel"}
            </Button>
          ) : null}
        </div>
        {!terminal ? (
          <div className="grid gap-1.5">
            <Progress value={p?.fraction ?? null} label="Fit progress" className="h-2" />
            <p className="flex justify-between text-xs text-muted-foreground tabular">
              <span>{p?.fraction != null ? `${Math.round(p.fraction * 100)}% done` : "The fit starts…"}</span>
              <span>{eta ?? ""}</span>
            </p>
          </div>
        ) : null}
        {!terminal ? <PhaseChecklist phase={p?.phase ?? null} done={false} /> : null}
        <p className="text-xs text-muted-foreground">
          You can leave this page. The fit continues. When you come back, this step shows the progress.{" "}
          <Link to="/runs/$runId" params={{ runId: current.id }} className="underline underline-offset-2 hover:text-foreground">
            Technical details
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}

export function RunStep({ session }: { session: GuidedSession }) {
  const create = useCreateRun();
  const qc = useQueryClient();
  const scope = useProjectScope();
  const grants = useGrants();
  const navigate = useNavigate();
  const key = useRef(newIdempotencyKey());
  const [error, setError] = useState<unknown>(null);
  const [started, setStarted] = useState<Run | null>(null);
  const run = started ?? session.currentFit;
  const dataReady = session.datasetVersion?.status === "ready";
  const canRun = can(grants, "create", "run");
  const finished = run && isTerminal(run.state) && run.state !== "succeeded";

  const start = async () => {
    setError(null);
    try {
      const r = await create.mutateAsync({
        key: key.current,
        body: { kind: "fit", spec_id: session.spec.id, revision: session.latest.revision, labels: { [GUIDED_LABEL]: session.template.id } },
      });
      key.current = newIdempotencyKey();
      setStarted(r);
      await qc.invalidateQueries({ queryKey: qk.runLists(scope.key) });
    } catch (e) {
      setError(e);
    }
  };

  return (
    <div className="grid gap-5">
      {!dataReady ? <IngestStatus version={session.datasetVersion} compact /> : null}
      {run ? <LiveRun key={run.id} run={run} session={session} /> : null}
      {!run || finished ? (
        <Card>
          <CardContent className="grid gap-3 pt-5">
            <h2 className="text-lg font-semibold tracking-tight">{run ? "Try again" : "Ready to start"}</h2>
            <p className="max-w-[62ch] text-sm text-muted-foreground">
              The fit runs in a secure sandbox. It usually takes a few minutes. First, the model learns without the latest weeks. This measures how well it forecasts. Then the model learns again from all the data.
              {session.lastGoodFit && session.lastGoodFit.spec_revision !== session.latest.revision ? " Your earlier results stay available until the new fit is complete." : ""}
            </p>
            <div className="flex flex-wrap items-center gap-3">
              <Button onClick={() => void start()} disabled={!dataReady || create.isPending || !canRun}>
                {create.isPending ? <Spinner /> : run ? <RotateCcw /> : <Play />} {run ? "Fit again" : "Fit the model"}
              </Button>
              {!canRun ? <span className="text-xs text-muted-foreground">You need the runner role to start a fit.</span> : null}
            </div>
            {/* v0.23: a refused start in plain words (the server's text is behind Details) */}
            {error ? <ErrorNotice error={error} /> : null}
          </CardContent>
        </Card>
      ) : null}
      <StepActions>
        <Button variant="ghost" onClick={() => void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: session.template.tasks?.includes("business_priors") ? "priors" : "data" } })}>
          Back
        </Button>
        {session.lastGoodFit ? (
          <Button variant="outline" onClick={() => void navigate({ to: "/guided/$specId/$step", params: { specId: session.spec.id, step: "report" } })}>
            {session.lastGoodFit.spec_revision === session.latest.revision ? "Results" : "Earlier results"} <ArrowRight />
          </Button>
        ) : null}
      </StepActions>
    </div>
  );
}
