import { describe, expect, it } from "vitest";

import type { SeriesBlock } from "../../types";
import { caseView, drawnFromCase, withObserved } from "./case-model";
import { CLASSIFIER_BLOCKS, fanBlock, FORECAST_OBSERVED, forecastBlocks, OVERVIEW_FORECAST } from "./test-fixtures";

const CASE = [
  { t: "1961-01-01", mean: 450, low: 420, high: 480 },
  { t: "1961-02-01", mean: 470, low: 425, high: 515 },
];
const overview = { panels: forecastBlocks(445, fanBlock(OVERVIEW_FORECAST, FORECAST_OBSERVED)) };
const pointsOf = (b: SeriesBlock) => b.series?.[0]?.points ?? [];

describe("the panels of a tried case", () => {
  it("keeps the panels a case's result gives, in the analyst's order", () => {
    const blocks = forecastBlocks(450, fanBlock(CASE));
    expect(blocks.filter(drawnFromCase).map((b) => b.panel_id)).toEqual(["next", "fan", "next_periods"]);
    expect(CLASSIFIER_BLOCKS.filter(drawnFromCase).map((b) => b.kind)).toEqual(["kpi", "kpi", "bars", "scatter", "calibration", "confusion", "field", "table", "series"]);
  });

  it("puts the observed periods before the case and never changes the case's own numbers", () => {
    const view = caseView({ panels: forecastBlocks(450, fanBlock(CASE)) }, overview);
    const fan = view.panels.find((b) => b.panel_id === "fan") as SeriesBlock;
    expect(pointsOf(fan)).toEqual([...FORECAST_OBSERVED, ...CASE]);
    expect(fan.split_at).toBe("1961-01-01");
    expect(view).toMatchObject({ observed: null, hasObserved: true });
  });

  it("puts the observed number on a period the case also has", () => {
    const seen = fanBlock([], [...FORECAST_OBSERVED, { t: "1961-01-01", actual: 444 }]);
    const merged = withObserved(fanBlock(CASE), seen);
    expect(pointsOf(merged).at(-2)).toEqual({ t: "1961-01-01", mean: 450, low: 420, high: 480, actual: 444 });
    expect(pointsOf(merged)).toHaveLength(FORECAST_OBSERVED.length + CASE.length);
  });

  it("leaves a chart that already has every observed number the Overview shows as the server sent it", () => {
    const own = fanBlock(CASE, FORECAST_OBSERVED);
    expect(withObserved(own, overview.panels[2])).toBe(own);
    expect(withObserved(own, undefined)).toBe(own);
    expect(withObserved(own, overview.panels[0])).toBe(own);
  });

  it("adds the observed numbers the Overview has and the case's result does not, and keeps the case's own", () => {
    // the case carries the history of the fit; the Overview also has a month sent after it
    const own = fanBlock(CASE, [{ t: "1960-12-01", actual: 400 }]);
    const seen = fanBlock([], [...FORECAST_OBSERVED, { t: "1961-01-01", actual: 444 }]);
    const merged = withObserved(own, seen);
    expect(pointsOf(merged).map((p) => [p.t, p.actual ?? null, p.mean ?? null])).toEqual([
      ["1960-09-01", 508, null],
      ["1960-10-01", 461, null],
      ["1960-11-01", 390, null],
      ["1960-12-01", 400, null],
      ["1961-01-01", 444, 450],
      ["1961-02-01", null, 470],
    ]);
  });

  it("keeps period labels that are not dates in the order given: what happened, then the case", () => {
    const seen = fanBlock([], [{ t: "week 1", actual: 5 }, { t: "week 2", actual: 6 }]);
    const merged = withObserved({ ...fanBlock([{ t: "week 3", mean: 7 }]), split_at: null }, seen);
    expect(pointsOf(merged).map((p) => p.t)).toEqual(["week 1", "week 2", "week 3"]);
    expect(merged.split_at).toBe("week 3");
    // a case with observed weeks of its own: no period is added where the order cannot be known
    const own = { ...fanBlock([{ t: "week 3", mean: 7 }], [{ t: "week 2", actual: 6 }]), split_at: null };
    expect(withObserved(own, seen)).toBe(own);
  });

  it("falls back to the Overview's own chart when no chart of the case can carry the observed numbers", () => {
    const view = caseView({ panels: forecastBlocks(450, fanBlock(CASE)).filter((b) => b.panel_id !== "fan") }, overview);
    expect(view.observed).toBe(overview.panels[2]);
    expect(view.hasObserved).toBe(true);
  });

  it("says that nothing is observed when neither the case nor the Overview has observed numbers", () => {
    expect(caseView({ panels: CLASSIFIER_BLOCKS }, { panels: CLASSIFIER_BLOCKS })).toMatchObject({ observed: null, hasObserved: false });
    expect(caseView({ panels: forecastBlocks(450, fanBlock(CASE)) }, null)).toMatchObject({ observed: null, hasObserved: false });
  });
});
