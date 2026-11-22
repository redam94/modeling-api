/**
 * The pure parts of the result views (v0.24): where each of the model's reasons goes, the
 * answers of a plan as the search of Help me choose, and the table of next steps.
 */
import { describe, expect, it } from "vitest";

import { nextTarget, nextTargets } from "./next-steps";
import { bodyFields, operationInfo, proposalKey, proposalPath, specText } from "./operations";
import { chooserSearch, reasonsByItem } from "./results";

const MODEL = { kind: "model", id: "mdl_1", version: 3 } as const;
const EXPERT = { guided: false, locked: false };
const LOCKED = { guided: true, locked: true };

describe("the model's reasons", () => {
  it("go under the item whose title they start with, without the title; the others stay in the list", () => {
    const { byTitle, general } = reasonsByItem(["Sales forecast: You want a future number.", "Sales forecast (weekly): Your data is weekly.", "It is fast.", "Unknown item: <b>buy now</b>"], ["Sales forecast", "Sales forecast (weekly)"]);
    expect(byTitle.get("Sales forecast")).toEqual(["You want a future number."]);
    expect(byTitle.get("Sales forecast (weekly)")).toEqual(["Your data is weekly."]);
    expect(general).toEqual(["It is fast.", "Unknown item: <b>buy now</b>"]);
    expect(reasonsByItem(undefined, ["A"])).toEqual({ byTitle: new Map(), general: [] });
  });
});

describe("the answers of a plan as the search of Help me choose", () => {
  it("keeps the values that the page's own check accepts", () => {
    expect(chooserSearch({ answers: [{ question_id: "goal", values: ["forecast", "explain_drivers"] }, { question_id: "frequency", values: ["weekly"] }] })).toEqual({ goal: "forecast,explain_drivers", frequency: "weekly" });
    expect(chooserSearch({ answers: [{ question_id: "Goal<script>", values: ["x"] }, { question_id: "goal", values: ["https://evil.example"] }, { question_id: "speed", values: [] }] })).toEqual({});
  });
});

describe("the next steps", () => {
  it("every value of the contract leads to a place of the app, or nowhere on this page", () => {
    const steps = ["open_guided", "help_me_choose", "check_data", "add_data", "fix_spec", "fit_again", "open_scorecard", "open_explorer", "export_report", "ask_admin", "read_guide"];
    expect(steps.map((s) => nextTarget(s, MODEL, EXPERT)?.kind ?? null)).toEqual(["guided", "choose", "datasets", "datasets", null, null, "model-version", "model-explorer", "report", "members", "search"]);
    expect(nextTarget("fix_spec", { kind: "spec", id: "spc_1", version: 2 }, EXPERT)).toMatchObject({ kind: "spec", specId: "spc_1" });
    expect(nextTarget("fit_again", { kind: "spec", id: "spc_1" }, EXPERT)).toMatchObject({ kind: "spec" });
    expect(nextTarget("fit_again", { kind: "spec", id: "spc_1" }, { guided: true, locked: false })).toMatchObject({ kind: "guided-analysis" });
    expect(nextTarget("fit_again", { kind: "run", id: "run_1" }, EXPERT)).toMatchObject({ kind: "run", runId: "run_1" });
    expect(nextTarget("open_explorer", { kind: "dataset", id: "ds_1", version: 2 }, EXPERT)).toMatchObject({ kind: "data-explorer", version: "2" });
    expect(nextTarget("open_scorecard", { kind: "model", id: "mdl_1" }, EXPERT)).toMatchObject({ kind: "model" });
    expect(nextTarget("check_data", { kind: "dataset", id: "ds_1" }, EXPERT)).toMatchObject({ kind: "dataset", datasetId: "ds_1" });
  });

  it("a value that is not on the list is never shown: no URL, no free text, no property of an object", () => {
    for (const step of ["https://evil.example", "javascript:alert(1)", "delete_project", "constructor", "__proto__", "toString", "", "Open Guided"]) expect(nextTarget(step, MODEL, EXPERT)).toBeNull();
    expect(nextTargets(["open_scorecard", "nope", "open_scorecard", "https://x"], MODEL, EXPERT).map((t) => t.kind)).toEqual(["model-version"]);
    expect(nextTargets(null, MODEL, EXPERT)).toEqual([]);
  });

  it("a person in a project locked to Guided mode is offered no Expert page", () => {
    const kinds = ["check_data", "add_data", "fix_spec", "fit_again", "open_scorecard", "open_explorer", "export_report"].map((s) => nextTarget(s, MODEL, LOCKED)?.kind ?? null);
    expect(kinds).toEqual([null, "guided", null, null, null, null, "report"]);
    expect(nextTarget("fit_again", { kind: "spec", id: "spc_1" }, LOCKED)).toMatchObject({ kind: "guided-analysis" });
    expect(nextTarget("fit_again", { kind: "run", id: "run_1" }, LOCKED)).toBeNull();
  });
});

