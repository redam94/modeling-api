/**
 * Settings › what the assistant may send about the selected project (v0.24, decision D2):
 * `Project.assistant_data`, one of `off`, `summaries`, `details`. A project admin chooses;
 * every other member reads the level that applies.
 *
 * While no admin has chosen, the server's default applies. The web does not know that default
 * by itself: it names the level `GET /v1/assistant` reports for the project, and checks no
 * option (so an admin can store the default's own level with one choice).
 */
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";

import { can } from "@/api/access";
import { errorMessage } from "@/api/client";
import { useUpdateProject } from "@/api/queries";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/primitives";
import { useWorkspace } from "@/features/auth/workspace";
import { useProjectInfo } from "@/features/guided/persona";
import { toast } from "@/stores/toast";

import { invalidateAvailability, useAssistantAvailability } from "./api";
import { DATA_LABEL, DATA_LEVELS, DATA_NEVER_ROWS, DATA_SENTENCE, SETTINGS_DATA_HASH, type AssistantData } from "./copy";

const OPTION = "flex cursor-pointer items-start gap-3 rounded-xl border bg-card p-3 text-sm transition-colors has-[:checked]:border-foreground has-[:disabled]:cursor-progress";

export function ProjectDataCard() {
  const ws = useWorkspace();
  const current = ws.current;
  const session = ws.mode === "session";
  const info = useProjectInfo(current?.tenant.id, current?.project.project_id, session);
  const availability = useAssistantAvailability();
  const update = useUpdateProject(current?.tenant.id ?? "", current?.project.project_id ?? "");
  const qc = useQueryClient();
  const ids = useId();
  const titleId = `${ids}-title`;
  /** The level that the admin just clicked, shown until the server's answer is on the page. */
  const [picked, setPicked] = useState<AssistantData | null>(null);
  const stored: AssistantData | null = info.data?.assistant_data ?? null;
  useEffect(() => {
    if (picked !== null && picked === stored) setPicked(null);
  }, [picked, stored]);
  if (!session || !current) return null;

  const admin = can(ws.grants, "update", "project");
  // A radio that does not move when you click it reads as broken: the click shows at once,
  // and goes back if the server refuses the change.
  const chosen: AssistantData | null = picked ?? stored;
  /** The level that applies now: the admin's choice, or the server's default. */
  const level: AssistantData | null = chosen ?? availability.data?.data ?? null;
  const unset = info.data != null && stored === null && picked === null;
  const project = current.project.name;

  const choose = (next: AssistantData) => {
    if (next === chosen) return;
    setPicked(next);
    update.mutate(
      { assistant_data: next },
      {
        onSuccess: () => {
          toast.success("The level of the project changed", `${project}: ${DATA_LABEL[next]}`);
          void invalidateAvailability(qc);
        },
        onError: (err) => {
          setPicked(null);
          toast.error("The app could not change the level", errorMessage(err));
        },
      },
    );
  };

  return (
    <Card id={SETTINGS_DATA_HASH} aria-labelledby={titleId}>
      <CardHeader>
        <div>
          <CardTitle id={titleId}>What the assistant can send about {project}</CardTitle>
          <CardDescription>
            When a member of this project uses the assistant, the app sends text to Google. This level sets how much of it is about the project. {DATA_NEVER_ROWS}
          </CardDescription>
        </div>
      </CardHeader>
      <CardContent className="grid gap-3">
        {unset ? (
          <p data-testid="assistant-data-default" className="text-sm text-muted-foreground">
            No admin has chosen a level for this project, so the default of this server applies{level ? `: ${DATA_LABEL[level]}.` : "."}
          </p>
        ) : null}
        {admin ? (
          <fieldset className="grid gap-2" disabled={update.isPending}>
            <legend className="sr-only">What the assistant can send about {project}</legend>
            {DATA_LEVELS.map((value) => (
              <label key={value} className={OPTION}>
                <input
                  type="radio"
                  name={`${ids}-level`}
                  className="mt-0.5 size-4 shrink-0 accent-foreground"
                  checked={chosen === value}
                  onChange={() => choose(value)}
                  aria-labelledby={`${ids}-${value}-name`}
                  aria-describedby={`${ids}-${value}`}
                />
                <span className="grid min-w-0 gap-0.5">
                  <span id={`${ids}-${value}-name`} className="font-medium">
                    {DATA_LABEL[value]}
                  </span>
                  <span id={`${ids}-${value}`} className="text-xs text-muted-foreground">
                    {DATA_SENTENCE[value]}
                  </span>
                </span>
              </label>
            ))}
          </fieldset>
        ) : (
          <div data-testid="assistant-data-readonly" className="grid gap-1 text-sm">
            {level ? (
              <>
                <p className="font-medium">{DATA_LABEL[level]}</p>
                <p className="text-muted-foreground">{DATA_SENTENCE[level]}</p>
              </>
            ) : (
              <p className="text-muted-foreground">The app could not read the level of this project.</p>
            )}
            <p className="text-xs text-muted-foreground">Only a project admin can change this.</p>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
