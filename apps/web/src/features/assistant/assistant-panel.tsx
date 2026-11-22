/**
 * The assistant's panel (v0.24): a side panel on signed-in pages (a sheet from the bottom on a
 * phone) with the four tasks. One lazy chunk (`assistant-panel-*`), loaded by the shell's
 * button the first time it opens. Share links and the client portal have no shell and never
 * load it.
 *
 * - It is not modal: the page beside it stays usable, Escape closes it, focus moves in when it
 *   opens and goes back to the button when it closes.
 * - It works on what the page registered (`stores/assistant-context.ts`): typed ids only. The
 *   panel says what it looks at in plain words and the person can turn that off.
 * - Each task draws its result from the structured result the server validated (`results.tsx`),
 *   and an action is only ever a confirmation card (`proposal-card.tsx`).
 * - When the assistant cannot answer, the panel says why and shows the task's own way with no
 *   model, right there (`own-way.tsx`). With no key the panel is still a way into each task.
 * - The conversation is in the memory of this component only. It is never stored, and a new
 *   person or a new project gets a new panel (the shell keys it).
 * - The panel never asks for a key: it links to "Your assistant key" in Settings.
 */
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Loader2, Maximize2, Minimize2, RotateCcw, SendHorizontal, X } from "lucide-react";
import { Dialog as DialogPrimitive } from "radix-ui";
import { useEffect, useReducer, useRef, useState } from "react";

import { useDataset, useModel, useProjectScope, useRun, useSpec } from "@/api/queries";
import type { AssistantPanelProps } from "@/components/shell/assistant-launcher";
import { InlineMessage } from "@/components/ods";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlays";
import { useEffectivePersona, useGuidedLock } from "@/features/guided/persona";
import { shortId } from "@/lib/format";
import { cn } from "@/lib/utils";
import { ASSISTANT_TASKS, useAssistant, useCurrentContext, usePageHasContext, type PageContext } from "@/stores/assistant-context";

import { invalidateAvailability, useAssistantAvailability } from "./api";
import { fallbackLink, taskFallback, type AssistantFallbackKind, type AssistantTask } from "./copy";
import { OwnWay, ReportEntry, termEntry } from "./own-way";
import { canAskAgain, CONVERSATION_FULL, fallbackWords, KIND_WORD, NEW_CONVERSATION, PANEL_DESCRIPTION, PANEL_TITLE, stopWords, TASK_INTRO, TASK_LABEL } from "./panel-copy";
import { ProposalCard } from "./proposal-card";
import { ChooserView, ExplanationView, SetupView } from "./results";
import { conversationReducer, emptyConversation, isFull, MAX_USER_CHARS, postTurn, sendBlock, stopOf, turnRequest, type Conversation, type ConversationAction, type Exchange, type Stop, type TurnTask } from "./turns";
import { useLive } from "./use-live";

const TURN_TASKS: readonly TurnTask[] = ["explain", "choose_model", "setup_analysis"];
const isTurnTask = (t: AssistantTask): t is TurnTask => (TURN_TASKS as readonly string[]).includes(t);

type Conversations = Record<TurnTask, Conversation>;
const noConversations: Conversations = { explain: emptyConversation, choose_model: emptyConversation, setup_analysis: emptyConversation };

function conversationsReducer(state: Conversations, action: { task: TurnTask; action: ConversationAction }): Conversations {
  return { ...state, [action.task]: conversationReducer(state[action.task], action.action) };
}

/** The reasons that hold until the person changes something in Settings (or tomorrow comes). */
const LASTING: ReadonlySet<AssistantFallbackKind> = new Set(["no_key", "key_invalid", "off", "residency", "project_data_off", "budget"]);

// ------------------------------------------------------------------------------ what the page shows

