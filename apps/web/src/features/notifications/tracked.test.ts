import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { isTerminal, RUN_STATES } from "@/lib/run-state";

import { addTracked, markOfferSeen, MAX_TRACKED, offerSeen, readTracked, removeTracked, startedRunId, startShape, trackedKey, TRACKED_TTL_MS, type TrackedRun } from "./tracked";

const run = (state: string, id = "run_1") => ({ id, state, kind: "fit", project_id: "prj_1", tenant_id: "ten_1" });

describe("startedRunId: which API answers start a run to follow", () => {
  it("takes the run of a new run, a retry and a resume", () => {
    expect(startedRunId("POST", "/v1/runs", true, run("queued"))).toBe("run_1");
    expect(startedRunId("POST", "/v1/runs/run_0:retry", true, run("created", "run_2"))).toBe("run_2");
    expect(startedRunId("POST", "/v1/runs/run_0:resume", true, run("queued", "run_0"))).toBe("run_0");
  });

  it("takes a workflow run and a score that continues in the background", () => {
    expect(startedRunId("POST", "/v1/workflows/wf_1/runs", true, { run_id: "run_w", status: "running", workflow_id: "wf_1" })).toBe("run_w");
    expect(startedRunId("POST", "/v1/models/mdl_1/versions/3:score", true, { done: false, run: run("queued", "run_s") })).toBe("run_s");
  });

  it("ignores a run that is finished already (a replayed request, a score that answered at once)", () => {
    for (const state of RUN_STATES.filter(isTerminal)) expect(startedRunId("POST", "/v1/runs", true, run(state)), state).toBeNull();
    expect(startedRunId("POST", "/v1/workflows/wf_1/runs", true, { run_id: "run_w", status: "succeeded" })).toBeNull();
    expect(startedRunId("POST", "/v1/models/mdl_1/versions/3:score", true, { done: true, run: run("succeeded") })).toBeNull();
  });

  it("does not follow a Guided score: the server can answer it with a run that a different user started", () => {
    const guided = { ...run("running", "run_theirs"), labels: { guided: "marketing-mix" } };
    expect(startedRunId("POST", "/v1/models/mdl_1/versions/3:score", true, { done: false, run: guided })).toBeNull();
    // a Guided fit is always a new run of this user
    expect(startedRunId("POST", "/v1/runs", true, { ...guided, id: "run_mine" })).toBe("run_mine");
  });

  it("ignores every route that does not start a run for the user", () => {
    const body = run("running");
    // a cancel answers with a run; an experiment's `/runs` is a membership write
    expect(startedRunId("POST", "/v1/runs/run_1:cancel", true, body)).toBeNull();
    expect(startedRunId("POST", "/v1/experiments/exp_1/runs", true, body)).toBeNull();
    expect(startedRunId("POST", "/v1/workflow-runs/run_w:cancel", true, { run_id: "run_w", status: "running" })).toBeNull();
    expect(startedRunId("POST", "/v1/specs/spc_1/revisions/2:dry-run", true, body)).toBeNull();
    expect(startedRunId("POST", "/v1/models/mdl_1/versions/3/explore", true, { done: false, run: body })).toBeNull();
    expect(startedRunId("POST", "/v1/runs/run_1/metrics", true, body)).toBeNull();
    expect(startedRunId("GET", "/v1/runs", true, body)).toBeNull();
    expect(startedRunId("PATCH", "/v1/runs/run_1", true, body)).toBeNull();
    expect(startShape("GET", "/v1/runs")).toBeNull();
  });

  it("ignores a refusal and an answer that is not a run", () => {
    expect(startedRunId("POST", "/v1/runs", false, { code: "QUOTA_EXCEEDED", title: "Quota exceeded", status: 429 })).toBeNull();
    expect(startedRunId("POST", "/v1/runs", true, null)).toBeNull();
    expect(startedRunId("POST", "/v1/runs", true, "run_1")).toBeNull();
    expect(startedRunId("POST", "/v1/runs", true, { id: 7, state: "queued" })).toBeNull();
    expect(startedRunId("POST", "/v1/models/mdl_1/versions/3:score", true, { done: false })).toBeNull();
  });
});