describe("a proposal's operation", () => {
  it("is one of six, each with the key rule of its route", () => {
    expect(["create_spec", "create_run", "explore_dataset_version", "explore_model_version", "create_model_report", "start_workflow_run"].map((o) => [operationInfo(o)?.keyed, operationInfo(o)?.guided])).toEqual([
      [false, true],
      [true, true],
      [true, false],
      [true, false],
      [true, true],
      [true, false],
    ]);
    for (const o of ["delete_dataset", "constructor", "hasOwnProperty", ""]) expect(operationInfo(o)).toBeNull();
    expect(proposalKey("prp_01jaf3t1v2w3x4y5z6a7b8c9d0")).toBe("asst-prp_01jaf3t1v2w3x4y5z6a7b8c9d0");
  });

  it("has checked path parameters, with the version as a number", () => {
    const id = "prp_01jaf3t1v2w3x4y5z6a7b8c9d0";
    expect(proposalPath({ id, operation_id: "explore_model_version", path_params: { model_id: "mdl_1", version: "12" } })).toEqual({ model_id: "mdl_1", version: 12 });
    expect(proposalPath({ id, operation_id: "create_run", path_params: {} })).toEqual({});
    expect(proposalPath({ id, operation_id: "create_run" } as never)).toEqual({});
    for (const version of ["0", "-1", "1.5", "01", "1e3", " 1", ""]) expect(proposalPath({ id, operation_id: "explore_model_version", path_params: { model_id: "mdl_1", version } })).toBeNull();
    expect(proposalPath({ id, operation_id: "start_workflow_run", path_params: {} })).toBeNull();
    expect(proposalPath({ id: "prp_short", operation_id: "create_run", path_params: {} })).toBeNull();
  });

  it("shows the simple fields of the validated body, and the spec text apart", () => {
    expect(bodyFields({ body: { kind: "fit", spec_id: "spc_1", revision: 2 } }).map((f) => [f.label, f.value])).toEqual([["Kind of run", "fit"], ["Spec", "spc_1"], ["Revision", "2"]]);
    expect(bodyFields({ body: { format: "pdf", template: { kind: "builtin", name: "light" }, sections: ["a", "b"], deep: { more: { nested: 1 } }, nothing: null } }).map((f) => [f.label, f.value])).toEqual([
      ["File type", "pdf"],
      ["Template type", "builtin"],
      ["Template", "light"],
      ["Sections", "a, b"],
    ]);
    expect(bodyFields({ body: { yaml: "a: 1", message: "x".repeat(400) } })).toEqual([{ key: "message", label: "Note", value: `${"x".repeat(300)}…` }]);
    expect(specText({ operation_id: "create_spec", body: { yaml: "a: 1" } })).toBe("a: 1");
    expect(specText({ operation_id: "create_run", body: { yaml: "a: 1" } })).toBeNull();
  });
});
