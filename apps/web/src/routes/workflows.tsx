/**
 * Workflows (M3.5): the list and the template gallery, the "use this template" wizard, the
 * Guided recipe flow, a workflow's editor / runs / automation / revisions, and the run monitor.
 * The React Flow canvas loads only with the editor and the run graph (lazy chunk).
 */
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import type { ColumnDef } from "@tanstack/react-table";
import { Archive, GitBranchPlus, Play, Plus, Wand2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { can } from "@/api/access";
import { ApiError } from "@/api/client";
import { EmptyArt } from "@/components/brand/empty-art";
import { EmptyState, ErrorNotice, LoadingRows, Mono, PageHeader, QueryView } from "@/components/common";
import { DataTable } from "@/components/data-table";
import { ListNoMatches, ListToolbar, matchesQuery, toolbarShown } from "@/components/list-toolbar";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlays";
import { Badge, Field, Input } from "@/components/ui/primitives";
import { useWorkspace } from "@/features/auth/workspace";
import { useEffectivePersona, useGuidedLock } from "@/features/guided/persona";
import { useCreateWorkflow, useCreateWorkflowRevision, useNodeCatalog, useUpdateWorkflow, useWorkflow, useWorkflowRevision, useWorkflowRuns, useWorkflows } from "@/features/workflows/api";
import { AutomationPanel } from "@/features/workflows/automation";
import { emptyWorkflow } from "@/features/workflows/doc";
import { WorkflowEditor, type SaveRequest } from "@/features/workflows/editor";
import { RevisionsPanel } from "@/features/workflows/revisions";
import { RunDialog } from "@/features/workflows/run-dialog";
import { WorkflowRunMonitor } from "@/features/workflows/run-monitor";
import { RUN_STATUS_META, TONE_BADGE, TRIGGER_LABEL } from "@/features/workflows/status";
import { RecipePicker, RecipeRunner, TemplateGallery, TemplateWizard } from "@/features/workflows/templates";
import type { Workflow, WorkflowDoc, WorkflowRun } from "@/features/workflows/types";
import { useRecordRecent } from "@/features/search/use-record-recent";
import { runCostView } from "@/lib/cost";
import { elapsedSeconds, formatDuration, relativeTime, shortId } from "@/lib/format";
import { toast } from "@/stores/toast";

const listRoute = getRouteApi("/workflows");
const newRoute = getRouteApi("/workflows/new");
const recipeRoute = getRouteApi("/workflows/recipe");
const detailRoute = getRouteApi("/workflows/$workflowId");
const runRoute = getRouteApi("/workflow-runs/$runId");

const NAME_RE = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$/;

/** What a workflow is for, in plain words (the page header in Guided mode and the empty list). */
const WHAT_A_WORKFLOW_IS = "A workflow does the same steps on your data each time. For example, it checks the data, fits a model and writes a report.";

// ----------------------------------------------------------------------------- list

const workflowColumns: ColumnDef<Workflow, unknown>[] = [
  {
    accessorKey: "name",
    header: "Workflow",
    cell: ({ row }) => (
      <Link to="/workflows/$workflowId" params={{ workflowId: row.original.id }} className="link font-medium" onClick={(e) => e.stopPropagation()}>
        {row.original.name}
      </Link>
    ),
  },
  { accessorKey: "description", header: "What it does", cell: ({ row }) => <span className="text-muted-foreground">{row.original.description ?? "—"}</span> },
  { accessorKey: "template", header: "From", cell: ({ row }) => (row.original.template ? <Badge variant="outline">{row.original.template}</Badge> : <span className="text-muted-foreground">blank</span>) },
  { accessorKey: "latest_revision", header: "Revision", cell: ({ row }) => <Mono>r{row.original.latest_revision}</Mono> },
  { accessorKey: "updated_at", header: "Updated", cell: ({ row }) => <span title={row.original.updated_at}>{relativeTime(row.original.updated_at)}</span> },
];

export function WorkflowsPage() {
  const search = listRoute.useSearch();
  const navigate = useNavigate({ from: "/workflows" });
  const persona = useEffectivePersona();
  const ws = useWorkspace();
  const guided = persona === "guided";
  const q = search.q ?? "";
  // A search (the global search's "See all in Workflows") is for the list, in each mode.
  const tab = search.tab ?? (guided && !q ? "templates" : "workflows");
  const setQuery = (next: string) => void navigate({ search: (s) => ({ ...s, q: next || undefined }), replace: true });
  const workflows = useWorkflows();
  // Making a workflow is for each person whose role allows it, in Guided mode too. The Guided
  // lock is the one exception: a project admin set it, and it keeps the builder away.
  const lock = useGuidedLock();
  // In Guided mode the way to make a workflow waits for the lock's answer: a locked user must
  // never see it, not even while the project is loading.
  const mayMake = can(ws.grants, "create", "workflow") && !lock.locked && !(guided && lock.pending);
  const items = workflows.data?.items;
  const more = Boolean(workflows.data?.next_cursor);
  const rows = q && items ? items.filter((w) => matchesQuery(q, [w.name], [w.description, w.template])) : (items ?? []);
  return (
    <>
      <PageHeader
        title="Workflows"
        description={
          guided
            ? mayMake
              ? `${WHAT_A_WORKFLOW_IS} Run a ready-made recipe on your data, or make your own workflow.`
              : "Ready-made recipes do a check of your data, fit a model and explain each decision. Select one and run it on your data."
            : "A workflow puts tests, data processing, train/test plans, models, governance checks and reports in one versioned graph. The graph runs the same way each time."
        }
        actions={
          mayMake ? (
            <>
              <Button asChild>
                <Link to="/workflows/new">
                  <Plus /> New workflow
                </Link>
              </Button>
              <Button variant="outline" asChild>
                <Link to="/workflows" search={{ tab: "templates" }}>
                  <Wand2 /> Start from a template
                </Link>
              </Button>
            </>
          ) : null
        }
      />
      <Tabs value={tab} onValueChange={(v) => void navigate({ search: (s) => ({ ...s, tab: v as "workflows" | "templates" }) })}>
        <TabsList>
          <TabsTrigger value="templates">{guided ? "Recipes" : "Templates"}</TabsTrigger>
          <TabsTrigger value="workflows">{guided ? "Your workflows" : "Workflows"}</TabsTrigger>
        </TabsList>
        <TabsContent value="templates">
          <TemplateGallery guided={guided} locked={lock.locked} />
        </TabsContent>
        <TabsContent value="workflows" className="space-y-3">
          {/* Outside the query view: a link with ?q= shows its text while the list loads and when the project has no workflow. */}
          {toolbarShown(q, items?.length) ? <ListToolbar things="workflows" value={q} onChange={setQuery} count={items ? { shown: rows.length, total: items.length, more } : undefined} /> : null}
          <QueryView query={workflows}>
            {(page) => {
              return page.items.length ? (
                <div className="grid gap-3">
                  {rows.length ? (
                    <DataTable label="Workflows" data={rows} columns={workflowColumns} getRowId={(w) => w.id} onRowClick={(w) => void navigate({ to: "/workflows/$workflowId", params: { workflowId: w.id } })} />
                  ) : (
                    <ListNoMatches things="workflows" query={q} firstPage={more ? page.items.length : undefined} onClear={() => setQuery("")} />
                  )}
                </div>
              ) : (
                <EmptyState
                  illustration={<EmptyArt kind="workflows" />}
                  title="No workflows yet"
                  primaryAction={
                    mayMake ? (
                      <Button asChild>
                        <Link to="/workflows/new">
                          <Plus /> New workflow
                        </Link>
                      </Button>
                    ) : null
                  }
                  action={
                    mayMake ? (
                      <Button variant="outline" asChild>
                        <Link to="/workflows" search={{ tab: "templates" }}>
                          <Wand2 /> Start from a template
                        </Link>
                      </Button>
                    ) : (
                      <Button variant="outline" onClick={() => void navigate({ search: (s) => ({ ...s, tab: "templates" as const }) })}>
                        {guided ? "Browse the recipes" : "Browse the templates"}
                      </Button>
                    )
                  }
                >
                  {WHAT_A_WORKFLOW_IS}{" "}
                  {mayMake
                    ? "Start from a template and change it, or start with a blank workflow and add the steps yourself. The readiness-to-ARIMAX template is a good first one."
                    : "Run a ready-made recipe on your data to get the first one."}
                </EmptyState>
              );
            }}
          </QueryView>
        </TabsContent>
      </Tabs>
    </>
  );
}

// ----------------------------------------------------------------------------- new

function BlankWorkflow() {
  const navigate = useNavigate();
  const ws = useWorkspace();
  const catalog = useNodeCatalog();
  const workflows = useWorkflows();
  const create = useCreateWorkflow();
  const [name, setName] = useState("");
  const [started, setStarted] = useState<WorkflowDoc | null>(null);
  const taken = workflows.data?.items.some((w) => w.name === name) ?? false;
  const nameError = name && !NAME_RE.test(name) ? "Use only lowercase letters, digits and -. Start and end with a letter or a digit." : taken ? "The project already has a workflow with this name." : null;
  const onSave = useCallback(
    async ({ doc, message }: SaveRequest) => {
      try {
        const wf = await create.mutateAsync({ document: doc as unknown as Record<string, never>, message });
        toast.success("Workflow created", wf.ref);
        await navigate({ to: "/workflows/$workflowId", params: { workflowId: wf.id }, search: { tab: "editor" } });
        return true;
      } catch {
        return false;
      }
    },
    [create, navigate],
  );
  if (!started) {
    return (
      <form
        className="grid max-w-xl gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (!name || nameError) return;
          setStarted(emptyWorkflow(name, ws.current?.project.project_id ?? "default"));
        }}
      >
        <Field label="Workflow name" htmlFor="new-wf-name" error={nameError} hint="References use this name: workflow://<project>/<name>. You cannot change it later.">
          <Input id="new-wf-name" autoFocus className="font-mono" value={name} onChange={(e) => setName(e.target.value.toLowerCase())} placeholder="weekly-readiness" />
        </Field>
        <div className="flex gap-2">
          <Button type="submit" disabled={!name || Boolean(nameError)}>
            <GitBranchPlus /> Open the editor
          </Button>
          <Button variant="outline" asChild>
            <Link to="/workflows" search={{ tab: "templates" }}>
              Start from a template instead
            </Link>
          </Button>
        </div>
      </form>
    );
  }
  if (catalog.isPending) return <LoadingRows rows={6} />;
  return <WorkflowEditor storageKey={`new-${started.metadata.name}`} initial={started} catalog={catalog.map} baseRevision={null} saving={create.isPending} saveError={create.error} onSave={onSave} />;
}

