/**
 * Help beside a metric or diagnostic name (v0.23, S5): a small button that opens the plain
 * definition of the name under it. A name without a definition renders as it is, with nothing
 * added.
 *
 * The button is a toggle, not a hover tooltip, so it works with a keyboard (Tab, then Enter or
 * Space; Escape closes) and on a touch screen, and a screen reader hears the definition when
 * it opens. Signed-in pages only (`features/models/terms.ts`).
 */
import { CircleHelp } from "lucide-react";
import { useId, useState, type ReactNode } from "react";

import { termFor } from "@/features/models/terms";
import { cn } from "@/lib/utils";

export function GlossaryTerm({ term, children, className }: { term: string | null | undefined; children: ReactNode; className?: string }) {
  const definition = termFor(term);
  const [open, setOpen] = useState(false);
  const id = useId();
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
        </span>
      ) : null}
    </span>
  );
}
