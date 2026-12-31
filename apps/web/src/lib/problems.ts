/**
 * Plain-language advice for the problems people hit on a shared platform: sign-in (401),
 * permissions (403), request rate (429 RATE_LIMITED) and quotas (429 QUOTA_EXCEEDED,
 * including the platform kill switches). The quota detail is the message
 * `mapi_spec.quotas.QuotaDecision` writes ("tenant acme would exceed vcpu_seconds_per_day
 * (3500 + 300 > 3600)"); anything unrecognised falls back to the server's own text.
 */
import type { Problem, ProjectRole } from "@/api/types";

import { formatBytes } from "./format";
import { formatMicros, formatVcpuSeconds } from "./cost";

export type QuotaLevel = "token" | "tenant" | "global";

export interface QuotaFacts {
  level: QuotaLevel;
  /** Tenant id or token id (`null` for the global level). */
  subject: string | null;
  /** A `LimitName` when the server's wording is recognised. */
  limit: string;
  used?: number;
  requested?: number | string;
  maximum?: number | string;
}

const WHO = String.raw`(global|token \S+|tenant \S+)`;
const NUM = String.raw`(-?[\d.]+(?:e[+-]?\d+)?)`;
const EXCEED_RE = new RegExp(String.raw`^${WHO} would exceed (\w+) \(${NUM} \+ ${NUM} > ${NUM}\)$`);
const LIMITS_RE = new RegExp(String.raw`^${WHO} limits (\w+) to ${NUM} \(requested ${NUM}\)$`);
const ALLOW_RE = new RegExp(String.raw`^${WHO} does not allow (\w+) (\S+) \(maximum (\S+)\)$`);

function who(raw: string): Pick<QuotaFacts, "level" | "subject"> {
  if (raw === "global") return { level: "global", subject: null };
  const [level, subject] = raw.split(" ", 2);
  return { level: level === "token" ? "token" : "tenant", subject: subject ?? null };
}

/** The structured facts in a quota problem's `detail`, or `null` when it is free text. */
export function parseQuotaDetail(detail: string | null | undefined): QuotaFacts | null {
  if (!detail) return null;
  const text = detail.trim();
  let m = EXCEED_RE.exec(text);
  if (m) return { ...who(m[1] ?? ""), limit: m[2] ?? "", used: Number(m[3]), requested: Number(m[4]), maximum: Number(m[5]) };
  m = LIMITS_RE.exec(text);
  if (m) return { ...who(m[1] ?? ""), limit: m[2] ?? "", maximum: Number(m[3]), requested: Number(m[4]) };
  m = ALLOW_RE.exec(text);
  if (m) return { ...who(m[1] ?? ""), limit: m[2] ?? "", requested: m[3] ?? "", maximum: m[4] ?? "" };
  if (/uploaded plugin code is paused/i.test(text)) return { level: "global", subject: null, limit: "untrusted_execution" };
  if (/spend cap .* is reached/i.test(text)) return { level: "global", subject: null, limit: "global_spend" };
  return null;
}

export type AdviceKind = "rate" | "quota" | "paused" | "unauthenticated" | "forbidden" | "suspended";

export interface AdviceAction {
  label: string;
  /** `retry`: try again (after the countdown); `signin`: start sign-in; `link`: go to `to`. */
  kind: "retry" | "signin" | "link";
  to?: string;
  search?: Record<string, string>;
}

export interface Advice {
  kind: AdviceKind;
  title: string;
  message: string;
  /** Short, imperative next steps (rendered as a list). */
  steps: string[];
  actions: AdviceAction[];
  retryAfter: number | null;
  facts: QuotaFacts | null;
}

export interface AdviceContext {
  retryAfter?: number | null;
  /** The caller's effective role in the selected project, for 403s. */
  role?: ProjectRole | null;
  /** `tenant/project`, for 403s. */
  projectKey?: string | null;
  tenantSuspended?: boolean;
}

function subjectLabel(f: QuotaFacts): string {
  if (f.level === "global") return "The platform";
  if (f.level === "token") return "This API token";
  return f.subject ? `Your organisation (${f.subject})` : "Your organisation";
}

