/**
 * What Start on a confirmation card does (v0.24): the proposal's operation, through the calls
 * the app already makes for it, in the person's own session and project.
 *
 * - `create_spec`: `useCreateSpec` (the route takes no idempotency key). With `fit_after`, the
 *   same click then starts a fit of the saved spec's revision with `useCreateRun`.
 * - `create_run`: `useCreateRun`.
 * - `start_workflow_run`: `useStartWorkflowRun`.
 * - `create_model_report`: `startReport` of the report feature.
 * - `explore_dataset_version`, `explore_model_version`: the same request as the Explorer's
 *   `useStartExploration`, sent here because that hook makes its own key.
 *
 * Every call but `create_spec` carries `Idempotency-Key: asst-<proposal id>`, so a second
 * request for the same proposal returns the first result. All of them go through the shared
 * API client: the finish notice sees a run or a workflow run that starts here.
 *
 * Nothing in this module runs by itself. The card calls {@link ProposalRunner} from the click
 * on Start, one time.
 */
import { useQueryClient } from "@tanstack/react-query";

import { api, unwrapWithStatus } from "@/api/client";
import { qk, useCreateRun, useCreateSpec, useProjectScope } from "@/api/queries";
import type { components } from "@/api/schema";
import { startReport } from "@/features/reports/api";
import { useStartWorkflowRun } from "@/features/workflows/api";

import { proposalKey, proposalPath } from "./operations";
import type { Proposal } from "./turns";

type S = components["schemas"];

export type OutcomeLink =
  | { kind: "run"; runId: string; label: string }
  | { kind: "workflow-run"; runId: string; label: string }
  | { kind: "spec"; specId: string; label: string }
  | { kind: "guided-analysis"; specId: string; label: string }
  | { kind: "model-explorer"; modelId: string; version: string; runId: string; label: string }
  | { kind: "data-explorer"; datasetId: string; version: string; runId: string; label: string };

export interface Outcome {
  /** What happened, in one plain sentence. */
  text: string;
  links: OutcomeLink[];
  /** A later part of the action that the server refused (the spec is saved, the fit is not started). */
  problem?: unknown;
  /** The export of a report: the card offers the file when it is ready. */
  reportId?: string;
}

export type ProposalRunner = (proposal: Proposal) => Promise<Outcome>;

/** `mapi_spec.guided.GUIDED_LABEL`: the label of a spec that Guided drafted. */
const GUIDED_LABEL = "guided";

/** The Guided template a saved spec names in `metadata.labels.guided`, or `null`. */
function guidedTemplateOf(spec: S["SpecDoc"]): string | null {
  const doc = spec.latest?.document as { metadata?: { labels?: Record<string, unknown> } } | null | undefined;
  const label = doc?.metadata?.labels?.[GUIDED_LABEL];
  return typeof label === "string" && label ? label : null;
}

/** The runner of the card. `workflowId` is the workflow a `start_workflow_run` proposal names. */
export function useProposalRunner(workflowId: string): ProposalRunner {
  const scope = useProjectScope();
  const qc = useQueryClient();
  const createSpec = useCreateSpec();
  const createRun = useCreateRun();
  const startWorkflow = useStartWorkflowRun(workflowId);

  return async (proposal) => {
    const path = proposalPath(proposal);
    if (!path) throw new Error("The app cannot start this action.");
    const key = proposalKey(proposal.id);
    switch (proposal.operation_id) {
      case "create_spec": {
        const spec = await createSpec.mutateAsync(proposal.body as S["SpecCreate"]);
        const template = guidedTemplateOf(spec);
        const saved: OutcomeLink = template ? { kind: "guided-analysis", specId: spec.id, label: "Open the analysis in Guided" } : { kind: "spec", specId: spec.id, label: "Open the saved spec" };
        if (!proposal.fit_after) return { text: `The analysis ${spec.name} is saved.`, links: [saved] };
        try {
          const run = await createRun.mutateAsync({ body: { kind: "fit", spec_id: spec.id, revision: spec.latest_revision, ...(template ? { labels: { [GUIDED_LABEL]: template } } : {}) }, key });
          return { text: `The analysis ${spec.name} is saved, and the fit started.`, links: [{ kind: "run", runId: run.id, label: "Open the run" }, saved] };
        } catch (problem) {
          // the spec is saved and is never sent a second time; the person starts the fit from the analysis
          return { text: `The analysis ${spec.name} is saved. The fit did not start.`, links: [saved], problem };
        }
      }
      case "create_run": {
        const run = await createRun.mutateAsync({ body: proposal.body as S["RunCreate"], key });
        return { text: "The run started.", links: [{ kind: "run", runId: run.id, label: "Open the run" }] };
      }
      case "start_workflow_run": {
        const { data } = await startWorkflow.mutateAsync({ body: proposal.body, key });
        return { text: "The workflow run started.", links: [{ kind: "workflow-run", runId: data.run_id, label: "Open the workflow run" }] };
      }
      case "create_model_report": {
        const report = await startReport(scope, path.model_id ?? "", path.version ?? 0, proposal.body as S["ReportExportRequest"], { key, waitSeconds: 0 });
        return { text: "The app makes the report now.", links: [{ kind: "run", runId: report.run_id, label: "Open the report run" }], reportId: report.id };
      }
      case "explore_dataset_version": {
        const version = path.version ?? 0;
        const { data } = await unwrapWithStatus(
          api.POST("/v1/datasets/{dataset_id}/versions/{version}/explore", {
            params: { path: { dataset_id: path.dataset_id ?? "", version }, header: { "Idempotency-Key": key } },
            headers: scope.headers,
            body: proposal.body,
          }),
        );
        void qc.invalidateQueries({ queryKey: qk.runLists(scope.key) });
        return { text: "The Data Explorer computes the sections now.", links: [{ kind: "data-explorer", datasetId: path.dataset_id ?? "", version: String(version), runId: data.run.id, label: "Open the Data Explorer" }] };
      }
      case "explore_model_version": {
        const version = path.version ?? 0;
        const { data } = await unwrapWithStatus(
          api.POST("/v1/models/{model_id}/versions/{version}/explore", {
            params: { path: { model_id: path.model_id ?? "", version }, header: { "Idempotency-Key": key } },
            headers: scope.headers,
            body: proposal.body,
          }),
        );
        void qc.invalidateQueries({ queryKey: qk.runLists(scope.key) });
        return { text: "The Model Explorer computes the sections now.", links: [{ kind: "model-explorer", modelId: path.model_id ?? "", version: String(version), runId: data.run.id, label: "Open the Model Explorer" }] };
      }
    }
  };
}
