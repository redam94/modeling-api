/**
 * The next steps of an explanation (`mapi_spec.assistant.AssistantNextStep`), as places and
 * actions the app already has. A next step is a word from a fixed list, never a URL and never
 * free text: this table is the only way one becomes a link. A value the table does not know,
 * or one that has nowhere to go on this page, gives `null` and is not shown.
 *
 * Every entry only moves the person or opens a dialog. None of them saves, fits or exports.
 */
import type { PageContext } from "@/stores/assistant-context";

export type NextTarget =
  | { kind: "guided"; label: string }
  | { kind: "guided-analysis"; specId: string; label: string }
  | { kind: "choose"; label: string }
  | { kind: "datasets"; label: string }
  | { kind: "dataset"; datasetId: string; label: string }
  | { kind: "spec"; specId: string; label: string }
  | { kind: "run"; runId: string; label: string }
  | { kind: "model"; modelId: string; label: string }
  | { kind: "model-version"; modelId: string; version: string; label: string }
  | { kind: "model-explorer"; modelId: string; version: string; label: string }
  | { kind: "data-explorer"; datasetId: string; version: string; label: string }
  | { kind: "members"; label: string }
  /** Opens the export dialog of a model version (the person still chooses and starts there). */
  | { kind: "report"; modelId: string; version: number; label: string }
  /** Opens the app's search, which also finds the guides. */
  | { kind: "search"; label: string };

export interface NextOptions {
  /** The person works in Guided mode. */
  guided: boolean;
  /** The project is locked to Guided mode for this person: no Expert page is offered. */
  locked: boolean;
}

const versioned = (c: PageContext | null, kind: PageContext["kind"]): c is PageContext & { version: number } => c?.kind === kind && typeof c.version === "number";

/** Where `step` leads from a page that shows `context`, or `null` when it leads nowhere here. */
export function nextTarget(step: string, context: PageContext | null, opts: NextOptions): NextTarget | null {
  const expert = !opts.locked;
  switch (step) {
    case "open_guided":
      return { kind: "guided", label: "Start in Guided" };
    case "help_me_choose":
      return { kind: "choose", label: "Open Help me choose" };
    case "check_data":
      if (!expert) return null;
      return context?.kind === "dataset" ? { kind: "dataset", datasetId: context.id, label: "Check the data" } : { kind: "datasets", label: "Check the data" };
    case "add_data":
      return expert ? { kind: "datasets", label: "Add data" } : { kind: "guided", label: "Add data in Guided" };
    case "fix_spec":
      return expert && context?.kind === "spec" ? { kind: "spec", specId: context.id, label: "Open the spec to correct it" } : null;
    case "fit_again":
      if (context?.kind === "spec") {
        return opts.guided || opts.locked ? { kind: "guided-analysis", specId: context.id, label: "Go to the fit step" } : { kind: "spec", specId: context.id, label: "Open the spec to fit it again" };
      }
      return expert && context?.kind === "run" ? { kind: "run", runId: context.id, label: "Open the run to start it again" } : null;
    case "open_scorecard":
      if (!expert || context?.kind !== "model") return null;
      return versioned(context, "model") ? { kind: "model-version", modelId: context.id, version: String(context.version), label: "Open the scorecard" } : { kind: "model", modelId: context.id, label: "Open the model" };
    case "open_explorer":
      if (!expert) return null;
      if (versioned(context, "model")) return { kind: "model-explorer", modelId: context.id, version: String(context.version), label: "Open the Model Explorer" };
      if (versioned(context, "dataset")) return { kind: "data-explorer", datasetId: context.id, version: String(context.version), label: "Open the Data Explorer" };
      return null;
    case "export_report":
      return versioned(context, "model") ? { kind: "report", modelId: context.id, version: context.version, label: "Export a report" } : null;
    case "ask_admin":
      return { kind: "members", label: "See who the project admins are" };
    case "read_guide":
      return { kind: "search", label: "Search the guides" };
    default:
      return null;
  }
}

/** The targets of `steps`, in order, without the ones that lead nowhere and without doubles. */
export function nextTargets(steps: readonly string[] | null | undefined, context: PageContext | null, opts: NextOptions): NextTarget[] {
  const out: NextTarget[] = [];
  for (const step of steps ?? []) {
    const t = nextTarget(step, context, opts);
    if (t && !out.some((o) => o.label === t.label)) out.push(t);
  }
  return out;
}