/** "in 3 h 20 min" / "in 45 s". */
export function humanWait(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return `${s} s`;
  const m = Math.round(s / 60);
  if (m < 90) return `${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  if (h < 48) return rest ? `${h} h ${rest} min` : `${h} h`;
  return `${Math.round(h / 24)} days`;
}

function amount(limit: string, v: number | string | undefined): string {
  if (v === undefined) return "?";
  if (typeof v === "string") return v;
  if (limit.startsWith("vcpu_seconds")) return formatVcpuSeconds(v);
  if (limit === "storage_bytes" || limit === "egress_bytes_per_month") return formatBytes(v);
  if (limit === "global_spend") return formatMicros(v);
  return v.toLocaleString("en");
}

function usage(f: QuotaFacts): string {
  if (f.used !== undefined && f.maximum !== undefined) {
    return ` ${amount(f.limit, f.used)} of ${amount(f.limit, f.maximum)} is used. This request needs ${amount(f.limit, f.requested)} more.`;
  }
  if (f.maximum !== undefined) return ` The limit is ${amount(f.limit, f.maximum)}. This request asked for ${amount(f.limit, f.requested)}.`;
  return "";
}

const USAGE_LINK: AdviceAction = { label: "See usage and quotas", kind: "link", to: "/usage" };

function quotaAdvice(f: QuotaFacts | null, detail: string | null, retryAfter: number | null): Advice {
  const base = { retryAfter, facts: f } as const;
  const when = retryAfter != null ? ` It resets in ${humanWait(retryAfter)}.` : "";
  const who = f ? subjectLabel(f) : "A quota";
  const limit = f?.limit ?? "";
  switch (limit) {
    case "max_resource_class":
      return {
        ...base,
        kind: "quota",
        title: f?.requested !== undefined ? `Resource class ${String(f.requested)} is not available` : "This resource class is not available",
        message: `${who} can use resource classes up to ${String(f?.maximum ?? "?")}.`,
        steps: [`Choose class ${String(f?.maximum ?? "S")} or smaller and try again.`, "Ask a platform operator if your work needs a larger class."],
        actions: [],
      };
    case "max_fanout_tasks":
      return {
        ...base,
        kind: "quota",
        title: "Too many parallel tasks",
        message: `${who} limits one run to ${amount(limit, f?.maximum)} tasks. This run asked for ${amount(limit, f?.requested)}.`,
        steps: ["Divide the sweep into smaller parts, or decrease the number of simulations."],
        actions: [],
      };
    case "concurrent_runs":
      return {
        ...base,
        kind: "quota",
        title: "Too many runs at once",
        message: `${who} can have ${amount(limit, f?.maximum)} runs at the same time. All of them are in use.`,
        steps: ["Wait until a run is complete, or cancel a run that you do not need. Then try again."],
        actions: [{ label: "Show running runs", kind: "link", to: "/runs", search: { state: "running" } }, { label: "Try again", kind: "retry" }],
      };
    case "vcpu_seconds_per_day":
    case "vcpu_seconds_per_month": {
      const period = limit.endsWith("day") ? "today's" : "this month's";
      return {
        ...base,
        kind: "quota",
        title: `${period[0]?.toUpperCase()}${period.slice(1)} compute budget is used up`,
        message: `${who} has a compute budget.${f ? usage(f) : ""}${when}`,
        steps: [
          "Use a smaller resource class, fewer draws or chains, or a shorter horizon.",
          limit.endsWith("day") ? "Try again after midnight UTC." : "Try again next month.",
          "If you need more, ask a platform operator to increase the quota.",
        ],
        actions: [USAGE_LINK],
      };
    }
    case "storage_bytes":
      return {
        ...base,
        kind: "quota",
        title: "Storage is full",
        message: `${who} has used all of its storage.${f ? usage(f) : ""} You can still read and delete data.`,
        steps: ["Delete the dataset versions and model versions that you do not need. Then try again."],
        actions: [USAGE_LINK, { label: "Open datasets", kind: "link", to: "/datasets" }],
      };
    case "egress_bytes_per_month":
      return {
        ...base,
        kind: "quota",
        title: "The download allowance is used up",
        message: `${who} has used this month's download allowance.${f ? usage(f) : ""}${when}`,
        steps: ["Download fewer or smaller artifacts, or wait for the next month."],
        actions: [USAGE_LINK],
      };
    case "untrusted_execution":
      return {
        ...base,
        kind: "paused",
        title: "Uploaded code is paused",
        message: "Platform operators paused all uploaded plugin code. Built-in models and steps continue to run.",
        steps: ["Use a built-in model now, or try again later."],
        actions: [],
      };
    case "global_spend":
      return {
        ...base,
        kind: "paused",
        title: "The platform is at its spend cap",
        message: `The platform pauses new runs until its spend window resets.${when}`,
        steps: ["Try again later. This does not stop the runs that already started."],
        actions: [{ label: "Try again", kind: "retry" }],
      };
    default:
      return {
        ...base,
        kind: "quota",
        title: "A quota stops this request",
        message: detail ?? "The request goes above a usage limit.",
        steps: ["Look at the usage and quotas, or ask a platform operator for help."],
        actions: [USAGE_LINK],
      };
  }
}

