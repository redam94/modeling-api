/**
 * The plain words of the assistant's panel (v0.24): its tasks, and what it says when the
 * model path is not taken. Text and small pure helpers only.
 *
 * Every task has a way that needs no model (S2). When the assistant cannot answer, the panel
 * says why in one sentence ({@link stopWords}) and shows that way right there.
 */
import { humanWait } from "@/lib/problems";

import { FALLBACK_REASON, type AssistantFallbackKind, type AssistantTask } from "./copy";
import type { Stop } from "./turns";

export const PANEL_TITLE = "Assistant";
export const PANEL_DESCRIPTION = "An AI model answers with your own Gemini API key. It can make mistakes, so check important numbers in the app.";

export const TASK_LABEL: Readonly<Record<AssistantTask, string>> = {
  explain: "Explain",
  choose_model: "Choose a model",
  setup_analysis: "Set up an analysis",
  report_plan: "Write a report",
};

/** What each task does, under its tab. */
export const TASK_INTRO: Readonly<Record<AssistantTask, string>> = {
  explain: "Ask about a result, a number, a run that failed or a problem on the page. The assistant also tells you what to do next.",
  choose_model: "Say what you want to know and what data you have. The assistant answers the questions of Help me choose for you, and the app ranks the models.",
  setup_analysis: "The assistant looks at a dataset and proposes a type of analysis and its answers. You check them in Guided before the app saves anything.",
  report_plan: "The assistant writes the words of a report for a business reader: a summary, a finding for each chart and what to do next. You read and change them before you export.",
};

/** The app's own way of each task, in one sentence (it follows the reason). */
export const TASK_OWN_WAY: Readonly<Record<AssistantTask, string>> = {
  explain: "The app's own explanation is below.",
  choose_model: "Help me choose asks you some questions and shows the models that fit.",
  setup_analysis: "Guided asks you some questions about your data and sets up the analysis.",
  report_plan: "The template writes the words of the report, and you can change them.",
};

export const DATA_OFF_SCOPE =
  "The assistant can still help you choose a model here, because that uses only the catalog and your own words. It cannot explain results, set up an analysis or write a report in this project.";

export const NEW_CONVERSATION = "New conversation";
export const HISTORY_REFUSED = "The app cannot continue this conversation. Start a new conversation.";
export const ACCESS_LOST = "You do not have access to the assistant in this project any more. Select a different project, or ask a project admin.";
export const NOT_SENT = "The question did not reach the assistant. Check your connection, then ask again.";
export const CONVERSATION_FULL = "This conversation is full. Start a new conversation to ask more.";

/** When to try again after the per-minute limit, from the server's `Retry-After`. */
export function rateWords(retryAfter: number | null): string {
  const wait = retryAfter !== null && Number.isFinite(retryAfter) && retryAfter > 0 ? humanWait(Math.ceil(retryAfter)) : "one minute";
  return `You asked many questions in a short time. Wait ${wait}, then ask again.`;
}

/** The kinds where the model was asked, or could be asked again, and did not answer. */
const COULD_NOT_ANSWER: ReadonlySet<AssistantFallbackKind> = new Set(["timeout", "model_error", "invalid_output", "blocked"]);

/** Asking again can help (the model did not answer this time). */
export function canAskAgain(kind: AssistantFallbackKind): boolean {
  return COULD_NOT_ANSWER.has(kind);
}

/**
 * Why the assistant does not do `task`, and what happens in its place: one or two plain
 * sentences. `project_data_off` says what still works; a missing key says that a key helps.
 */
export function fallbackWords(kind: AssistantFallbackKind, task: AssistantTask): string {
  const reason = FALLBACK_REASON[kind];
  if (kind === "project_data_off") return `${reason}. ${DATA_OFF_SCOPE} ${TASK_OWN_WAY[task]}`;
  if (kind === "off") return `${reason}. Everything else works as usual. ${TASK_OWN_WAY[task]}`;
  if (kind === "budget") return `${reason}. Try again tomorrow. ${TASK_OWN_WAY[task]}`;
  if (kind === "no_key") return `${reason} yet. With a key, the assistant answers here. ${TASK_OWN_WAY[task]}`;
  if (canAskAgain(kind)) return `${reason}. You can ask again. ${TASK_OWN_WAY[task]}`;
  return `${reason}. ${TASK_OWN_WAY[task]}`;
}

/** The sentence for a question that got no answer. */
export function stopWords(why: Stop, task: AssistantTask): string {
  switch (why.kind) {
    case "fallback":
      return fallbackWords(why.fallback, task);
    case "rate":
      return rateWords(why.retryAfter);
    case "access":
      return ACCESS_LOST;
    case "history":
      return HISTORY_REFUSED;
    case "error":
      return NOT_SENT;
  }
}

/** What the confirmation card says. */
export const CARD = {
  start: "Start",
  notNow: "Not now",
  running: "The app does this now.",
  dismissed: "You did not start this. Ask again if you want it later.",
  nothingRan: "Nothing starts until you select Start.",
  unknown: "This version of the app cannot start this action. Load the page again, or do it on the page for it.",
  notReady: "The app cannot start this action, because the proposal does not say what it is for.",
  locked: "This project is locked to Guided mode, so this action is not available to you.",
  refused: "The app did not do this. You can ask the assistant again.",
} as const;

/** The plain name of each kind of page thing, for "About: the model …". */
export const KIND_WORD: Readonly<Record<string, string>> = {
  dataset: "dataset",
  spec: "spec",
  run: "run",
  model: "model",
  exploration: "exploration",
  workflow: "workflow",
  report: "report",
};

/**
 * A list of settings in the panel (the plan of a setup, a confirmation card): each label above
 * its value, each row the full width. A label can be a whole question; in two columns it took
 * all of the width of the 440 px panel and its value was one letter per line.
 */
export const SETTING_LIST = "grid gap-2.5";
export const SETTING_ROW = "grid min-w-0 gap-0.5";
export const SETTING_LABEL = "text-xs text-muted-foreground [overflow-wrap:anywhere]";
export const SETTING_VALUE = "font-medium [overflow-wrap:anywhere]";
