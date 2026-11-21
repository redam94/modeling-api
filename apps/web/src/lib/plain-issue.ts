/**
 * Plain words for a builder field's problem (v0.18 live). The server's checks pass on the
 * validator's own text ("String should match pattern '^[A-Za-z_]…'", "'obs' is not of type
 * 'array'"); a builder field shows what to do instead. Text that matches no known validator
 * shape (the platform's own messages, already plain) comes back unchanged.
 *
 * Pure: no React; the only runtime import is the JSON pointer parser.
 */
import type { Issue } from "@/api/types";

import { parsePointer } from "./pointer";

/** The patterns of `mapi_spec._types` (and friends), each with what it asks for. */
const PATTERNS: Record<string, string> = {
  "^[A-Za-z_][A-Za-z0-9_.\\-]{0,127}$": "Use letters, digits, _, . and -, and start with a letter or _.",
  "^[a-z_][a-z0-9_]{0,62}$": "Use lower-case letters, digits and _, and start with a letter or _.",
  "^[a-z0-9](?:[a-z0-9_-]{0,126}[a-z0-9])?$": "Use lower-case letters, digits, - and _, and start and end with a letter or digit.",
  "^[a-z][a-z0-9_]{0,63}$": "Use lower-case letters, digits and _, and start with a letter.",
  "^[A-Za-z_][A-Za-z0-9_\\-]{0,63}$": "Use letters, digits, _ and -, and start with a letter or _.",
};

const TYPES: Record<string, string> = {
  string: "Type some text here.",
  number: "Type a number here.",
  integer: "Type a whole number here.",
  boolean: "Choose yes or no here.",
  object: "This needs a group of settings, not a single value.",
  array: "This needs a list. Pick one or more.",
  null: "Leave this empty.",
};

function patternWords(pattern: string): string {
  return PATTERNS[pattern] ?? "Some of these characters are not allowed here.";
}

function choices(raw: string): string {
  const items = [...raw.matchAll(/'([^']*)'/g)].map((m) => m[1]);
  return items.length ? `Choose one of: ${items.join(", ")}.` : "Choose one of the listed values.";
}

type Rule = [RegExp, (m: RegExpMatchArray) => string];

