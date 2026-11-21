/**
 * The finish notice (v0.23, S5): when a fit or another long run that this user started in this
 * browser finishes, fails or is cancelled, the app says so on whatever page the user is on,
 * with a link to the result. When the user turned browser notifications on, a tab in the
 * background sends one too.
 *
 * How it works, with no new endpoint:
 * - Registration: while this component is mounted, a middleware on the shared API client
 *   (`api.use`) sees every answer of the `POST` routes that start a run (`tracked.ts` has the
 *   list) and records the run id, with its project, in `localStorage` under the user's id. Every
 *   run submission of the app goes through that client, so no page registers by itself.
 * - Following: one `GET /v1/runs/{id}` query for each tracked run of the open project (the
 *   query of the run pages, same cache key), every {@link POLL_MS} while the run is active,
 *   also with the tab in the background. No tracked run: no query. A run that ended, or that is
 *   gone, is dropped from the list.
 * - The text says the kind of work, its name and its outcome. It never has a data value or
 *   the server's detail.
 *
 * A lazy chunk of the signed-in shell only (`app-shell.tsx`): share links and the client
 * portal never load it.
 */
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import type { Middleware } from "openapi-fetch";
import { Bell, CheckCircle2, Info, X, XCircle } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, PROJECT_HEADER, unwrap } from "@/api/client";
import { qk, useProjectScope } from "@/api/queries";
import { runName } from "@/api/tracking";
import type { Run } from "@/api/types";
import { useWorkspace } from "@/features/auth/workspace";
import { isTerminal } from "@/lib/run-state";
import { activeScopeKey } from "@/stores/scope";

import { addTracked, markOfferSeen, offerSeen, readTracked, removeTracked, startedRunId, startShape, type TrackedRun } from "./tracked";

/** How often an active tracked run is looked at (the run pages' own safety net is 15 s). */
export const POLL_MS = 20_000;
/** Runs followed at the same time in one project: at most 18 requests a minute. */
export const MAX_WATCHED = 6;
/** Notices on the page at the same time (the oldest goes first). */
const MAX_NOTICES = 4;
/** `features/guided/session.ts` `GUIDED_LABEL` (not imported: that module is not small). */
export const GUIDED_RUN_LABEL = "guided";

// --------------------------------------------------------------------------- the words

const KIND_WORDS: Readonly<Record<string, string>> = {
  fit: "fit",
  score: "scoring run",
  validate: "check",
  ingest: "data import",
  evaluate: "evaluation",
  backtest: "backtest",
  optimize: "budget plan",
  sweep: "sweep",
  explore: "exploration",
  workflow: "workflow run",
};

const OUTCOME_WORDS: Readonly<Record<string, string>> = {
  succeeded: "is finished.",
  failed: "did not finish.",
  cancelled: "was stopped.",
  partial: "stopped before the end. You can continue it.",
  rejected: "did not start.",
};

const MAX_NAME = 80;

/** "Your fit "Weekly sales" is finished.": the kind of work, its name and its outcome only. */
export function finishWords(run: Pick<Run, "kind" | "state" | "name">): string {
  const kind = Object.prototype.hasOwnProperty.call(KIND_WORDS, run.kind) ? KIND_WORDS[run.kind]! : "run";
  const name = runName(run as Run);
  const shown = name ? ` "${name.length > MAX_NAME ? `${name.slice(0, MAX_NAME)}…` : name}"` : "";
  return `Your ${kind}${shown} ${OUTCOME_WORDS[run.state] ?? "ended."}`;
}

export type FinishLink =
  | { kind: "guided"; specId: string; step: "report" | "run"; label: string }
  | { kind: "workflow"; runId: string; label: string }
  | { kind: "run"; runId: string; label: string };

/** Where the result is: the Guided analysis of a Guided fit, the monitor of a workflow run, else the run. */
export function finishLink(run: Pick<Run, "id" | "kind" | "state" | "labels" | "spec_id">): FinishLink {
  const good = run.state === "succeeded";
  if (run.kind === "fit" && run.spec_id && typeof run.labels?.[GUIDED_RUN_LABEL] === "string") {
    return { kind: "guided", specId: run.spec_id, step: good ? "report" : "run", label: good ? "See the results" : "Open the analysis" };
  }
  if (run.kind === "workflow") return { kind: "workflow", runId: run.id, label: "Open the workflow run" };
  return { kind: "run", runId: run.id, label: good ? "See the result" : "See what happened" };
}

interface Notice {
  id: string;
  tone: "success" | "error" | "info";
  text: string;
  link: FinishLink;
}

const toneOf = (state: Run["state"]): Notice["tone"] => (state === "succeeded" ? "success" : state === "failed" || state === "rejected" ? "error" : "info");