function ModelName({ id }: { id: string }) {
  return <>{useModel(id).data?.name ?? shortId(id)}</>;
}
function DatasetName({ id }: { id: string }) {
  return <>{useDataset(id).data?.name ?? shortId(id)}</>;
}
function SpecName({ id }: { id: string }) {
  return <>{useSpec(id).data?.name ?? shortId(id)}</>;
}
function RunName({ id }: { id: string }) {
  const name = useRun(id, { poll: false }).data?.name?.trim();
  return <>{name || shortId(id)}</>;
}

/** "the model weekly-sales, version 3": the kind in plain words and the thing's own name, read by the app. */
function ContextWords({ context }: { context: PageContext }) {
  const version = context.version !== undefined ? `, ${context.kind === "spec" ? "revision" : "version"} ${context.version}` : "";
  return (
    <span className="[overflow-wrap:anywhere]">
      the {KIND_WORD[context.kind] ?? "page"}{" "}
      {context.kind === "model" ? <ModelName id={context.id} /> : context.kind === "dataset" ? <DatasetName id={context.id} /> : context.kind === "spec" ? <SpecName id={context.id} /> : context.kind === "run" ? <RunName id={context.id} /> : shortId(context.id)}
      {version}
    </span>
  );
}

function ContextLine({ context, hasContext }: { context: PageContext | null; hasContext: boolean }) {
  if (!hasContext) {
    return (
      <p className="text-xs text-muted-foreground" data-testid="assistant-context">
        About: nothing on this page. Open a model, a run or a dataset to ask about it.
      </p>
    );
  }
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground" data-testid="assistant-context">
      {context ? (
        <>
          <span>
            About: <ContextWords context={context} />
          </span>
          <button type="button" className="link" onClick={() => useAssistant.getState().clearContext()}>
            Do not use this page
          </button>
        </>
      ) : (
        <>
          <span>About: nothing. The assistant does not look at this page.</span>
          <button type="button" className="link" onClick={() => useAssistant.setState({ clearedToken: null })}>
            Use this page
          </button>
        </>
      )}
    </p>
  );
}

// ------------------------------------------------------------------------------ notices

function SettingsLink({ kind }: { kind: AssistantFallbackKind }) {
  if (kind !== "no_key" && kind !== "key_invalid" && kind !== "project_data_off") return null;
  const link = fallbackLink(kind);
  return (
    <Link to="/settings" hash={link.hash} className="link text-sm">
      {link.label}
    </Link>
  );
}

/** The assistant does not do this task now: why, where to change that, and the task's own way. */
function Unavailable({ kind, task, context, term, locked, guided }: { kind: AssistantFallbackKind; task: AssistantTask; context: PageContext | null; term: string | null; locked: boolean; guided: boolean }) {
  return (
    <div className="grid gap-3" data-testid={`assistant-unavailable-${kind}`}>
      <InlineMessage tone={kind === "budget" ? "warning" : "info"} role="none" action={<SettingsLink kind={kind} />}>
        {fallbackWords(kind, task)}
      </InlineMessage>
      <OwnWay task={task} context={context} term={term} locked={locked} guided={guided} />
    </div>
  );
}

function Question({ text, pending = false }: { text: string; pending?: boolean }) {
  return (
    <div data-testid="assistant-question" className="flex justify-end">
      <p className={cn("max-w-[85%] rounded-2xl rounded-tr-sm bg-accent px-3.5 py-2.5 text-sm break-words whitespace-pre-wrap text-accent-foreground", pending && "opacity-80")}>
        <span className="sr-only">You: </span>
        {text}
      </p>
    </div>
  );
}

// ------------------------------------------------------------------------------ one turn task

const PLACEHOLDER: Readonly<Record<TurnTask, string>> = {
  explain: "Ask about what this page shows",
  choose_model: "Say what you want to know and what data you have",
  setup_analysis: "Say what you want to learn from this data (optional)",
};

const WORKING: Readonly<Record<TurnTask, string>> = {
  explain: "The assistant reads what the page shows…",
  choose_model: "The assistant reads the catalog…",
  setup_analysis: "The assistant looks at the dataset…",
};

