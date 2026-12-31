import { describe, expect, it } from "vitest";

import { ShareApiError } from "../../client";
import type { PredictionResult } from "../../types";
import { sentCases } from "../panel-model";
import { downloadGone, inputLabels } from "./results";
import { classWords, predictionCases } from "./results-model";
import { classifierDashboard, forecastCase } from "./test-fixtures";

const problem = (code: string) => ({ type: "about:blank", title: "Gone", status: 410, code });

describe("client results", () => {
  it("says the predictions expired only for DASHBOARD_DOWNLOAD_GONE, never for an ended link", () => {
    expect(downloadGone(new ShareApiError(410, problem("DASHBOARD_DOWNLOAD_GONE") as never))).toBe(true);
    expect(downloadGone(new ShareApiError(410, problem("LINK_EXPIRED") as never))).toBe(false);
    expect(downloadGone(new ShareApiError(404, null))).toBe(false);
  });

  it("names tried inputs with the analyst's labels", () => {
    const d = classifierDashboard();
    const labels = inputLabels(d);
    for (const i of d.scenario_form?.inputs ?? []) expect(labels[i.name]).toBe(i.label);
  });

  it("counts every result row as a case, as before, unless one sent case has rows without inputs after it", () => {
    const value = { centre: 1, low: 0, high: 2 };
    const two: PredictionResult = { band: "outcome", rows: [{ inputs: { price: 1 }, outputs: { y: value } }, { inputs: { price: 2 }, outputs: { y: value } }] };
    const each = [{ inputs: { price: 1 }, rows: [0], periods: false }, { inputs: { price: 2 }, rows: [1], periods: false }];
    expect(predictionCases(two)).toEqual(each);
    expect(predictionCases(two, null)).toEqual(each);
    expect(predictionCases(two, 2, { horizon: null })).toEqual(each);
    // one sent case, but the second row has its own inputs: still two cases
    expect(predictionCases(two, 1)).toEqual(each);
    expect(predictionCases({ band: "none", rows: [{ inputs: {}, outputs: {} }, { inputs: {}, outputs: {} }] })).toHaveLength(2);
  });

  it("keeps the periods of one forecast case together and names them periods only when their number is the horizon sent", () => {
    const snap = forecastCase().snapshot!;
    const horizon = { dim: "t", min: 1, max: 12, default: 2 };
    expect(sentCases(snap)).toBe(1);
    expect(predictionCases(snap.prediction!, sentCases(snap), { horizon })).toEqual([{ inputs: { horizon: 2 }, rows: [0, 1], periods: true }]);
    expect(predictionCases(snap.prediction!, 1, { horizon: null })).toEqual([{ inputs: { horizon: 2 }, rows: [0, 1], periods: false }]);
    // a caller that does not know the number sent (the builder's review of a kept case)
    expect(predictionCases(snap.prediction!, undefined, { horizon })).toEqual([{ inputs: { horizon: 2 }, rows: [0, 1], periods: true }]);
    // two cases were sent: the rows are never put together
    expect(predictionCases(snap.prediction!, 2, { horizon })).toHaveLength(2);
    const three = { ...snap.prediction!, rows: [...(snap.prediction!.rows ?? []), { inputs: {}, outputs: {} }] };
    expect(predictionCases(three, 1, { horizon })[0]).toMatchObject({ rows: [0, 1, 2], periods: false });
    expect(sentCases({ inputs_echo: [] })).toBeNull();
  });

  it("words the codes of a yes/no outcome and keeps every other label", () => {
    expect(classWords(["0", "1"])).toEqual(["No", "Yes"]);
    expect(classWords(["false", "true"])).toEqual(["No", "Yes"]);
    expect(classWords(["1.0", "0.0"])).toEqual(["Yes", "No"]);
    expect(classWords(["low", "mid", "high"])).toEqual(["low", "mid", "high"]);
    expect(classWords(["churned", "stayed"])).toEqual(["churned", "stayed"]);
  });
});