export function NewWorkflowPage() {
  const { template, data } = newRoute.useSearch();
  return (
    <>
      <PageHeader crumbs={[{ label: "Workflows", to: "/workflows" }, { label: "New workflow" }]} title={template ? "New workflow from a template" : "New workflow"} description={template ? "Give it a name. Then set its defaults and bind your data." : "Give it a name. Then add nodes from the palette."} />
      {template ? <TemplateWizard templateId={template} initialData={data} /> : <BlankWorkflow />}
    </>
  );
}

export function RecipePage() {
  const { template, data } = recipeRoute.useSearch();
  return (
    <>
      <PageHeader crumbs={[{ label: "Workflows", to: "/workflows" }, { label: "Run a recipe" }]} title="Run a recipe on your data" description="Select your data and click Run. The app explains each step while it runs." />
      {template ? <RecipeRunner templateId={template} initialData={data} /> : <RecipePicker />}
    </>
  );
}

// ----------------------------------------------------------------------------- detail

function RunsTable({ runs }: { runs: WorkflowRun[] }) {
  const navigate = useNavigate();
  const columns = useMemo<ColumnDef<WorkflowRun, unknown>[]>(
    () => [
      { accessorKey: "status", header: "Status", cell: ({ row }) => <Badge variant={TONE_BADGE[RUN_STATUS_META[row.original.status].tone]}>{RUN_STATUS_META[row.original.status].label}</Badge> },
      {
        accessorKey: "run_id",
        header: "Run",
        cell: ({ row }) => (
          <Link to="/workflow-runs/$runId" params={{ runId: row.original.run_id }} className="link" onClick={(e) => e.stopPropagation()}>
            <Mono>{shortId(row.original.run_id)}</Mono>
          </Link>
        ),
      },
      { accessorKey: "revision", header: "Revision", cell: ({ row }) => <Mono>r{row.original.revision}</Mono> },
      { accessorKey: "trigger", header: "Started by", cell: ({ row }) => TRIGGER_LABEL[row.original.trigger ?? "manual"] },
      { id: "duration", header: "Duration", cell: ({ row }) => formatDuration(elapsedSeconds(row.original.started_at, row.original.finished_at)) },
      { id: "cost", header: "Cost", cell: ({ row }) => runCostView(row.original.cost)?.text ?? "—" },
      { accessorKey: "created_at", header: "Started", cell: ({ row }) => relativeTime(row.original.started_at ?? row.original.created_at) },
    ],
    [],
  );
  return <DataTable label="Runs" data={runs} columns={columns} getRowId={(r) => r.run_id} onRowClick={(r) => void navigate({ to: "/workflow-runs/$runId", params: { runId: r.run_id } })} empty="This workflow has no runs." />;
}

