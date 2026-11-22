/**
 * Settings › "Your assistant key" (v0.24, S3): a person's own Gemini API key in the selected
 * workspace. For every signed-in member, viewer and up.
 *
 * What the card may know of a stored key is its last four characters, a status and a time
 * (`AssistantKeyView`): the server never returns a key, so there is nothing to show or copy.
 *
 * The rule of the field: a key leaves it only in the body of the one `PUT`.
 * - the field is not a controlled input: what is typed lives in the DOM node only, never in
 *   React state, a store, a query or mutation cache, the URL or a log. The card keeps one
 *   boolean ("something is typed") for the button;
 * - the field has no `name`, so no form submission could put it in a URL, and the browser is
 *   told not to fill it in or check its spelling;
 * - the field is cleared at once when the person submits (before the request is sent, so also
 *   when it fails) and when the card goes away.
 */
import { useQueryClient } from "@tanstack/react-query";
import { KeyRound, Trash2 } from "lucide-react";
import { useCallback, useId, useRef, useState, type FormEvent } from "react";

import { ApiError } from "@/api/client";
import { ErrorNotice, ProblemNotice, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "@/components/ui/overlays";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, Skeleton } from "@/components/ui/primitives";
import { useWorkspace } from "@/features/auth/workspace";
import { absoluteTime } from "@/lib/format";
import { toast } from "@/stores/toast";

import { ak, invalidateAvailability, putAssistantKey, unavailableReason, useAssistantAvailability, useAssistantKey, useAssistantTenant, useDeleteAssistantKey } from "./api";
import {
  assistantModel,
  DATA_LABEL,
  DATA_NEVER_ROWS,
  DATA_SENTENCE,
  KEY_COST,
  KEY_GATE,
  KEY_INVALID,
  KEY_NONE,
  KEY_PURPOSE,
  KEY_SEALED,
  KEY_STATUS_LABEL,
  KEY_UNCHECKED,
  keyHint,
  keyProblem,
  needsPaidKey,
  paidTierSentence,
  SETTINGS_KEY_HASH,
  type AssistantKeyStatus,
  type AssistantKeyView,
} from "./copy";

const STATUS_BADGE: Readonly<Record<AssistantKeyStatus, "secondary" | "success" | "warning" | "danger">> = { none: "secondary", ok: "success", unchecked: "warning", invalid: "danger" };

/** The sentence about a stored key: its last four characters, and what the provider said. */
function StoredLine({ view }: { view: AssistantKeyView }) {
  return (
    <p className="text-sm">
      Your key {keyHint(view.hint)}.{view.status === "ok" && view.checked_at ? ` Google accepted it on ${absoluteTime(view.checked_at)}.` : ""}
      {view.status === "invalid" && view.checked_at ? ` The last check was on ${absoluteTime(view.checked_at)}.` : ""}
    </p>
  );
}

