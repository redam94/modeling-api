/** Shared building blocks used across pages. */
import type { UseQueryResult } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AlertTriangle, Check, ChevronRight, Clock, Copy, Gauge, Loader2, Lock, LogIn, PauseCircle, RefreshCw } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { ApiError, errorMessage } from "@/api/client";
import { signIn } from "@/api/session";
import type { Issue, Problem, RunState } from "@/api/types";
import { useWorkspace } from "@/features/auth/workspace";
import { stripAnsi } from "@/lib/ansi";
import { fieldName, plainIssue } from "@/lib/plain-issue";
import { adviseProblem, explainProblem, type Advice, type AdviceKind } from "@/lib/problems";
import { STATE_META, TONE_CLASSES } from "@/lib/run-state";
import { cn } from "@/lib/utils";

import { Button } from "./ui/button";
import { Skeleton } from "./ui/primitives";

// ----------------------------------------------------------------------- page chrome

/** One step of a breadcrumb trail. The last one is the page itself and needs no `to`. */
export interface Crumb {
  label: ReactNode;
  /** A route path (`/models/$modelId`, with `params`) or a full path. */
  to?: string;
  params?: Record<string, string>;
  search?: Record<string, unknown>;
}

/** Where this page is: the pages above it as links, then the page itself. */
export function Breadcrumbs({ crumbs }: { crumbs: readonly Crumb[] }) {
  return (
    <nav aria-label="Breadcrumb" className="mb-2">
      <ol className="kicker flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
        {crumbs.map((c, i) => (
          <li key={i} className="flex min-w-0 items-center gap-1.5">
            {i ? <ChevronRight aria-hidden className="size-3.5 shrink-0 opacity-60" /> : null}
            {i === crumbs.length - 1 ? (
              <span aria-current="page" className="max-w-[40ch] truncate text-foreground">
                {c.label}
              </span>
            ) : c.to ? (
              // The trail takes any route: the typed `to` of a literal link is not needed here.
              // `exact`: the router marks a link to a page above the open page as the current
              // page (aria-current). Only the last item of the trail is the current page.
              <Link
                to={c.to as never}
                params={c.params as never}
                search={c.search as never}
                activeOptions={{ exact: true }}
                className="max-w-[32ch] truncate rounded-sm transition-colors hover:text-foreground"
              >
                {c.label}
              </Link>
            ) : (
              <span className="max-w-[32ch] truncate">{c.label}</span>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}

/**
 * The one header of a page: an optional breadcrumb trail (detail and nested pages) or kicker
 * (list pages), the title, a description, a meta row and the actions.
 */
export function PageHeader({
  title,
  description,
  actions,
  meta,
  eyebrow,
  crumbs,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  meta?: ReactNode;
  /** A small label above the title (the kicker of a list page). */
  eyebrow?: ReactNode;
  /** The breadcrumb trail above the title; the last item is this page. It replaces `eyebrow`. */
  crumbs?: readonly Crumb[] | undefined;
}) {
  return (
    <header className="flex min-w-0 flex-wrap items-end justify-between gap-x-6 gap-y-3 pb-6">
      <div className="min-w-0">
        {crumbs?.length ? <Breadcrumbs crumbs={crumbs} /> : eyebrow ? <p className="kicker mb-2">{eyebrow}</p> : null}
        {/* the in-app title scale: the hero sizes are for landing and empty states only */}
        <h1 className="display-title text-[clamp(1.75rem,3vw,2.25rem)] leading-[1.1]">{title}</h1>
        {description ? <p className="mt-2 max-w-[68ch] text-base text-muted-foreground">{description}</p> : null}
        {meta ? <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">{meta}</div> : null}
      </div>
      {actions ? <div className="flex max-w-full min-w-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

/**
 * What a list or page shows before it has anything in it: a block without a border, with 28px
 * corners, on the opposite surface (the card colour on the page, the page colour inside a card).
 * Without `illustration` it holds an icon, the title, the text and the actions. With one (a glyph
 * from `components/brand/empty-art`, passed in so this module never imports the art) the glyph
 * comes first and the title is set larger. `primaryAction` comes first in the action row, before
 * `action`.
 */
export function EmptyState({
  icon,
  title,
  children,
  action,
  primaryAction,
  illustration,
  className,
}: {
  icon?: ReactNode;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  /** The main call to action (a filled button); `action` then holds the quieter ones. */
  primaryAction?: ReactNode;
  /** Decorative art (`aria-hidden`), shown above the words. */
  illustration?: ReactNode;
  className?: string;
}) {
  const actions =
    primaryAction || action ? (
      <div className={cn("flex flex-wrap items-center gap-2", illustration ? "pt-3" : "pt-2")}>
        {primaryAction}
        {action}
      </div>
    ) : null;
  if (illustration) {
    return (
      <div
        data-slot="empty-state"
        className={cn("grid justify-items-start gap-3 rounded-3xl bg-card p-[clamp(1.75rem,4vw,3rem)] in-data-[slot=card]:bg-background", className)}
      >
        <div className="-mt-2 -ml-3 min-w-0">{illustration}</div>
        {icon ? <div className="text-muted-foreground [&_svg]:size-5">{icon}</div> : null}
        <h3 className="display-title text-[clamp(1.5rem,3vw,2rem)] leading-[1.1]">{title}</h3>
        {children ? <div className="max-w-[52ch] text-base text-muted-foreground">{children}</div> : null}
        {actions}
      </div>
    );
  }
  return (
    <div className={cn("flex flex-col items-start gap-2 rounded-3xl bg-card p-8 in-data-[slot=card]:bg-background", className)}>
      {icon ? <div className="text-muted-foreground [&_svg]:size-5">{icon}</div> : null}
      <h3 className="font-semibold">{title}</h3>
      {children ? <div className="max-w-[60ch] text-muted-foreground">{children}</div> : null}
      {primaryAction ? actions : action ? <div className="pt-2">{action}</div> : null}
    </div>
  );
}

// ----------------------------------------------------------------------- run state

export function StateBadge({ state, className }: { state: RunState; className?: string }) {
  const meta = STATE_META[state];
  const active = meta.tone === "active";
  return (
    <span
      title={meta.description}
      data-state={state}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap",
        TONE_CLASSES[meta.tone],
        className,
      )}
    >
      <span
        aria-hidden
        className={cn(
          "size-1.5 rounded-full bg-current",
          state === "stalled" && "animate-stall",
          active && "shadow-[0_0_0_3px_color-mix(in_oklab,currentColor_22%,transparent)]",
        )}
      />
      {meta.label}
    </span>
  );
}

// ----------------------------------------------------------------------- errors

/** Untrusted text (tracebacks, plugin messages, log lines): text only, ANSI stripped. */
export function UntrustedText({ text, className, maxHeight = "16rem" }: { text: string; className?: string; maxHeight?: string }) {
  return (
    <pre
      className={cn(
        "overflow-auto rounded-lg bg-muted/60 p-3 font-mono text-xs leading-5 whitespace-pre-wrap text-foreground/90",
        className,
      )}
      style={{ maxHeight }}
    >
      {stripAnsi(text)}
    </pre>
  );
}

/** Seconds left of a countdown that starts at `seconds` (re-armed when it changes). */
export function useCountdown(seconds: number | null): number {
  const [left, setLeft] = useState(seconds ?? 0);
  useEffect(() => {
    setLeft(seconds ?? 0);
    if (!seconds) return undefined;
    const started = Date.now();
    const t = setInterval(() => {
      const rest = Math.max(0, Math.ceil(seconds - (Date.now() - started) / 1000));
      setLeft(rest);
      if (rest === 0) clearInterval(t);
    }, 250);
    return () => clearInterval(t);
  }, [seconds]);
  return left;
}

const ADVICE_ICON: Record<AdviceKind, ReactNode> = {
  rate: <Clock className="mt-0.5 size-4 shrink-0 text-warning" />,
  quota: <Gauge className="mt-0.5 size-4 shrink-0 text-warning" />,
  paused: <PauseCircle className="mt-0.5 size-4 shrink-0 text-warning" />,
  unauthenticated: <LogIn className="mt-0.5 size-4 shrink-0 text-info" />,
  forbidden: <Lock className="mt-0.5 size-4 shrink-0 text-warning" />,
  suspended: <Lock className="mt-0.5 size-4 shrink-0 text-warning" />,
};

function AdviceActions({ advice, onRetry }: { advice: Advice; onRetry?: (() => void) | undefined }) {
  const left = useCountdown(advice.retryAfter != null && advice.actions.some((a) => a.kind === "retry") ? advice.retryAfter : null);
  const actions = advice.actions.filter((a) => a.kind !== "retry" || onRetry);
  if (!actions.length) return null;
  return (
    <div className="flex flex-wrap gap-2 pt-1">
      {actions.map((a) =>
        a.kind === "retry" ? (
          <Button key="retry" size="sm" variant="outline" disabled={left > 0} onClick={onRetry}>
            <RefreshCw /> {left > 0 ? `Try again in ${left} s` : a.label}
          </Button>
        ) : a.kind === "signin" ? (
          <Button key="signin" size="sm" onClick={() => signIn()}>
            <LogIn /> {a.label}
          </Button>
        ) : (
          <Button key={a.label} size="sm" variant="outline" asChild>
            <Link to={a.to ?? "/"} {...(a.search ? { search: a.search } : {})}>
              {a.label}
            </Link>
          </Button>
        ),
      )}
    </div>
  );
}

/**
 * A problem the user can act on (sign-in, permissions, rate limits, quotas): what happened in
 * plain words, what to do next, and the server's code and detail one click away.
 */
export function AdviceNotice({ advice, problem, onRetry }: { advice: Advice; problem: Problem; onRetry?: (() => void) | undefined }) {
  const tone = advice.kind === "unauthenticated" ? "border-info/35 bg-info/6" : "border-warning/40 bg-warning/8";
  return (
    <div role="alert" data-advice={advice.kind} className={cn("grid gap-2 rounded-xl border p-4", tone)}>
      <div className="flex items-start gap-2">
        {ADVICE_ICON[advice.kind]}
        <div className="grid min-w-0 gap-1">
          <p className="font-semibold">{advice.title}</p>
          <p className="text-muted-foreground">{advice.message}</p>
          {advice.steps.length ? (
            <ul className="list-disc pl-5 text-sm text-muted-foreground">
              {advice.steps.map((s) => (
                <li key={s}>{s}</li>
              ))}
            </ul>
          ) : null}
          <AdviceActions advice={advice} onRetry={onRetry} />
          <details className="pt-1">
            <summary className="cursor-pointer text-xs text-muted-foreground">Details</summary>
            <p className="mt-1 font-mono text-xs text-muted-foreground">
              {problem.code}
              {problem.detail ? ` · ${problem.detail}` : ""}
            </p>
          </details>
        </div>
      </div>
    </div>
  );
}

/**
 * A problem from the API. Sign-in, permission, rate and quota problems get the advice notice.
 * Every other problem says what happened and what to do next in plain words
 * (`explainProblem`), then each issue as a plain sentence. The server's code, title and detail,
 * and each issue's code, JSON pointer and own text, are behind "Details" (closed at first; a
 * native disclosure, so Tab reaches it and Enter or Space opens it).
 */
export function ProblemNotice({
  problem,
  title,
  retryAfter = null,
  onRetry,
}: {
  problem: Problem;
  title?: string;
  retryAfter?: number | null;
  onRetry?: (() => void) | undefined;
}) {
  const ws = useWorkspace();
  const advice = adviseProblem(problem, {
    retryAfter,
    role: ws.mode === "session" ? (ws.current?.role ?? null) : null,
    projectKey: ws.current?.key ?? null,
    tenantSuspended: ws.current?.tenant.status === "suspended",
  });
  if (advice) return <AdviceNotice advice={advice} problem={problem} onRetry={onRetry} />;
  const words = explainProblem(problem);
  const headline = title ?? words.title;
  const issues = problem.errors ?? [];
  return (
    <div role="alert" className="grid gap-2 rounded-xl border border-destructive/35 bg-destructive/6 p-4">
      <div className="flex items-start gap-2">
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" />
        <div className="grid min-w-0 gap-1" data-testid="problem-plain">
          <p className="font-semibold">{headline}</p>
          <p className="text-muted-foreground">{words.message}</p>
          <p>{words.next}</p>
          {onRetry && words.retry ? (
            <div className="pt-1">
              <Button size="sm" variant="outline" onClick={onRetry}>
                <RefreshCw /> Try again
              </Button>
            </div>
          ) : null}
        </div>
      </div>
      {issues.length ? <PlainIssues issues={issues} /> : null}
      <details className="text-xs text-muted-foreground">
        <summary className="focus-ring w-fit cursor-pointer rounded-sm">Details</summary>
        <div className="mt-1.5 grid gap-1">
          <p className="font-mono">{problem.code}</p>
          {/* each of the server's texts is on the page one time only */}
          {problem.title !== headline ? <p>{problem.title}</p> : null}
          {problem.detail ? <p className="[overflow-wrap:anywhere]">{problem.detail}</p> : null}
          {issues.length ? <RawIssues issues={issues} /> : null}
        </div>
      </details>
      {problem.untrusted_text ? (
        <details>
          <summary className="cursor-pointer text-xs text-muted-foreground">Output from the run (untrusted)</summary>
          <UntrustedText text={problem.untrusted_text} className="mt-2" />
        </details>
      ) : null}
    </div>
  );
}

export function ErrorNotice({ error, title, onRetry }: { error: unknown; title?: string; onRetry?: () => void }) {
  if (error instanceof ApiError && error.problem) {
    return <ProblemNotice problem={error.problem} retryAfter={error.retryAfter} onRetry={onRetry} {...(title ? { title } : {})} />;
  }
  return (
    <div role="alert" className="flex items-start gap-2 rounded-xl border border-destructive/35 bg-destructive/6 p-4">
      <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" />
      <div>
        {title ? <p className="font-semibold">{title}</p> : null}
        <p className="text-muted-foreground">{errorMessage(error)}</p>
      </div>
    </div>
  );
}

const SEVERITY_CLASS = {
  error: "text-destructive",
  warning: "text-warning",
  info: "text-info",
} as const;

const SEVERITY_DOT = {
  error: "bg-destructive",
  warning: "bg-warning",
  info: "bg-info",
} as const;

/** What a reader hears before a finding that is not an error (the colour alone does not say it). */
const SEVERITY_WORD = { error: null, warning: "Warning: ", info: "Note: " } as const;

const issueKey = (issue: Issue, i: number): string => `${issue.code}-${issue.pointer ?? ""}-${i}`;

/** One issue in plain words: the field's name, what is wrong, and the server's suggestion. */
function PlainIssue({ issue }: { issue: Issue }) {
  const field = fieldName(issue.pointer);
  const sev = issue.severity ?? "error";
  return (
    <>
      <span aria-hidden className={cn("mt-[0.45rem] size-1.5 shrink-0 rounded-full", SEVERITY_DOT[sev])} />
      <span className="grid min-w-0 flex-1 gap-0.5">
        {SEVERITY_WORD[sev] ? <span className="sr-only">{SEVERITY_WORD[sev]}</span> : null}
        {field ? (
          <span>
            <span className="font-medium">{field.name}</span>
            {field.where ? <span className="text-xs text-muted-foreground"> in {field.where}</span> : null}
          </span>
        ) : null}
        <span>{plainIssue(issue)}</span>
        {issue.suggested_action ? <span className="text-xs text-muted-foreground">{issue.suggested_action}</span> : null}
      </span>
    </>
  );
}

/** The issues as plain sentences (a button for each when the page can go to the place). */
function PlainIssues({ issues, onSelect }: { issues: readonly Issue[]; onSelect?: ((issue: Issue) => void) | undefined }) {
  return (
    <ul aria-label="What to correct" className="grid gap-1.5">
      {issues.map((issue, i) => (
        <li key={issueKey(issue, i)}>
          {onSelect ? (
            <button
              type="button"
              onClick={() => onSelect(issue)}
              className="focus-ring flex w-full items-start gap-2 rounded-md px-2 py-1 text-left text-sm hover:bg-surface-hover"
            >
              <PlainIssue issue={issue} />
            </button>
          ) : (
            <div className="flex items-start gap-2 px-2 py-1 text-sm">
              <PlainIssue issue={issue} />
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

/**
 * What support and expert users need of each issue, in the order of the plain list: its code,
 * its JSON pointer, and the validator's own text where the plain sentence replaced it.
 */
function RawIssues({ issues }: { issues: readonly Issue[] }) {
  return (
    <div role="group" aria-label="Code and place of each item" className="grid gap-1">
      {issues.map((issue, i) => (
        <p key={issueKey(issue, i)} className="flex flex-wrap items-baseline gap-x-2">
          <span className={cn("font-mono font-semibold", SEVERITY_CLASS[issue.severity ?? "error"])}>{issue.code}</span>
          {issue.pointer ? <span className="font-mono [overflow-wrap:anywhere]">{issue.pointer}</span> : null}
          {plainIssue(issue) !== issue.message ? <span>{issue.message}</span> : null}
        </p>
      ))}
    </div>
  );
}

/**
 * A list of validation issues. v0.23: each issue is a plain sentence with the name of its
 * field; the codes and JSON pointers are behind one "Details" under the list.
 */
export function IssueList({ issues, onSelect }: { issues: readonly Issue[]; onSelect?: (issue: Issue) => void }) {
  return (
    <div className="grid gap-1.5">
      <PlainIssues issues={issues} onSelect={onSelect} />
      {issues.length ? (
        <details className="px-2 text-xs text-muted-foreground">
          <summary className="focus-ring w-fit cursor-pointer rounded-sm">Details</summary>
          <div className="mt-1.5">
            <RawIssues issues={issues} />
          </div>
        </details>
      ) : null}
    </div>
  );
}

// ----------------------------------------------------------------------- query wrapper

export function QueryView<T>({
  query,
  children,
  loading,
  errorTitle,
}: {
  query: Pick<UseQueryResult<T>, "data" | "error" | "isPending" | "isError">;
  children: (data: T) => ReactNode;
  loading?: ReactNode;
  errorTitle?: string;
}) {
  if (query.isPending) return <>{loading ?? <LoadingRows />}</>;
  if (query.isError) return <ErrorNotice error={query.error} {...(errorTitle ? { title: errorTitle } : {})} />;
  return <>{children(query.data as T)}</>;
}

export function LoadingRows({ rows = 4 }: { rows?: number }) {
  return (
    <div className="grid gap-2" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-9" />
      ))}
    </div>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <Loader2 aria-hidden className={cn("size-4 animate-spin", className)} />;
}

// ----------------------------------------------------------------------- small widgets

export function CopyButton({ value, label = "Copy", onCopied }: { value: string; label?: string; onCopied?: () => void }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      variant="ghost"
      size="icon-sm"
      aria-label={label}
      title={label}
      onClick={() => {
        void navigator.clipboard?.writeText(value).then(() => {
          setDone(true);
          onCopied?.();
          setTimeout(() => setDone(false), 1200);
        });
      }}
    >
      {done ? <Check className="text-success" /> : <Copy />}
    </Button>
  );
}

export function Mono({ children, className, title }: { children: ReactNode; className?: string; title?: string }) {
  return (
    <span className={cn("font-mono text-xs tracking-tight", className)} title={title}>
      {children}
    </span>
  );
}

export function KeyValues({ items, className }: { items: [ReactNode, ReactNode][]; className?: string }) {
  return (
    <dl className={cn("grid grid-cols-[minmax(8rem,auto)_1fr] gap-x-6 gap-y-2 text-sm", className)}>
      {items.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="min-w-0 break-words">{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Pretty JSON shown as text (never interpreted). */
export function JsonBlock({ value, className, maxHeight = "28rem" }: { value: unknown; className?: string; maxHeight?: string }) {
  let text: string;
  try {
    text = JSON.stringify(value, null, 2) ?? "null";
  } catch {
    text = "(cannot show as JSON)";
  }
  return (
    <pre
      className={cn("overflow-auto rounded-lg bg-muted/50 p-3 font-mono text-xs leading-5", className)}
      style={{ maxHeight }}
    >
      {text}
    </pre>
  );
}