// --------------------------------------------------------------------------- following one run

const GONE = new Set([403, 404, 410]);

/** The run's end, or `null`: an end counts only when it was read after the run was registered. */
function endOf(run: Run | undefined, readAt: number, entry: TrackedRun): Run | null {
  // a resumed run is still "partial" in the cache until the next read
  return run && isTerminal(run.state) && readAt >= entry.at ? run : null;
}

function WatchRun({ entry, pollMs, onEnd, onGone }: { entry: TrackedRun; pollMs: number; onEnd: (run: Run) => void; onGone: (id: string) => void }) {
  const scope = useProjectScope();
  const q = useQuery({
    // The watcher reads through its own query, never the run page's (`runQuery`). Two observers
    // of one key share the options of whichever starts the fetch, so with the page's key this
    // `retry: false` put the run page into its error state after one failed poll.
    queryKey: [...qk.run(scope.key, entry.id), "finish-notice"] as const,
    queryFn: ({ signal }) => unwrap(api.GET("/v1/runs/{run_id}", { params: { path: { run_id: entry.id } }, headers: scope.headers, signal })),
    retry: false,
    refetchInterval: (query) => {
      if (endOf(query.state.data, query.state.dataUpdatedAt, entry)) return false;
      // a refusal does not get better with a second request (an ended session, a lost role)
      const status = query.state.error instanceof ApiError ? query.state.error.status : null;
      return status === 401 || (status !== null && GONE.has(status)) ? false : pollMs;
    },
    // the tab in the background is when the user needs to be told
    refetchIntervalInBackground: true,
  });
  const ended = endOf(q.data, q.dataUpdatedAt, entry);
  const gone = q.error instanceof ApiError && GONE.has(q.error.status);
  useEffect(() => {
    if (ended) onEnd(ended);
  }, [ended, onEnd]);
  useEffect(() => {
    if (gone) onGone(entry.id);
  }, [gone, entry.id, onGone]);
  return null;
}

// --------------------------------------------------------------------------- browser notifications

function notificationPermission(): NotificationPermission | null {
  try {
    return typeof Notification === "undefined" ? null : Notification.permission;
  } catch {
    return null;
  }
}

/** A browser notification for a tab in the background (only when the user turned them on). */
function notifyInBackground(text: string, tag: string): void {
  if (!document.hidden || notificationPermission() !== "granted") return;
  try {
    const n = new Notification(text, { tag });
    n.onclick = () => window.focus();
  } catch {
    // some browsers permit notifications only from a service worker: the notice in the app stays
  }
}

type Offer = "none" | "ask" | "on" | "blocked";

// --------------------------------------------------------------------------- the component

const CARD = "pointer-events-auto flex items-start gap-3 rounded-lg bg-tooltip px-4 py-3 text-sm text-tooltip-foreground shadow-lg";
const CARD_BUTTON = "focus-ring rounded-full bg-tooltip-foreground/15 px-3 py-1 text-xs font-medium hover:bg-tooltip-foreground/25";
const CARD_LINK = "focus-ring rounded-sm font-medium underline underline-offset-2";

function ResultLink({ link, onClick }: { link: FinishLink; onClick: () => void }) {
  if (link.kind === "guided") {
    return (
      <Link to="/guided/$specId/$step" params={{ specId: link.specId, step: link.step }} onClick={onClick} className={CARD_LINK}>
        {link.label}
      </Link>
    );
  }
  if (link.kind === "workflow") {
    return (
      <Link to="/workflow-runs/$runId" params={{ runId: link.runId }} onClick={onClick} className={CARD_LINK}>
        {link.label}
      </Link>
    );
  }
  return (
    <Link to="/runs/$runId" params={{ runId: link.runId }} onClick={onClick} className={CARD_LINK}>
      {link.label}
    </Link>
  );
}

