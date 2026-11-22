/**
 * The plan step of the Export report dialog (v0.24, S4): read the words of the report and
 * change them before the export. The summary lines, what each chart shows and what it means,
 * the order of the charts (move up, move down), "leave this chart out", the recommendations.
 *
 * "Write it for a business reader" asks the assistant for the words. Without a key, with the
 * assistant turned off, in a project that sends nothing to Google, or when the model's answer
 * did not pass, one sentence says why and the template's words stay (S2).
 *
 * Every text of a narrative is data (a model or a person wrote it; a chart's title comes from
 * a plugin): it is shown as the value of a field or as React text, never as HTML.
 */
import { Link } from "@tanstack/react-router";
import { ArrowDown, ArrowUp, Plus, RotateCcw, Sparkles, X } from "lucide-react";
import { useId } from "react";

import { ErrorNotice, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/primitives";
import { fallbackLink, FALLBACK_REASON } from "@/features/assistant/copy";

import { canAddLine, charCount, moveRow, type ChartRow, type DraftProblems, type NarrativeDraft } from "./narrative";
import { MAX_FINDING_CHARS, MAX_NARRATIVE_POINTS, MAX_POINT_CHARS, type ReportNarrative } from "./types";
import type { ReportWords } from "./use-narrative";

/** D6: a report whose words a model wrote always says so. */
export const AI_LABEL = "Written with an AI model. Check the numbers.";

function Counter({ text, max }: { text: string; max: number }) {
  const n = charCount(text.trim());
  if (n < max * 0.8) return null;
  return (
    <span className="text-xs text-muted-foreground">
      {n} of {max} characters
    </span>
  );
}

function TextField({
  id,
  label,
  hideLabel,
  value,
  max,
  problem,
  rows = 2,
  onChange,
}: {
  id: string;
  label: string;
  hideLabel?: boolean;
  value: string;
  max: number;
  problem: string | null;
  rows?: number;
  onChange: (next: string) => void;
}) {
  return (
    <div className="grid min-w-0 flex-1 gap-1">
      <label htmlFor={id} className={hideLabel ? "sr-only" : "text-xs font-medium text-muted-foreground"}>
        {label}
      </label>
      <Textarea id={id} rows={rows} className="min-h-0" value={value} aria-invalid={problem ? true : undefined} aria-describedby={problem ? `${id}-problem` : undefined} onChange={(e) => onChange(e.target.value)} />
      {problem ? (
        <p id={`${id}-problem`} role="alert" className="text-xs font-medium text-destructive">
          {problem}
        </p>
      ) : (
        <Counter text={value} max={max} />
      )}
    </div>
  );
}

/** A short list of lines (the summary, the recommendations): change, remove, add up to the limit. */
function Lines({
  legend,
  one,
  lines,
  problems,
  empty,
  onChange,
}: {
  legend: string;
  /** "Summary line", "Recommendation": the name of one line. */
  one: string;
  lines: string[];
  problems: (string | null)[];
  empty: string;
  onChange: (next: string[]) => void;
}) {
  const ids = useId();
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-2 text-sm font-semibold">{legend}</legend>
      {lines.length === 0 ? <p className="text-sm text-muted-foreground">{empty}</p> : null}
      {lines.map((line, i) => (
        // Lines have no id of their own: the index is the line.
        <div key={i} className="flex items-start gap-2">
          <TextField id={`${ids}-${i}`} label={`${one} ${i + 1}`} hideLabel value={line} max={MAX_POINT_CHARS} problem={problems[i] ?? null} onChange={(next) => onChange(lines.map((l, j) => (j === i ? next : l)))} />
          <Button variant="ghost" size="icon-sm" aria-label={`Remove ${one.toLowerCase()} ${i + 1}`} title="Remove" onClick={() => onChange(lines.filter((_, j) => j !== i))}>
            <X />
          </Button>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="outline" size="sm" disabled={!canAddLine(lines)} onClick={() => onChange([...lines, ""])}>
          <Plus /> Add a {one.toLowerCase()}
        </Button>
        {!canAddLine(lines) ? <p className="text-xs text-muted-foreground">A report holds a maximum of {MAX_NARRATIVE_POINTS} of these.</p> : null}
      </div>
    </fieldset>
  );
}

function ChartItem({
  row,
  index,
  total,
  title,
  problem,
  onChange,
  onMove,
}: {
  row: ChartRow;
  index: number;
  total: number;
  title: string;
  problem: { finding: string | null; soWhat: string | null };
  onChange: (next: ChartRow) => void;
  onMove: (by: -1 | 1) => void;
}) {
  const ids = useId();
  return (
    <li data-testid="narrative-chart" data-chart-id={row.id} className="grid gap-2 rounded-xl border bg-card p-3">
      <div className="flex items-start justify-between gap-2">
        <p className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">
          <span className="text-muted-foreground">{index + 1}. </span>
          {title}
        </p>
        <div className="flex shrink-0 items-center gap-1">
          <Button variant="ghost" size="icon-sm" aria-label={`Move ${title} up`} title="Move up" disabled={index === 0} onClick={() => onMove(-1)}>
            <ArrowUp />
          </Button>
          <Button variant="ghost" size="icon-sm" aria-label={`Move ${title} down`} title="Move down" disabled={index === total - 1} onClick={() => onMove(1)}>
            <ArrowDown />
          </Button>
        </div>
      </div>
      <label className="flex w-fit cursor-pointer items-center gap-2 text-sm">
        <input type="checkbox" className="size-4 accent-foreground" checked={row.leftOut} onChange={(e) => onChange({ ...row, leftOut: e.target.checked })} />
        Leave this chart out
      </label>
      {row.leftOut ? (
        <p className="text-xs text-muted-foreground">The file does not show this chart.</p>
      ) : (
        <>
          <TextField id={`${ids}-finding`} label="What this chart shows (its title in the report)" value={row.finding} max={MAX_FINDING_CHARS} problem={problem.finding} rows={1} onChange={(finding) => onChange({ ...row, finding })} />
          <TextField id={`${ids}-so-what`} label="What it means for the reader" value={row.soWhat} max={MAX_POINT_CHARS} problem={problem.soWhat} onChange={(soWhat) => onChange({ ...row, soWhat })} />
        </>
      )}
    </li>
  );
}

export function NarrativeFields({ draft, problems, title, onChange }: { draft: NarrativeDraft; problems: DraftProblems; title: (id: string) => string; onChange: (next: NarrativeDraft) => void }) {
  return (
    <div className="grid gap-5">
      <Lines legend="Summary" one="Summary line" lines={draft.summary} problems={problems.summary} empty="The report has no summary." onChange={(summary) => onChange({ ...draft, summary })} />
      <fieldset className="grid gap-2">
        <legend className="mb-2 text-sm font-semibold">Charts</legend>
        {draft.charts.length === 0 ? <p className="text-sm text-muted-foreground">This model version has no charts.</p> : null}
        <ol aria-label="Charts of the report, in order" className="grid gap-2">
          {draft.charts.map((row, i) => (
            <ChartItem
              key={row.id}
              row={row}
              index={i}
              total={draft.charts.length}
              title={title(row.id)}
              problem={problems.charts[i] ?? { finding: null, soWhat: null }}
              onChange={(next) => onChange({ ...draft, charts: draft.charts.map((c, j) => (j === i ? next : c)) })}
              onMove={(by) => onChange({ ...draft, charts: moveRow(draft.charts, i, by) })}
            />
          ))}
        </ol>
      </fieldset>
      <Lines
        legend="Recommendations"
        one="Recommendation"
        lines={draft.recommendations}
        problems={problems.recommendations}
        empty="The report has no recommendations."
        onChange={(recommendations) => onChange({ ...draft, recommendations })}
      />
    </div>
  );
}

/** Who wrote the words, in one line (the first screen of the dialog and the plan step). */
export function WrittenBy({ narrative, edited }: { narrative: ReportNarrative; edited: boolean }) {
  if (narrative.source === "assistant") {
    return (
      <p data-testid="narrative-ai-label" className="w-fit rounded-md bg-warning/14 px-2 py-1 text-xs font-medium text-warning">
        {AI_LABEL}
      </p>
    );
  }
  return <p className="text-sm text-muted-foreground">{edited ? "The template wrote these words, and you changed them." : "The template wrote these words from the results of the model."}</p>;
}

/** The plan step: who wrote the words, the assistant's button or why it cannot write, and the fields. */
export function NarrativeStep({ words, onLeave }: { words: ReportWords; onLeave: () => void }) {
  const narrative = words.current;
  if (!narrative) return null;
  const why = words.blocked ?? words.fellBack;
  const link = why ? fallbackLink(why) : null;
  return (
    <div className="grid gap-5">
      <div className="grid gap-3 rounded-xl border bg-card p-3">
        <WrittenBy narrative={narrative} edited={words.edited} />
        {why && link ? (
          <p data-testid="narrative-fallback" className="text-sm">
            {FALLBACK_REASON[why]}, so the template wrote these words.{" "}
            <Link to="/settings" hash={link.hash} className="font-medium underline underline-offset-4" onClick={onLeave}>
              {link.label}
            </Link>
          </p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          {words.blocked ? null : (
            <Button variant="outline" size="sm" disabled={words.asking} onClick={words.ask}>
              {words.asking ? <Spinner /> : <Sparkles />} Write it for a business reader
            </Button>
          )}
          <Button variant="ghost" size="sm" disabled={!words.changed || words.asking} onClick={words.startAgain}>
            <RotateCcw /> Start again from the template
          </Button>
        </div>
        {words.asking ? (
          <p role="status" className="text-xs text-muted-foreground">
            The AI model writes the words. This can take about one minute.
          </p>
        ) : words.blocked ? null : (
          <p className="text-xs text-muted-foreground">The assistant writes new words with your own API key. They take the place of the words below.</p>
        )}
        {words.askError ? <ErrorNotice error={words.askError} title="The app could not ask the assistant" /> : null}
      </div>
      {words.draft && words.problems ? (
        <NarrativeFields draft={words.draft} problems={words.problems} title={words.title} onChange={words.change} />
      ) : (
        <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          <Spinner /> The app loads the charts of the report.
        </p>
      )}
    </div>
  );
}
