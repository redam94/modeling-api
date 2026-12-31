/**
 * The words of a report between the form and the request (`narrative.ts`): the rows of the
 * editor, the narrative they make, the rules of `mapi_spec.reports.ReportNarrative` the form
 * must never break, and when a request carries a narrative at all.
 */
import { describe, expect, it } from "vitest";

import { canAddLine, charCount, draftOf, draftProblems, moveRow, narrativeOf, narrativeToSend, sameJson } from "./narrative";
import type { ReportNarrative } from "./types";

const PLAN: ReportNarrative = {
  audience: "business",
  length: "full",
  summary: ["Sales grew.", "The checks passed."],
  chart_notes: [
    { chart_id: "a", finding: "TV adds the most sales", so_what: "Keep the TV budget." },
    { chart_id: "b", finding: "Search is saturated" },
  ],
  order: ["b", "a"],
  leave_out: ["trace"],
  recommendations: ["Test a higher search budget."],
  source: "template",
};

describe("draftOf", () => {
  it("puts the ordered charts first, then the report's other charts, then the ones left out", () => {
    const draft = draftOf(PLAN, ["a", "b", "c", "trace", "d"]);
    expect(draft.charts.map((c) => [c.id, c.leftOut])).toEqual([
      ["b", false],
      ["a", false],
      ["c", false],
      ["d", false],
      ["trace", true],
    ]);
    expect(draft.charts[1]).toEqual({ id: "a", finding: "TV adds the most sales", soWhat: "Keep the TV budget.", leftOut: false });
    expect(draft.charts[2]).toEqual({ id: "c", finding: "", soWhat: "", leftOut: false });
    expect(draft.summary).toEqual(PLAN.summary);
    expect(draft.recommendations).toEqual(PLAN.recommendations);
  });

  it("keeps a chart that the order does not name in its report place, also when it has a note", () => {
    const plan: ReportNarrative = { source: "assistant", order: [], chart_notes: [{ chart_id: "c", finding: "C leads" }] };
    const draft = draftOf(plan, ["a", "b", "c"]);
    expect(draft.charts.map((c) => c.id)).toEqual(["a", "b", "c"]);
    // an edit of a summary line does not move a chart in the file
    draft.summary = ["My words."];
    expect(narrativeOf(draft, plan).order).toEqual(["a", "b", "c"]);
    const partly = draftOf({ source: "assistant", order: ["b"], chart_notes: [{ chart_id: "c", finding: "C leads" }] }, ["a", "b", "c"]);
    expect(partly.charts.map((c) => c.id)).toEqual(["b", "a", "c"]);
    // before the charts of the report are known, the rows are the charts the narrative names
    expect(draftOf(plan).charts.map((c) => c.id)).toEqual(["c"]);
  });

  it("works for a narrative with nothing in it", () => {
    expect(draftOf({ source: "template" }, ["a"])).toEqual({ summary: [], charts: [{ id: "a", finding: "", soWhat: "", leftOut: false }], recommendations: [] });
  });
});

describe("narrativeOf", () => {
  it("keeps the words of an untouched draft", () => {
    const out = narrativeOf(draftOf(PLAN), PLAN);
    // the notes follow the reading order of the charts; nothing else moves
    expect(out).toEqual({ ...PLAN, chart_notes: [PLAN.chart_notes?.[1], PLAN.chart_notes?.[0]] });
  });

  it("never names a chart in both order and leave_out, and drops the note of a chart left out", () => {
    const draft = draftOf(PLAN, ["a", "b", "c"]);
    draft.charts[0] = { ...draft.charts[0]!, leftOut: true }; // b
    const out = narrativeOf(draft, PLAN);
    expect(out.order).toEqual(["a", "c"]);
    expect(out.leave_out).toEqual(["b", "trace"]);
    expect(out.order?.filter((id) => out.leave_out?.includes(id))).toEqual([]);
    expect(out.chart_notes?.map((n) => n.chart_id)).toEqual(["a"]);
  });

  it("leaves out an emptied 'so what', the note of an emptied finding and emptied lines, and trims the rest", () => {
    const draft = draftOf(PLAN);
    draft.charts = draft.charts.map((c) => (c.id === "a" ? { ...c, finding: "  TV leads  ", soWhat: "   " } : c.id === "b" ? { ...c, finding: "" } : c));
    draft.summary = ["  Sales grew.  ", "", "   "];
    draft.recommendations = [""];
    const out = narrativeOf(draft, PLAN);
    expect(out.chart_notes).toEqual([{ chart_id: "a", finding: "TV leads" }]);
    expect(out.chart_notes?.[0]).not.toHaveProperty("so_what");
    expect(out.summary).toEqual(["Sales grew."]);
    expect(out.recommendations).toEqual([]);
    // a chart with no note keeps its place in the order
    expect(out.order).toEqual(["b", "a"]);
  });

  it("never changes who wrote the words, the audience or the length, and adds no key of its own", () => {
    const base: ReportNarrative = { ...PLAN, source: "assistant", audience: "analyst", length: "executive" };
    const draft = draftOf(base);
    draft.summary = ["My own words."];
    const out = narrativeOf(draft, base);
    expect([out.source, out.audience, out.length]).toEqual(["assistant", "analyst", "executive"]);
    expect(Object.keys(out).sort()).toEqual(["audience", "chart_notes", "leave_out", "length", "order", "recommendations", "source", "summary"]);
    for (const note of out.chart_notes ?? []) expect(Object.keys(note).every((k) => ["chart_id", "finding", "so_what"].includes(k))).toBe(true);
  });
});