export function AssistantKeyCard() {
  const tenant = useAssistantTenant();
  const ws = useWorkspace();
  const view = useAssistantKey();
  const availability = useAssistantAvailability();
  const remove = useDeleteAssistantKey();
  const qc = useQueryClient();
  const ids = useId();
  const titleId = `${ids}-title`;
  const fieldId = `${ids}-key`;

  // The field's node. What is typed is read from it once, at submit, and never kept.
  const node = useRef<HTMLInputElement | null>(null);
  const attach = useCallback((el: HTMLInputElement | null) => {
    // The field went away (the card closed, or the assistant was turned off): nothing typed stays behind.
    if (!el && node.current) node.current.value = "";
    node.current = el;
  }, []);
  const [typed, setTyped] = useState(false);
  const [saving, setSaving] = useState(false);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  /** The server took no key (503): the reason, until the assistant's state is read again. */
  const [refusedBy, setRefusedBy] = useState<"off" | "residency" | null>(null);
  const [confirming, setConfirming] = useState(false);

  if (!tenant) return null;

  const stored = view.data && view.data.status !== "none" ? view.data : null;
  const status: AssistantKeyStatus = view.data?.status ?? "none";
  const model = assistantModel(availability.data);
  const paid = needsPaidKey(availability.data);
  /** What the selected project sends (the admin's choice, or the server's default). */
  const level = availability.data?.data ?? null;
  const reason = availability.data?.reason;
  const gate = reason === "off" || reason === "residency" ? reason : refusedBy;
  const workspace = ws.current?.tenant.name ?? tenant;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const el = node.current;
    if (!el || saving) return;
    const key = el.value.trim();
    el.value = "";
    setTyped(false);
    setError(null);
    const wrong = keyProblem(key);
    setFieldError(wrong);
    if (wrong) return;
    setSaving(true);
    try {
      const next = await putAssistantKey(tenant, key);
      qc.setQueryData(ak.key(tenant), next);
      setRefusedBy(null);
      if (next.status === "unchecked") toast.info("The key is stored", "The model provider could not check it now.");
      else toast.success("The key is stored", "Google accepted it.");
    } catch (err) {
      const why = unavailableReason(err);
      if (why) setRefusedBy(why);
      else setError(err);
    } finally {
      setSaving(false);
      void invalidateAvailability(qc);
    }
  };

  return (
    <Card id={SETTINGS_KEY_HASH} aria-labelledby={titleId}>
      <CardHeader>
        <div>
          <CardTitle id={titleId}>Your assistant key</CardTitle>
          <CardDescription>
            {KEY_PURPOSE} The key is yours alone in {workspace}: the app uses it for your own requests only.
          </CardDescription>
        </div>
        {view.data ? (
          <Badge data-testid="assistant-key-state" variant={STATUS_BADGE[status]}>
            {KEY_STATUS_LABEL[status]}
          </Badge>
        ) : null}
      </CardHeader>
      <CardContent className="grid gap-4">
        {view.isPending ? <Skeleton className="h-9" /> : null}
        {view.isError ? <ErrorNotice error={view.error} title="The app could not read the state of your key" onRetry={() => void view.refetch()} /> : null}
        {view.data ? (
          <div className="grid gap-1.5">
            {stored ? <StoredLine view={stored} /> : <p className="text-sm">{KEY_NONE}</p>}
            {status === "unchecked" ? (
              <p data-testid="assistant-key-note" className="rounded-xl border border-warning/40 bg-warning/8 p-3 text-sm">
                {KEY_UNCHECKED}
                {paid ? ` ${paidTierSentence(model)}` : ""}
              </p>
            ) : null}
            {status === "invalid" ? (
              <p data-testid="assistant-key-note" className="rounded-xl border border-destructive/35 bg-destructive/6 p-3 text-sm">
                {KEY_INVALID}
              </p>
            ) : null}
          </div>
        ) : null}

        <ul className="grid list-disc gap-1 pl-5 text-sm text-muted-foreground">
          <li>{KEY_COST}</li>
          {paid ? <li>{paidTierSentence(model)}</li> : null}
          <li>{KEY_SEALED}</li>
          <li data-testid="assistant-key-data">
            {level && ws.current
              ? `A project admin sets how much about a project goes to Google. In ${ws.current.project.name} now: ${DATA_LABEL[level]}. ${DATA_SENTENCE[level]} ${DATA_NEVER_ROWS}`
              : `A project admin sets how much about a project goes to Google. ${DATA_NEVER_ROWS}`}
          </li>
        </ul>

        {gate ? (
          <p role="status" className="rounded-xl border bg-muted/40 p-3 text-sm">
            {KEY_GATE[gate]}
          </p>
        ) : view.data ? (
          <form className="grid gap-3 border-t pt-4" onSubmit={(e) => void submit(e)} noValidate>
            <Field label={stored ? "New Gemini API key" : "Gemini API key"} htmlFor={fieldId} error={fieldError ?? undefined} hint="Paste a key from Google AI Studio. The app sends it one time, and then clears this field.">
              <Input
                ref={attach}
                id={fieldId}
                type="password"
                className="font-mono"
                autoComplete="off"
                autoCapitalize="off"
                autoCorrect="off"
                spellCheck={false}
                disabled={saving}
                onInput={(e) => setTyped(e.currentTarget.value.length > 0)}
              />
            </Field>
            <div className="flex flex-wrap items-center gap-3">
              <Button type="submit" size="sm" disabled={!typed || saving}>
                {saving ? <Spinner /> : <KeyRound />} {stored ? "Replace key" : "Save key"}
              </Button>
              {saving ? <p className="text-xs text-muted-foreground">Google does a check of the key. This can take some seconds.</p> : null}
            </div>
          </form>
        ) : null}
        {error ? (
          error instanceof ApiError && error.problem?.code === "ASSISTANT_KEY_INVALID" ? (
            <ProblemNotice problem={error.problem} />
          ) : (
            <ErrorNotice error={error} title="The app could not store the key" />
          )
        ) : null}

        {stored ? (
          <div className="flex flex-wrap items-center gap-3 border-t pt-4">
            <Button variant="outline" size="sm" onClick={() => setConfirming(true)}>
              <Trash2 /> Remove key
            </Button>
            <p className="text-xs text-muted-foreground">The app deletes the stored key. You can add a key again at any time.</p>
          </div>
        ) : null}
      </CardContent>

      <Dialog open={confirming} onOpenChange={(o) => (o ? setConfirming(true) : (setConfirming(false), remove.reset()))}>
        <DialogContent>
          <DialogTitle>Remove your key?</DialogTitle>
          <DialogDescription>
            The app deletes your stored key that {keyHint(stored?.hint)}. The assistant then stops for you in {workspace}, and each of its tasks uses its template. Nothing else changes.
          </DialogDescription>
          {remove.isError ? <ErrorNotice error={remove.error} title="The app could not remove the key" /> : null}
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirming(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={remove.isPending}
              onClick={() =>
                remove.mutate(undefined, {
                  onSuccess: () => {
                    setConfirming(false);
                    setError(null);
                    toast.success("The key is removed");
                  },
                })
              }
            >
              Remove key
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