/** Questions to start with, by what the page shows. They are the person's own words once selected. */
function suggestionsFor(task: TurnTask, context: PageContext | null): string[] {
  if (task === "choose_model") return ["I want to know what my marketing spend adds to sales.", "I want a forecast of next quarter's sales."];
  if (task === "setup_analysis") return ["Set up an analysis of this data."];
  switch (context?.kind) {
    case "model":
      return ["Can I trust this model?", "What do these results mean for my business?"];
    case "run":
      return ["What happened in this run?", "Why did this run fail, and what do I do next?"];
    case "dataset":
      return ["Is this data ready for a model?"];
    case "spec":
      return ["What is wrong with this spec, and how do I correct it?"];
    default:
      return ["What can I do first in this project?"];
  }
}

interface TurnTaskProps {
  task: TurnTask;
  conversation: Conversation;
  context: PageContext | null;
  term: string | null;
  locked: boolean;
  guided: boolean;
  onSend: (text: string) => void;
  onReset: () => void;
}

function Answer({ exchange, context, locked, guided }: { exchange: Exchange; context: PageContext | null; locked: boolean; guided: boolean }) {
  const r = exchange.result;
  return (
    <div className="grid gap-3" data-testid="assistant-answer">
      {r.kind === "explanation" ? (
        <ExplanationView result={r} context={context} options={{ guided, locked }} />
      ) : r.kind === "chooser" ? (
        <ChooserView result={r} />
      ) : (
        <SetupView result={r} />
      )}
      {exchange.proposals.map((p) => (
        <ProposalCard key={p.id} proposal={p} locked={locked} />
      ))}
    </div>
  );
}

function StopNotice({ why, task, onAgain, onReset }: { why: Stop; task: TurnTask; onAgain: () => void; onReset: () => void }) {
  const again = why.kind === "error" || (why.kind === "fallback" && canAskAgain(why.fallback));
  const tone = why.kind === "history" || why.kind === "access" || why.kind === "error" ? "error" : "warning";
  return (
    <div data-testid={`assistant-stop-${why.kind === "fallback" ? why.fallback : why.kind}`}>
      <InlineMessage
        tone={tone}
        action={
          why.kind === "history" ? (
            <Button size="sm" variant="secondary" onClick={onReset}>
              {NEW_CONVERSATION}
            </Button>
          ) : again ? (
            <Button size="sm" variant="secondary" onClick={onAgain}>
              Ask again
            </Button>
          ) : why.kind === "fallback" ? (
            <SettingsLink kind={why.fallback} />
          ) : undefined
        }
      >
        {stopWords(why, task)}
      </InlineMessage>
    </div>
  );
}

