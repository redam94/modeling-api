/**
 * The words of the report in the Export report dialog (v0.24, S2 and S4): the narrative the
 * template writes (always there, and the default), the one the assistant writes when the
 * person asks for it, and the person's own changes.
 *
 * Nothing here is needed to export: while the template's narrative is loading or cannot be
 * read (an older server, an error), {@link ReportWords.toSend} is `null` and the export is
 * the request of v0.23. No key, the assistant turned off, a project that sends nothing and a
 * model answer that failed all end the same way: the template's words stay, with one sentence
 * that says why.
 */
import { useMutation } from "@tanstack/react-query";
import { useCallback, useMemo, useState } from "react";

import { useProjectScope } from "@/api/queries";
import { useAssistantAvailability } from "@/features/assistant/api";
import { taskFallback, type AssistantFallbackKind } from "@/features/assistant/copy";

import { planNarrative, useTemplateNarrative, useVersionPlots } from "./api";
import { reportCharts } from "./chart-images";
import { draftOf, draftProblems, narrativeOf, narrativeToSend, sameJson, type DraftProblems, type NarrativeDraft } from "./narrative";
import type { ReportNarrative } from "./types";

export interface ReportWords {
  /** The template's narrative: on its way, here, or not readable (the export still works). */
  state: "loading" | "ready" | "unavailable";
  /** What the dialog shows now (`null` until the template's narrative is here). */
  current: ReportNarrative | null;
  /** The narrative of the export request, or `null` to send none. */
  toSend: ReportNarrative | null;
  /** The rows of the plan step (`null` until the narrative and the charts are here). */
  draft: NarrativeDraft | null;
  problems: DraftProblems | null;
  /** The person changed a text, the order or a "leave out". */
  edited: boolean;
  /** The words are not the untouched template's (so "Start again from the template" does something). */
  changed: boolean;
  /** Why the assistant cannot write the words now, when the app knows before asking. */
  blocked: AssistantFallbackKind | null;
  /** Why the assistant's last answer was the template's. */
  fellBack: AssistantFallbackKind | null;
  asking: boolean;
  askError: unknown;
  title: (chartId: string) => string;
  change: (next: NarrativeDraft) => void;
  /** Ask the assistant for a narrative for a business reader. */
  ask: () => void;
  startAgain: () => void;
  /** The plan step opened: load the charts' titles and the assistant's state. */
  openPlan: () => void;
}

export function useReportWords(modelId: string, version: number, open: boolean): ReportWords {
  const s = useProjectScope();
  const template = useTemplateNarrative(modelId, version, open);
  const [planOpen, setPlanOpen] = useState(false);
  const plots = useVersionPlots(modelId, version, open && planOpen);
  const availability = useAssistantAvailability(open && planOpen);
  /** The assistant's narrative, once it wrote one. */
  const [written, setWritten] = useState<ReportNarrative | null>(null);
  const [edits, setEdits] = useState<NarrativeDraft | null>(null);
  const [fellBack, setFellBack] = useState<AssistantFallbackKind | null>(null);

  const templateNarrative = template.data?.narrative ?? null;
  const base = written ?? templateNarrative;
  const charts = useMemo(() => (plots.data ? reportCharts(plots.data) : []), [plots.data]);
  const initial = useMemo(() => (base ? draftOf(base, charts.map((c) => c.id)) : null), [base, charts]);
  // The rows are complete only when the charts are here (or will not come): no edit starts before.
  const chartsSettled = !planOpen || !plots.isPending;
  const draft = initial && chartsSettled ? (edits ?? initial) : null;
  const edited = edits !== null && initial !== null && !sameJson(edits, initial);
  const current = useMemo(() => (base && edited && edits ? narrativeOf(edits, base) : base), [base, edited, edits]);
  const problems = useMemo(() => (draft ? draftProblems(draft) : null), [draft]);

  const ask = useMutation({
    mutationFn: () => planNarrative(s, modelId, version, { audience: "business", use_assistant: true }),
    onSuccess: (plan) => {
      if (plan.fallback || plan.narrative.source !== "assistant") {
        // The template wrote it: the words on the page (and the person's changes) stay.
        setFellBack(plan.fallback?.kind ?? "model_error");
        return;
      }
      setWritten(plan.narrative);
      setEdits(null);
      setFellBack(null);
    },
  });

  const titles = useMemo(() => new Map(charts.map((c) => [c.id, c.title])), [charts]);
  const title = useCallback((id: string) => titles.get(id) ?? id, [titles]);
  const { reset: resetAsk, mutate: askNow } = ask;
  const startAgain = useCallback(() => {
    setWritten(null);
    setEdits(null);
    setFellBack(null);
    resetAsk();
  }, [resetAsk]);

  return {
    state: template.data ? "ready" : template.isError ? "unavailable" : "loading",
    current,
    toSend: narrativeToSend(current, templateNarrative),
    draft,
    problems,
    edited,
    changed: written !== null || edited,
    blocked: taskFallback(availability.data, "report_plan"),
    fellBack,
    asking: ask.isPending,
    askError: ask.isError ? ask.error : null,
    title,
    change: setEdits,
    ask: useCallback(() => askNow(), [askNow]),
    startAgain,
    openPlan: useCallback(() => setPlanOpen(true), []),
  };
}
