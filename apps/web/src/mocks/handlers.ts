/**
 * MSW handlers emulating the M1 API for `--mode mock`, the Playwright smoke test and
 * component tests. Behaviour follows docs/reference/http-api.md closely enough to exercise
 * the UI (pages, SSE, artifact links, problem documents); it is not a server.
 */
import { delay, http, HttpResponse, type HttpHandler } from "msw";

import { filterByLevel } from "@/api/logs";
import { LOG_LEVELS, type LogLevel } from "@/api/tracking";
import type { DatasetVersion, Problem, Run, RunEventView, SpecRevision, UploadSession } from "@/api/types";
import { env } from "@/env";

import { createAssistantHandlers, createAssistantState } from "./assistant";
import { recommend } from "./chooser";
import { createChatHandlers, createChatState } from "./chat";
import { collectionDataset, createCollectionHandlers, createCollectionState } from "./collections";
import { createDashboardHandlers, createDashboardsState } from "./dashboards";
import { addDlMedia, createDlHandlers, DL_RUN_ID, dlRun, dlTracking } from "./dl";
import editorGen from "./editor.gen.json";
import * as fx from "./fixtures";
import { createExperimentHandlers, createExperimentsState, listRuns } from "./experiments";
import { createExploreHandlers, createExploreState, explorerValidations, FIXTURE as EXPLORE_FIXTURE } from "./explore";
import { createSciHandlers, createSciState, SCI_DATASETS } from "./explore-sci";
import { createSciDemoHandlers } from "./explore-sci-demo";
import { createGovernanceHandlers, createGovernanceState, notValidatedProblem } from "./governance";
import { createGuidedHandlers, createGuidedState, seedSampleSession, type SampleSession } from "./guided";
// v0.18: the sample project's data (the same file as the server's geo_mmm.csv and the e2e fixture).
import sampleCsv from "../../e2e/fixtures/guided-geo-mmm.csv?raw";
import { createIntegrationHandlers, createIntegrationsState } from "./integrations";
import { createLibraryHandlers, createLibraryState, mockCatalog, seedSampleLibrary } from "./library";
import { createMediaHandlers, createMediaState } from "./media";
import { createOnboardingHandlers, createOnboardingState, restoreSampleProjects } from "./onboarding";
import { createPluginAuthHandlers, createPluginHandlers, createPluginsState, withUploadedEntries } from "./plugins";
import { createReportHandlers, createReportsState } from "./reports";
import { createShapeHandlers, SHAPE_RUNS } from "./score-shapes";
import { createTenancyHandlers, createTenancyState } from "./tenancy";
import { advanceTracking, createTrackingHandlers, createTrackingState } from "./tracking";
import { createTreeHandlers, createTreeState, TREE, treeSpecIssues } from "./tree";
import { createTrustHandlers, createTrustState } from "./trust";
import { createWorkflowHandlers, createWorkflowsState } from "./workflows";

const API = env.apiBase;
const API_RE = API.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const enc = new TextEncoder();

function problem(status: number, code: Problem["code"], title: string, detail?: string) {
  return HttpResponse.json(
    { type: `urn:mapi:error:${code}`, title, status, code, detail: detail ?? null, errors: [] } satisfies Problem,
    { status, headers: { "content-type": "application/problem+json" } },
  );
}

const page = <T,>(items: T[]) => HttpResponse.json({ items, next_cursor: null });