const RULES: Rule[] = [
  // pydantic v2
  [/^Value error, (.+)$/s, (m) => plainIssueMessage(m[1]!)],
  [/^String should match pattern '(.*)'$/s, (m) => patternWords(m[1]!)],
  [/^String should have at most (\d+) characters?$/, (m) => `Keep it to ${m[1]} characters or fewer.`],
  [/^String should have at least (\d+) characters?$/, (m) => (m[1] === "1" ? "Fill this in." : `Use at least ${m[1]} characters.`)],
  [/^Field required$/, () => "Fill this in."],
  [/^Extra inputs are not permitted$/, () => "This setting is not used here. Remove it."],
  [/^Input should be a valid integer/, () => TYPES.integer!],
  [/^Input should be a valid number/, () => TYPES.number!],
  [/^Input should be a valid string/, () => TYPES.string!],
  [/^Input should be a valid boolean/, () => TYPES.boolean!],
  [/^Input should be a valid list/, () => TYPES.array!],
  [/^Input should be a valid dictionary/, () => TYPES.object!],
  [/^Input should be greater than or equal to (\S+)$/, (m) => `Use ${m[1]} or more.`],
  [/^Input should be greater than (\S+)$/, (m) => `Use a number above ${m[1]}.`],
  [/^Input should be less than or equal to (\S+)$/, (m) => `Use ${m[1]} or less.`],
  [/^Input should be less than (\S+)$/, (m) => `Use a number below ${m[1]}.`],
  [/^Input should be (('[^']*'(, | or )?)+)$/, (m) => choices(m[1]!)],
  [/^List should have at most (\d+) items?/, (m) => `Pick at most ${m[1]}.`],
  [/^List should have at least (\d+) items?/, (m) => (m[1] === "1" ? "Pick at least one." : `Pick at least ${m[1]}.`)],
  // jsonschema
  [/^'([^']*)' is a required property$/, (m) => `Fill in ${m[1]}.`],
  [/ is not of type '([a-z]+)'$/s, (m) => TYPES[m[1]!] ?? "This value has the wrong kind here."],
  [/ is not of type (('[a-z]+'(, )?)+)$/s, () => "This value has the wrong kind here."],
  [/ does not match '(.*)'$/s, (m) => patternWords(m[1]!)],
  [/ is not one of \[(.*)\]$/s, (m) => choices(m[1]!)],
  [/ is less than the minimum of (\S+)$/, (m) => `Use ${m[1]} or more.`],
  [/ is greater than the maximum of (\S+)$/, (m) => `Use ${m[1]} or less.`],
  [/ is less than or equal to the minimum of (\S+)$/, (m) => `Use a number above ${m[1]}.`],
  [/ is greater than or equal to the maximum of (\S+)$/, (m) => `Use a number below ${m[1]}.`],
  [/ is too long$/s, () => "This is too long. Shorten it."],
  [/ is too short$/s, () => "This is too short, or empty. Fill it in."],
  [/ should be non-empty$/s, () => "Fill this in."],
  [/^Additional properties are not allowed \('([^']*)' (was|were) unexpected\)$/, (m) => `${m[1]} is not a setting here. Remove it.`],
  [/ has non-unique elements$/s, () => "Each value can be in the list only once."],
];

/** The plain version of one issue message (unchanged when no validator shape matches). */
export function plainIssueMessage(message: string): string {
  const text = message.trim();
  for (const [re, words] of RULES) {
    const m = text.match(re);
    if (m) return words(m);
  }
  return message;
}

/** Notes a checker makes for its own records: nothing changed that the reader wrote, nothing to do. */
const BOOKKEEPING_RULES: ReadonlySet<string> = new Set(["schema_url"]);

/**
 * Whether a check's finding tells the reader something to act on. An error or a warning always
 * does. An informational note does when it says what the check changed or left out ("removed
 * HTML outside the allowed tags", "Role bindings apply on a real model"), and does not when it
 * is the plot sanitizer's bookkeeping (`context.rule: schema_url`: "added $schema"), which
 * read as a problem under a chart that had none.
 */
export function actionableIssue(issue: Pick<Issue, "severity" | "context">): boolean {
  if ((issue.severity ?? "error") !== "info") return true;
  const rule = issue.context?.rule;
  return !(typeof rule === "string" && BOOKKEEPING_RULES.has(rule));
}

/** `issue.message` in plain words. */
export function plainIssue(issue: Pick<Issue, "message">): string {
  return plainIssueMessage(issue.message);
}

/** A readable name for the field a JSON pointer names (v0.23). */
export interface FieldName {
  /** The field: "Seasonal order, item 2". */
  name: string;
  /** Where the field is, outermost first: "model, settings" (`null` at the top level). */
  where: string | null;
}

const isIndex = (segment: string): boolean => /^\d+$/.test(segment);
const position = (segment: string): string => `item ${Number(segment) + 1}`;

/** `seasonal_order` as "seasonal order"; a name with capitals (`apiVersion`) stays as it is. */
function segmentWords(segment: string, capital: boolean): string {
  const text = segment.replace(/[_-]+/g, " ").trim();
  if (!capital || text !== text.toLowerCase()) return text;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * The field of `pointer` in words, for a reader who does not know JSON pointers:
 * `/model/settings/seasonal_order/1` is "Seasonal order, item 2" in "model, settings". `null`
 * when the pointer names the whole document or is not a pointer (the caller then shows the
 * message alone). The pointer itself stays available behind "Details".
 */
export function fieldName(pointer: string | null | undefined): FieldName | null {
  if (!pointer) return null;
  let segments: string[];
  try {
    segments = parsePointer(pointer);
  } catch {
    return null;
  }
  // a request body check names its fields under `/body`
  if (segments[0] === "body") segments = segments.slice(1);
  let last = segments.length - 1;
  while (last >= 0 && isIndex(segments[last]!)) last -= 1;
  const field = last >= 0 ? segmentWords(segments[last]!, true) : "";
  if (!field) return null;
  const name = field + segments.slice(last + 1).map((s) => `, ${position(s)}`).join("");
  const before = segments.slice(0, last).map((s) => (isIndex(s) ? position(s) : segmentWords(s, false))).filter(Boolean);
  return { name, where: before.length ? before.join(", ") : null };
}
