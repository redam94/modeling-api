/**
 * The plain words of the assistant (v0.24): the states of a person's own API key, the three
 * data levels of a project and why a task took its deterministic path.
 *
 * This module holds text and small pure helpers only. It imports nothing at run time, so any
 * signed-in chunk can use it (the settings cards, the export dialog, the assistant panel).
 */
import type { components } from "@/api/schema";

type S = components["schemas"];

export type AssistantKeyView = S["AssistantKeyView"];
export type AssistantKeyStatus = AssistantKeyView["status"];
export type AssistantAvailability = S["AssistantAvailability"];
export type AssistantData = AssistantAvailability["data"];
export type AssistantTask = NonNullable<AssistantAvailability["tasks"]>[number];
export type AssistantUnavailableReason = NonNullable<AssistantAvailability["reason"]>;
export type AssistantFallback = S["AssistantFallback"];
export type AssistantFallbackKind = AssistantFallback["kind"];

/**
 * The assistant's model (`MAPI_ASSISTANT_MODEL`), for the time before `GET /v1/assistant`
 * answers or when it names none. The only place in the web app that spells the id.
 */
export const ASSISTANT_MODEL_FALLBACK = "gemini-4-neon";

/** The model id to show: the server's when it sent one. */
export function assistantModel(availability: Pick<AssistantAvailability, "model"> | null | undefined): string {
  return availability?.model || ASSISTANT_MODEL_FALLBACK;
}

/**
 * Whether the model works only with a paid-tier key. The server says so for the model it
 * names (`needs_paid_key`). While the app does not know the model, it shows the fallback
 * model, which has no free tier.
 */
export function needsPaidKey(availability: Pick<AssistantAvailability, "model" | "needs_paid_key"> | null | undefined): boolean {
  return availability?.model ? availability.needs_paid_key !== false : true;
}

// ------------------------------------------------------------------------------ the key

/** `mapi_spec.assistant.ASSISTANT_KEY_MIN_LEN` and `…_MAX_LEN`. */
export const KEY_MIN_LEN = 20;
export const KEY_MAX_LEN = 256;
/** `mapi_spec.assistant.KEY_LENGTH_MESSAGE` and `KEY_CHARACTERS_MESSAGE`: fixed text, never built from what was typed. */
export const KEY_LENGTH_MESSAGE = `An API key has between ${KEY_MIN_LEN} and ${KEY_MAX_LEN} characters. Copy the whole key and try again.`;
export const KEY_CHARACTERS_MESSAGE = "The API key has a space, a line break or a character that a key cannot have. Copy the key again.";

/**
 * What is wrong with a key before it is sent, in the server's own fixed words, or `null`.
 * The same check as `mapi_spec.assistant._check_key`: a length, and only the characters an
 * HTTP header value can hold. The message never holds a part of the key.
 */
export function keyProblem(key: string): string | null {
  if (key.length < KEY_MIN_LEN || key.length > KEY_MAX_LEN) return KEY_LENGTH_MESSAGE;
  for (let i = 0; i < key.length; i += 1) {
    const c = key.charCodeAt(i);
    if (c < 0x21 || c > 0x7e) return KEY_CHARACTERS_MESSAGE;
  }
  return null;
}

/** "ends in ····abcd": the only part of a stored key the app ever shows. */
export function keyHint(hint: string | null | undefined): string {
  return hint ? `ends in ····${hint}` : "is stored";
}

export const KEY_STATUS_LABEL: Readonly<Record<AssistantKeyStatus, string>> = {
  none: "No key",
  ok: "Accepted",
  unchecked: "Not checked yet",
  invalid: "Does not work",
};

export const KEY_PURPOSE = "The assistant uses your own Gemini API key. With it, the assistant explains results, helps you set up a model and writes the words of a report.";
export const KEY_COST = "Requests go to Google under your own account, and Google bills you for them.";
export const KEY_SEALED = "The app stores the key sealed and never shows it again. You see only its last four characters.";
export const KEY_NONE = "You have not added a key. The app works the same without one: each task of the assistant then uses its template.";
export const KEY_UNCHECKED = "The key is stored, but the model provider could not check it now. The assistant will try it when you next use it.";
export const KEY_INVALID = "This key does not work any more. Google refused it, or the app can no longer open it. Enter a key again.";

