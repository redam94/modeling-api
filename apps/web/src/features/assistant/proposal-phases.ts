/**
 * What happened to each confirmation card, by proposal id (v0.24).
 *
 * The panel unmounts a card when the person changes tab or closes the panel. If the card kept
 * its own state, it came back with Start, and a second click sent the request again. So the
 * use of a card lives here, outside the component: a card that was started, refused or put
 * aside stays so for as long as the page is open.
 *
 * In memory only. Nothing is stored in the browser, and a reload starts with no cards (the
 * conversation is in memory too). A proposal id is made by the server for one answer, so an
 * entry is never reused for another action.
 */
import { useSyncExternalStore } from "react";

import type { Outcome } from "./use-confirm";

export type Phase = { at: "idle" } | { at: "running" } | { at: "done"; outcome: Outcome } | { at: "refused"; error: unknown } | { at: "dismissed" };

const IDLE: Phase = { at: "idle" };
const phases = new Map<string, Phase>();
const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** The phase of a card now. Read it at the click: two clicks in one moment are then one use. */
export function phaseOf(proposalId: string): Phase {
  return phases.get(proposalId) ?? IDLE;
}

export function setPhase(proposalId: string, phase: Phase): void {
  phases.set(proposalId, phase);
  for (const listener of [...listeners]) listener();
}

/** The phase of a card, for rendering. */
export function usePhase(proposalId: string): Phase {
  return useSyncExternalStore(
    subscribe,
    () => phaseOf(proposalId),
    () => IDLE,
  );
}

/**
 * Forget every card. For tests only: the mock API gives the same proposal ids again after a
 * reset, which the real server never does.
 */
export function forgetProposalPhases(): void {
  phases.clear();
  for (const listener of [...listeners]) listener();
}