describe("narrativeToSend", () => {
  it("sends nothing while the words are the template's, untouched", () => {
    expect(narrativeToSend(PLAN, PLAN)).toBeNull();
    expect(narrativeToSend(structuredClone(PLAN), PLAN)).toBeNull();
    expect(narrativeToSend(null, PLAN)).toBeNull();
    expect(narrativeToSend(null, null)).toBeNull();
  });

  it("sends the words once the person changed them", () => {
    const changed = { ...PLAN, summary: ["Other words."] };
    expect(narrativeToSend(changed, PLAN)).toBe(changed);
  });

  it("always sends words a model wrote, also when nobody changed them", () => {
    const written: ReportNarrative = { ...PLAN, source: "assistant" };
    expect(narrativeToSend(written, PLAN)).toBe(written);
  });
});

describe("the limits of the form", () => {
  it("marks a text over its limit with a plain message, and nothing else", () => {
    const draft = draftOf(PLAN);
    expect(draftProblems(draft).count).toBe(0);
    draft.summary[0] = "x".repeat(401);
    draft.recommendations[0] = "y".repeat(400);
    draft.charts[0] = { ...draft.charts[0]!, finding: "f".repeat(201), soWhat: "s".repeat(401) };
    const p = draftProblems(draft);
    expect(p.summary[0]).toBe("This line has 401 characters. The maximum is 400. Make it shorter.");
    expect(p.summary[1]).toBeNull();
    expect(p.recommendations[0]).toBeNull();
    expect(p.charts[0]).toEqual({ finding: "This text has 201 characters. The maximum is 200. Make it shorter.", soWhat: "This text has 401 characters. The maximum is 400. Make it shorter." });
    expect(p.count).toBe(3);
  });

  it("asks for a finding when a chart has only a 'so what', and ignores a chart left out", () => {
    const draft = draftOf(PLAN);
    draft.charts[0] = { ...draft.charts[0]!, finding: " ", soWhat: "It matters." };
    expect(draftProblems(draft).charts[0]?.finding).toBe("Write what this chart shows, or remove the text below it.");
    draft.charts[0] = { ...draft.charts[0], leftOut: true };
    expect(draftProblems(draft).count).toBe(0);
  });

  it("counts characters as the server does, and allows five lines", () => {
    expect(charCount("a😀b")).toBe(3);
    expect(canAddLine(["1", "2", "3", "4"])).toBe(true);
    expect(canAddLine(["1", "2", "3", "4", "5"])).toBe(false);
  });
});

describe("small helpers", () => {
  it("moves a row one place and stays inside the list", () => {
    expect(moveRow(["a", "b", "c"], 2, -1)).toEqual(["a", "c", "b"]);
    expect(moveRow(["a", "b", "c"], 0, 1)).toEqual(["b", "a", "c"]);
    expect(moveRow(["a", "b", "c"], 0, -1)).toEqual(["a", "b", "c"]);
    expect(moveRow(["a", "b", "c"], 2, 1)).toEqual(["a", "b", "c"]);
  });

  it("compares data, not key order, and treats a missing value as null", () => {
    expect(sameJson({ a: 1, b: [1, { c: null }] }, { b: [1, {}], a: 1 })).toBe(true);
    expect(sameJson({ a: [1, 2] }, { a: [2, 1] })).toBe(false);
    expect(sameJson({ a: "x" }, { a: "y" })).toBe(false);
  });
});
