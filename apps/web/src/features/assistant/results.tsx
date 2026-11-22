/**
 * The result of each task, drawn from the structured result the server validated (v0.24):
 *
 * - an explanation: its text through the app's safe renderer (text only: no link, no image,
 *   no markup becomes an element), its `terms` as the app's own glossary help, and its `next`
 *   steps as the app's own links (`next-steps.ts`);
 * - a chooser plan: the catalog items the server ranked, as the cards of Help me choose;
 * - a setup plan: the proposed type of analysis and its answers as a list, and the way into
 *   Guided to check them. Nothing is saved from here.
 *
 * Words the model wrote (a reason, an explanation) are plain React text. Every link is one of
 * the app's routes.
 */
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";

import { GlossaryTerm } from "@/components/glossary-term";
import { Button } from "@/components/ui/button";
import { RecommendationCard } from "@/features/about/chooser";
import { SafeText } from "@/features/dashboards/chat/render-safe";
import { useGuidedTemplates } from "@/features/guided/api";
import { loadLocalDraft, saveLocalDraft } from "@/features/guided/session";
import { useAssistant, type PageContext } from "@/stores/assistant-context";
import { useUi } from "@/stores/ui";

import { nextTargets, type NextOptions, type NextTarget } from "./next-steps";
import { ReportEntry, termEntry } from "./own-way";
import { SETTING_LABEL, SETTING_LIST, SETTING_ROW, SETTING_VALUE } from "./panel-copy";
import type { ChooserPlan, Explanation, SetupPlan } from "./turns";

const LINK = "link text-sm";

function NextLink({ target, context }: { target: NextTarget; context: PageContext | null }) {
  const setPaletteOpen = useUi((s) => s.setPaletteOpen);
  switch (target.kind) {
    case "guided":
      return (
        <Link to="/guided" className={LINK}>
          {target.label}
        </Link>
      );
    case "guided-analysis":
      return (
        <Link to="/guided/$specId" params={{ specId: target.specId }} className={LINK}>
          {target.label}
        </Link>
      );
    case "choose":
      return (
        <Link to="/choose" className={LINK}>
          {target.label}
        </Link>
      );
    case "datasets":
      return (
        <Link to="/datasets" className={LINK}>
          {target.label}
        </Link>
      );
    case "dataset":
      return (
        <Link to="/datasets/$datasetId" params={{ datasetId: target.datasetId }} className={LINK}>
          {target.label}
        </Link>
      );
    case "spec":
      return (
        <Link to="/build/$specId" params={{ specId: target.specId }} className={LINK}>
          {target.label}
        </Link>
      );
    case "run":
      return (
        <Link to="/runs/$runId" params={{ runId: target.runId }} className={LINK}>
          {target.label}
        </Link>
      );
    case "model":
      return (
        <Link to="/models/$modelId" params={{ modelId: target.modelId }} className={LINK}>
          {target.label}
        </Link>
      );
    case "model-version":
      return (
        <Link to="/models/$modelId/versions/$version" params={{ modelId: target.modelId, version: target.version }} className={LINK}>
          {target.label}
        </Link>
      );
    case "model-explorer":
      return (
        <Link to="/models/$modelId/versions/$version/explore" params={{ modelId: target.modelId, version: target.version }} className={LINK}>
          {target.label}
        </Link>
      );
    case "data-explorer":
      return (
        <Link to="/datasets/$datasetId/versions/$version/explore" params={{ datasetId: target.datasetId, version: target.version }} className={LINK}>
          {target.label}
        </Link>
      );
    case "members":
      return (
        <Link to="/members" className={LINK}>
          {target.label}
        </Link>
      );
    case "report":
      return <ReportEntry context={context} label={target.label} />;
    case "search":
      return (
        <button type="button" className={LINK} onClick={() => setPaletteOpen(true)}>
          {target.label}
        </button>
      );
  }
}

