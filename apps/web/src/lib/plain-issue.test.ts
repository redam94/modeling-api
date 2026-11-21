import { describe, expect, it } from "vitest";

import { actionableIssue, fieldName, plainIssueMessage } from "./plain-issue";

describe("plainIssueMessage (v0.18 live: builder fields showed the validator's own text)", () => {
  it.each([
    ["String should match pattern '^[A-Za-z_][A-Za-z0-9_.\\-]{0,127}$'", "Use letters, digits, _, . and -, and start with a letter or _."],
    ["String should match pattern '^x+$'", "Some of these characters are not allowed here."],
    ["String should have at most 120 characters", "Keep it to 120 characters or fewer."],
    ["String should have at least 1 character", "Fill this in."],
    ["Field required", "Fill this in."],
    ["Extra inputs are not permitted", "This setting is not used here. Remove it."],
    ["Input should be a valid number, unable to parse string as a number", "Type a number here."],
    ["Input should be greater than 0", "Use a number above 0."],
    ["Input should be less than or equal to 1", "Use 1 or less."],
    ["Input should be 'auto', 'log' or 'none'", "Choose one of: auto, log, none."],
    ["List should have at most 8 items after validation, not 9", "Pick at most 8."],
    ["Value error, String should have at most 3 characters", "Keep it to 3 characters or fewer."],
    ["'obs' is not of type 'array'", "This needs a list. Pick one or more."],
    ["'dims' is a required property", "Fill in dims."],
    ["'Ab c' does not match '^[a-z][a-z0-9_]{0,63}$'", "Use lower-case letters, digits and _, and start with a letter."],
    ["'q' is not one of ['a', 'b']", "Choose one of: a, b."],
    ["-2 is less than the minimum of 0", "Use 0 or more."],
    ["Additional properties are not allowed ('colour' was unexpected)", "colour is not a setting here. Remove it."],
  ])("%s", (raw, plain) => {
    expect(plainIssueMessage(raw)).toBe(plain);
  });

  it("leaves the platform's own words alone", () => {
    expect(plainIssueMessage("The scale must be more than 0")).toBe("The scale must be more than 0");
    expect(plainIssueMessage("Variable 'spend' is not on the (week, region) grid of the outcome")).toBe("Variable 'spend' is not on the (week, region) grid of the outcome");
  });
});

describe("actionableIssue (v0.22: \"added $schema\" read as a problem under a chart that had none)", () => {
  it("drops the plot sanitizer's bookkeeping notes", () => {
    expect(actionableIssue({ severity: "info", context: { rule: "schema_url" } })).toBe(false);
  });

  it("keeps an informational note that says what was changed or left out", () => {
    expect(actionableIssue({ severity: "info", context: { rule: "html_stripped" } })).toBe(true);
    expect(actionableIssue({ severity: "info", context: { rule: "template_pruned" } })).toBe(true);
    // "Role bindings apply on a real model. The preview leaves them empty." has no rule
    expect(actionableIssue({ severity: "info" })).toBe(true);
  });

  it("always keeps a warning and an error (no severity is an error)", () => {
    expect(actionableIssue({ severity: "warning", context: { rule: "schema_url" } })).toBe(true);
    expect(actionableIssue({ severity: "error", context: { rule: "schema_url" } })).toBe(true);
    expect(actionableIssue({ context: { rule: "schema_url" } })).toBe(true);
  });
});

describe("fieldName (v0.23: a readable name in place of a JSON pointer)", () => {
  it.each([
    ["/model/settings/seasonal_order", { name: "Seasonal order", where: "model, settings" }],
    ["/model/settings/seasonal_order/1", { name: "Seasonal order, item 2", where: "model, settings" }],
    ["/pipeline/2/with/columns", { name: "Columns", where: "pipeline, item 3, with" }],
    ["/body/kind", { name: "Kind", where: null }],
    ["/apiVersion", { name: "apiVersion", where: null }],
    ["/bindings/y~1x/dim-name", { name: "Dim name", where: "bindings, y/x" }],
    ["/steps/0", { name: "Steps, item 1", where: null }],
    ["#/model/name", { name: "Name", where: "model" }],
  ])("%s", (pointer, expected) => {
    expect(fieldName(pointer)).toEqual(expected);
  });

  it("gives no name when the problem is about the whole document, or the pointer is not one", () => {
    expect(fieldName("")).toBeNull();
    expect(fieldName(null)).toBeNull();
    expect(fieldName(undefined)).toBeNull();
    expect(fieldName("model.settings")).toBeNull();
    expect(fieldName("/")).toBeNull();
    expect(fieldName("/0")).toBeNull();
  });
});