// ------------------------------------------------------------------- plain words per code

/** What happened and what to do next, in plain words (v0.23, S5). */
export interface ProblemWords {
  /** What happened, as a short headline (no full stop). */
  title: string;
  /** One or two plain sentences that say what happened. */
  message: string;
  /** What to do next. */
  next: string;
  /** A second try can help (the server marks the code as one to try again). */
  retry: boolean;
}

type Words = readonly [title: string, message: string, next: string];

const FIX_LIST = "Correct the items in the list below, then try again.";
const RELOAD = "Load the page again to see the current state, then try again.";
const RELOAD_REDO = "Load the page again, then make your change again.";
const TELL_OPERATOR = "Try again. If it occurs again, give the details below to a platform operator.";
const ASK_SENDER = "Ask the person who sent the link.";
const ASK_OWNER = "Ask the owner of the dashboard.";

/**
 * Plain words for every `mapi_spec.errors.ErrorCode`. The type makes a missing code a compile
 * error after `make api-types`; `problems.test.ts` reads the same list from the generated
 * types. The words never repeat the server's detail: that text stays behind "Details".
 */
const WORDS: Readonly<Record<Problem["code"], Words>> = {
  // --- documents, settings and checks before a run
  SCHEMA_INVALID: ["Some values are not valid", "The app checked what you sent. One or more values do not fit.", FIX_LIST],
  SPEC_PARSE_ERROR: ["The app cannot read this document", "The text is not valid YAML or JSON.", "Correct the text at the place that the details show, then try again."],
  PAYLOAD_TOO_LARGE: ["This is too large", "The file or the document is larger than the limit.", "Make it smaller, or divide it into parts. Then try again."],
  UNSUPPORTED_API_VERSION: ["This document version is not supported", "The document names a format version that this platform cannot read.", "Use a format version that the platform supports."],
  REF_UNRESOLVED: ["The app cannot find an item that this uses", "A dataset, a model or a different item that this names does not exist, or you cannot see it.", "Make sure that the name is correct and that the item is in this project."],
  SETTINGS_INVALID: ["Some settings are not valid", "One or more settings do not fit what the model or the step accepts.", FIX_LIST],
  BINDING_INVALID: ["The data does not fit the model", "The model needs columns that the data does not give in the way that the model expects.", "Change the columns that the model uses, or select a different dataset."],
  SPLIT_INVALID: ["The test period is not valid", "The app cannot divide the data into a part to learn from and a part to test on.", "Change the dates or the size of the test period."],
  LEAKAGE_RISK: ["A data step runs too early", "A step that learns from the data runs before the data is divided. The test would then use data that it must not see.", "Move the step to after the split, or remove the step."],
  DIM_POLICY_LOOSENED: ["A rule for new values cannot become less strict", "A step permits new values where an earlier rule does not permit them.", "Keep the rule as strict as the earlier rule, or change the earlier rule."],
  SCHEMA_DYNAMIC: ["The app must do a test run first", "The app cannot know the shape of this data without a test run.", "Start a dry run, then try again."],
  SIDE_TABLE_COVERAGE: ["An extra table is missing", "The model needs an extra table that the data does not have.", "Add the table to the dataset, or remove the part of the model that uses it."],
  PLOT_UNSAFE: ["This chart is not permitted", "The chart uses a feature that the platform does not permit, for safety.", "Remove the feature that the details name, then try again."],
  // --- scoring and forecasting
  UNSEEN_LEVELS: ["The data has values that the model did not see", "The new data has categories that were not in the data that the model learned from.", "Remove those rows, or fit the model again with data that includes them."],
  COORD_NOT_ALLOWED: ["Some dates or categories are not permitted here", "The request uses values that the rules of the model do not permit.", "Use values from the data that the model learned from."],
  HORIZON_EXCEEDS_FIT: ["The forecast goes too far", "The request asks for a period that is further than the model can forecast.", "Select a shorter period, or fit the model again with a longer horizon."],
  MISSING_FUTURE_COVARIATE: ["Future values are missing", "The forecast needs future values for one or more inputs. They are not in the data.", "Add the future values for the inputs that the details name."],
  NON_CONTIGUOUS_EXTENSION: ["There is a gap in the new data", "The new periods must continue directly after the data that the model learned from.", "Add the missing periods, or start the new data at the next period."],
  CAPABILITY_UNSUPPORTED: ["This model cannot do this", "The model type does not have the feature that this request needs.", "Select a different action, or use a model type that has this feature."],
  RECURSIVE_UNSUPPORTED: ["This model cannot forecast step by step", "The request needs the model to use its own forecasts as inputs. This model type cannot do that.", "Give the future values of the inputs, or use a different model type."],
  MODE_NOT_SUPPORTED: ["This model cannot make this kind of result", "The model type does not have the kind of scoring that you asked for.", "Select a kind of scoring that the model page lists."],
  // --- limits, sign-in and permissions (the notice shows the fuller advice of adviseProblem)
  QUOTA_EXCEEDED: ["A quota stops this request", "The request goes above a usage limit.", "Look at the usage and quotas, or ask a platform operator for help."],
  RATE_LIMITED: ["Too many requests", "The app sent more requests in the last minute than the limit permits.", "Wait a minute, then try again."],
  UNAUTHENTICATED: ["Sign in again", "Your session has ended.", "Sign in to continue."],
  FORBIDDEN: ["You do not have permission to do this", "Your role does not permit this action.", "Ask a project admin for a higher role."],
  NOT_FOUND: ["The app cannot find this", "It does not exist, it was deleted, or it is in a different project.", "Make sure that the link is correct and that the correct project is selected."],
  CONFLICT: ["This does not agree with what is saved", "The item exists already, it changed, or its state does not permit this action.", RELOAD],
  IDEMPOTENCY_CONFLICT: ["The same request was sent with different content", "The server keeps the first request and refuses the second one.", "Load the page again, then do the action again."],
  PRECONDITION_FAILED: ["Someone changed this while you worked", "Your copy is older than the saved one. The app did not save your change.", RELOAD_REDO],
  // --- runs
  USER_CODE_ERROR: ["The run stopped with an error", "The model or a data step could not work with this data or these settings.", "Read the output from the run. Then change the settings or the data and start the run again."],
  RESOURCE_EXHAUSTED: ["The run needed more resources than it had", "The work was too large for the resource class that it ran on.", "Try again with a larger resource class, or use less data, fewer draws or fewer chains."],
  INFRA_ERROR: ["The platform had a problem", "The run stopped because of a fault in the platform. Your data and settings did not cause it.", TELL_OPERATOR],
  INTEGRITY_FAILURE: ["The results did not pass a safety check", "The files that the run made did not agree with their checksums. The platform did not keep them.", TELL_OPERATOR],
  TIMEOUT: ["The run took too long", "The run did not finish before its time limit.", "Try again with a longer time limit or a larger resource class, or use less data or fewer draws."],
  SANDBOX_VIOLATION: ["The run tried an action that is not permitted", "The code tried to do something that the secure sandbox blocks.", "Remove that action from the code, or ask a platform operator for help."],
  CANCELLED: ["The run was stopped", "Someone cancelled the run before it finished.", "Start it again when you are ready."],
  INTERNAL_ERROR: ["Something went wrong on the platform", "This is a fault in the platform. You did not cause it.", TELL_OPERATOR],
  // --- Guided, calibration and imports
  GUIDED_ANSWERS_INVALID: ["Some answers do not fit this analysis", "One or more answers do not agree with the data or with the type of analysis.", "Correct the answers in the list below, then continue."],
  BUSINESS_PRIORS_INVALID: ["Some of your expectations do not agree", "The values that you gave for what you expect cannot all be true at the same time.", "Change the values in the list below, then continue."],
  CALIBRATION_UNSUPPORTED: ["The model cannot use these test results", "This model type cannot use the experiment results that you gave.", "Remove the test results, or use a model type that accepts them."],
  IMPORT_UNSUPPORTED: ["The app cannot import this model", "The model uses a feature that the import does not support.", "Remove the feature that the details name, or build the model here."],
  SCENARIO_OUT_OF_RANGE: ["This plan is outside the calculated range", "The values are larger or smaller than the range that the model prepared.", "Select values nearer to the current plan."],
  // --- promotion
  PROMOTION_BLOCKED: ["A health check blocks this step", "The model did not pass a check that it must pass before promotion.", "Read the scorecard. Correct the problem and fit again, or ask an admin to override the check."],
  OVERRIDE_REQUIRED: ["An admin must approve this", "The promotion needs an override from an admin, with a written reason.", "Ask a project admin to promote the model and to give a reason."],
  // --- integrations and links
  WEBHOOK_URL_BLOCKED: ["This web address is not permitted", "The network rules of the platform do not permit it to send data to this address.", "Use a different address, or ask a platform operator to permit this one."],
  WEBHOOK_SIGNATURE_INVALID: ["The message signature is not correct", "The platform could not confirm who sent this message.", "Make sure that the sender uses the current signing secret."],
  EMBED_NOT_ALLOWED: ["This chart cannot be embedded", "Only the built-in charts of the platform can be embedded on other sites.", "Use a built-in chart, or share the page with a link."],
  LINK_EXPIRED: ["This link does not work now", "The link is past its end date, or its owner turned it off.", "Ask the person who sent the link for a new one."],
  // --- sign-up and trust
  EMAIL_NOT_ALLOWED: ["This email address cannot sign up", "The platform does not accept sign-ups from this address.", "Use a different email address, or ask a platform operator for help."],
  TERMS_NOT_ACCEPTED: ["Accept the terms first", "You must accept the terms of service to continue.", "Read and accept the terms, then try again."],
  EMAIL_NOT_VERIFIED: ["Confirm your email address first", "The platform does not know yet that this email address is yours.", "Confirm your email address, then sign in again."],
  IDENTITY_VERIFICATION_REQUIRED: ["An identity check is necessary first", "This action is available only after an identity check.", "Complete the identity check, or ask the admin of your organisation."],
  // --- catalog and chooser
  ABOUT_INCOMPLETE: ["The description is not complete", "A catalog item does not have all the parts of its description.", "Fill in the parts that the list below names."],
  CHOOSER_ANSWER_INVALID: ["An answer is not valid", "One of the answers is not one of the choices.", "Select one of the listed choices, then try again."],
  // --- workflows
  WORKFLOW_INVALID: ["The workflow has problems", "One or more steps or connections are not valid.", "Correct the items in the list below, then save again."],
  EXPRESSION_INVALID: ["A condition is not written correctly", "The app cannot read the condition of a branch.", "Correct the condition that the details name."],
  EXPRESSION_ERROR: ["A condition could not be calculated", "The condition of a branch failed while the workflow ran. A value that it uses can be missing.", "Make sure that the earlier steps give the values that the condition uses."],
  NODE_UNKNOWN: ["A step type is not known", "The workflow uses a step that this platform does not have.", "Replace the step with one from the list of steps."],
  SCHEDULE_INVALID: ["The schedule is not valid", "The app cannot read the schedule or the trigger.", "Correct the schedule, then save again."],
  WORKFLOW_NOT_RUNNABLE: ["This workflow cannot run yet", "The saved workflow has errors.", "Open the workflow, correct the errors and save it. Then run it."],
  // --- governance
  POLICY_INVALID: ["The policy is not valid", "One or more rules of the policy do not fit.", "Correct the items in the list below, then save again."],
  VALIDATION_TRANSITION_INVALID: ["This step is not possible now", "The validation of the model is in a status that does not permit this action.", RELOAD],
  SELF_APPROVAL_FORBIDDEN: ["You cannot approve your own request", "The person who approves must be different from the person who asked.", "Ask a different person to approve."],
  NOT_VALIDATED: ["The model must be validated first", "The policy of the project permits this only for a validated model.", "Send the model for validation. Try again after it is approved."],
  // --- explorers, optimisation and actuals
  EXPLORE_INVALID: ["This exploration is not valid", "One or more of the choices do not fit the data or the model.", "Change the choices, then try again."],
  OPTIMIZE_INFEASIBLE: ["No plan fits all the limits", "The budget and the limits cannot all be met at the same time.", "Make one or more limits less strict, or change the total budget."],
  ACTUALS_NOT_SUPPORTED: ["This model cannot update its forecast", "The model type cannot use actual numbers to update a forecast.", "Compare the actual numbers with the forecast, or ask the analyst to fit the model again."],
  ACTUALS_INVALID: ["The app cannot use the actual numbers", "The numbers that you gave do not fit this forecast.", "Make sure that the dates and the columns agree with the forecast, then try again."],
  // --- data
  NOT_READY: ["This is not ready yet", "The work is still in progress.", "Wait a moment, then try again."],
  INGEST_UNSAFE_FILE: ["The app refused this file", "The file is not safe to read. It can be damaged, or it has content that is not permitted.", "Save the file again in a simple format such as CSV, then upload it again."],
  // --- dashboards and share links
  DASHBOARD_NOT_PUBLISHED: ["This dashboard is not published", "People can open a dashboard only after it is published.", "Publish the dashboard, or ask its owner to publish it."],
  DASHBOARD_INPUT_DISABLED: ["This is not available on this dashboard", "The owner of the dashboard did not turn this input on.", ASK_OWNER],
  DASHBOARD_LIVE_PAUSED: ["New results are paused", "New results are paused on this dashboard. You can still read the results that are there.", "Try again later, or ask the owner of the dashboard."],
  DASHBOARD_RUN_LIMIT: ["The limit for new results is reached", "This dashboard made as many new results as it can for now.", "Try again later."],
  DASHBOARD_SPEC_STALE: ["Someone changed this dashboard while you worked", "Your draft is older than the saved one. The app did not save your change.", RELOAD_REDO],
  SHARE_PASSCODE_REQUIRED: ["This link needs a passcode", "The person who shared the link protected it with a passcode.", `Type the passcode. If you do not have it: ${ASK_SENDER}`],
  SHARE_PASSCODE_INVALID: ["The passcode is not correct", "The passcode that you typed is not the passcode of this link.", `Type it again. If it fails again: ${ASK_SENDER}`],
  SHARE_LOCKED: ["This link is locked for now", "There were too many wrong passcodes.", "Wait, then try again with the correct passcode."],
  INVALID_ROLE_SCOPE: ["This role cannot be given for the whole organisation", "The role can be given only on a project.", "Select a project, or select a different role."],
  DASHBOARD_INPUT_INVALID: ["Some values are not valid", "One or more values that you typed do not fit this dashboard.", FIX_LIST],
  DASHBOARD_BATCH_TOO_LARGE: ["The file has too many rows", "One file can have only a limited number of rows or results.", "Divide the file into smaller files. Send them one at a time."],
  DASHBOARD_DOWNLOAD_GONE: ["This download is not available now", "The platform keeps download files for a limited time.", "Make the results again, then download them."],
  DASHBOARD_LAYOUT_RETIRED: ["This dashboard layout is not used now", "New dashboards cannot use the old layout.", "Create the dashboard with the current layout."],
  // --- library, extensions and previews
  LIBRARY_INVALID: ["This library item is not valid", "One or more parts of the item do not fit.", "Correct the items in the list below, then save again."],
  LIBRARY_DATA_SHAPE: ["The data does not fit this item", "The dataset does not have the columns or the shape that the item needs.", "Select a different dataset, or change the item."],
  SCHEMA_UNSAFE: ["The settings definition is not permitted", "The definition uses a feature that the platform does not permit, for safety.", "Remove the feature that the details name."],
  EXTENSION_UNAVAILABLE: ["An extension is missing", "This item needs an extension that is not installed now.", "Ask a platform operator to install the extension, or use a different item."],
  SAMPLES_DISABLED: ["Sample projects are turned off", "This platform does not offer sample projects.", "Use your own data, or ask a platform operator."],
  PREVIEW_DISABLED: ["Live chart previews are turned off", "This platform does not draw a preview while you edit.", "Save the chart, then open it to see it."],
  // --- uploaded code
  PLUGIN_REFUSED: ["The app refused the uploaded package", "The package did not pass the checks for uploaded code.", "Read the list below. Correct the package and upload it again."],
  PLUGIN_NAMESPACE_TAKEN: ["This plugin name is in use", "A different plugin in this workspace has the same name.", "Use a different name."],
  PLUGIN_VERSION_EXISTS: ["This version is uploaded already", "A version can be uploaded only one time.", "Increase the version number, then upload again."],
  PLUGIN_STATE_CONFLICT: ["This step is not possible now", "The plugin version is in a status that does not permit this action.", RELOAD],
  PLUGIN_UNAVAILABLE: ["An uploaded plugin is not available", "This item needs an uploaded plugin that you cannot use, or that was removed.", "Ask a workspace admin for access, or use a different item."],
  UPLOADED_CODE_NOT_SHAREABLE: ["These results cannot leave the workspace", "The results were made with uploaded code. The platform keeps such results in the workspace.", "Use a built-in model for results that you want to share."],
  UNTRUSTED_PLACEMENT_UNAVAILABLE: ["Uploaded code cannot run here", "This platform has no secure place to run uploaded code now.", "Use a built-in model, or ask a platform operator."],
  REAUTH_REQUIRED: ["Sign in again to do this", "This action needs a recent sign-in.", "Sign in again, then do the action again."],
  // --- dashboard chat and read tokens
  CHAT_DISABLED: ["Chat is off for this dashboard", "The chat is turned off for this dashboard.", "Read the dashboard, or ask its owner."],
  CHAT_UNAVAILABLE: ["The chat assistant is not available now", "The assistant did not answer.", "Try again later."],
  CHAT_BUDGET_EXHAUSTED: ["The chat is used up for today", "This dashboard used all of its chat allowance for today.", "Try again tomorrow."],
  CHAT_HISTORY_INVALID: ["The app cannot continue this conversation", "The conversation history changed, or it is from a different chat.", "Start a new conversation."],
  READ_TOKEN_LIMIT: ["You have the maximum number of read tokens", "A dashboard permits only a limited number of active read tokens for each person.", "Delete a token that you do not use, then create a new one."],
  // --- the assistant (each person brings their own API key)
  ASSISTANT_NO_KEY: ["The assistant needs your API key", "You did not add a Gemini API key yet, so the assistant cannot answer.", "Add your key in Settings, or continue without the assistant."],
  ASSISTANT_KEY_INVALID: ["Google did not accept your API key", "Google refused the Gemini API key. A key stops working when it is deleted or blocked.", "Copy a key from Google AI Studio, then enter it in Settings."],
  ASSISTANT_UNAVAILABLE: ["The assistant is not available now", "The assistant could not answer this time.", "Continue without the assistant, or try again later."],
  ASSISTANT_BUDGET_EXHAUSTED: ["The assistant is used up for today", "You used all of your assistant allowance for today.", "Try again tomorrow. The rest of the app works as usual."],
};

