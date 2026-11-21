/**
 * The runs that this user started in this browser and that are not finished yet (v0.23, S5),
 * so the app can say when one finishes on whatever page the user is on.
 *
 * Pure (no React): which API answers start a long run, and the list in `localStorage`. The
 * list is one key per user, and each entry names its project, so a run of another user or of
 * another project is never watched. The entries hold ids only: no names, no data.
 *
 * Storage can be missing or full (private windows, blocked site data): every read and write
 * is in try/catch. A list that could not be written is kept in memory, so the app works
 * without storage until the page is closed (a reload then forgets the runs).
 */

export interface TrackedRun {
  /** The run id (`GET /v1/runs/{id}` follows it; a workflow run is a run of kind `workflow`). */
  id: string;
  /** The project the run was started in (`scopeKey`, the value of `X-Mapi-Project`). */
  scope: string;
  /** When the browser registered it (ms since the epoch). */
  at: number;
}

/** Runs kept per user, over all projects (the oldest are dropped). */
export const MAX_TRACKED = 12;
/** An entry that never reached an end (deleted project, lost access) is dropped after a week. */
export const TRACKED_TTL_MS = 7 * 24 * 60 * 60 * 1000;

const KEY_PREFIX = "mapi.tracked-runs.v1:";
const OFFER_KEY = "mapi.notify-offer.v1";

export const trackedKey = (userId: string): string => `${KEY_PREFIX}${userId}`;

/** The lists that storage did not take (by user id); empty while storage works. */
const unsaved = new Map<string, TrackedRun[]>();

function isEntry(v: unknown): v is TrackedRun {
  if (typeof v !== "object" || v === null) return false;
  const e = v as Record<string, unknown>;
  return typeof e.id === "string" && e.id !== "" && typeof e.scope === "string" && typeof e.at === "number";
}

/** The user's tracked runs, oldest first (`[]` when storage is missing or its content is not a list). */
export function readTracked(userId: string, now: number = Date.now()): TrackedRun[] {
  const fresh = (entries: TrackedRun[]) => entries.filter((e) => now - e.at < TRACKED_TTL_MS);
  const kept = unsaved.get(userId);
  if (kept) return fresh(kept);
  try {
    const raw = localStorage.getItem(trackedKey(userId));
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? fresh(parsed.filter(isEntry)) : [];
  } catch {
    return [];
  }
}

function writeTracked(userId: string, entries: TrackedRun[]): void {
  try {
    if (entries.length) localStorage.setItem(trackedKey(userId), JSON.stringify(entries));
    else localStorage.removeItem(trackedKey(userId));
    unsaved.delete(userId);
  } catch {
    // no storage: the runs are followed from memory until the page is closed
    unsaved.set(userId, entries);
  }
}

/** Add a run (once) and return the new list. */
export function addTracked(userId: string, entry: TrackedRun): TrackedRun[] {
  const rest = readTracked(userId, entry.at).filter((e) => e.id !== entry.id);
  const next = [...rest, entry].slice(-MAX_TRACKED);
  writeTracked(userId, next);
  return next;
}

/** Stop tracking a run and return the new list. */
export function removeTracked(userId: string, id: string): TrackedRun[] {
  const next = readTracked(userId).filter((e) => e.id !== id);
  writeTracked(userId, next);
  return next;
}

/** Whether the opt-in to browser notifications was offered already (it is offered one time). */
export function offerSeen(): boolean {
  try {
    return localStorage.getItem(OFFER_KEY) !== null;
  } catch {
    return true; // no storage to remember the answer: do not offer on every run
  }
}

export function markOfferSeen(): void {
  try {
    localStorage.setItem(OFFER_KEY, "1");
  } catch {
    // nothing to do
  }
}

// ------------------------------------------------------------------ which answers start a run

const RUN_END_STATES: ReadonlySet<string> = new Set(["rejected", "succeeded", "partial", "failed", "cancelled"]);

type Shape = "run" | "workflow" | "job";

/** `mapi_spec.guided.GUIDED_LABEL`: the label of a run that a Guided analysis started. */
const GUIDED_LABEL = "guided";

/**
 * The `POST` routes that start a long run for the user, with the shape of their answer. An
 * explicit list: a path that ends in `/runs` is not enough (`POST /v1/experiments/{id}/runs`
 * changes which runs are in an experiment, and `:cancel` answers with a run too). Explorations,
 * budget plans, dry runs, uploads and dashboard refreshes are not here: their own pages show
 * them.
 */
const STARTS: readonly (readonly [RegExp, Shape])[] = [
  [/^\/v1\/runs$/, "run"],
  [/^\/v1\/runs\/[^/:]+:(?:retry|resume)$/, "run"],
  [/^\/v1\/workflows\/[^/:]+\/runs$/, "workflow"],
  [/^\/v1\/models\/[^/:]+\/versions\/[^/:]+:score$/, "job"],
];

/** Whether a `POST` to `pathname` can start a run to follow (checked before the answer is read). */
export function startShape(method: string, pathname: string): Shape | null {
  if (method.toUpperCase() !== "POST") return null;
  return STARTS.find(([re]) => re.test(pathname))?.[1] ?? null;
}

const text = (v: unknown): string | null => (typeof v === "string" && v !== "" ? v : null);

/**
 * The id of the run that an answer started, or `null`: not a start route, a refusal, or a run
 * that is finished already (a replayed request, or a score that answered at once).
 */
export function startedRunId(method: string, pathname: string, ok: boolean, body: unknown): string | null {
  const shape = startShape(method, pathname);
  if (!shape || !ok || typeof body !== "object" || body === null) return null;
  const b = body as Record<string, unknown>;
  if (shape === "workflow") {
    const status = text(b.status);
    return status && !RUN_END_STATES.has(status) ? text(b.run_id) : null;
  }
  if (shape === "job" && b.done !== false) return null;
  const run = (shape === "job" ? b.run : b) as Record<string, unknown> | null | undefined;
  if (typeof run !== "object" || run === null) return null;
  // A Guided score can be answered with the run of an identical earlier request, which a
  // different user of the project can have started (`services/submit.py`
  // `_saved_guided_score`). The answer does not say which, so a Guided score is not followed:
  // its "What if" page shows the result itself.
  if (shape === "job" && typeof run.labels === "object" && run.labels !== null && GUIDED_LABEL in run.labels) return null;
  const state = text(run.state);
  return state && !RUN_END_STATES.has(state) ? text(run.id) : null;
}