export function ExplanationView({ result, context, options }: { result: Explanation; context: PageContext | null; options: NextOptions }) {
  const terms = (result.terms ?? []).map((key) => ({ key, entry: termEntry(key) })).filter((t) => t.entry !== null);
  const next = nextTargets(result.next, context, options);
  return (
    <div className="grid gap-3" data-testid="assistant-explanation">
      <div className="rounded-2xl rounded-tl-sm border bg-card px-3.5 py-2.5 text-sm text-card-foreground">
        <span className="sr-only">Assistant: </span>
        <SafeText text={result.text} />
      </div>
      {terms.length ? (
        <div className="grid gap-1" data-testid="assistant-terms">
          <p className="text-xs font-medium text-muted-foreground">Words in this answer</p>
          <ul className="grid gap-1 text-sm">
            {terms.map((t) => (
              <li key={t.key}>
                <GlossaryTerm term={t.key} definition={t.entry} explain={false}>
                  {t.entry?.label}
                </GlossaryTerm>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {next.length ? (
        <div className="grid gap-1" data-testid="assistant-next">
          <p className="text-xs font-medium text-muted-foreground">What you can do next</p>
          <ul className="flex flex-wrap items-start gap-x-4 gap-y-2">
            {next.map((t) => (
              <li key={t.label}>
                <NextLink target={t} context={context} />
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

/** A plan's answers as the search of Help me choose (`goal=a,b`), for the values its route accepts. */
export function chooserSearch(plan: Pick<ChooserPlan, "answers">): Record<string, string> {
  const out: Record<string, string> = {};
  for (const a of plan.answers ?? []) {
    const value = (a.values ?? []).join(",");
    if (/^[a-z][a-z0-9_]{0,31}$/.test(a.question_id) && /^[a-z0-9_,]{1,300}$/.test(value)) out[a.question_id] = value;
  }
  return out;
}

function Reasons({ reasons }: { reasons: readonly string[] | undefined }) {
  if (!reasons?.length) return null;
  return (
    <div className="grid gap-1" data-testid="assistant-reasons">
      <p className="text-xs font-medium text-muted-foreground">Why the assistant says this</p>
      <ul className="grid list-disc gap-1 pl-5 text-sm">
        {reasons.map((r, i) => (
          <li key={i} className="[overflow-wrap:anywhere]">
            {r}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The model's reasons, by the ranked item each is about. The server writes a kept reason as
 * "<the item's title>: <the reason>" (a reason for an item it did not rank is dropped there).
 * A reason that names no item of the list stays in `general`.
 */
export function reasonsByItem(reasons: readonly string[] | undefined, titles: readonly string[]): { byTitle: Map<string, string[]>; general: string[] } {
  const byTitle = new Map<string, string[]>();
  const general: string[] = [];
  // the longest title first, so "Sales forecast (weekly)" is not read as "Sales forecast"
  const ordered = [...titles].sort((a, b) => b.length - a.length);
  for (const reason of reasons ?? []) {
    const title = ordered.find((t) => reason.startsWith(`${t}: `));
    const text = title ? reason.slice(title.length + 2).trim() : "";
    if (title && text) byTitle.set(title, [...(byTitle.get(title) ?? []), text]);
    else general.push(reason);
  }
  return { byTitle, general };
}

export function ChooserView({ result }: { result: ChooserPlan }) {
  const items = (result.recommendations?.items ?? []).slice(0, 5);
  const search = chooserSearch(result);
  const { byTitle, general } = reasonsByItem(result.reasons, items.map((i) => i.title));
  return (
    <div className="grid gap-3" data-testid="assistant-chooser">
      <Reasons reasons={general} />
      {items.length ? (
        <ol className="grid gap-3" aria-label="Recommendations">
          {items.map((rec, i) => {
            const own = byTitle.get(rec.title) ?? [];
            return (
              <RecommendationCard
                key={`${rec.kind}:${rec.id}`}
                rec={rec}
                rank={i + 1}
                compact
                startLabel="Use this"
                note={
                  own.length ? (
                    <div className="grid gap-0.5 text-sm" data-testid="assistant-item-reason">
                      <p className="text-xs font-medium text-muted-foreground">Why the assistant says this fits you</p>
                      {own.map((r, j) => (
                        <p key={j} className="[overflow-wrap:anywhere]">
                          {r}
                        </p>
                      ))}
                    </div>
                  ) : undefined
                }
              />
            );
          })}
        </ol>
      ) : (
        <p className="text-sm text-muted-foreground">No item of the catalog fits these answers. Change an answer in Help me choose.</p>
      )}
      <Link to="/choose" search={search} className={LINK}>
        See these answers in Help me choose
      </Link>
    </div>
  );
}

function answerText(v: unknown): string {
  if (Array.isArray(v)) return v.map(answerText).join(", ");
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return v === null || v === undefined ? "" : JSON.stringify(v);
}

export function SetupView({ result }: { result: SetupPlan }) {
  const navigate = useNavigate();
  const templates = useGuidedTemplates();
  const [asked, setAsked] = useState(false);
  const a = result.answers;
  const template = templates.data?.items.find((t) => t.id === a.template_id) ?? null;
  const rows = Object.entries(a.answers ?? {}).map(([id, v]) => ({ id, label: template?.questions.find((q) => q.id === id)?.prompt_plain ?? id.replace(/_/g, " "), value: answerText(v) }));

  const openInGuided = () => {
    // The wizard's own unsaved answers for this type of analysis (this tab). Nothing is saved on the server.
    saveLocalDraft(a.template_id, { name: a.name, answers: { ...(a.answers ?? {}) }, ...(a.stored_dataset ? { stored: a.stored_dataset } : {}) });
    useAssistant.getState().bumpDraft();
    void navigate({ to: "/guided/new/$templateId", params: { templateId: a.template_id } });
  };
  const check = () => {
    const mine = loadLocalDraft(a.template_id);
    if (mine && Object.keys(mine.answers).length > 0 && !asked) setAsked(true);
    else openInGuided();
  };

  return (
    <div className="grid gap-3" data-testid="assistant-setup">
      <div className="grid gap-2 rounded-2xl border bg-card p-4 text-sm">
        <p className="text-xs font-medium text-muted-foreground">The assistant proposes this analysis</p>
        {/* The question above its answer: a question is a sentence, and beside its answer in a
            panel of 440 px it left the answer no width at all (one letter per line). */}
        <dl className={SETTING_LIST} data-testid="assistant-setup-answers">
          <div className={SETTING_ROW}>
            <dt className={SETTING_LABEL}>Type of analysis</dt>
            <dd className={SETTING_VALUE}>{template?.title ?? a.template_id}</dd>
          </div>
          <div className={SETTING_ROW}>
            <dt className={SETTING_LABEL}>Name</dt>
            <dd className={SETTING_VALUE}>{a.name}</dd>
          </div>
          {a.stored_dataset ? (
            <div className={SETTING_ROW}>
              <dt className={SETTING_LABEL}>Data</dt>
              <dd className={SETTING_VALUE}>{a.stored_dataset}</dd>
            </div>
          ) : null}
          {rows.map((r) => (
            <div key={r.id} className={SETTING_ROW}>
              <dt className={SETTING_LABEL}>{r.label}</dt>
              <dd className={SETTING_VALUE}>{r.value}</dd>
            </div>
          ))}
        </dl>
        {asked ? (
          <div className="grid gap-2 rounded-xl bg-warning/14 p-3" role="alert">
            <p>You have answers in Guided for this type of analysis that are not saved. If you continue, these answers replace them.</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" onClick={openInGuided}>
                Replace my answers and open Guided
              </Button>
              <Button size="sm" variant="outline" onClick={() => setAsked(false)}>
                Keep my answers
              </Button>
            </div>
          </div>
        ) : (
          <div>
            <Button size="sm" variant="outline" onClick={check}>
              Open in Guided to check it
            </Button>
          </div>
        )}
        <p className="text-xs text-muted-foreground">Guided opens with these answers filled in. The app saves nothing until you continue there.</p>
      </div>
      <Reasons reasons={result.reasons} />
    </div>
  );
}