/** `mapi_spec.errors.ERROR_INFO[...].retryable`: a second try can help. */
const RETRYABLE: ReadonlySet<string> = new Set(["RATE_LIMITED", "INFRA_ERROR", "INTERNAL_ERROR", "NOT_READY", "DASHBOARD_RUN_LIMIT", "SHARE_LOCKED", "CHAT_UNAVAILABLE", "ASSISTANT_UNAVAILABLE"]);

/** A code from a newer server than this build of the app. */
const UNKNOWN_WORDS: Words = ["The request did not work", "The server refused the request, and this version of the app has no explanation for the reason.", "Open Details to read what the server said, or load the page again and try again."];

/** For a validation code whose problem came without a list of items. */
const NO_LIST = "Open Details to read what is not valid. Correct it, then try again.";

/** Whether {@link explainProblem} has its own words for `code` (the coverage test reads this). */
export function hasProblemWords(code: string): boolean {
  return Object.prototype.hasOwnProperty.call(WORDS, code);
}

/**
 * What happened and what to do next for any problem, in plain words. Every code has words;
 * a code this build does not know gets general words. The server's code, title and detail
 * are not part of the text: the notice keeps them behind "Details".
 */
export function explainProblem(problem: Pick<Problem, "code"> & { errors?: readonly unknown[] | null | undefined }): ProblemWords {
  const [title, message, next] = hasProblemWords(problem.code) ? WORDS[problem.code] : UNKNOWN_WORDS;
  // "the list below" is true only when the server sent the items
  const listed = (problem.errors?.length ?? 0) > 0;
  return { title, message, next: !listed && next.includes("list below") ? NO_LIST : next, retry: RETRYABLE.has(problem.code) };
}