describe("the tracked runs in localStorage", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it("keeps the runs of each user apart, with the project of each run", () => {
    addTracked("usr_a", { id: "run_1", scope: "acme/growth", at: 1000 });
    addTracked("usr_a", { id: "run_2", scope: "acme/brand", at: 2000 });
    addTracked("usr_b", { id: "run_9", scope: "acme/growth", at: 3000 });
    expect(readTracked("usr_a", 4000)).toEqual([{ id: "run_1", scope: "acme/growth", at: 1000 }, { id: "run_2", scope: "acme/brand", at: 2000 }]);
    expect(readTracked("usr_b", 4000).map((e) => e.id)).toEqual(["run_9"]);
    expect(readTracked("usr_c", 4000)).toEqual([]);
    // ids, the project and a time: no names and no data
    expect(JSON.parse(localStorage.getItem(trackedKey("usr_a"))!)).toEqual([{ id: "run_1", scope: "acme/growth", at: 1000 }, { id: "run_2", scope: "acme/brand", at: 2000 }]);
  });

  it("adds a run one time, removes a finished run, and removes the key with the last run", () => {
    addTracked("usr_a", { id: "run_1", scope: "p", at: 1000 });
    expect(addTracked("usr_a", { id: "run_1", scope: "p", at: 1500 })).toEqual([{ id: "run_1", scope: "p", at: 1500 }]);
    addTracked("usr_a", { id: "run_2", scope: "p", at: Date.now() });
    expect(removeTracked("usr_a", "run_1").map((e) => e.id)).toEqual(["run_2"]);
    expect(removeTracked("usr_a", "run_2")).toEqual([]);
    expect(localStorage.getItem(trackedKey("usr_a"))).toBeNull();
  });

  it("keeps the newest runs only, and forgets a run that never reached an end", () => {
    for (let i = 0; i < MAX_TRACKED + 3; i += 1) addTracked("usr_a", { id: `run_${i}`, scope: "p", at: 1000 + i });
    const kept = readTracked("usr_a", 5000);
    expect(kept).toHaveLength(MAX_TRACKED);
    expect(kept[0]!.id).toBe("run_3");
    // a week after run_5 was added: run_3 to run_5 are too old, run_6 and later stay
    const later = readTracked("usr_a", 1005 + TRACKED_TTL_MS);
    expect(later[0]!.id).toBe("run_6");
    expect(later.at(-1)!.id).toBe(`run_${MAX_TRACKED + 2}`);
  });

  it("reads content that is not a list of runs as no runs", () => {
    localStorage.setItem(trackedKey("usr_a"), "{not json");
    expect(readTracked("usr_a")).toEqual([]);
    localStorage.setItem(trackedKey("usr_a"), JSON.stringify({ id: "run_1" }));
    expect(readTracked("usr_a")).toEqual([]);
    localStorage.setItem(trackedKey("usr_a"), JSON.stringify([{ id: "run_1", scope: "p", at: Date.now() }, { id: 3 }, null, "x"]));
    expect(readTracked("usr_a").map((e) => e.id)).toEqual(["run_1"]);
  });

  it("works without storage, from memory, until the page is closed", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(readTracked("usr_nostore")).toEqual([]);
    addTracked("usr_nostore", { id: "run_1", scope: "p", at: Date.now() });
    expect(addTracked("usr_nostore", { id: "run_2", scope: "p", at: Date.now() }).map((e) => e.id)).toEqual(["run_1", "run_2"]);
    // the end of one run does not forget the other
    expect(removeTracked("usr_nostore", "run_1").map((e) => e.id)).toEqual(["run_2"]);
    expect(readTracked("usr_nostore").map((e) => e.id)).toEqual(["run_2"]);
    expect(() => markOfferSeen()).not.toThrow();
    // without a place to remember the answer, the offer is not made
    expect(offerSeen()).toBe(true);
    expect(set).toHaveBeenCalled();
    // storage works again: the list goes back to it
    vi.restoreAllMocks();
    addTracked("usr_nostore", { id: "run_3", scope: "p", at: Date.now() });
    const stored = JSON.parse(localStorage.getItem(trackedKey("usr_nostore")) ?? "[]") as TrackedRun[];
    expect(stored.map((e) => e.id)).toEqual(["run_2", "run_3"]);
    removeTracked("usr_nostore", "run_2");
    removeTracked("usr_nostore", "run_3");
  });

  it("remembers that the notification offer was made", () => {
    expect(offerSeen()).toBe(false);
    markOfferSeen();
    expect(offerSeen()).toBe(true);
  });
});