export default function RunWatcher({ pollMs = POLL_MS }: { pollMs?: number }) {
  const userId = useWorkspace().user.id;
  const scope = useProjectScope();
  const [tracked, setTracked] = useState<TrackedRun[]>(() => readTracked(userId));
  const [notices, setNotices] = useState<Notice[]>([]);
  const [offer, setOffer] = useState<Offer>("none");
  /** Runs that were announced (an effect can run two times for one end). */
  const announced = useRef(new Set<string>());
  /**
   * The watcher is mounted. An answer that started a run can be read after the shell is gone
   * (the request was already on its way), and so can the browser's answer about notifications.
   * The run is still written to the list in storage, but no state changes then: an update
   * after unmount is work for React, and in a test it runs after jsdom's `window` is gone.
   */
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  useEffect(() => {
    setTracked(readTracked(userId));
  }, [userId]);

  // Registration: every run submission of the app passes through the shared API client.
  useEffect(() => {
    const middleware: Middleware = {
      async onResponse({ request, response }) {
        try {
          const path = new URL(request.url).pathname;
          const at = path.indexOf("/v1/");
          const route = at > 0 ? path.slice(at) : path;
          // the list of routes is checked first: no other answer is read a second time
          if (!response.ok || !startShape(request.method, route)) return undefined;
          const id = startedRunId(request.method, route, true, await response.clone().json());
          if (!id) return undefined;
          const project = request.headers.get(PROJECT_HEADER) ?? activeScopeKey() ?? "-";
          const next = addTracked(userId, { id, scope: project, at: Date.now() });
          if (!live.current) return undefined;
          setTracked(next);
          // the one-time offer: after the user started a run, never when a page loads
          if (notificationPermission() === "default" && !offerSeen()) {
            markOfferSeen();
            setOffer("ask");
          }
        } catch {
          // following a run must never break the request that started it
        }
        return undefined;
      },
    };
    api.use(middleware);
    return () => api.eject(middleware);
  }, [userId]);

  const onEnd = useCallback(
    (run: Run) => {
      setTracked(removeTracked(userId, run.id));
      if (announced.current.has(run.id)) return;
      announced.current.add(run.id);
      const text = finishWords(run);
      setNotices((list) => [...list.filter((n) => n.id !== run.id), { id: run.id, tone: toneOf(run.state), text, link: finishLink(run) }].slice(-MAX_NOTICES));
      notifyInBackground(text, run.id);
    },
    [userId],
  );
  const onGone = useCallback((id: string) => setTracked(removeTracked(userId, id)), [userId]);
  const dismiss = (id: string) => setNotices((list) => list.filter((n) => n.id !== id));

  const turnOn = async () => {
    try {
      await Promise.resolve(Notification.requestPermission());
    } catch {
      // the answer is read from the permission below
    }
    if (live.current) setOffer(notificationPermission() === "granted" ? "on" : "blocked");
  };

  // only the open project's runs, and only the newest: a resumed run registers again, so the
  // start of a new run also clears an old notice of the same run
  const watched = tracked.filter((e) => e.scope === scope.key).slice(-MAX_WATCHED);
  useEffect(() => {
    for (const e of tracked) announced.current.delete(e.id);
  }, [tracked]);

  return (
    <>
      {watched.map((entry) => (
        <WatchRun key={`${entry.id}:${entry.at}`} entry={entry} pollMs={pollMs} onEnd={onEnd} onGone={onGone} />
      ))}
      <div role="region" aria-label="Finished runs" aria-live="polite" className="pointer-events-none fixed top-14 right-4 z-[60] grid w-[calc(100%-2rem)] max-w-[380px] gap-2">
        {offer !== "none" ? (
          <div role="group" aria-label="Browser notifications" className={CARD}>
            <Bell aria-hidden className="mt-0.5 size-4 shrink-0" />
            <div className="grid min-w-0 flex-1 gap-2">
              {offer === "ask" ? (
                <>
                  <p>The app tells you here when your run is finished. Do you also want a browser notification when this tab is in the background?</p>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" className={CARD_BUTTON} onClick={() => void turnOn()}>
                      Turn on browser notifications
                    </button>
                    <button type="button" className={CARD_BUTTON} onClick={() => setOffer("none")}>
                      No, thank you
                    </button>
                  </div>
                </>
              ) : (
                <p>{offer === "on" ? "Browser notifications are on." : "The browser did not permit notifications. The app still tells you here."}</p>
              )}
            </div>
            {offer !== "ask" ? (
              <button type="button" aria-label="Close" onClick={() => setOffer("none")} className="focus-ring rounded-sm text-tooltip-foreground/80 hover:text-tooltip-foreground">
                <X className="size-4" />
              </button>
            ) : null}
          </div>
        ) : null}
        {notices.map((n) => {
          const Icon = n.tone === "success" ? CheckCircle2 : n.tone === "error" ? XCircle : Info;
          return (
            <div key={n.id} role="status" className={CARD}>
              <Icon aria-hidden className="mt-0.5 size-4 shrink-0" />
              <div className="grid min-w-0 flex-1 gap-1">
                <p className="font-medium [overflow-wrap:anywhere]">{n.text}</p>
                <p>
                  <ResultLink link={n.link} onClick={() => dismiss(n.id)} />
                </p>
              </div>
              <button type="button" aria-label="Dismiss" onClick={() => dismiss(n.id)} className="focus-ring rounded-sm text-tooltip-foreground/80 hover:text-tooltip-foreground">
                <X className="size-4" />
              </button>
            </div>
          );
        })}
      </div>
    </>
  );
}