interface MockState {
  tenancy: ReturnType<typeof createTenancyState>;
  integrations: ReturnType<typeof createIntegrationsState>;
  trust: ReturnType<typeof createTrustState>;
  explore: ReturnType<typeof createExploreState>;
  workflows: ReturnType<typeof createWorkflowsState>;
  governance: ReturnType<typeof createGovernanceState>;
  /** M4: upload records (names, inspections) and the tree dataset. */
  tree: ReturnType<typeof createTreeState>;
  /** The science datasets of the Data Explorer (explorer-sci.gen.json). */
  sci: ReturnType<typeof createSciState>;
  /** v0.11: metric series and params of the runs (fixtures.trackingFixtures). */
  tracking: ReturnType<typeof createTrackingState>;
  /** v0.14: experiments and saved views; media items of the runs (bytes in `artifacts`). */
  experiments: ReturnType<typeof createExperimentsState>;
  media: ReturnType<typeof createMediaState>;
  /** v0.15: the image collection dataset and its uploads. */
  collections: ReturnType<typeof createCollectionState>;
  /** v0.16: client dashboards, readouts, share links and share sessions, refit requests; v0.17: layout 2. */
  dashboards: ReturnType<typeof createDashboardsState>;
  /** v0.18: library items and revisions, recipe previews (mocks/library.ts). */
  library: ReturnType<typeof createLibraryState>;
  /** v0.18: onboarding progress and sample projects (mocks/onboarding.ts; survive a reload). */
  onboarding: ReturnType<typeof createOnboardingState>;
  /** v0.19: uploaded code (plugins, versions, tickets, tenant settings; mocks/plugins.ts). */
  plugins: ReturnType<typeof createPluginsState>;
  /** v0.20: dashboard chat settings, budgets, kept conversations and read tokens (mocks/chat.ts). */
  chat: ReturnType<typeof createChatState>;
  /** v0.23: report templates and report exports (mocks/reports.ts). */
  reports: ReturnType<typeof createReportsState>;
  /** v0.24: each person's assistant key (hint and status only) and the assistant's switches (mocks/assistant.ts). */
  assistant: ReturnType<typeof createAssistantState>;
  runs: Map<string, Run>;
  revisions: SpecRevision[];
  artifacts: Map<string, { bytes: Uint8Array; type: string }>;
  versions: DatasetVersion[];
  uploads: Map<string, number>;
}

/** The validations the explorer fixtures computed join the governance mock's (one store). */
function seedGovernance(governance: ReturnType<typeof createGovernanceState>): ReturnType<typeof createGovernanceState> {
  for (const v of explorerValidations()) governance.validations.set(v.id, { v, finishesAt: null, pending: null });
  return governance;
}

export function createState(): MockState {
  const json = (v: unknown) => enc.encode(JSON.stringify(v));
  const artifacts: MockState["artifacts"] = new Map([
    ["ui/plotdata/ppc_fan.arrow", { bytes: fx.fanArrow(), type: "application/vnd.apache.arrow.stream" }],
    ["ui/tree_index.json", { bytes: json(fx.treeIndexView), type: "application/json" }],
    ["ui/preprocess.json", { bytes: json(fx.preprocessView), type: "application/json" }],
    ["profile.json", { bytes: json(fx.profileView), type: "application/json" }],
    ["preview.json", { bytes: json(fx.previewView), type: "application/json" }],
  ]);
  const tenancy = createTenancyState();
  const onboarding = createOnboardingState();
  restoreSampleProjects(onboarding, addProject(tenancy));
  return {
    tenancy,
    integrations: createIntegrationsState(),
    trust: createTrustState(),
    explore: createExploreState(),
    workflows: createWorkflowsState(),
    governance: seedGovernance(createGovernanceState()),
    tree: createTreeState(),
    sci: createSciState(),
    tracking: createTrackingState().set(DL_RUN_ID, dlTracking()),
    experiments: createExperimentsState(),
    media: withDlMedia(createMediaState(artifacts), artifacts),
    collections: createCollectionState(),
    dashboards: createDashboardsState(() => tenancy.members),
    library: createLibraryState(),
    onboarding,
    plugins: createPluginsState(),
    chat: createChatState(),
    reports: createReportsState(),
    assistant: createAssistantState(),
    runs: new Map([...fx.runs, ...SHAPE_RUNS, dlRun].map((r) => [r.id, structuredClone(r)])),
    revisions: [fx.specRevision1, fx.specRevision].map((r) => structuredClone(r)),
    versions: [structuredClone(fx.datasetVersion)],
    uploads: new Map(),
    artifacts,
  };
}

/** v0.18: a sample project joins the tenant's projects (the switcher and the per-request checks see it). */
function addProject(tenancy: ReturnType<typeof createTenancyState>) {
  return (tenant: string, project: string, name: string) => {
    const key = `${tenant}/${project}`;
    if (tenancy.projects.has(key)) return;
    tenancy.projects.set(key, { id: project, tenant_id: tenant, name, description: "A sample project with a real fit, made for you to explore.", created_at: new Date().toISOString() });
  };
}

