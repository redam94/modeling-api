/**
 * A conversation with the assistant (v0.24): the state the open panel keeps in memory, and the
 * one call that sends a turn (`POST /v1/assistant/turns`).
 *
 * The server stores no conversation (decision D4). The browser holds the history, and each
 * answer carries the server's signature (`sig`): it goes back unchanged with the next
 * question. So a conversation here is a list of answered exchanges. A question that got no
 * answer (a fallback, a limit, a refusal, a lost connection) is never part of the history:
 * the next request would have two questions in a row, which the server refuses.
 *
 * Nothing here is written to browser storage, and nothing here knows a key: the server opens
 * the person's own key for the request.
 */
import { api, ApiError, unwrap } from "@/api/client";
import type { components } from "@/api/schema";
import type { PageContext } from "@/stores/assistant-context";

import type { AssistantFallbackKind } from "./copy";

type S = components["schemas"];

export type TurnTask = S["AssistantTurnRequest"]["task"];
export type AssistantMessage = S["AssistantMessage"];
export type TurnRequest = S["AssistantTurnRequest"];
export type TurnResponse = S["AssistantTurnResponse"];
export type Explanation = S["Explanation"];
export type ChooserPlan = S["ChooserPlan"];
export type SetupPlan = S["SetupPlan"];
export type TurnResult = NonNullable<TurnResponse["result"]>;
export type Proposal = S["Proposal"];
export type NextStep = NonNullable<Explanation["next"]>[number];

/** `mapi_spec.assistant`: the limits of one request. */
export const MAX_TURNS = 20;
export const MAX_USER_CHARS = 2000;
export const MAX_HISTORY_CHARS = 24_000;

/** A question and the answer the server signed for it. */
export interface Exchange {
  question: string;
  reply: AssistantMessage;
  result: TurnResult;
  proposals: Proposal[];
}

/** Why a question got no answer. */
export type Stop =
  /** The server took the task's own path (no key, a limit, a model that did not answer, …). */
  | { kind: "fallback"; fallback: AssistantFallbackKind }
  /** Too many turns in a minute (`429`); `retryAfter` is the server's `Retry-After`, in seconds. */
  | { kind: "rate"; retryAfter: number | null }
  /** The person lost access while the turn ran (`403`). */
  | { kind: "access" }
  /** The server refused the history (`400 CHAT_HISTORY_INVALID`): only a new conversation helps. */
  | { kind: "history" }
  /** Anything else: the request did not get through, or the server had a problem. */
  | { kind: "error"; error: unknown };

export interface Conversation {
  /** `conversation_id`: the server makes one with the first answer. */
  id: string | null;
  /** Answered exchanges only, oldest first. This is the signed history. */
  exchanges: Exchange[];
  /** The question on its way. */
  pending: string | null;
  /** The last question, which got no answer, and why. It is not in the history. */
  stopped: { question: string; why: Stop } | null;
}

export const emptyConversation: Conversation = { id: null, exchanges: [], pending: null, stopped: null };

export type ConversationAction =
  | { type: "send"; text: string }
  | { type: "replied"; response: TurnResponse }
  | { type: "stopped"; why: Stop; conversationId?: string | null }
  | { type: "reset" };

export function conversationReducer(state: Conversation, action: ConversationAction): Conversation {
  switch (action.type) {
    case "send":
      return { ...state, pending: action.text, stopped: null };
    case "replied": {
      const question = state.pending;
      const { reply, result } = action.response;
      if (question === null || !reply || !result) return state;
      const exchange: Exchange = { question, reply, result, proposals: action.response.proposals ?? [] };
      return { id: action.response.conversation_id, exchanges: [...state.exchanges, exchange], pending: null, stopped: null };
    }
    case "stopped":
      // the unanswered question leaves the history; it stays on screen with the reason
      return state.pending === null ? state : { ...state, id: state.id ?? action.conversationId ?? null, pending: null, stopped: { question: state.pending, why: action.why } };
    case "reset":
      return emptyConversation;
  }
}

/** The `messages` of the next request: the signed history, then the new question. */
export function messagesFor(conversation: Conversation, text: string): AssistantMessage[] {
  return [...conversation.exchanges.flatMap((e): AssistantMessage[] => [{ role: "user", text: e.question }, e.reply]), { role: "user", text }];
}

export type SendBlock = "pending" | "empty" | "too_long" | "full";

/** Why `text` cannot be sent now, or `null`. The limits are the server's. */
export function sendBlock(conversation: Conversation, text: string): SendBlock | null {
  const t = text.trim();
  if (conversation.pending !== null) return "pending";
  if (!t) return "empty";
  if (t.length > MAX_USER_CHARS) return "too_long";
  const messages = messagesFor(conversation, t);
  if (messages.length > MAX_TURNS || messages.reduce((n, m) => n + m.text.length, 0) > MAX_HISTORY_CHARS) return "full";
  return null;
}

/** The conversation has no room for one more short question. */
export function isFull(conversation: Conversation): boolean {
  return sendBlock({ ...conversation, pending: null }, "?") === "full";
}

/**
 * The request for `text`. `context` is the cleaned page context (`kind`, `id`, `version`):
 * the fields are copied one by one, so nothing else can travel with it.
 */
export function turnRequest(task: TurnTask, conversation: Conversation, text: string, context: PageContext | null): TurnRequest {
  return {
    task,
    ...(context ? { context: { kind: context.kind, id: context.id, ...(context.version !== undefined ? { version: context.version } : {}) } } : {}),
    ...(conversation.id ? { conversation_id: conversation.id } : {}),
    messages: messagesFor(conversation, text.trim()),
  };
}

/** One turn, in the person's own session and project. It takes no idempotency key. */
export function postTurn(body: TurnRequest, headers: Record<string, string>, signal: AbortSignal): Promise<TurnResponse> {
  // the generated response type spells a fixed-length list of a nested answer another way: same JSON
  return unwrap(api.POST("/v1/assistant/turns", { body, headers, signal })) as Promise<TurnResponse>;
}

/** Why a turn that threw got no answer. */
export function stopOf(error: unknown): Stop {
  if (error instanceof ApiError) {
    if (error.status === 429) return { kind: "rate", retryAfter: error.retryAfter };
    if (error.status === 403) return { kind: "access" };
    if (error.status === 400 && error.code === "CHAT_HISTORY_INVALID") return { kind: "history" };
  }
  return { kind: "error", error };
}