function TurnTaskView({ task, conversation, context, term, locked, guided, onSend, onReset }: TurnTaskProps) {
  const [draft, setDraft] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const count = conversation.exchanges.length + (conversation.pending ? 1 : 0) + (conversation.stopped ? 1 : 0);
  useEffect(() => {
    const el = log.current?.lastElementChild;
    if (count && el instanceof HTMLElement) el.scrollIntoView?.({ block: "nearest" });
  }, [count]);
  const full = isFull(conversation);
  const empty = count === 0;
  const submit = (text: string) => {
    if (sendBlock(conversation, text) !== null) return;
    onSend(text);
    setDraft("");
  };
  const stopped = conversation.stopped;
  // After the history is refused or access is lost, a new question would be refused too.
  const closed = stopped?.why.kind === "history" || stopped?.why.kind === "access";
  // setup_analysis works with no words of the person: the dataset on the page is the question
  const emptyAllowed = task === "setup_analysis" && context?.kind === "dataset";
  return (
    <div className="grid gap-4">
      <p className="text-sm text-muted-foreground">{TASK_INTRO[task]}</p>
      {task === "setup_analysis" && context?.kind !== "dataset" ? (
        <p className="text-sm text-muted-foreground" data-testid="assistant-setup-hint">
          Open a dataset first, or name the dataset in your words. The assistant then proposes an analysis of it.
        </p>
      ) : null}
      <div ref={log} role="log" aria-live="polite" aria-relevant="additions" aria-label="Conversation" className="grid content-start gap-4">
        {conversation.exchanges.map((e, i) => (
          <div key={i} className="grid gap-3">
            <Question text={e.question} />
            <Answer exchange={e} context={context} locked={locked} guided={guided} />
          </div>
        ))}
        {conversation.pending !== null ? (
          <div className="grid gap-3">
            <Question text={conversation.pending} pending />
            <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
              <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
              {WORKING[task]}
            </p>
          </div>
        ) : null}
        {stopped ? (
          <div className="grid gap-3">
            <Question text={stopped.question} />
            <StopNotice why={stopped.why} task={task} onAgain={() => submit(stopped.question)} onReset={onReset} />
            {stopped.why.kind !== "history" && stopped.why.kind !== "access" ? <OwnWay task={task} context={context} term={term} locked={locked} guided={guided} /> : null}
          </div>
        ) : null}
      </div>
      {full && conversation.pending === null ? (
        <InlineMessage tone="info" action={<Button size="sm" variant="secondary" onClick={onReset}>{NEW_CONVERSATION}</Button>}>
          {CONVERSATION_FULL}
        </InlineMessage>
      ) : null}
      {empty ? (
        <ul className="grid gap-2" aria-label="Questions to start with">
          {suggestionsFor(task, context).map((s) => (
            <li key={s}>
              <button type="button" onClick={() => submit(s)} className="focus-ring w-full rounded-xl border bg-card px-3.5 py-2.5 text-left text-sm text-foreground transition-colors hover:border-primary hover:bg-accent">
                {s}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <form
        className="grid gap-1.5"
        onSubmit={(e) => {
          e.preventDefault();
          submit(draft.trim() || (emptyAllowed ? "Set up an analysis of this data." : ""));
        }}
      >
        <div className="flex items-end gap-2">
          <textarea
            data-testid="assistant-input"
            aria-label="Your question"
            rows={2}
            maxLength={MAX_USER_CHARS}
            value={draft}
            disabled={full || closed}
            placeholder={PLACEHOLDER[task]}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                submit(draft);
              }
            }}
            className="focus-ring max-h-40 min-h-11 flex-1 resize-none rounded-lg border border-input bg-card px-3 py-2 text-sm text-foreground placeholder:text-hint disabled:opacity-60"
          />
          <Button type="submit" size="icon" aria-label="Send" disabled={closed || conversation.pending !== null || full || (!draft.trim() && !emptyAllowed)}>
            {conversation.pending !== null ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden /> : <SendHorizontal aria-hidden />}
          </Button>
        </div>
        <p className="text-2xs text-hint">Enter sends. Shift+Enter starts a new line. Your words go to Google under your own key.</p>
      </form>
    </div>
  );
}

// ------------------------------------------------------------------------------ the panel

export default function AssistantPanel({ returnFocus }: AssistantPanelProps) {
  const open = useAssistant((s) => s.open);
  const setOpen = useAssistant((s) => s.setOpen);
  const size = useAssistant((s) => s.size);
  const setSize = useAssistant((s) => s.setSize);
  const request = useAssistant((s) => s.request);
  const context = useCurrentContext();
  const hasContext = usePageHasContext();
  const scope = useProjectScope();
  const qc = useQueryClient();
  const lock = useGuidedLock();
  const guided = useEffectivePersona() === "guided";
  const availability = useAssistantAvailability(open);
  const live = useLive();

  const [task, setTask] = useState<AssistantTask>("explain");
  /** The name the person asked about with "Explain this" (a glossary key). */
  const [term, setTerm] = useState<string | null>(null);
  const [conversations, dispatch] = useReducer(conversationsReducer, noConversations);
  const content = useRef<HTMLDivElement>(null);
  /** The turn on its way, by task: a newer turn, a new conversation or the end of the panel makes it stale. */
  const inflight = useRef<Partial<Record<TurnTask, { gen: number; ctrl: AbortController }>>>({});
  const gen = useRef(0);

  useEffect(
    () => () => {
      gen.current += 1;
      for (const turn of Object.values(inflight.current)) turn?.ctrl.abort();
    },
    [],
  );

  const send = (t: TurnTask, text: string) => {
    const conversation = conversations[t];
    if (sendBlock(conversation, text) !== null) return;
    // "Choose a model" is about the catalog. A setup is about a dataset. An explanation is about the page.
    const about = t === "choose_model" ? null : t === "setup_analysis" ? (context?.kind === "dataset" ? context : null) : context;
    const body = turnRequest(t, conversation, text, about);
    inflight.current[t]?.ctrl.abort();
    const mine = { gen: ++gen.current, ctrl: new AbortController() };
    inflight.current[t] = mine;
    dispatch({ task: t, action: { type: "send", text: text.trim() } });
    const current = () => live.current && inflight.current[t] === mine;
    postTurn(body, scope.headers, mine.ctrl.signal).then(
      (response) => {
        if (!current()) return;
        if (response.fallback) {
          dispatch({ task: t, action: { type: "stopped", why: { kind: "fallback", fallback: response.fallback.kind }, conversationId: response.conversation_id } });
          // the tabs then show this reason without a second question
          if (LASTING.has(response.fallback.kind)) void invalidateAvailability(qc);
        } else dispatch({ task: t, action: { type: "replied", response } });
      },
      (error: unknown) => {
        if (current()) dispatch({ task: t, action: { type: "stopped", why: stopOf(error) } });
      },
    );
  };

  const reset = (t: TurnTask) => {
    inflight.current[t]?.ctrl.abort();
    delete inflight.current[t];
    dispatch({ task: t, action: { type: "reset" } });
    if (t === "explain") setTerm(null);
  };

  // An entry point of a page asked for a task ("Explain this" names its term).
  const [asked, setAsked] = useState<{ seq: number; text: string } | null>(null);
  const seen = useRef(0);
  useEffect(() => {
    if (!request || request.seq === seen.current) return;
    seen.current = request.seq;
    setTask(request.task);
    if (request.task !== "explain") return;
    const entry = termEntry(request.term);
    setTerm(entry ? (request.term ?? null) : null);
    if (entry) setAsked({ seq: request.seq, text: `What does "${entry.label}" mean on this page?` });
  }, [request]);
  const blockedExplain = taskFallback(availability.data, "explain");
  const settled = !availability.isPending;
  useEffect(() => {
    if (!asked || !settled) return;
    setAsked(null);
    // the click on "Explain this" is the question; with no assistant, the glossary entry answers it
    if (blockedExplain === null) send("explain", asked.text);
    // `send` reads the conversation of this render: the question is sent one time, for this request
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked, settled, blockedExplain]);

  const wide = size === "wide";
  const active = isTurnTask(task) ? conversations[task] : null;
  const started = active !== null && (active.exchanges.length > 0 || active.stopped !== null || active.pending !== null);

  return (
    <DialogPrimitive.Root open={open} onOpenChange={setOpen} modal={false}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Content
          ref={content}
          data-testid="assistant-panel"
          aria-describedby="assistant-panel-description"
          onOpenAutoFocus={(e) => {
            e.preventDefault();
            // The selected task's tab: it is there in every state of the panel (a question field is not).
            content.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus();
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            returnFocus.current?.focus();
          }}
          // Not modal: working on the page beside the panel never closes it.
          onInteractOutside={(e) => e.preventDefault()}
          className={cn(
            "fixed z-40 flex flex-col border bg-popover text-popover-foreground shadow-2xl print:hidden",
            "inset-y-0 right-0 border-y-0 border-r-0",
            wide ? "w-[min(720px,100vw)]" : "w-[min(440px,100vw)]",
            "max-sm:inset-x-0 max-sm:top-auto max-sm:bottom-0 max-sm:h-[85svh] max-sm:w-full max-sm:rounded-t-2xl max-sm:border-x-0 max-sm:border-b-0",
          )}
        >
          <header className="grid gap-2 border-b px-4 py-3">
            <div className="flex items-start gap-2">
              <div className="grid min-w-0 flex-1 gap-0.5">
                <DialogPrimitive.Title className="font-display text-base font-semibold text-foreground">{PANEL_TITLE}</DialogPrimitive.Title>
                <DialogPrimitive.Description id="assistant-panel-description" className="text-xs text-muted-foreground">
                  {PANEL_DESCRIPTION}
                </DialogPrimitive.Description>
              </div>
              {started && isTurnTask(task) ? (
                <Button variant="ghost" size="sm" className="px-2.5" onClick={() => reset(task)}>
                  <RotateCcw /> {NEW_CONVERSATION}
                </Button>
              ) : null}
              <button
                type="button"
                aria-label={wide ? "Make the panel narrower" : "Make the panel wider"}
                onClick={() => setSize(wide ? "normal" : "wide")}
                className="focus-ring rounded-md p-1.5 text-muted-foreground hover:bg-surface-hover hover:text-foreground max-sm:hidden"
              >
                {wide ? <Minimize2 className="size-4" aria-hidden /> : <Maximize2 className="size-4" aria-hidden />}
              </button>
              <DialogPrimitive.Close className="focus-ring rounded-md p-1.5 text-muted-foreground hover:bg-surface-hover hover:text-foreground" aria-label="Close the assistant">
                <X className="size-4" aria-hidden />
              </DialogPrimitive.Close>
            </div>
            <ContextLine context={context} hasContext={hasContext} />
          </header>

          <Tabs value={task} onValueChange={(t) => setTask(ASSISTANT_TASKS.find((x) => x === t) ?? "explain")} className="flex min-h-0 flex-1 flex-col">
            {/* Four names do not fit one row of the 440 px panel (the last was cut off): two rows of two there, one row in the wide panel. */}
            <TabsList aria-label="What the assistant helps with" className={cn("grid h-auto shrink-0 gap-1 overflow-visible border-b px-3 py-2", wide ? "grid-cols-4" : "grid-cols-2")}>
              {ASSISTANT_TASKS.map((t) => (
                <TabsTrigger key={t} value={t} className="justify-center">
                  {TASK_LABEL[t]}
                </TabsTrigger>
              ))}
            </TabsList>
            <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-4">
              {ASSISTANT_TASKS.map((t) => {
                const blocked = taskFallback(availability.data, t);
                return (
                  <TabsContent key={t} value={t} className="pt-4">
                    {blocked ? (
                      <div className="grid gap-3">
                        <p className="text-sm text-muted-foreground">{TASK_INTRO[t]}</p>
                        <Unavailable kind={blocked} task={t} context={context} term={t === "explain" ? term : null} locked={lock.locked} guided={guided} />
                      </div>
                    ) : isTurnTask(t) ? (
                      <TurnTaskView
                        task={t}
                        conversation={conversations[t]}
                        context={context}
                        term={t === "explain" ? term : null}
                        locked={lock.locked}
                        guided={guided}
                        onSend={(text) => send(t, text)}
                        onReset={() => reset(t)}
                      />
                    ) : (
                      <div className="grid gap-3">
                        <p className="text-sm text-muted-foreground">{TASK_INTRO.report_plan}</p>
                        <ReportEntry context={context} />
                      </div>
                    )}
                  </TabsContent>
                );
              })}
            </div>
          </Tabs>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
