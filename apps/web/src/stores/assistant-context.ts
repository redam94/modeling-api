/**
 * What the assistant (v0.24) knows about where the person is, and whether its panel is open.
 *
 * A page registers what is on screen as typed ids only: a kind, an id and, for a dataset, a
 * spec or a model, a version (`mapi_spec.assistant.PageContext`). {@link cleanContext} builds
 * the stored value field by field, so no text of a page, no data value and no other key can
 * ride along. The server reads the thing again with the person's own permissions: the context
 * is a pointer, never a source of facts.
 *
 * Pages nest (a Guided step shows a spec and, after a fit, its model), so registrations are a
 * stack: the newest is the context, and a page that leaves removes only its own entry.
 *
 * This module is small on purpose: the signed-in shell, the pages and the help beside a
 * metric import it, and the panel itself is a lazy chunk. The only things kept in the browser
 * are whether the panel was open and its size. No conversation and no context is stored.
 */
import { useEffect } from "react";
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

/** `mapi_spec.assistant.PageKind`. */
export const PAGE_KINDS = ["dataset", "spec", "run", "model", "exploration", "workflow", "report"] as const;
export type PageKind = (typeof PAGE_KINDS)[number];

/** `mapi_spec.assistant.PageContext`: nothing but these three fields. */
export interface PageContext {
  kind: PageKind;
  id: string;
  version?: number;
}

/** The tasks of the panel (`mapi_spec.assistant.AssistantTask`). */
export const ASSISTANT_TASKS = ["explain", "choose_model", "setup_analysis", "report_plan"] as const;
export type AssistantTaskId = (typeof ASSISTANT_TASKS)[number];

export type PanelSize = "normal" | "wide";

/** An entry point asked for the panel on a task (the help beside a metric names its term). */
export interface AssistantRequest {
  seq: number;
  task: AssistantTaskId;
  /** A glossary key of the app (a slug), never free text. */
  term?: string;
}

/** `mapi_spec.storage.SEGMENT_RE`: what an id may be. */
const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
/** The kinds that have a version (a spec's revision). */
const VERSIONED: ReadonlySet<string> = new Set(["dataset", "spec", "model"]);
/** `mapi_spec._types.SLUG_RE`, at most 64 characters: a glossary key. */
const TERM_RE = /^[a-z0-9][a-z0-9_.-]{0,63}$/;

/**
 * The context as it may be stored and sent: `kind`, `id` and (where the kind has one) a
 * whole `version` of 1 or more, each checked, in a new object. Anything else gives `null`.
 */
export function cleanContext(value: unknown): PageContext | null {
  if (typeof value !== "object" || value === null) return null;
  const v = value as Record<string, unknown>;
  const kind = PAGE_KINDS.find((k) => k === v.kind);
  if (!kind || typeof v.id !== "string" || !ID_RE.test(v.id)) return null;
  const version = v.version;
  if (VERSIONED.has(kind) && typeof version === "number" && Number.isInteger(version) && version >= 1) return { kind, id: v.id, version };
  return { kind, id: v.id };
}

interface Entry {
  token: number;
  context: PageContext;
}

export interface AssistantState {
  /** The panel is open. In memory only: a page load starts with the panel closed. */
  open: boolean;
  /** The width of the panel (kept per browser). */
  size: PanelSize;
  /** What the mounted pages registered, oldest first. */
  entries: Entry[];
  /** The token of the entry the person cleared ("do not look at this"), or `null`. */
  clearedToken: number | null;
  /** The newest request of an entry point, or `null`. */
  request: AssistantRequest | null;
  /** The shell shows the assistant's button now (entry points on a page show only then). */
  launchers: number;
  /** Counts the Guided drafts the panel wrote: Guided's first step reads its draft again. */
  draftSeq: number;
  setOpen: (open: boolean) => void;
  setSize: (size: PanelSize) => void;
  /** Add a context and get the token that removes it (`null`: the value was not a context). */
  register: (context: unknown) => number | null;
  unregister: (token: number) => void;
  /** The person does not want the assistant to look at the page. */
  clearContext: () => void;
  /** Open the panel on a task. */
  ask: (task: AssistantTaskId, term?: string) => void;
  /** The shell's button mounted (`+1`) or left (`-1`). */
  countLauncher: (by: 1 | -1) => void;
  /** The panel wrote a Guided draft. */
  bumpDraft: () => void;
}

let nextToken = 1;
let nextSeq = 1;

export const useAssistant = create<AssistantState>()(
  persist(
    (set) => ({
      open: false,
      size: "normal",
      entries: [],
      clearedToken: null,
      request: null,
      launchers: 0,
      draftSeq: 0,
      setOpen: (open) => set({ open }),
      setSize: (size) => set({ size: size === "wide" ? "wide" : "normal" }),
      register: (context) => {
        const clean = cleanContext(context);
        if (!clean) return null;
        const token = nextToken++;
        set((s) => ({ entries: [...s.entries, { token, context: clean }] }));
        return token;
      },
      unregister: (token) => set((s) => ({ entries: s.entries.filter((e) => e.token !== token), clearedToken: s.clearedToken === token ? null : s.clearedToken })),
      clearContext: () => set((s) => ({ clearedToken: s.entries.at(-1)?.token ?? null })),
      ask: (task, term) => {
        if (!ASSISTANT_TASKS.includes(task)) return;
        const request: AssistantRequest = { seq: nextSeq++, task, ...(typeof term === "string" && TERM_RE.test(term) ? { term } : {}) };
        set({ open: true, request });
      },
      countLauncher: (by) => set((s) => ({ launchers: Math.max(0, s.launchers + by) })),
      bumpDraft: () => set((s) => ({ draftSeq: s.draftSeq + 1 })),
    }),
    {
      name: "mapi.assistant",
      version: 1,
      storage: createJSONStorage(() => localStorage),
      // Only the size leaves memory: no context, no request, no conversation. Not `open`
      // either: the conversation is in memory only, so a panel that opened by itself after a
      // page load was empty, and it covered the buttons at the right of the page's header.
      partialize: (s) => ({ size: s.size }),
      merge: (persisted, current) => {
        const p = (persisted ?? {}) as Partial<AssistantState>;
        return { ...current, open: false, size: p.size === "wide" ? "wide" : "normal" };
      },
    },
  ),
);

/** The context the panel works with: the newest registered one, unless the person cleared it. */
export function currentContext(state: Pick<AssistantState, "entries" | "clearedToken">): PageContext | null {
  const top = state.entries.at(-1);
  return top && top.token !== state.clearedToken ? top.context : null;
}

/** The shell shows the assistant's button, so an entry point on the page can open the panel. */
export function useAssistantPresent(): boolean {
  return useAssistant((s) => s.launchers > 0);
}

/** The context of the page the person is on (`null`: none, or they cleared it). */
export function useCurrentContext(): PageContext | null {
  // the entry's object is stable between renders, so the selector returns the same value
  return useAssistant(currentContext);
}

/** The page registered something, also when the person cleared it (the panel offers it again). */
export function usePageHasContext(): boolean {
  return useAssistant((s) => s.entries.length > 0);
}

/**
 * Register what the page shows while it is mounted. Pass `null` while the page does not know
 * it yet. Leaving the page removes this registration, and only this one.
 */
export function useAssistantContext(context: PageContext | null | undefined): void {
  const kind = context?.kind;
  const id = context?.id;
  const version = context?.version;
  useEffect(() => {
    if (!kind || !id) return;
    const { register, unregister } = useAssistant.getState();
    const token = register({ kind, id, version });
    if (token === null) return;
    return () => unregister(token);
  }, [kind, id, version]);
}
