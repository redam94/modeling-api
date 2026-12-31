/**
 * The assistant's button in the header of the signed-in shell (v0.24), and the mount of its
 * panel. The panel is a lazy chunk (`assistant-panel-*`): it loads the first time the panel
 * opens, or when the pointer or focus reaches the button.
 *
 * This file is in the shell's chunk, so it stays small: a button, one icon, the small store
 * and an `import()`. It asks the server nothing: whether the assistant can answer is the
 * panel's question. The button is always there for a signed-in member with a project, because
 * every task of the panel has a path that needs no key.
 *
 * {@link useChunk} mounts the panel's chunk without `React.lazy`: the import's promise stays
 * outside React, a chunk that arrives after the shell is gone is dropped (no state changes
 * after unmount), and a chunk that cannot be loaded closes the panel with a notice and can be
 * asked for again, where a failed `React.lazy` would take the whole shell to its error screen.
 */
import { Sparkles } from "lucide-react";
import { useEffect, useRef, useState, type ComponentType } from "react";

import { cn } from "@/lib/utils";
import { useAssistant } from "@/stores/assistant-context";
import { toast } from "@/stores/toast";

type Loader<P> = () => Promise<{ default: ComponentType<P> }>;

/**
 * The component of a lazy chunk, or `null` until it arrives. `wanted: false` loads nothing.
 * A chunk that arrives after the caller unmounted is dropped: no state changes. `onFail` runs
 * when the chunk cannot be loaded (and the caller is still there).
 */
export function useChunk<P>(load: Loader<P>, wanted = true, onFail?: () => void): ComponentType<P> | null {
  const [chunk, setChunk] = useState<{ load: Loader<P>; component: ComponentType<P> } | null>(null);
  const failed = useRef(onFail);
  failed.current = onFail;
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    load().then(
      (m) => {
        if (live) setChunk({ load, component: m.default });
      },
      () => {
        if (live) failed.current?.();
      },
    );
    return () => {
      live = false;
    };
  }, [load, wanted]);
  return wanted && chunk?.load === load ? chunk.component : null;
}

export interface AssistantPanelProps {
  /** The button that opened the panel: focus goes back to it when the panel closes. */
  returnFocus: React.RefObject<HTMLButtonElement | null>;
}

const loadPanel: Loader<AssistantPanelProps> = () => import("@/features/assistant/assistant-panel");

/**
 * The header button and the panel. `conversationKey` names the person and the project: when
 * either changes, the panel starts again with no conversation.
 */
export function AssistantLauncher({ conversationKey }: { conversationKey: string }) {
  const open = useAssistant((s) => s.open);
  const setOpen = useAssistant((s) => s.setOpen);
  const button = useRef<HTMLButtonElement>(null);
  const [started, setStarted] = useState(open);
  useEffect(() => {
    if (open) setStarted(true);
  }, [open]);
  // entry points on a page ("Explain this", "Set up an analysis") show only while this button does
  useEffect(() => {
    const { countLauncher } = useAssistant.getState();
    countLauncher(1);
    return () => countLauncher(-1);
  }, []);
  const Panel = useChunk(loadPanel, started, () => {
    setStarted(false);
    setOpen(false);
    toast.error("The assistant did not load", "Check your connection, then select Assistant again.");
  });
  const warm = () => void loadPanel().catch(() => undefined);
  return (
    <>
      <button
        ref={button}
        type="button"
        data-testid="assistant-launcher"
        aria-label="Assistant"
        aria-haspopup="dialog"
        aria-expanded={open}
        onPointerEnter={warm}
        onFocus={warm}
        onClick={() => setOpen(!open)}
        className={cn(
          "focus-ring flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground print:hidden",
          open && "bg-accent text-foreground",
        )}
      >
        <Sparkles aria-hidden className="size-4" />
      </button>
      {Panel ? <Panel key={conversationKey} returnFocus={button} /> : null}
    </>
  );
}