/** The sentence about the paid tier (owner's decision L6: the model has no free tier). */
export function paidTierSentence(model: string): string {
  return `The assistant's model (${model}) works only with a paid-tier Gemini API key. A free-tier key cannot use it.`;
}

/** Why the app takes no key now (`503 ASSISTANT_UNAVAILABLE`, or `GET /v1/assistant`). */
export const KEY_GATE: Readonly<Record<"off" | "residency", string>> = {
  off: "The assistant is turned off for this workspace, so the app takes no key now. Everything else works as usual.",
  residency: "This workspace keeps its data in a region that the model provider does not serve. The assistant is not available here, and the app takes no key.",
};

// ------------------------------------------------------------------------------ the data level

/** `mapi_spec.assistant.ASSISTANT_DATA_LEVELS`: from the least to the most. */
export const DATA_LEVELS: readonly AssistantData[] = ["off", "summaries", "details"];

export const DATA_LABEL: Readonly<Record<AssistantData, string>> = {
  off: "Nothing about the data",
  summaries: "Summaries",
  details: "Details",
};

/** Exactly what leaves the workspace to Google at each level (decision D2). */
export const DATA_SENTENCE: Readonly<Record<AssistantData, string>> = {
  off: "Only catalog text and the person's own words go to Google. The app sends nothing about this project's data, models or results.",
  summaries: "Names, the data's schema, metrics, the scorecard, problems and chart captions also go to Google.",
  details: "Everything in Summaries goes to Google, and also column profiles, the end of a run log and spec text.",
};

export const DATA_NEVER_ROWS = "The app never sends rows of data, at any level.";

// ------------------------------------------------------------------------------ fallbacks

/**
 * Why the assistant did not do a task, as the start of a sentence (no full stop): the caller
 * adds what happened instead ("…, so the template wrote these words.").
 */
export const FALLBACK_REASON: Readonly<Record<AssistantFallbackKind, string>> = {
  no_key: "You have not added a Gemini API key",
  key_invalid: "Your Gemini API key does not work any more",
  off: "The assistant is turned off for this workspace",
  residency: "The assistant is not available in the region where this workspace keeps its data",
  project_data_off: "This project sends nothing about its data to Google",
  budget: "You used all of your assistant allowance for today",
  timeout: "The AI model did not answer in time",
  model_error: "The AI model could not answer",
  invalid_output: "The answer of the AI model did not pass the app's checks",
  blocked: "A safety rule of the AI model stopped its answer",
};

/** Where the person can act on a fallback: the key card or the project's data level, both in Settings. */
export const SETTINGS_KEY_HASH = "assistant-key";
export const SETTINGS_DATA_HASH = "assistant-data";

export function fallbackLink(kind: AssistantFallbackKind): { label: string; hash: string } {
  if (kind === "no_key") return { label: "Add your key in Settings", hash: SETTINGS_KEY_HASH };
  if (kind === "key_invalid") return { label: "Enter a key in Settings", hash: SETTINGS_KEY_HASH };
  if (kind === "project_data_off") return { label: "See what this project sends, in Settings", hash: SETTINGS_DATA_HASH };
  return { label: "Open your assistant key in Settings", hash: SETTINGS_KEY_HASH };
}

/**
 * Why `task` cannot use the model now, from `GET /v1/assistant`, or `null` when it can (or
 * when the app does not know: the task's own route then answers with a fallback).
 */
export function taskFallback(availability: AssistantAvailability | null | undefined, task: AssistantTask): AssistantFallbackKind | null {
  if (!availability) return null;
  if (!availability.available) return availability.reason ?? "off";
  return (availability.tasks ?? []).includes(task) ? null : "project_data_off";
}
