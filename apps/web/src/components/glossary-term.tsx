/**
 * Help beside a metric or diagnostic name (v0.23, S5): a small button that opens the plain
 * definition of the name under it. A name without a definition renders as it is, with nothing
 * added.
 *
 * The button is a toggle, not a hover tooltip, so it works with a keyboard (Tab, then Enter or
 * Space; Escape closes) and on a touch screen, and a screen reader hears the definition when
 * it opens. Signed-in pages only (`features/models/terms.ts`).
 *
 * v0.24: under the definition, "Explain this" opens the assistant on this name. The link
 * carries the name's key only, and it shows only where the shell has the assistant's button.
 */
import { CircleHelp } from "lucide-react";
import { useId, useState, type ReactNode } from "react";

import { termFor, type ModelTerm } from "@/features/models/terms";
import { cn } from "@/lib/utils";
import { useAssistant, useAssistantPresent } from "@/stores/assistant-context";

export function GlossaryTerm({
  term,
  children,
  className,
  definition: given,
  explain = true,
}: {
  term: string | null | undefined;
  children: ReactNode;
  className?: string;
  /** A definition from another list of the app (the assistant's panel passes a dashboard word). */
  definition?: ModelTerm | null;
  /** Offer "Explain this" (v0.24). The assistant's own panel turns it off. */
  explain?: boolean;
}) {
  const definition = given ?? termFor(term);
  const [open, setOpen] = useState(false);
  const id = useId();
  // v0.24: the assistant explains the name on this page. Only where the shell has the assistant.
  const assistant = useAssistantPresent();
  if (!definition) return <>{children}</>;
  return (
    <span className={cn("inline-flex max-w-full flex-wrap items-center gap-x-1 gap-y-0.5", className)} data-term={term}>
      {children}
      <button
        type="button"
        aria-label={`What does ${definition.label} mean?`}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key === "Escape" && open) {
            e.stopPropagation();
            setOpen(false);
          }
        }}
        className="focus-ring inline-flex size-5 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:text-foreground"
      >
        <CircleHelp aria-hidden className="size-3.5" />
      </button>
      {open ? (
        <span id={id} role="note" className="basis-full font-sans text-xs leading-snug font-normal tracking-normal text-muted-foreground normal-case">
          {definition.text}
          {explain && assistant && term ? (
            <>
              {" "}
              <button type="button" className="link" onClick={() => useAssistant.getState().ask("explain", term.trim().toLowerCase())}>
                Explain this
              </button>
            </>
          ) : null}
        </span>
      ) : null}
    </span>
  );
}