export function WorkflowPage() {
  const { workflowId } = detailRoute.useParams();
  const search = detailRoute.useSearch();
  const navigate = useNavigate({ from: "/workflows/$workflowId" });
  const ws = useWorkspace();
  const persona = useEffectivePersona();
  const wf = useWorkflow(workflowId);
  useRecordRecent(wf.data ? { group: "workflows", title: wf.data.name, secondary: wf.data.description || wf.data.id, href: `/workflows/${wf.data.id}` } : null);
  const latest = wf.data?.latest_revision;
  const revNo = search.rev ?? latest;
  const rev = useWorkflowRevision(workflowId, revNo);
  const latestRev = useWorkflowRevision(workflowId, latest);
  const catalog = useNodeCatalog();
  const runs = useWorkflowRuns(workflowId);
  const save = useCreateWorkflowRevision(workflowId);
  const update = useUpdateWorkflow(workflowId);
  const [running, setRunning] = useState(false);
  const [dirty, setDirty] = useState(false);
  const tab = search.tab ?? (persona === "guided" ? "runs" : "editor");
  const mayEdit = can(ws.grants, "update", "workflow");
  const mayRun = can(ws.grants, "run", "workflow");
  const initial = useMemo(() => (rev.data ? (rev.data.document as unknown as WorkflowDoc) : null), [rev.data]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const onSave = useCallback(
    async ({ doc, message }: SaveRequest) => {
      try {
        const r = await save.mutateAsync({ document: doc as unknown as Record<string, never>, message, expected_revision: latest ?? null });
        toast.success(`Saved revision ${r.revision}`, r.validation.valid ? "It is ready to run." : "It has problems. Correct them before you run it.");
        void navigate({ search: (s) => ({ ...s, tab: "editor", rev: r.revision }), replace: true });
        return true;
      } catch {
        return false;
      }
    },
    [save, latest, navigate],
  );

  if (wf.isPending) return <LoadingRows rows={6} />;
  if (wf.isError || !wf.data) return <ErrorNotice error={wf.error} title="The app could not load the workflow" />;
  const w = wf.data;
  return (
    <>
      <PageHeader
        crumbs={[{ label: "Workflows", to: "/workflows" }, { label: w.name }]}
        title={w.name}
        description={w.description ?? undefined}
        meta={
          <>
            <Mono>{w.ref}</Mono>
            <span>·</span>
            <span>latest r{w.latest_revision}</span>
            {w.template ? <Badge variant="outline">from {w.template}</Badge> : null}
            {w.archived ? <Badge variant="warning">archived</Badge> : null}
          </>
        }
        actions={
          <>
            {mayRun ? (
              <Button onClick={() => setRunning(true)} disabled={!latestRev.data}>
                <Play /> Run workflow
              </Button>
            ) : null}
            {mayEdit ? (
              <Button variant="outline" onClick={() => update.mutate({ archived: !w.archived })}>
                <Archive /> {w.archived ? "Unarchive" : "Archive"}
              </Button>
            ) : null}
          </>
        }
      />
      {latestRev.data && !latestRev.data.validation.valid ? (
        <p role="status" className="mb-4 rounded-md border border-warning/40 bg-warning/8 px-3 py-2 text-sm">
          The latest revision has problems and cannot run. Open the editor to see each problem next to its node.
        </p>
      ) : null}
      <Tabs
        value={tab}
        onValueChange={(v) => {
          if (dirty && tab === "editor" && !window.confirm("Leave the editor? Your unsaved changes stay until you load another revision.")) return;
          void navigate({ search: (s) => ({ ...s, tab: v as typeof tab }) });
        }}
      >
        <TabsList>
          <TabsTrigger value="editor">Editor</TabsTrigger>
          <TabsTrigger value="runs">Runs</TabsTrigger>
          <TabsTrigger value="automation">Schedules and triggers</TabsTrigger>
          <TabsTrigger value="revisions">Revisions</TabsTrigger>
        </TabsList>
        <TabsContent value="editor">
          {search.rev && latest && search.rev !== latest ? (
            <p className="mb-3 text-sm text-muted-foreground">
              You see revision {search.rev}. When you save, the app makes revision {latest + 1} from it.{" "}
              <Link to="/workflows/$workflowId" params={{ workflowId }} search={{ tab: "editor" }} className="link">
                Open the latest
              </Link>
            </p>
          ) : null}
          {initial && catalog.map.size ? (
            <WorkflowEditor
              storageKey={workflowId}
              initial={initial}
              catalog={catalog.map}
              baseRevision={rev.data?.revision ?? null}
              saving={save.isPending}
              saveError={save.error instanceof ApiError || save.error ? save.error : null}
              onSave={onSave}
              readOnly={!mayEdit}
              onDirtyChange={setDirty}
            />
          ) : rev.isError ? (
            <ErrorNotice error={rev.error} title="The app could not load the revision" />
          ) : (
            <LoadingRows rows={6} />
          )}
        </TabsContent>
        <TabsContent value="runs">
          <QueryView query={runs}>
            {(page) =>
              page.items.length ? (
                <RunsTable runs={page.items} />
              ) : (
                <EmptyState
                  icon={<Play />}
                  title="No runs yet"
                  action={
                    mayRun ? (
                      <Button onClick={() => setRunning(true)} disabled={!latestRev.data}>
                        <Play /> Run it now
                      </Button>
                    ) : null
                  }
                >
                  A run binds your data. The run records the result, the decision and the cost of each step.
                </EmptyState>
              )
            }
          </QueryView>
        </TabsContent>
        <TabsContent value="automation">{latestRev.data ? <AutomationPanel workflowId={workflowId} doc={latestRev.data.document as unknown as WorkflowDoc} /> : <LoadingRows rows={3} />}</TabsContent>
        <TabsContent value="revisions">
          <RevisionsPanel workflowId={workflowId} latest={w.latest_revision} />
        </TabsContent>
      </Tabs>
      {running && latestRev.data ? <RunDialog workflowId={workflowId} revision={latestRev.data} onClose={() => setRunning(false)} /> : null}
    </>
  );
}

// ----------------------------------------------------------------------------- run

export function WorkflowRunPage() {
  const { runId } = runRoute.useParams();
  const persona = useEffectivePersona();
  return <WorkflowRunMonitor key={runId} runId={runId} plain={persona === "guided"} />;
}
