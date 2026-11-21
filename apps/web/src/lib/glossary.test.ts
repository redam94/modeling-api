/**
 * v0.23 (S5): the dashboard's plain definitions moved to `lib/glossary.ts`, one source for the
 * dashboard chat and for the help on the model and run pages. The chat's `explain_metric` tool
 * must answer with the same text as before the move: `BASELINE` is the glossary as it was at
 * commit 44d022e3 (`features/dashboards/tools.ts`), copied here by hand.
 */
import { describe, expect, it } from "vitest";

import { explainMetric, GLOSSARY as TOOLS_GLOSSARY, ToolArgsError } from "@/features/dashboards/tools";
import { GLOSSARY_KEYS_V2 } from "@/features/dashboards/types";
import { termFor } from "@/features/models/terms";

import { GLOSSARY } from "./glossary";

const BASELINE: Record<string, string> = {
  expected: "The result that the model calculates from your media spend and the other inputs.",
  vs_expected: "The difference between the actual result and the result that the model expected. A positive number means that the actual result was better.",
  return_on_media: "The result that each 1 unit of media spend brought. For money results, a value above 1 means that the media paid back.",
  marginal_return: "The result that the next 1 unit of spend on a channel brings. It tells you if more spend on the channel is still useful.",
  contribution: "The part of the result that a channel caused, as the model calculates it.",
  share: "The part of all media contribution that comes from one channel.",
  range: "The likely range of a value. The model is 90% sure that the true value is in this range.",
  zones: "Where the spend on a channel sits on its response curve: more room, within range, past its best or not paying back.",
  headroom: "More room: the next unit of spend still brings a good return. You can spend more on this channel.",
  optimal: "Within range: the spend on this channel is near its best level.",
  over: "Past its best: the next unit of spend brings back less than it costs.",
  no_payback: "Not paying back: this channel brings back less than its spend.",
  in_range_spend: "The part of media spend that is in channels within range or with more room.",
  accuracy: "How near the model's predictions were to the actual numbers that you sent.",
  bias: "The average difference between the prediction and the actual number. A positive number means that the model expected more.",
  band_hit_rate: "The percentage of periods where the actual number was in the likely range.",
  index: "The result compared with the model's expectation, where 100 is the expectation.",
  scenario: "A plan with different spend per channel. The model calculates its result. The model does not change.",
  compared: "We compare your numbers with what the model expected. The model does not change.",
  conditioned: "The model uses your numbers to update its forecast. The model parameters do not change.",
  refit: "The analyst fits the model again with new data. Only the analyst can start a refit.",
  prediction: "The value that the model calculates for the case or the period that you selected.",
  likely_range: "The range where one new result will probably be. The model is 90% sure that the result is in this range.",
  probability: "How probable a result is, from 0% (it will not occur) to 100% (it will occur).",
  share_positive: "The percentage of cases where the probability of the selected result is more than the threshold that the analyst set.",
  accuracy_rate: "The percentage of cases where the most probable class was the actual class.",
  calibration: "A check of the probabilities. When the model gives a probability of 70%, the result must occur in approximately 70% of those cases.",
  typical_error: "The average size of the difference between the prediction and the actual number, in the units of the result.",
  effect: "The difference between the actual result and the result that the model calculates without the change.",
  cumulative_effect: "The total effect of the change over all periods since it started.",
  without_intervention: "The result that the model calculates for the time after the change, as if the change did not occur.",
  chance_of_effect: "How probable it is that the change had a positive effect, as the model calculates it.",
  map: "A map of the values that the model calculates for each place. The legend shows the value of each colour.",
  batch: "A file of many cases. The model calculates a prediction for each case, and you can download the predictions as a CSV file.",
  approximate: "This value is approximate. The model gives one value per case without a range, so the total does not show the uncertainty.",
  expected_count: "The number of cases where the result will probably occur. It is the sum of the probabilities of all the cases.",
};

describe("the dashboard glossary after the move to lib/glossary", () => {
  it("has the same keys and texts as before", () => {
    expect(GLOSSARY).toEqual(BASELINE);
    expect(Object.keys(BASELINE).sort()).toEqual([...GLOSSARY_KEYS_V2].sort());
  });

  it("is one object: the dashboard tools give out the shared module's glossary, not a copy", () => {
    expect(TOOLS_GLOSSARY).toBe(GLOSSARY);
  });

  it.each(Object.entries(BASELINE))("explain_metric answers %s with the same text as before", (metric, text) => {
    expect(explainMetric({ metric: metric as never })).toEqual({ metric, text });
  });

  it("still refuses a metric that is not in the glossary", () => {
    expect(() => explainMetric({ metric: "rhat" as never })).toThrow(ToolArgsError);
  });

  it("is the source of the model page's words where the meaning is the same", () => {
    expect(termFor("mae")?.text.startsWith(GLOSSARY.typical_error)).toBe(true);
    expect(termFor("roi")?.text).toBe(GLOSSARY.return_on_media);
    expect(termFor("mroi")?.text).toBe(GLOSSARY.marginal_return);
  });
});