/** v0.15: the media of the deep-learning fit (mocks/dl.ts) join the media of the study fits. */
function withDlMedia(media: ReturnType<typeof createMediaState>, artifacts: MockState["artifacts"]): ReturnType<typeof createMediaState> {
  addDlMedia(media, artifacts);
  return media;
}

function sseFrame(event: string, data: unknown, id?: number | string, retry?: number): string {
  let s = "";
  if (id !== undefined) s += `id: ${id}\n`;
  if (retry !== undefined) s += `retry: ${retry}\n`;
  return `${s}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

const TERMINAL = new Set(["rejected", "succeeded", "partial", "failed", "cancelled"]);

function sseResponse(state: MockState, run: Run, request: Request): Response {
  const lastId = Number(request.headers.get("Last-Event-ID") ?? "0") || 0;
  const persisted: RunEventView[] = fx.events(run.id).filter((e) => e.id > lastId);
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(enc.encode(sseFrame("snapshot", run, undefined, 3000)));
      for (const e of persisted) controller.enqueue(enc.encode(sseFrame(e.type, e, e.id)));
      if (TERMINAL.has(run.state)) {
        controller.enqueue(enc.encode(sseFrame("end", run)));
        controller.close();
        return;
      }
      let seq = 100;
      let done = run.progress?.chains?.[0]?.draws_done ?? 0;
      const timer = setInterval(() => {
        const current = state.runs.get(run.id);
        if (!current || TERMINAL.has(current.state)) {
          if (current) controller.enqueue(enc.encode(sseFrame("end", current)));
          clearInterval(timer);
          controller.close();
          return;
        }
        done = Math.min(1000, done + 25);
        seq += 1;
        const payload = {
          phase: "sample",
          fraction: done / 1000,
          message: "drawing samples",
          eta_seconds: (1000 - done) / 10,
          chains: [
            { chain: 0, draws_done: done, draws_total: 1000, tuning: false, divergences: 0, step_size: 0.12 },
            { chain: 1, draws_done: Math.max(0, done - 20), draws_total: 1000, tuning: false, divergences: 2, step_size: 0.135 },
            { chain: 2, draws_done: Math.max(0, done - 5), draws_total: 1000, tuning: false, divergences: 0, step_size: 0.15 },
            { chain: 3, draws_done: Math.max(0, done - 10), draws_total: 1000, tuning: false, divergences: 1, step_size: 0.165 },
          ],
        };
        // Same shape as the server's live frames (`_live_json`): not persisted, so no `id`.
        const ev: Omit<RunEventView, "id"> = { run_id: run.id, attempt: 1, seq, ts: new Date().toISOString(), type: "progress", payload };
        controller.enqueue(enc.encode(sseFrame("progress", ev)));
        // v0.11: the summaries that changed, as the server's live `tracking` frame (no id).
        const tracking = advanceTracking(state.tracking, run.id);
        if (tracking) controller.enqueue(enc.encode(sseFrame("tracking", tracking)));
      }, 800);
      request.signal.addEventListener("abort", () => {
        clearInterval(timer);
        try {
          controller.close();
        } catch {
          // already closed
        }
      });
    },
  });
  return new Response(stream, { headers: { "content-type": "text/event-stream", "cache-control": "no-store" } });
}

export function createHandlers(state: MockState = createState()): HttpHandler[] {
  const link = (name: string) => {
    const a = state.artifacts.get(name);
    return a ? fx.artifactLink(name, a.bytes, a.type) : null;
  };
  // M3.5: explorers, About cards, Help me choose, governance evidence, budget optimisation.
  const explore = createExploreHandlers(state, state.explore);
  // v0.18: the Guided mock state, so the sample project can be a real Guided session in it.
  const guided = createGuidedState();
  const sessions = new Map<string, SampleSession | null>();
  const sampleSession = (tenant: string): SampleSession | null => {
    if (!sessions.has(tenant)) {
      sessions.set(tenant, seedSampleSession(guided, { tenant, project: "sample" }, new TextEncoder().encode(sampleCsv), sessions.size));
    }
    return sessions.get(tenant) ?? null;
  };
  // A sample installed before this page load (localStorage) exists again at once, so its pages
  // load after a reload (the session's ids do not change).
  for (const tenant of state.onboarding.samples.keys()) sampleSession(tenant);
  return [
    // v0.19: a mock sign-in also answers a pending reauth of the plugin review (falls through).
    ...createPluginAuthHandlers(),
    // v0.3: session, tenancy and the per-request checks (first, so they guard every /v1 route).
    ...createTenancyHandlers(state.tenancy),
    // v0.18: onboarding progress and sample projects (tenant routes), the library, recipe
    // previews and catalog diagnostics (mocks/onboarding.ts, mocks/library.ts).
    ...createOnboardingHandlers(state.onboarding, {
      addProject: addProject(state.tenancy),
      seedLibrary: (tenant, project) => seedSampleLibrary(state.library, tenant, project),
      session: sampleSession,
    }),
    ...createLibraryHandlers(state.library),
    // v0.23: report templates (upload, check, sample) and report export, before the model routes.
    ...createReportHandlers(state.reports, { plots: () => fx.plotItems, modelName: (id) => (id === fx.MODEL_ID ? fx.model.name : null) }),
    // v0.24: a person's own assistant key, the assistant's availability and the narrative of a report.
    ...createAssistantHandlers(state.assistant, {
      killSwitches: () => state.tenancy.killSwitches,
      projectData: (key) => state.tenancy.projects.get(key)?.assistant_data ?? null,
      plots: () => fx.plotItems,
      modelName: (id) => (id === fx.MODEL_ID ? fx.model.name : null),
      // v0.24, the panel: what a turn may name, and the mock's own chooser for "Choose a model"
      runState: (id) => state.runs.get(id)?.state ?? null,
      recommend: (answers) => {
        const starting = new Set(["model", "template", "workflow_template"]);
        return recommend(EXPLORE_FIXTURE.chooser.questions, answers, EXPLORE_FIXTURE.abouts.filter((a) => starting.has(a.kind)), { limit: 3, includeAbout: true });
      },
      things: {
        spec: { id: fx.SPEC_ID, name: fx.specDoc.name, revision: fx.specDoc.latest_revision, yaml: fx.specRevision.yaml },
        model: { id: fx.MODEL_ID, name: fx.model.name, version: 1 },
        dataset: { id: fx.dataset.id, name: fx.dataset.name, ref: fx.dataset.ref, version: fx.datasetVersion.version },
        workflow: [...state.workflows.workflows.values()].map((w) => ({ id: w.id, name: w.name, revision: w.latest_revision }))[0] ?? null,
      },
    }),
    // v0.19: uploaded code (claim, upload, checks, review, yank, tenant settings).
    ...createPluginHandlers(state.plugins),
    // v0.10: score results by output shape (grid summary table, classifier, areal output).
    ...createShapeHandlers({ artifacts: state.artifacts }),
    // M4: the tree dataset and upload inspection (before the generic dataset routes).
    ...createTreeHandlers(state.tree, { artifacts: state.artifacts, runs: state.runs }),
    // v0.15: the image collection dataset (uploads, missing images, versions) and the plots of
    // the deep-learning fit, before the generic dataset and run routes.
    ...createCollectionHandlers(state.collections),
    ...createDlHandlers(),
    // The Data Explorer on scientific data (ds-sci-<case>), before the generic explorer routes.
    ...createSciHandlers(state.sci, { artifacts: state.artifacts, runs: state.runs }),
    // Demo datasets of the Data Explorer on scientific data (the spec's example views).
    ...createSciDemoHandlers({ artifacts: state.artifacts }),
    ...explore.early,
    // M3 Guided mode: answers for the resources a Guided session creates, falls through otherwise.
    ...createGuidedHandlers(state, guided),
    ...explore.late,
    // M3.5: workflows (mocks/workflows.ts) and governance (mocks/governance.ts); the promotion
    // gate refuses unvalidated versions when a policy says so, before the endpoint routes run.
    ...createWorkflowHandlers(state.workflows, { artifacts: state.artifacts }),
    ...createGovernanceHandlers(state.governance, { members: () => state.tenancy.members, artifacts: state.artifacts }),
    http.put(`${API}/v1/endpoints/:alias`, async ({ request }) => {
      const body = (await request.clone().json()) as { model_version_id?: string | null };
      return (body.model_version_id && notValidatedProblem(state.governance, body.model_version_id)) || undefined;
    }),
    // v0.16: client dashboards and the public share-link routes; v0.17: layout 2 dashboards of
    // any model type, presets, sources, upgrade, tried cases, scored files, pictures (mocks/dashboards.ts).
    ...createDashboardHandlers(state.dashboards),
    // v0.20: "Ask about your dashboard" (members, client users, share links), the chat settings
    // and kept conversations, and dashboard read tokens (mocks/chat.ts).
    ...createChatHandlers(state.chat, { dashboards: state.dashboards, killSwitches: () => state.tenancy.killSwitches, members: () => state.tenancy.members }),
    // v0.4: endpoints, webhooks, sharing (mocks/integrations.ts) and the trust lifecycle (mocks/trust.ts).
    ...createIntegrationHandlers(state.integrations, { artifacts: state.artifacts }),
    ...createTrustHandlers(state.trust, { tenancy: state.tenancy, artifacts: state.artifacts }),
    http.get(`${API}/readyz`, () =>
      HttpResponse.json({ status: "ok", version: "0.24.0-mock", contract_version: "0.2", api_version: "v1", checks: { postgres: { status: "ok", latency_ms: 1.2 }, object_store: { status: "ok", latency_ms: 2.1 } } }),
    ),
    http.get(`${API}/healthz`, () => HttpResponse.json({ status: "ok", version: "0.24.0-mock", contract_version: "0.2" })),
    // The real catalog and ModelSpec schema (editor.gen.json), so the editor's hints are real
    // (v0.18: plus a team's plugin step with `mapi.mock.extensions=1`, mocks/library.ts;
    // v0.19: plus the uploads the caller may use in the tenant `X-Mapi-Project` names).
    http.get(`${API}/v1/catalog`, ({ request }) => HttpResponse.json(withUploadedEntries(mockCatalog(), state.plugins, request))),
    // What each plot looks like (plot-examples.gen.json, loaded on first use: it is large).
    http.get(`${API}/v1/catalog/plots/:id/:version/example`, async ({ params }) => {
      const { plots } = (await import("./plot-examples.gen.json")).default as { plots: Record<string, unknown> };
      const spec = plots[`${String(params.id)}@${String(params.version)}`];
      return spec ? HttpResponse.json(spec) : problem(404, "NOT_FOUND", "Not found", "no example for this plot");
    }),
    http.get(`${API}/v1/schemas/:name`, ({ params }) =>
      params.name === "modelspec.json" ? HttpResponse.json(editorGen.modelspec_schema) : problem(404, "NOT_FOUND", "Not found"),
    ),

    // datasets
    http.get(`${API}/v1/datasets`, () => page([fx.dataset, TREE.dataset, collectionDataset, ...SCI_DATASETS])),
    http.get(`${API}/v1/datasets/:id`, ({ params }) => (params.id === fx.DS_ID ? HttpResponse.json(fx.dataset) : problem(404, "NOT_FOUND", "Not found", "no such dataset"))),
    http.post(`${API}/v1/datasets`, async ({ request }) => {
      const body = (await request.json()) as { name: string; description?: string };
      if (body.name === fx.dataset.name) return problem(409, "CONFLICT", "Conflict", "the name is taken");
      return HttpResponse.json({ ...fx.dataset, id: "ds_01jaf3a1b2c3d4e5f6g7h8j9z9", name: body.name, ref: `dataset://default/${body.name}`, description: body.description ?? null, latest_version: null }, { status: 201 });
    }),
    http.get(`${API}/v1/datasets/:id/versions`, () => page([...state.versions].reverse())),
    http.get(`${API}/v1/datasets/:id/versions/:v`, ({ params }) => {
      const v = state.versions.find((x) => x.version === Number(params.v));
      return v ? HttpResponse.json(v) : problem(404, "NOT_FOUND", "Not found");
    }),
    http.post(`${API}/v1/datasets/:id/uploads`, async ({ request, params }) => {
      const body = (await request.json()) as { filename: string; content_type: string; size_bytes: number };
      // Each upload gets its own id (M4: several files make one version).
      const id = `upl_01jaf3d1e2f3g4h5j6k7m8n9p${state.tree.uploads.size}`;
      state.tree.uploads.set(id, { filename: body.filename, bytes: null, inspectRunId: null, polls: 0, attempts: 0 });
      const session: UploadSession = {
        ...fx.dataset,
        id,
        dataset_id: String(params.id),
        filename: body.filename,
        content_type: body.content_type,
        size_bytes: body.size_bytes,
        status: "pending",
        upload: {
          method: "PUT",
          url: `http://127.0.0.1:4443/mock-upload/${id}?X-Goog-Signature=mock`,
          name: `t/default/uploads/${id}`,
          expires_at: "2099-01-01T00:00:00Z",
          headers: { "content-type": body.content_type, "x-goog-if-generation-match": "0" },
          max_bytes: body.size_bytes,
        },
        expires_at: "2099-01-01T00:00:00Z",
        created_at: fx.T0,
      };
      return HttpResponse.json(session, { status: 201 });
    }),
    http.put("http://127.0.0.1:4443/mock-upload/:id", async ({ request, params }) => {
      if (request.headers.get("x-goog-if-generation-match") !== "0") return new HttpResponse(null, { status: 412 });
      const size = (await request.arrayBuffer()).byteLength;
      state.uploads.set(String(params.id), size);
      const rec = state.tree.uploads.get(String(params.id));
      if (rec) rec.bytes = size;
      return HttpResponse.json({ generation: "1" });
    }),
    http.post(`${API}/v1/datasets/:id/versions`, async ({ request }) => {
      const body = (await request.json()) as { upload_id?: string; assembly?: { sources: { upload_id: string }[] }; message?: string };
      // M4: one upload, or an assembly of several (every one must have arrived, each used once).
      const ids = body.assembly ? body.assembly.sources.map((s) => s.upload_id) : body.upload_id ? [body.upload_id] : [];
      if (!ids.length || (body.assembly && body.upload_id)) return problem(422, "SCHEMA_INVALID", "Invalid request", "give upload_id and mapping, or assembly");
      if (new Set(ids).size !== ids.length) return problem(422, "SCHEMA_INVALID", "Invalid request", "an upload may be used once");
      if (ids.some((id) => !state.uploads.has(id))) return problem(409, "CONFLICT", "Conflict", "the upload is not finished");
      const version = state.versions.length + 1;
      const v: DatasetVersion = {
        ...fx.datasetVersion,
        version,
        ref: `dataset://default/eu_media_daily@v${version}`,
        status: "ingesting",
        ingest_run_id: fx.RUN_RUNNING,
        message: body.message ?? null,
        ready_at: null,
        sources: ids,
      };
      state.versions.push(v);
      return HttpResponse.json(v, { status: 202 });
    }),
    http.get(`${API}/v1/datasets/:id/versions/:v/artifacts/:name`, ({ params }) => {
      const l = link(String(params.name));
      return l ? HttpResponse.json(l) : problem(404, "NOT_FOUND", "Not found");
    }),

    // specs
    http.post(new RegExp(`^${API_RE}/v1/specs:validate$`), async ({ request }) => {
      const body = (await request.json()) as { yaml?: string };
      if (!body.yaml || body.yaml.includes("\t")) {
        return HttpResponse.json(
          { type: "urn:mapi:error:SPEC_PARSE_ERROR", title: "The document could not be parsed", status: 400, code: "SPEC_PARSE_ERROR", detail: "tabs are not allowed in YAML indentation", errors: [] },
          { status: 400 },
        );
      }
      await delay(60);
      const res = fx.validateResponseFor(body.yaml);
      // M4: data.nodes of a tree dataset.
      const nodeIssues = treeSpecIssues(body.yaml);
      return HttpResponse.json(nodeIssues.length ? { ...res, valid: false, issues: [...(res.issues ?? []), ...nodeIssues] } : res);
    }),
    http.get(`${API}/v1/specs`, () => page([{ ...fx.specDoc, latest_revision: state.revisions.length, latest: state.revisions.at(-1) ?? null }])),
    http.get(`${API}/v1/specs/:id`, ({ params }) =>
      params.id === fx.SPEC_ID ? HttpResponse.json({ ...fx.specDoc, latest_revision: state.revisions.length, latest: state.revisions.at(-1) ?? null }) : problem(404, "NOT_FOUND", "Not found"),
    ),
    http.get(`${API}/v1/specs/:id/revisions`, () => page([...state.revisions].reverse())),
    http.get(`${API}/v1/specs/:id/revisions/:rev`, ({ params }) => {
      const r = state.revisions.find((x) => x.revision === Number(params.rev));
      return r ? HttpResponse.json(r) : problem(404, "NOT_FOUND", "Not found");
    }),
    http.post(`${API}/v1/specs`, async ({ request }) => {
      const body = (await request.json()) as { yaml: string };
      return HttpResponse.json({ ...fx.specDoc, latest_revision: 1, latest: { ...fx.specRevision1, yaml: body.yaml } }, { status: 201 });
    }),
    http.post(`${API}/v1/specs/:id/revisions`, async ({ request }) => {
      const body = (await request.json()) as { yaml: string; parent_revision: number; message?: string };
      if (body.parent_revision !== state.revisions.length) return problem(409, "CONFLICT", "Conflict", "parent_revision is stale");
      const v = fx.validateResponseFor(body.yaml);
      const rev: SpecRevision = { ...fx.specRevision, revision: state.revisions.length + 1, ref: `spec://default/eu-geo-mmm@r${state.revisions.length + 1}`, yaml: body.yaml, valid: v.valid, issues: v.issues ?? [], parent_revision: body.parent_revision, message: body.message ?? null };
      state.revisions.push(rev);
      return HttpResponse.json(rev, { status: 201 });
    }),
    http.post(new RegExp(`^${API_RE}/v1/specs/[^/]+/revisions/\\d+:dry-run$`), () => HttpResponse.json({ ...fx.runRunning, kind: "validate" }, { status: 202 })),

    // runs (v0.11: name, note and tags, metrics and params in mocks/tracking.ts; v0.14: the run
    // search, experiments, saved views and comparison in mocks/experiments.ts, media in mocks/media.ts)
    ...createTrackingHandlers(state.tracking, { runs: state.runs, experiments: state.experiments.experiments }),
    ...createMediaHandlers(state.media, { runs: state.runs, artifacts: state.artifacts }),
    ...createExperimentHandlers(state.experiments, { runs: state.runs, tracking: state.tracking, media: state.media }),
    http.get(`${API}/v1/runs`, ({ request }) => listRuns({ runs: state.runs, tracking: state.tracking, media: state.media }, new URL(request.url))),
    http.post(`${API}/v1/runs`, async ({ request }) => {
      const body = (await request.json()) as { kind: Run["kind"] };
      const r: Run = { ...fx.runRunning, id: "run_01jaf3q2x8m9v7k5h4g3f2e1c3", kind: body.kind, state: "queued", progress: null };
      state.runs.set(r.id, r);
      return HttpResponse.json(r, { status: 201 });
    }),
    http.get(`${API}/v1/runs/:id`, ({ params }) => {
      const r = state.runs.get(String(params.id));
      return r ? HttpResponse.json(r) : problem(404, "NOT_FOUND", "Not found", "no such run");
    }),
    http.get(`${API}/v1/runs/:id/events`, ({ params, request }) => {
      const r = state.runs.get(String(params.id));
      if (!r) return problem(404, "NOT_FOUND", "Not found");
      if ((request.headers.get("accept") ?? "").includes("text/event-stream")) return sseResponse(state, r, request);
      return page(fx.events(r.id));
    }),
    // Plots a run rendered (the score runs of mocks/score-shapes.ts have their own).
    http.get(`${API}/v1/runs/:id/plots`, ({ params }) => (state.runs.has(String(params.id)) ? page([]) : problem(404, "NOT_FOUND", "Not found", "no such run"))),
    http.get(`${API}/v1/runs/:id/logs`, ({ params, request }) => {
      const url = new URL(request.url);
      const stream = url.searchParams.get("stream");
      const level = url.searchParams.get("level");
      const min = LOG_LEVELS.includes(level as LogLevel) ? (level as LogLevel) : null;
      // Like the server: `user` lines only for `stream=user` or `include_user=true`.
      const withUser = url.searchParams.get("include_user") === "true";
      return page(
        filterByLevel(fx.logLines(String(params.id)), min).filter((l) =>
          stream ? l.stream === stream : withUser || l.stream !== "user",
        ),
      );
    }),
    http.post(new RegExp(`^${API_RE}/v1/runs/[^/]+:cancel$`), ({ request }) => {
      const id = decodeURIComponent(new URL(request.url).pathname.split("/").at(-1)!.split(":")[0]!);
      const r = state.runs.get(id);
      if (!r) return problem(404, "NOT_FOUND", "Not found");
      const next: Run = TERMINAL.has(r.state) ? r : { ...r, state: "cancelling" };
      state.runs.set(id, next);
      return HttpResponse.json(next, { status: 202 });
    }),
    http.post(new RegExp(`^${API_RE}/v1/runs/[^/]+:retry$`), async ({ request }) => {
      const body = (await request.json()) as { resource_class?: string };
      if (body.resource_class === "L" || body.resource_class === "XL") {
        // The mock tenant's quota policy caps the resource class at M.
        return problem(429, "QUOTA_EXCEEDED", "Quota exceeded", `tenant acme does not allow max_resource_class ${body.resource_class} (maximum M)`);
      }
      const r: Run = { ...fx.runRunning, id: "run_01jaf3q2x8m9v7k5h4g3f2e1d4", state: "queued", resource_class: (body.resource_class ?? "M") as Run["resource_class"], retry_of: fx.RUN_FAILED, progress: null };
      state.runs.set(r.id, r);
      return HttpResponse.json(r, { status: 201 });
    }),
    http.post(new RegExp(`^${API_RE}/v1/runs/[^/]+:resume$`), () => problem(409, "CONFLICT", "Conflict", "the run is not partial")),

    // models
    http.get(`${API}/v1/models`, () => page([fx.model])),
    http.get(`${API}/v1/models/:id`, ({ params }) => (params.id === fx.MODEL_ID ? HttpResponse.json(fx.model) : problem(404, "NOT_FOUND", "Not found"))),
    http.get(`${API}/v1/models/:id/versions`, () => page([fx.modelVersion])),
    http.get(`${API}/v1/models/:id/versions/:v`, ({ params }) => (params.v === "1" ? HttpResponse.json(fx.modelVersion) : problem(404, "NOT_FOUND", "Not found"))),
    // The input contract of eu-geo-mmm v1, as the server builds it (editor.gen.json).
    http.get(`${API}/v1/models/:id/versions/:v/inputs`, ({ params }) =>
      params.v === "1" ? HttpResponse.json(editorGen.model_inputs) : problem(404, "NOT_FOUND", "Not found"),
    ),
    http.get(`${API}/v1/models/:id/versions/:v/plots`, () => page(fx.plotItems)),
    http.get(`${API}/v1/models/:id/versions/:v/plots/:plotId`, () => HttpResponse.json(fx.plotSpec)),
    http.get(new RegExp(`^${API_RE}/v1/models/[^/]+/versions/\\d+/artifacts/(.+)$`), ({ request }) => {
      const raw = new URL(request.url).pathname.split("/artifacts/")[1] ?? "";
      const l = link(decodeURIComponent(raw));
      return l ? HttpResponse.json(l) : problem(404, "NOT_FOUND", "Not found");
    }),
    http.post(new RegExp(`^${API_RE}/v1/models/[^/]+/versions/\\d+:score$`), () => {
      const out = enc.encode(JSON.stringify({ format: "mapi.score-summary/v1", note: "mock" }));
      state.artifacts.set("outputs/summary.json", { bytes: out, type: "application/json" });
      return HttpResponse.json(
        {
          done: true,
          run: { ...fx.runDone, kind: "score", model_version_id: fx.MV_ID, spec_id: null, spec_revision: null },
          outputs: [link("ui/plotdata/ppc_fan.arrow"), link("outputs/summary.json")],
        },
        { headers: { "Preference-Applied": "wait=30" } },
      );
    }),

    // signed URLs (GCS shim)
    http.get("http://127.0.0.1:4443/mock-artifacts/:name", ({ params }) => {
      const a = state.artifacts.get(decodeURIComponent(String(params.name)));
      return a ? new HttpResponse(a.bytes, { headers: { "content-type": a.type } }) : new HttpResponse(null, { status: 404 });
    }),
  ];
}
