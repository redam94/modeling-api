/**
 * The operations a proposal may name (`mapi_spec.assistant.ProposalOperation`), and what the
 * confirmation card needs to know about each before it offers Start.
 *
 * A proposal is a description. The model never runs it and neither does this module: the
 * person selects Start, and the card then calls the operation's existing route with the
 * person's own session (`use-confirm.ts`). An operation that is not in this table, or whose
 * ids are missing or malformed, has no Start at all.
 */
import type { components } from "@/api/schema";

import type { Proposal } from "./turns";

type JsonValue = components["schemas"]["JsonValue"];

export type KnownOperation = Proposal["operation_id"];

interface OperationInfo {
  /** A person in a Guided-locked project may do this (`mapi_spec.assistant_tools`, `guided`). */
  guided: boolean;
  /** The path parameters the route needs. */
  path: readonly ("dataset_id" | "model_id" | "version" | "workflow_id")[];
  /** The call carries `Idempotency-Key: asst-<proposal id>` (`create_spec` takes no key). */
  keyed: boolean;
}

export const OPERATIONS: Readonly<Record<KnownOperation, OperationInfo>> = {
  create_spec: { guided: true, path: [], keyed: false },
  create_run: { guided: true, path: [], keyed: true },
  explore_dataset_version: { guided: false, path: ["dataset_id", "version"], keyed: true },
  explore_model_version: { guided: false, path: ["model_id", "version"], keyed: true },
  create_model_report: { guided: true, path: ["model_id", "version"], keyed: true },
  start_workflow_run: { guided: false, path: ["workflow_id"], keyed: true },
};

export function operationInfo(operationId: string): OperationInfo | null {
  return Object.prototype.hasOwnProperty.call(OPERATIONS, operationId) ? OPERATIONS[operationId as KnownOperation] : null;
}

/** `mapi_spec.assistant.proposal_idempotency_key`: a second click, or a retry, returns the first result. */
export function proposalKey(proposalId: string): string {
  return `asst-${proposalId}`;
}

const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const PROPOSAL_ID_RE = /^prp_[0-9a-z]{26}$/;

export interface ProposalPath {
  dataset_id?: string;
  model_id?: string;
  workflow_id?: string;
  /** The version as a number (it travels as text in `path_params`). */
  version?: number;
}

/**
 * The checked path parameters of a proposal, or `null` when Start must not be offered: an
 * unknown operation, a malformed proposal id, a missing or malformed id, or a version that is
 * not a whole number of 1 or more.
 */
export function proposalPath(proposal: Pick<Proposal, "id" | "operation_id" | "path_params">): ProposalPath | null {
  const info = operationInfo(proposal.operation_id);
  if (!info || !PROPOSAL_ID_RE.test(proposal.id)) return null;
  const given = proposal.path_params ?? {};
  const out: ProposalPath = {};
  for (const name of info.path) {
    const raw = given[name];
    if (typeof raw !== "string") return null;
    if (name === "version") {
      if (!/^[1-9]\d{0,8}$/.test(raw)) return null;
      out.version = Number(raw);
    } else {
      if (!ID_RE.test(raw)) return null;
      out[name] = raw;
    }
  }
  return out;
}

const WORDS: Readonly<Record<string, string>> = {
  kind: "Kind of run",
  spec_id: "Spec",
  revision: "Revision",
  format: "File type",
  message: "Note",
  sections: "Sections",
  resource_class: "Resource class",
  timeout: "Time limit",
  "template.kind": "Template type",
  "template.name": "Template",
  "template.template_id": "Template",
};

const MAX_VALUE = 300;

function plain(v: JsonValue): string | null {
  if (typeof v === "string") return v.length > MAX_VALUE ? `${v.slice(0, MAX_VALUE)}…` : v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  if (Array.isArray(v) && v.every((x) => typeof x === "string" || typeof x === "number")) return v.join(", ") || null;
  return null;
}

export interface BodyField {
  key: string;
  label: string;
  value: string;
}

/**
 * The fields of the body the server validated, as a list a person can read: simple values,
 * and the simple values one level down. The spec text of `create_spec` is not in the list
 * (the card shows it apart, as text).
 */
export function bodyFields(proposal: Pick<Proposal, "body">): BodyField[] {
  const out: BodyField[] = [];
  const add = (key: string, v: JsonValue) => {
    const value = plain(v);
    if (value !== null && value !== "") out.push({ key, label: WORDS[key] ?? key.replace(/[._]/g, " "), value });
  };
  for (const [key, v] of Object.entries(proposal.body ?? {})) {
    if (key === "yaml") continue;
    if (v !== null && typeof v === "object" && !Array.isArray(v)) {
      for (const [k2, v2] of Object.entries(v)) if (v2 !== undefined) add(`${key}.${k2}`, v2 as JsonValue);
    } else if (v !== null && v !== undefined) add(key, v);
  }
  return out.slice(0, 12);
}

/** The spec text of a `create_spec` proposal (the server built it from the answers), or `null`. */
export function specText(proposal: Pick<Proposal, "operation_id" | "body">): string | null {
  const yaml = proposal.operation_id === "create_spec" ? proposal.body?.yaml : null;
  return typeof yaml === "string" && yaml ? yaml : null;
}