/**
 * Advice for a problem the user can act on, or `null` for ordinary errors (validation, not
 * found, run failures); {@link explainProblem} has the plain words for those.
 */
export function adviseProblem(problem: Pick<Problem, "code" | "detail" | "title">, ctx: AdviceContext = {}): Advice | null {
  const retryAfter = ctx.retryAfter ?? null;
  switch (problem.code) {
    case "RATE_LIMITED": {
      const f = parseQuotaDetail(problem.detail);
      const wait = retryAfter ?? 60;
      return {
        kind: "rate",
        title: "Too many requests",
        message: `${f ? subjectLabel(f) : "You"} sent more requests in the last minute than the limit permits${
          f?.maximum !== undefined ? ` (${amount("requests_per_minute", f.maximum)} per minute)` : ""
        }. The server did not change data.`,
        steps: [`Wait ${humanWait(wait)}, then try again.`],
        actions: [{ label: "Try again", kind: "retry" }],
        retryAfter: wait,
        facts: f,
      };
    }
    case "QUOTA_EXCEEDED":
      return quotaAdvice(parseQuotaDetail(problem.detail), problem.detail ?? null, retryAfter);
    case "UNAUTHENTICATED":
      return {
        kind: "unauthenticated",
        title: "Sign in again",
        message: "Your session has ended. Sign in to continue. The data on this page does not change.",
        steps: [],
        actions: [{ label: "Sign in", kind: "signin" }],
        retryAfter: null,
        facts: null,
      };
    case "FORBIDDEN": {
      if (ctx.tenantSuspended || /suspend/i.test(problem.detail ?? "")) {
        return {
          kind: "suspended",
          title: "This organisation is read-only",
          message: "The organisation is suspended. You cannot change data or start runs. You can still look at all the data.",
          steps: ["Contact your organisation's admin or the platform operators."],
          actions: [],
          retryAfter: null,
          facts: null,
        };
      }
      const role = ctx.role ? ` Your role${ctx.projectKey ? ` in ${ctx.projectKey}` : ""} is ${ctx.role}.` : "";
      return {
        kind: "forbidden",
        title: "You do not have permission to do this",
        message: `${problem.detail ? `${problem.detail.replace(/\.?$/, ".")}` : "Your role does not permit this action."}${role}`,
        steps: ["Ask a project admin for a higher role. A runner can start runs. An editor can change data and specs."],
        actions: [{ label: "See project members", kind: "link", to: "/members" }],
        retryAfter: null,
        facts: null,
      };
    }
    default:
      return null;
  }
}
