/**
 * v0.24 (the assistant) clicked through against a real local stack: the real API, database,
 * local runner and web app, never the MSW mock. The assistant's MODEL is the server's local
 * model (`MAPI_ASSISTANT_PROVIDER=fake`): it reads one thing with a tool and gives a fixed,
 * valid result for each task, and like the real provider it needs a stored key. Six flows,
 * one test each, independent of each other:
 *
 *   1. S3      the key card: only the last four characters come back, a refused key, Remove
 *   2. S1, S2  Explain on a fitted model: with no key, with a key, and with the project's data
 *              level at "Nothing about the data"
 *   3. S1      Choose a model: the server's ranking, and where "Use this" leads
 *   4. S1, S5  Set up an analysis on a stored dataset, the confirmation card, one Start, the
 *              finish notice, and the saved analysis on the Guided home
 *   5. S1, S4  the words of a report: the template's (PowerPoint) and the assistant's (PDF)
 *   6. S1      a viewer, and a share link
 *
 * The keys in this file are invented text, not keys. A key and a project's data level outlive
 * a test, so each test sets both through the API at its start.
 *
 * Start an isolated stack (not the `make dev` one on the default ports), then run this file:
 *
 *   MAPI_DATA_DIR=<scratch> MAPI_API_URL=http://127.0.0.1:18000 MAPI_GCS_ENDPOINT=http://127.0.0.1:14443 \
 *   MAPI_WEB_ORIGIN=http://127.0.0.1:15173 MAPI_PLOTS_ORIGIN=http://127.0.0.1:15174 \
 *   MAPI_ASSISTANT_PROVIDER=fake uv run --no-sync python scripts/dev.py up
 *   # the same variables, plus VITE_API_BASE=$MAPI_API_URL:
 *   MAPI_E2E=1 pnpm --dir apps/web exec playwright test e2e/v024-live.e2e.spec.ts --output <scratch>/results
 *
 * `MAPI_V024_OUT` is where downloads, screenshots and the evidence file go (default: a new
 * directory under the system temp directory; nothing is written into the repository).
 * `MAPI_V024_SEED` names a JSON file of an earlier seed to use again.
 *
 * The last describe block is one more test, for the owner only: one turn of each task with a
 * REAL Gemini key on a stack started with the `gemini` provider. It is skipped unless
 * `MAPI_V024_REAL_KEY_ENV` holds the NAME of an environment variable that holds the key. The
 * key goes from that variable into the body of one `PUT` and nowhere else: the block records
 * no trace, video or screenshot and prints status codes and counts only.
 *
 * Tagged @e2e: never part of the mocked run.
 */
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type APIRequestContext, type APIResponse, type Browser, type BrowserContext, type Locator, type Page, type Request } from "@playwright/test";

const ROOT = fileURLToPath(new URL("../../../", import.meta.url));
const API = (process.env.VITE_API_BASE ?? process.env.MAPI_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const OUT = process.env.MAPI_V024_OUT || mkdtempSync(join(tmpdir(), "v024-live-"));
const RUN = Date.now().toString(36);
const TENANT = "default";
const FAKE_MODEL = "fake-assistant";
const COMPUTE_TIMEOUT = 3 * 60_000;
/** The geo marketing mix of Guided mode samples 4 chains of 1,000 + 1,000 draws. */
const GUIDED_FIT_TIMEOUT = 15 * 60_000;

/** Invented text in the shape of a key (20 to 256 characters). The local key check accepts it. */
const KEY = `v024-live-invented-not-a-key-${RUN}-Qz7K`;
/** The local key check refuses a key with this word in it. */
const KEY_REFUSED = `v024-live-invented-refused-${RUN}-Xy9Z`;
const KEY_VIEWER = `v024-live-invented-viewer-key-${RUN}-Vw3R`;
/** A key without the four characters that the app may show. */
const secretPart = (key: string) => key.slice(0, -4);

interface Seeded {
  tenant: string;
  tenant_name: string;
  project: string;
  project_name: string;
  datasets: Record<"store_weekly" | "media_panel" | "heat_plate", string>;
  models: Record<"arima-base" | "heat-plate", string>;
  /** A share link of a published dashboard of `arima-base`, or why the stack made none. */
  share: { dashboard?: string; fragment?: string; error?: string };
}
interface SetupSeed {
  project: string;
  project_name: string;
  datasets: Record<"media_panel", string>;
}
const evidence: Record<string, Record<string, unknown>> = {};

/**
 * The seed (Python client, as `tests/e2e/m35_browser_seed.py`).
 *
 * `main`: a project with three datasets ingested through the ordinary upload (dims and
 * variables named unlike any Guided template), a fitted `ts.sarimax` model with two charts
 * whose checks pass, a fitted `sci.heat_plate` model whose short fit does not pass every
 * check, `viewer@dev.local` as a viewer, and a share link of a published dashboard.
 * `setup`: a project with the marketing data only, for the journey that saves an analysis.
 */
const SEED_PY = String.raw`
import json, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "tests" / "e2e"))
import m35_stack as m35
import xarray as xr
from mapi_conformance.fixtures.guided_mmm.data import generate
from mapi_spec import DataSchema
from mapi_spec.jobs import DATASET_SCHEMA_ATTR
from mapi_workflows.testing import weekly_series

MODE, RUN = sys.argv[2], sys.argv[3]
VIEWER = "viewer@dev.local"

def with_schema(ds, schema):
    ds.attrs = {DATASET_SCHEMA_ATTR: DataSchema.model_validate(schema).model_dump_json(exclude_none=True)}
    return ds

def store_weekly():
    ds = weekly_series(120, phi=0.5, beta=3.0, seed=11, season=4.0)
    ds = ds.rename({"time": "wk", "sales": "units", "price": "shelf_price"})
    return with_schema(ds, {
        "dims": {"wk": {"kind": "time", "policy": "extend", "freq": "W-SUN"}},
        "vars": {"units": {"dims": ["wk"], "dtype": "float64", "role": "target"},
                 "shelf_price": {"dims": ["wk"], "dtype": "float64", "role": "covariate"}}})

def media_panel():
    # the Guided marketing-mix data under names of its own (not the template's)
    ds, _ = generate(0, "tiny")
    ds = ds.rename({"week": "wk", "region": "territory", "channel": "media_channel",
                    "revenue": "net_revenue", "spend": "media", "avg_price": "shelf_price"})
    return with_schema(ds, {
        "dims": {"wk": {"kind": "time", "policy": "extend", "freq": "W-SUN"},
                 "territory": {"kind": "categorical", "policy": "new_levels", "new_level_strategy": "pooled"},
                 "media_channel": {"kind": "categorical"}},
        "vars": {"net_revenue": {"dims": ["wk", "territory"], "dtype": "float64", "role": "target"},
                 "shelf_price": {"dims": ["wk", "territory"], "dtype": "float64", "role": "control"},
                 "media": {"dims": ["wk", "territory", "media_channel"], "dtype": "float64",
                           "role": "spend", "future_required": True}}})

def heat_plate():
    # the synthetic case of the science plugin: its charts are Plotly figures, and its short
    # fit does not pass every check
    out = Path(tempfile.mkdtemp(prefix="v024-seed-")) / "heat_plate.nc"
    subprocess.run([sys.executable, "-m", "mapi_plugin_science.export", "e51", "--synthetic", "--out", str(out)],
                   check=True, capture_output=True)
    ds = xr.open_dataset(out).load()
    # the same bytes ingested twice on one stack were refused once (v0.23 live pass): an
    # offset of the readings that differs per seed keeps the content new
    ds["reading_c"] = ds["reading_c"] + (int(RUN, 36) % 9973) * 1e-9
    return ds

def arima(project):
    return f"""
apiVersion: mapi/v1
kind: ModelSpec
metadata: {{name: arima-base, project: {project}}}
data:
  dataset: dataset://{project}/store_weekly@latest
  bind: {{dims: {{t: wk}}, vars: {{y: units}}}}
  split: {{kind: time_holdout, dim: t, last: 12}}
model:
  use: ts.sarimax@^1
  settings: {{order: [1, 0, 0]}}
  fit: {{mode: evaluate_then_refit, seed: 1}}
outputs: {{plots: [core.fit_vs_actual, core.residuals_over_time]}}
evaluate: {{metrics: [rmse, mape]}}
"""

def heat_spec(project):
    return f"""
apiVersion: mapi/v1
kind: ModelSpec
metadata: {{name: heat-plate, project: {project}}}
data:
  dataset: dataset://{project}/heat_plate@latest
  bind:
    dims: {{run: run, y: y_cm, x: x_cm}}
    vars: {{heater_power: heater_w, temperature: reading_c}}
model:
  use: sci.heat_plate@^1
  settings: {{thickness_mm: 5.0, room_temperature: 20.0}}
  fit: {{seed: 51, tune: 200, draws: 200, chains: 2, engine: nutpie, target_accept: 0.9}}
outputs:
  plots: [core.posterior_forest, sci.field_map, sci.image_residuals]
"""

def add_viewer(op, world):
    members = list(op.tenants.members(m35.TENANT, "default"))
    viewer = next(m for m in members if (m.email or "").lower() == VIEWER)
    op.tenants.add_member(m35.TENANT, "viewer", project_id=world.project, principal_id=viewer.principal_id)

def share_link(op, model_id):
    # a published dashboard of the fitted model with a share link (best effort: the journey
    # says so when the stack made none)
    try:
        found = op.dashboards.presets(model_id=model_id, version=1)
        dash = op.dashboards.create(f"share-{RUN}", found.spec)
        op.dashboards.publish(dash.id)
        share = op.dashboards.create_share(dash.id, label="v0.24 live", expires_in_days=1)
        return {"dashboard": dash.id, "fragment": share.url_fragment}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}

with m35.sign_in(m35.OPERATOR) as op:
    if MODE == "setup":
        # a project of its own for the journey that saves an analysis: the local model always
        # gives the analysis the same name, and a project takes a name once
        world = m35.create_world(op, "v024s", RUN)
        m35.upload(op, world, "media_panel", media_panel())
        out = {"project": world.project, "project_name": world.project_name, "datasets": world.datasets}
    else:
        world = m35.create_world(op, "v024", RUN)
        p = world.project
        for name, ds in (("store_weekly", store_weekly()), ("media_panel", media_panel()), ("heat_plate", heat_plate())):
            m35.upload(op, world, name, ds)
        m35.fit_all(op, world, {"arima-base": arima(p), "heat-plate": heat_spec(p)})
        add_viewer(op, world)
        out = {"tenant": m35.TENANT, "tenant_name": world.tenant_name, "project": p,
               "project_name": world.project_name, "datasets": world.datasets, "models": world.models,
               "share": share_link(op, world.models["arima-base"]), "timings": world.timings}
    print(json.dumps(out))
`;

/** Reopen an exported report with python-pptx or pypdf: the pages, the text of each, its pictures. */
const REOPEN_PY = String.raw`
import json, sys
path = sys.argv[1]
if path.endswith(".pptx"):
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    prs = Presentation(path)
    text, pics = [], []
    for slide in prs.slides:
        parts, n = [], 0
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
            if shape.has_table:
                for row in shape.table.rows:
                    parts.append(" | ".join(cell.text for cell in row.cells))
            picture = shape.shape_type == MSO_SHAPE_TYPE.PICTURE or (shape.is_placeholder and hasattr(shape, "image"))
            # a chart, not a background that fills the slide
            if picture and not (shape.width >= prs.slide_width * 0.98 and shape.height >= prs.slide_height * 0.98):
                n += 1
        text.append("\n".join(parts))
        pics.append(n)
    print(json.dumps({"kind": "pptx", "pages": len(prs.slides), "text": text, "chart_pictures": pics}))
else:
    from pypdf import PdfReader
    reader = PdfReader(path)
    print(json.dumps({"kind": "pdf", "pages": len(reader.pages), "text": [p.extract_text() or "" for p in reader.pages],
                      "chart_pictures": [len(p.images) for p in reader.pages]}))
`;

interface OpenedReport {
  kind: "pptx" | "pdf";
  pages: number;
  /** the text of each slide or page */
  text: string[];
  chart_pictures: number[];
}

function reopen(path: string): OpenedReport {
  const out = execFileSync("uv", ["run", "--no-sync", "python", "-I", "-c", REOPEN_PY, path], { cwd: ROOT, encoding: "utf8" });
  return JSON.parse(out.trim().split("\n").at(-1) ?? "{}") as OpenedReport;
}

/** One line of text with single spaces (a PDF breaks lines where the page is full). */
const flat = (text: string) => text.replace(/\s+/g, " ").trim();

function python(mode: "main" | "setup", run: string): string {
  return execFileSync("uv", ["run", "--no-sync", "python", "-c", SEED_PY, ROOT, mode, run], { cwd: ROOT, encoding: "utf8", env: { ...process.env, MAPI_API_URL: API } }).trim().split("\n").at(-1) ?? "{}";
}

let seededOnce: Seeded | undefined;
/** The main seed, made once per worker (or read from the file that `MAPI_V024_SEED` names). */
function seedMain(): Seeded {
  if (seededOnce) return seededOnce;
  mkdirSync(OUT, { recursive: true });
  const reuse = process.env.MAPI_V024_SEED;
  if (reuse && existsSync(reuse)) seededOnce = JSON.parse(readFileSync(reuse, "utf8")) as Seeded;
  else {
    seededOnce = JSON.parse(python("main", RUN)) as Seeded;
    writeFileSync(join(OUT, "seed.json"), `${JSON.stringify(seededOnce, null, 2)}\n`);
  }
  return seededOnce;
}

function note(flow: string, key: string, value: unknown): void {
  evidence[flow] = { ...(evidence[flow] ?? {}), [key]: value };
}

async function timed<T>(flow: string, name: string, fn: () => Promise<T>): Promise<T> {
  const t0 = Date.now();
  try {
    return await test.step(name, fn);
  } finally {
    note(flow, `t.${name}`, Math.round((Date.now() - t0) / 100) / 10);
  }
}

async function shot(page: Page, name: string): Promise<void> {
  await page.mouse.move(0, 0);
  await page.screenshot({ path: join(OUT, `v024-${name}.png`), animations: "disabled", fullPage: true });
}

async function openProject(page: Page, tenantName: string, projectName: string): Promise<void> {
  const switcher = page.getByRole("button", { name: /^Project: / });
  await expect(switcher).toBeVisible();
  if ((await switcher.getAttribute("aria-label"))?.includes(projectName)) return;
  await switcher.click();
  await page.getByRole("group", { name: tenantName }).getByRole("menuitem", { name: new RegExp(projectName) }).click();
  await expect(page.getByRole("button", { name: new RegExp(`^Project: .*${projectName}`) })).toBeVisible();
}

// ------------------------------------------------------------------ the API with a session

const scopeOf = (project: string) => ({ "X-Mapi-Project": `${TENANT}/${project}` });

/** The session's CSRF token: what the web app sends with every request that changes something. */
async function csrfOf(req: APIRequestContext): Promise<string> {
  const session = await req.get(`${API}/auth/session`);
  return session.headers()["x-csrf-token"] ?? "";
}

async function apiGet<T>(req: APIRequestContext, project: string, path: string): Promise<T> {
  const res = await req.get(`${API}${path}`, { headers: scopeOf(project) });
  expect(res.ok(), `GET ${path} -> ${res.status()}`).toBeTruthy();
  return (await res.json()) as T;
}

/** A request that changes something, as the signed-in person (never throws on a refusal). */
async function apiSend(req: APIRequestContext, project: string, method: "POST" | "PUT" | "PATCH" | "DELETE", path: string, data?: unknown): Promise<APIResponse> {
  return req.fetch(`${API}${path}`, { method, headers: { ...scopeOf(project), "X-CSRF-Token": await csrfOf(req) }, ...(data === undefined ? {} : { data }) });
}

interface KeyView {
  hint: string | null;
  status: "none" | "ok" | "invalid" | "unchecked";
  checked_at: string | null;
}
const KEY_PATH = `/v1/tenants/${TENANT}/assistant/key`;

/** Put the person's key in the state a test needs (`null`: no key). It asks first: key sets are limited per minute. */
async function setKey(req: APIRequestContext, project: string, key: string | null): Promise<void> {
  const now = await apiGet<KeyView>(req, project, KEY_PATH);
  if (key === null) {
    if (now.status === "none") return;
    expect((await apiSend(req, project, "DELETE", KEY_PATH)).status()).toBeLessThan(300);
    return;
  }
  if (now.status === "ok" && now.hint === key.slice(-4)) return;
  const res = await apiSend(req, project, "PUT", KEY_PATH, { key });
  expect(res.status(), "the key was stored").toBe(200);
}

type DataLevel = "off" | "summaries" | "details";
async function setLevel(req: APIRequestContext, project: string, level: DataLevel): Promise<void> {
  const res = await apiSend(req, project, "PATCH", `/v1/tenants/${TENANT}/projects/${project}`, { assistant_data: level });
  expect(res.status(), `the data level of ${project} is ${level}`).toBe(200);
}

interface Availability {
  available: boolean;
  reason: string | null;
  data: DataLevel;
  key_status: string;
  model: string | null;
  tasks: string[];
}

interface RunDoc {
  id: string;
  kind: string;
  state: string;
  spec_id?: string | null;
  labels?: Record<string, string>;
}
/** What a project holds: its specs and its runs by kind. */
async function counts(req: APIRequestContext, project: string): Promise<{ specs: string[]; runs: Record<string, number> }> {
  const specs = await apiGet<{ items: { name: string }[] }>(req, project, "/v1/specs?limit=200");
  const runs = await apiGet<{ items: RunDoc[] }>(req, project, "/v1/runs?limit=200");
  const byKind: Record<string, number> = {};
  for (const r of runs.items) byKind[r.kind] = (byKind[r.kind] ?? 0) + 1;
  return { specs: specs.items.map((s) => s.name).sort(), runs: byKind };
}

interface Usage {
  input_tokens: number;
  output_tokens: number;
  thought_tokens: number;
  total_tokens: number;
  model_calls: number;
  tool_calls: number;
  model?: string | null;
}
interface TurnResponse {
  task: string;
  reply: { text: string } | null;
  result: ({ kind: string } & Record<string, unknown>) | null;
  proposals: { id: string; operation_id: string; fit_after: boolean }[];
  fallback: { kind: string; code: string } | null;
  usage: Usage;
}

// ------------------------------------------------------------------ the page

const panel = (page: Page) => page.getByRole("dialog", { name: "Assistant" });
const launcher = (page: Page) => page.getByRole("button", { name: "Assistant", exact: true });
const pathOf = (r: Request) => new URL(r.url()).pathname;
const isTurn = (r: Request) => r.method() === "POST" && pathOf(r).endsWith("/v1/assistant/turns");
const line = (r: Request) => `${r.method()} ${pathOf(r)}`;

/** Every request of the page to the API, from now on. */
function record(page: Page): Request[] {
  const seen: Request[] = [];
  page.on("request", (r) => {
    if (r.url().startsWith(API)) seen.push(r);
  });
  return seen;
}
/** Requests that change something in the project: not a read, not a question to the assistant. */
const writes = (requests: Request[]) => requests.filter((r) => !["GET", "HEAD", "OPTIONS"].includes(r.method()) && /\/v1\//.test(pathOf(r)) && !isTurn(r) && !pathOf(r).endsWith("/assistant/key") && !pathOf(r).endsWith("/report-narrative"));
/** Everything of a request where a key could be: its address, its headers and its body. */
const carries = (r: Request, text: string) => `${r.url()} ${JSON.stringify(r.headers())} ${r.postData() ?? ""}`.includes(text);

function watch(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(String(err)));
  page.on("console", (msg) => {
    if (msg.type() === "error" && !/Failed to load resource|ws:\/\/|WebSocket|favicon/.test(msg.text())) errors.push(msg.text());
  });
  return errors;
}

/** Open the panel. The app remembers that it was open, so after a page load it can open by itself. */
async function openPanel(page: Page): Promise<void> {
  await expect(launcher(page)).toBeVisible();
  if ((await launcher(page).getAttribute("aria-expanded")) !== "true") await launcher(page).click();
  await expect(panel(page)).toBeVisible();
}

/** Ask in the open tab of the panel and wait for the server's answer to that question. */
async function ask(page: Page, text: string): Promise<{ request: Request; body: TurnResponse; status: number }> {
  const answered = page.waitForResponse((r) => isTurn(r.request()), { timeout: COMPUTE_TIMEOUT });
  const active = panel(page).getByRole("tabpanel");
  await active.getByLabel("Your question").fill(text);
  await active.getByRole("button", { name: "Send" }).click();
  const res = await answered;
  return { request: res.request(), body: (await res.json()) as TurnResponse, status: res.status() };
}

/** A second person in a browser of their own, signed in through the development identity provider. */
async function signInAs(browser: Browser, web: string, email: string): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  await context.addInitScript((origin) => {
    if (window.location.origin === origin) localStorage.setItem("mapi.noTour", "1");
  }, new URL(web).origin);
  const page = await context.newPage();
  await page.goto(`${API}/auth/login?return_to=${encodeURIComponent("/")}`);
  await page.getByRole("link", { name: email, exact: true }).click();
  await page.waitForURL((url) => url.toString().startsWith(web), { waitUntil: "commit" });
  return { context, page };
}

// ------------------------------------------------------------------ reports

interface Narrative {
  source: "template" | "assistant";
  summary: string[];
  chart_notes: { chart_id: string; finding: string; so_what?: string | null }[];
  order?: string[];
  leave_out?: string[];
  recommendations: string[];
}
interface NarrativePlan {
  narrative: Narrative;
  fallback: { kind: string; code: string } | null;
  usage: Usage;
}
interface PlotRow {
  id: string;
  kind: string;
  title: string;
  caption_plain?: string | null;
}

/** In the open Export report dialog (first screen): export, wait for the file, save it and reopen it. */
async function exportAndReopen(page: Page, format: "PowerPoint" | "PDF", file: string): Promise<{ doc: OpenedReport; sent: Record<string, unknown> }> {
  const dialog = page.getByRole("dialog", { name: "Export report" });
  const posted = page.waitForResponse((r) => r.request().method() === "POST" && /\/versions\/\d+\/reports$/.test(r.url()));
  await dialog.getByRole("button", { name: "Export report" }).click();
  const res = await posted;
  expect(res.status(), "the export started").toBeLessThan(300);
  const button = dialog.getByRole("button", { name: `Download the ${format} file` });
  await expect(button).toBeVisible({ timeout: COMPUTE_TIMEOUT });
  const download = page.waitForEvent("download");
  await button.click();
  const path = join(OUT, file);
  await (await download).saveAs(path);
  return { doc: reopen(path), sent: res.request().postDataJSON() as Record<string, unknown> };
}

/**
 * No trace, video or automatic screenshot in this file. A trace keeps the body of every
 * request, and the last test sends a real key in one. Playwright takes these three options
 * for a whole file only (in a describe block it refuses them: they need a worker of their
 * own), so the journeys with the local model go without them too: they take their own
 * screenshots, and one more when a test fails.
 */
test.use({ trace: "off", video: "off", screenshot: "off" });

// =========================================================================== the local model

test.describe("@e2e v0.24: the assistant against the real stack, with the server's local model", () => {
  test.use({ actionTimeout: 30_000 });
  let seeded: Seeded;
  let web: string;
  /** What the stack says its assistant model is (`null` while not asked). */
  let model: string | null = null;

  test.beforeAll(async ({ request }, info) => {
    test.setTimeout(12 * 60_000);
    web = String(info.project.use.baseURL ?? "").replace(/\/$/, "");
    // an isolated stack only: the default port is a developer's own stack
    expect(API, "point VITE_API_BASE or the API URL variable at the isolated stack").not.toMatch(process.env.MAPI_V023_ALLOW_DEFAULT_STACK === "1" ? /^$/ : /:8000$/);
    const ready = await request.get(`${API}/readyz`);
    expect(ready.ok(), `the API at ${API} must be ready`).toBeTruthy();
    mkdirSync(OUT, { recursive: true });
    // Before any key is sent: the stack must use the local model. With the real provider an
    // invented key would go to Google.
    const first = await request.get(`${API}/v1/assistant`, { headers: scopeOf("default") });
    model = first.ok() ? ((await first.json()) as Availability).model : null;
    if (model !== FAKE_MODEL) return;
    seeded = seedMain();
    expect(seeded.project).toMatch(/^v024-/);
  });

  test.beforeEach(() => {
    test.skip(model !== FAKE_MODEL, `these flows need the server's local assistant model; this stack says "${model ?? "none"}"`);
  });

  test.afterEach(async ({ page }, info) => {
    if (info.status === info.expectedStatus || page.url() === "about:blank") return;
    await page.screenshot({ path: join(OUT, `v024-failed-${info.title.slice(0, 1)}-${RUN}.png`), fullPage: true }).catch(() => undefined);
  });

  test.afterAll(() => {
    if (!Object.keys(evidence).length) return;
    const file = join(OUT, `v024-evidence-${RUN}.json`);
    writeFileSync(file, `${JSON.stringify({ run: RUN, api: API, project: seeded?.project, evidence }, null, 2)}\n`);
    console.log(`v0.24 live evidence: ${file}`);
  });

  test("1. the key card: only the last four characters come back, a refused key is not stored, Remove asks first @e2e", async ({ page, playwright }) => {
    test.setTimeout(6 * 60_000);
    const F = "flow1";
    const errors = watch(page);
    const req = page.request;
    await setKey(req, seeded.project, null);
    await setLevel(req, seeded.project, "summaries");
    await page.goto("/");
    await openProject(page, seeded.tenant_name, seeded.project_name);

    const card = page.getByRole("region", { name: "Your assistant key" });
    const state = card.getByTestId("assistant-key-state");
    const requests = record(page);
    const bodies: Promise<string>[] = [];
    page.on("response", (r) => {
      if (r.url().startsWith(API)) bodies.push(r.text().catch(() => ""));
    });
    const consoleText: string[] = [];
    page.on("console", (m) => consoleText.push(m.text()));

    await timed(F, "no key, then a key: the card shows its last four characters and Accepted", async () => {
      await page.goto("/settings");
      await expect(state).toHaveText("No key");
      const field = card.getByLabel("Gemini API key");
      await expect(field).toHaveAttribute("type", "password");
      await field.fill(KEY);
      await card.getByRole("button", { name: "Save key" }).click();
      await expect(state).toHaveText("Accepted");
      await expect(card).toContainText("Your key ends in ····Qz7K.");
      await expect(card.getByLabel("New Gemini API key")).toHaveValue("");
      expect(await card.innerText()).not.toContain(secretPart(KEY));
      // the key went out one time, in the body of the PUT
      const carrying = requests.filter((r) => carries(r, secretPart(KEY)));
      expect(carrying.map(line)).toEqual([`PUT ${KEY_PATH}`]);
      expect(carrying[0]?.url()).not.toContain(secretPart(KEY));
      expect(JSON.stringify(carrying[0]?.headers())).not.toContain(secretPart(KEY));
      await shot(page, "1-key-accepted");
    });

    await timed(F, "after a reload the key is in no field, no storage, no later request and no response", async () => {
      const from = requests.length;
      await page.reload();
      await expect(state).toHaveText("Accepted");
      await expect(card.getByLabel("New Gemini API key")).toHaveValue("");
      // the app goes on: a page of a model and one question to the assistant
      await page.goto(`/models/${seeded.models["arima-base"]}/versions/1`);
      await openPanel(page);
      await panel(page).getByRole("button", { name: "Can I trust this model?" }).click();
      await expect(panel(page).getByTestId("assistant-explanation")).toBeVisible({ timeout: COMPUTE_TIMEOUT });
      await page.goto("/settings");
      await expect(state).toHaveText("Accepted");

      const later = requests.slice(from);
      expect(later.length).toBeGreaterThan(10);
      expect(later.filter((r) => carries(r, secretPart(KEY))).map(line)).toEqual([]);
      expect(later.filter(isTurn)).toHaveLength(1);
      expect(await page.content()).not.toContain(secretPart(KEY));
      const stored = await page.evaluate(() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage), document.cookie]));
      expect(stored).not.toContain(secretPart(KEY));
      expect((await page.context().cookies()).map((c) => c.value).join(" ")).not.toContain(secretPart(KEY));
      expect(consoleText.join("\n")).not.toContain(secretPart(KEY));
      const answers = await Promise.all(bodies);
      expect(answers.filter((b) => b.includes(secretPart(KEY)))).toHaveLength(0);
      note(F, "requests_after_the_save", later.length);
      note(F, "responses_read", answers.length);
    });

    await timed(F, "the API gives the hint, the status and the time of the check, and nothing else", async () => {
      const res = await req.get(`${API}${KEY_PATH}`, { headers: scopeOf(seeded.project) });
      expect(res.status()).toBe(200);
      const view = (await res.json()) as KeyView;
      expect(Object.keys(view).sort()).toEqual(["checked_at", "hint", "status"]);
      expect(view.hint).toBe("Qz7K");
      expect(view.status).toBe("ok");
      expect(view.checked_at).toMatch(/^\d{4}-\d{2}-\d{2}T/);
      expect(await res.text()).not.toContain(secretPart(KEY));
    });

    await timed(F, "a key that the provider refuses is not stored, and the card says so", async () => {
      const from = requests.length;
      await card.getByLabel("New Gemini API key").fill(KEY_REFUSED);
      await card.getByRole("button", { name: "Replace key" }).click();
      const alert = card.getByRole("alert");
      await expect(alert).toContainText("Google did not accept your API key");
      note(F, "refused_words", flat(await alert.innerText()));
      expect(flat(await alert.innerText())).not.toContain(secretPart(KEY_REFUSED));
      await expect(card.getByLabel("New Gemini API key")).toHaveValue("");
      // the key that was stored before stays
      await expect(state).toHaveText("Accepted");
      await expect(card).toContainText("Your key ends in ····Qz7K.");
      const sent = requests.slice(from).filter((r) => r.method() === "PUT");
      expect(sent.map(line)).toEqual([`PUT ${KEY_PATH}`]);
      const view = await apiGet<KeyView>(req, seeded.project, KEY_PATH);
      expect([view.hint, view.status]).toEqual(["Qz7K", "ok"]);
      await shot(page, "1-key-refused");
    });

    await timed(F, "an API token is refused on the key routes and on a turn", async () => {
      const minted = await apiSend(req, seeded.project, "POST", "/v1/tokens", { name: `v024-live-${RUN}`, scopes: ["admin"], expires_in_days: 1 });
      expect(minted.status(), "a token was minted").toBeLessThan(300);
      const made = (await minted.json()) as { secret?: string; token: { id: string } };
      const secret = made.secret ?? "";
      expect(secret).toMatch(/^mapi_/);
      // a client with the token only: no cookie of the signed-in person
      const bare = await playwright.request.newContext({ extraHTTPHeaders: { Authorization: `Bearer ${secret}`, ...scopeOf(seeded.project) } });
      try {
        // the token itself works where a token may go
        expect((await bare.get(`${API}/v1/models`)).status()).toBe(200);
        const turn = { task: "explain", messages: [{ role: "user", text: "What is a holdout?" }] };
        const got = {
          "GET key": (await bare.get(`${API}${KEY_PATH}`)).status(),
          "PUT key": (await bare.put(`${API}${KEY_PATH}`, { data: { key: KEY_REFUSED } })).status(),
          "DELETE key": (await bare.delete(`${API}${KEY_PATH}`)).status(),
          "POST turn": (await bare.post(`${API}/v1/assistant/turns`, { data: turn })).status(),
        };
        note(F, "token_statuses", got);
        expect(got).toEqual({ "GET key": 403, "PUT key": 403, "DELETE key": 403, "POST turn": 403 });
      } finally {
        await bare.dispose();
        await apiSend(req, seeded.project, "DELETE", `/v1/tokens/${made.token.id}`);
      }
      // the person's key is as it was
      const view = await apiGet<KeyView>(req, seeded.project, KEY_PATH);
      expect([view.hint, view.status]).toEqual(["Qz7K", "ok"]);
    });

    await timed(F, "Remove asks first, then there is no key", async () => {
      await card.getByRole("button", { name: "Remove key" }).click();
      const confirm = page.getByRole("dialog", { name: "Remove your key?" });
      await expect(confirm).toContainText("Qz7K");
      await confirm.getByRole("button", { name: "Cancel" }).click();
      await expect(state).toHaveText("Accepted");
      await card.getByRole("button", { name: "Remove key" }).click();
      await page.getByRole("dialog", { name: "Remove your key?" }).getByRole("button", { name: "Remove key" }).click();
      await expect(state).toHaveText("No key");
      expect(await apiGet<KeyView>(req, seeded.project, KEY_PATH)).toEqual({ hint: null, status: "none", checked_at: null });
      await page.reload();
      await expect(state).toHaveText("No key");
    });
    expect(errors).toEqual([]);
  });

  test("2. Explain on a fitted model: with no key, with a key, and when the project sends nothing about its data @e2e", async ({ page }) => {
    test.setTimeout(8 * 60_000);
    const F = "flow2";
    const errors = watch(page);
    const req = page.request;
    const modelId = seeded.models["arima-base"];
    const modelPage = `/models/${modelId}/versions/1`;
    const turn = { task: "explain", context: { kind: "model", id: modelId, version: 1 }, messages: [{ role: "user", text: "Can I trust this model?" }] };
    await setKey(req, seeded.project, null);
    await setLevel(req, seeded.project, "summaries");
    await page.goto("/");
    await openProject(page, seeded.tenant_name, seeded.project_name);
    const requests = record(page);

    try {
      await timed(F, "no key: the panel says so, links to the key card and shows the app's own explanation", async () => {
        await page.goto(modelPage);
        await openPanel(page);
        await expect(panel(page).getByTestId("assistant-context")).toContainText("About: the model arima-base, version 1");
        const notice = panel(page).getByTestId("assistant-unavailable-no_key");
        await expect(notice).toContainText("You have not added a Gemini API key yet.");
        await expect(notice.getByRole("link", { name: "Add your key in Settings" })).toHaveAttribute("href", "/settings#assistant-key");
        const own = panel(page).getByTestId("own-way-model");
        await expect(own).toBeVisible();
        note(F, "no_key_notice", flat(await notice.innerText()));
        note(F, "own_explanation", flat(await own.innerText()));
        expect(flat(await own.innerText()).length).toBeGreaterThan(20);
        // the panel has no field for a question or a key, and no question went out
        await expect(panel(page).getByRole("tabpanel").locator("input, textarea")).toHaveCount(0);
        expect(requests.filter(isTurn).map(line)).toEqual([]);
        // a question sent anyway gets the fallback, with no call of a model
        const res = await apiSend(req, seeded.project, "POST", "/v1/assistant/turns", turn);
        expect(res.status()).toBe(200);
        const body = (await res.json()) as TurnResponse;
        expect([body.fallback?.kind, body.result, body.reply, body.usage.model_calls]).toEqual(["no_key", null, null, 0]);
        await shot(page, "2-no-key");
        await panel(page).getByRole("button", { name: "Close the assistant" }).click();
      });

      await timed(F, "with a key: an answer about this model, from its typed ids only", async () => {
        await setKey(req, seeded.project, KEY);
        await page.goto(modelPage);
        await openPanel(page);
        const from = requests.length;
        const answered = page.waitForResponse((r) => isTurn(r.request()), { timeout: COMPUTE_TIMEOUT });
        await panel(page).getByRole("button", { name: "Can I trust this model?" }).click();
        const res = await answered;
        const sent = res.request().postDataJSON() as { task: string; context: Record<string, unknown>; messages: unknown[] };
        expect(sent).toEqual(turn);
        expect(Object.keys(sent.context).sort()).toEqual(["id", "kind", "version"]);
        const body = (await res.json()) as TurnResponse;
        expect(body.fallback).toBeNull();
        expect(body.result?.kind).toBe("explanation");
        note(F, "usage", body.usage);
        expect(body.usage.model).toBe(FAKE_MODEL);
        expect(body.usage.tool_calls).toBe(1);

        const answer = panel(page).getByTestId("assistant-explanation");
        await expect(answer).toContainText("This is the local test assistant. It read what your page shows and found it.");
        // the next steps are the app's own links, to pages of this model
        const next = answer.getByTestId("assistant-next").getByRole("link");
        const links = await next.evaluateAll((els) => els.map((a) => `${a.textContent?.trim()} -> ${a.getAttribute("href")}`));
        note(F, "next_steps", links);
        expect(links.length).toBeGreaterThanOrEqual(2);
        for (const l of links) expect(l).toContain(`-> /models/${modelId}`);
        // (the local model gives no glossary terms: that part of an answer is not shown here)
        note(F, "glossary_terms_in_the_answer", await answer.getByTestId("assistant-terms").count());
        // the answer started nothing
        expect(writes(requests.slice(from)).map(line)).toEqual([]);
        await shot(page, "2-explained");
      });

      await timed(F, "the admin sets Nothing about the data: Explain shows the project's fallback, Choose a model still answers", async () => {
        await page.goto("/settings");
        const data = page.getByRole("region", { name: /^What the assistant can send about / });
        await data.getByRole("radio", { name: "Nothing about the data" }).check();
        await expect(data.getByRole("radio", { name: "Nothing about the data" })).toBeChecked();
        await expect.poll(async () => (await apiGet<Availability>(req, seeded.project, "/v1/assistant")).data).toBe("off");
        const availability = await apiGet<Availability>(req, seeded.project, "/v1/assistant");
        note(F, "availability_at_off", availability);
        expect(availability.tasks).toContain("choose_model");
        expect(availability.tasks).not.toContain("explain");

        await page.goto(modelPage);
        await openPanel(page);
        const from = requests.length;
        const notice = panel(page).getByTestId("assistant-unavailable-project_data_off");
        await expect(notice).toContainText("This project sends nothing about its data to Google.");
        await expect(notice).toContainText("The assistant can still help you choose a model here");
        await expect(notice.getByRole("link", { name: "See what this project sends, in Settings" })).toHaveAttribute("href", /^\/settings#/);
        await expect(panel(page).getByTestId("own-way-model")).toBeVisible();
        expect(requests.slice(from).filter(isTurn)).toHaveLength(0);
        const refused = (await (await apiSend(req, seeded.project, "POST", "/v1/assistant/turns", turn)).json()) as TurnResponse;
        expect([refused.fallback?.kind, refused.usage.model_calls]).toEqual(["project_data_off", 0]);
        await shot(page, "2-data-off");

        await panel(page).getByRole("tab", { name: "Choose a model" }).click();
        const chosen = await ask(page, "I want a forecast of next quarter's sales.");
        expect(chosen.body.fallback).toBeNull();
        expect(chosen.body.result?.kind).toBe("chooser");
        await expect(panel(page).getByTestId("assistant-chooser").getByRole("list", { name: "Recommendations" }).getByRole("listitem").first()).toBeVisible();
      });
    } finally {
      await setLevel(req, seeded.project, "summaries");
    }
    expect(errors).toEqual([]);
  });

  test("3. Choose a model: the server's ranking with the assistant's reason, and Use this goes where Help me choose goes @e2e", async ({ page }) => {
    test.setTimeout(5 * 60_000);
    const F = "flow3";
    const errors = watch(page);
    const req = page.request;
    await setKey(req, seeded.project, KEY);
    await setLevel(req, seeded.project, "summaries");
    await page.goto("/");
    await openProject(page, seeded.tenant_name, seeded.project_name);
    const requests = record(page);

    interface Rec {
      kind: string;
      id: string;
      title: string;
    }
    const cards = panel(page).getByTestId("assistant-chooser").getByRole("list", { name: "Recommendations" }).locator("> li");
    const ranked = await timed(F, "from Help me choose, the assistant answers its questions and the app ranks", async () => {
      await page.goto("/choose");
      await expect(page.getByRole("heading", { name: "Help me choose" })).toBeVisible();
      await openPanel(page);
      await panel(page).getByRole("tab", { name: "Choose a model" }).click();
      const { request, body } = await ask(page, "I want a forecast of next quarter's sales.");
      const sent = request.postDataJSON() as { task: string; context?: unknown };
      expect(sent.task).toBe("choose_model");
      // choosing is about the catalog: nothing of the page goes with it
      expect(sent.context ?? null).toBeNull();
      expect(body.fallback).toBeNull();
      const items = ((body.result as { recommendations?: { items?: Rec[] } }).recommendations?.items ?? []).slice(0, 5);
      expect(items.length).toBeGreaterThan(0);
      note(F, "ranking", items.map((i) => `${i.kind}:${i.id}`));
      note(F, "usage", body.usage);
      // the panel shows the server's items, in the server's order
      await expect(cards).toHaveCount(items.length);
      for (const [i, item] of items.entries()) await expect(cards.nth(i)).toContainText(item.title);
      // the local model gives one reason, for the first item: it is under that item
      const reasons = panel(page).getByTestId("assistant-item-reason");
      await expect(cards.first().getByTestId("assistant-item-reason")).toContainText("The local test assistant took the first item of the ranking.");
      note(F, "items_with_a_reason", await reasons.count());
      note(F, "items", items.length);
      expect(writes(requests).map(line)).toEqual([]);
      await shot(page, "3-chooser");
      return items;
    });

    await timed(F, "Use this goes where Start with this of Help me choose goes", async () => {
      const first = ranked[0]!;
      const start = (item: Locator) => item.getByRole("link").last();
      const used = await start(cards.first()).getAttribute("href");
      note(F, "use_this", { text: flat((await start(cards.first()).textContent()) ?? ""), href: used });
      expect(flat((await start(cards.first()).textContent()) ?? "")).toContain("Use this");
      // the same answers in Help me choose: the same first item, and its start link
      await panel(page).getByRole("link", { name: "See these answers in Help me choose" }).click();
      await expect(page).toHaveURL(/\/choose\?.*goal=forecast/);
      const own = page.locator("main").getByRole("list", { name: "Recommendations" }).locator("> li");
      await expect(own.first()).toContainText(first.title);
      for (const [i, item] of ranked.entries()) await expect(own.nth(i)).toContainText(item.title);
      const theirs = await start(own.first()).getAttribute("href");
      note(F, "start_with_this", { text: flat((await start(own.first()).textContent()) ?? ""), href: theirs });
      expect(used).toBeTruthy();
      expect(used).toBe(theirs);
      await start(cards.first()).click();
      await expect.poll(() => new URL(page.url()).pathname + new URL(page.url()).search).toBe(used);
      note(F, "landed_on", new URL(page.url()).pathname + new URL(page.url()).search);
    });
    expect(errors).toEqual([]);
  });

  test("4. Set up an analysis on a stored dataset: nothing is saved until Start, Start runs one time, and the Guided home lists the analysis @e2e", async ({ page }) => {
    test.setTimeout(GUIDED_FIT_TIMEOUT + 10 * 60_000);
    const F = "flow4";
    const errors = watch(page);
    const req = page.request;
    // a project of its own: the local model always names the analysis "assistant-geo-mmm"
    // (its run tag starts with a letter of its own: the name of neither project is part of the other's)
    const setup = await timed(F, "seed a project with the marketing data under its own names", async () => JSON.parse(python("setup", `s${RUN}`)) as SetupSeed);
    const project = setup.project;
    note(F, "project", project);
    await setKey(req, project, KEY);
    await setLevel(req, project, "summaries");
    await page.goto("/");
    await openProject(page, seeded.tenant_name, setup.project_name);
    const requests = record(page);
    const before = await counts(req, project);
    note(F, "before", before);
    const card = panel(page).getByTestId("proposal-card");

    await timed(F, "the assistant proposes a template, its answers and a confirmation card", async () => {
      await page.goto(`/datasets/${setup.datasets.media_panel}`);
      await page.getByRole("button", { name: "Set up an analysis" }).click();
      await expect(panel(page)).toBeVisible();
      await expect(panel(page).getByRole("tab", { name: "Set up an analysis" })).toHaveAttribute("aria-selected", "true");
      await expect(panel(page).getByTestId("assistant-context")).toContainText("About: the dataset media_panel");
      const { request, body } = await ask(page, "Set up a media mix analysis of this data.");
      const sent = request.postDataJSON() as { task: string; context: Record<string, unknown> };
      expect(sent.task).toBe("setup_analysis");
      expect(Object.keys(sent.context).filter((k) => !["kind", "id", "version"].includes(k))).toEqual([]);
      expect([sent.context.kind, sent.context.id]).toEqual(["dataset", setup.datasets.media_panel]);
      expect(body.fallback).toBeNull();
      expect(body.result?.kind).toBe("setup");
      note(F, "usage", body.usage);
      note(F, "proposals", body.proposals.map((p) => ({ operation_id: p.operation_id, fit_after: p.fit_after })));
      expect(body.proposals.map((p) => p.operation_id)).toEqual(["create_spec"]);

      // the template and the answers: the dataset's own names, not the template's
      const answers = panel(page).getByTestId("assistant-setup-answers");
      // (for a moment the plan shows the ids of the template and of its questions: the app
      // reads the templates after the answer came)
      note(F, "plan_at_first", flat(await answers.innerText()));
      await expect(answers).toContainText("Geo marketing mix", { timeout: 15_000 });
      await expect(answers).toContainText("Which column is the result you want to explain?");
      const read = flat(await answers.innerText());
      note(F, "plan", read);
      for (const name of ["net_revenue", "wk", "territory", "media"]) expect(read).toContain(name);
      expect(read).toContain(`dataset://${project}/media_panel`);

      // the card: the action, the target and the settings
      await expect(card).toHaveCount(1);
      const action = flat(await card.getByRole("heading").innerText());
      const target = flat(await card.getByTestId("proposal-target").innerText());
      const settings = await card.getByTestId("proposal-settings").locator("dt").evaluateAll((dts) => dts.map((dt) => `${dt.textContent?.trim()}: ${dt.nextElementSibling?.textContent?.trim()}`));
      note(F, "card", { action, target, settings });
      expect(action.length).toBeGreaterThan(3);
      expect(target).toContain("assistant-geo-mmm");
      expect(settings.join(" | ")).toContain("Geo marketing mix");
      expect(settings.join(" | ")).toContain("media_panel");
      for (const name of ["net_revenue", "wk", "territory", "media"]) expect(settings.join(" | ")).toContain(name);
      await expect(card).toContainText("Nothing starts until you select Start.");
      await expect(card.getByRole("button", { name: "Start" })).toBeEnabled();
      await shot(page, "4-proposal");

      // Can a person read the values? The width of the narrowest value of each list, in the
      // panel at its usual size (a value some characters wide is one letter per line).
      const narrowest = (list: Locator) => list.locator("dd").evaluateAll((dds) => Math.round(Math.min(...dds.map((dd) => dd.getBoundingClientRect().width))));
      const measure = async () => ({ panel: Math.round((await panel(page).boundingBox())?.width ?? 0), plan_value: await narrowest(answers), card_value: await narrowest(card.getByTestId("proposal-settings")) });
      const widths = await measure();
      note(F, "widths_px", widths);
      // (for the report: the same lists in the wider panel)
      await panel(page).getByRole("button", { name: "Make the panel wider" }).click();
      note(F, "widths_px_wide_panel", await measure());
      await panel(page).getByRole("button", { name: "Make the panel narrower" }).click();
      await answers.scrollIntoViewIfNeeded();
      await page.screenshot({ path: join(OUT, "v024-4-plan-in-the-panel.png"), animations: "disabled" });
      await card.scrollIntoViewIfNeeded();
      await page.screenshot({ path: join(OUT, "v024-4-card-in-the-panel.png"), animations: "disabled" });
      expect.soft(widths.plan_value, `the values of the plan are ${widths.plan_value} px wide in a panel of ${widths.panel} px: one letter per line`).toBeGreaterThanOrEqual(80);
      expect.soft(widths.card_value, `the values of the confirmation card are ${widths.card_value} px wide in a panel of ${widths.panel} px`).toBeGreaterThanOrEqual(80);
    });

    await timed(F, "nothing was saved or started by the answer", async () => {
      expect(await counts(req, project)).toEqual(before);
      expect(writes(requests).map(line)).toEqual([]);
    });

    await timed(F, "Not now: nothing happens", async () => {
      await card.getByRole("button", { name: "Not now" }).click();
      await expect(card).toContainText("You did not start this. Ask again if you want it later.");
      await expect(card.getByRole("button", { name: "Start" })).toHaveCount(0);
      await page.waitForTimeout(1_500);
      expect(await counts(req, project)).toEqual(before);
      expect(writes(requests).map(line)).toEqual([]);
    });

    const outcome = card.last().getByTestId("proposal-outcome");
    await timed(F, "asked again, then Start one time: one spec is saved and one fit starts", async () => {
      const again = await ask(page, "Set up the media mix analysis again, please.");
      note(F, "second_answer", { fallback: again.body.fallback?.kind ?? null, proposals: again.body.proposals.length, status: again.status });
      expect(again.body.fallback, "the same conversation takes a second question").toBeNull();
      await expect(card).toHaveCount(2);
      const ids = await card.evaluateAll((els) => els.map((e) => e.getAttribute("data-proposal")));
      expect(new Set(ids).size).toBe(2);
      expect(await counts(req, project)).toEqual(before);

      await card.last().getByRole("button", { name: "Start" }).click();
      await expect(outcome).toBeVisible({ timeout: 60_000 });
      const words = flat(await outcome.locator("p").first().innerText());
      const links = await outcome.getByRole("link").evaluateAll((els) => els.map((a) => `${a.textContent?.trim()} -> ${a.getAttribute("href")}`));
      note(F, "outcome", { words, links });
      expect(links.some((l) => /-> \/runs\/run_/.test(l)), links.join(" | ")).toBe(true);
      expect(links.some((l) => /-> \/guided\/spc_/.test(l)), links.join(" | ")).toBe(true);
      await expect(card.last().getByRole("button", { name: "Start" })).toHaveCount(0);

      const started = writes(requests);
      expect(started.map(line)).toEqual(["POST /v1/specs", "POST /v1/runs"]);
      expect(started[1]?.headers()["idempotency-key"]).toMatch(/^asst-prp_[0-9a-z]+$/);
      const after = await counts(req, project);
      note(F, "after", after);
      expect(after.specs).toEqual([...before.specs, "assistant-geo-mmm"].sort());
      expect((after.runs.fit ?? 0) - (before.runs.fit ?? 0)).toBe(1);
      await shot(page, "4-started");
    });

    await timed(F, "the card stays used: another tab and back, the panel closed and opened again, and no second request", async () => {
      await panel(page).getByRole("tab", { name: "Explain" }).click();
      await panel(page).getByRole("tab", { name: "Set up an analysis" }).click();
      await expect(card.last()).toHaveAttribute("data-state", "done");
      await expect(outcome).toBeVisible();
      await panel(page).getByRole("button", { name: "Close the assistant" }).click();
      await expect(panel(page)).toBeHidden();
      await openPanel(page);
      await panel(page).getByRole("tab", { name: "Set up an analysis" }).click();
      const kept = await card.count();
      note(F, "cards_after_the_panel_was_closed_and_opened", kept);
      if (kept) {
        await expect(card.last()).toHaveAttribute("data-state", "done");
        await expect(card.first()).toHaveAttribute("data-state", "dismissed");
      }
      await expect(panel(page).getByTestId("proposal-card").getByRole("button", { name: "Start" })).toHaveCount(0);
      expect(writes(requests).map(line)).toEqual(["POST /v1/specs", "POST /v1/runs"]);
      const now = await counts(req, project);
      expect(now.specs.filter((s) => s === "assistant-geo-mmm")).toHaveLength(1);
      expect(now.runs.fit ?? 0).toBe((before.runs.fit ?? 0) + 1);
    });

    await timed(F, "the finish notice follows the run", async () => {
      await panel(page).getByRole("button", { name: "Close the assistant" }).click();
      const notice = page.getByRole("region", { name: "Finished runs" }).getByRole("status").filter({ hasText: "Your fit" });
      await expect(notice).toBeVisible({ timeout: GUIDED_FIT_TIMEOUT });
      const link = notice.getByRole("link");
      note(F, "finish_notice", { words: flat(await notice.innerText()), href: await link.getAttribute("href") });
      await expect(notice).toContainText(/Your fit( ".+")? is finished\./);
      const fit = (await apiGet<{ items: RunDoc[] }>(req, project, "/v1/runs?limit=200")).items.find((r) => r.kind === "fit");
      expect(fit?.state).toBe("succeeded");
      note(F, "fit_run", { id: fit?.id, labels: fit?.labels });
      await shot(page, "4-finish-notice");
      await link.click();
      await expect(page).toHaveURL(/\/(guided\/spc_[0-9a-z]+\/report|runs\/run_[0-9a-z]+)/);
    });

    await timed(F, "the Guided home lists the saved analysis", async () => {
      await page.goto("/guided");
      await expect(page.getByRole("heading", { name: "Continue a saved analysis" })).toBeVisible();
      const listed = page.getByRole("list", { name: "Your analyses" }).getByRole("link", { name: /assistant-geo-mmm/ });
      await expect(listed).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText("Nothing in progress yet")).toHaveCount(0);
      await shot(page, "4-guided-home");
      await listed.click();
      await expect(page).toHaveURL(/\/guided\/spc_[0-9a-z]+\//);
    });
    expect(errors).toEqual([]);
  });

  test("5. the words of a report: the template's in a PowerPoint file, then the assistant's, changed, in a PDF @e2e", async ({ page }) => {
    test.setTimeout(8 * COMPUTE_TIMEOUT);
    const F = "flow5";
    const errors = watch(page);
    const req = page.request;
    await setKey(req, seeded.project, null);
    await setLevel(req, seeded.project, "summaries");
    await page.goto("/");
    await openProject(page, seeded.tenant_name, seeded.project_name);
    const dialog = page.getByRole("dialog", { name: "Export report" });
    const AI_LINE = "Written with an AI model";

    /** The template's words for a model, as the server writes them (no model is asked). */
    const templatePlan = async (modelId: string): Promise<Narrative> => {
      const res = await apiSend(req, seeded.project, "POST", `/v1/models/${modelId}/versions/1/report-narrative`, { use_assistant: false });
      expect(res.status()).toBe(200);
      const plan = (await res.json()) as NarrativePlan;
      expect([plan.narrative.source, plan.fallback, plan.usage.model_calls]).toEqual(["template", null, 0]);
      return plan.narrative;
    };

    for (const name of ["arima-base", "heat-plate"] as const) {
      await timed(F, `${name}: the template's words, untouched, in a PowerPoint file`, async () => {
        const modelId = seeded.models[name];
        const plan = await templatePlan(modelId);
        const plots = (await apiGet<{ items: PlotRow[] }>(req, seeded.project, `/v1/models/${modelId}/versions/1/plots`)).items;
        await page.goto(`/models/${modelId}/versions/1/explore`);
        await page.getByRole("button", { name: "Export report" }).click();
        const words = dialog.getByTestId("report-words");
        await expect(words).toContainText("The template wrote these words from the results of the model.");
        await expect(words.getByRole("listitem").first()).toHaveText(plan.summary[0]!);
        await expect(dialog.getByTestId("narrative-ai-label")).toHaveCount(0);
        await expect(dialog.getByRole("radio", { name: "PowerPoint" })).toBeChecked();
        const { doc, sent } = await exportAndReopen(page, "PowerPoint", `${name}-template-words.pptx`);
        // untouched words: the request names no narrative, and the server writes the template's
        expect(Object.keys(sent)).not.toContain("narrative");
        const slides = doc.text.map(flat);
        note(F, `${name}.slides`, slides.map((s) => s.slice(0, 90)));

        // a Summary slide after the cover and the headline, with the template's points
        expect(slides[0]).toContain(name);
        expect(slides[1]).toContain("Details are in the appendix.");
        expect(slides[2]).toMatch(/^Summary\b/);
        // each point is a card; a long summary continues on a second Summary slide
        const summaryText = slides.filter((s) => /^Summary\b/.test(s)).join(" ");
        for (const point of plan.summary) expect(summaryText).toContain(flat(point));
        // the checks, the method notes and the caveats are an appendix at the end
        const appendix = slides.findIndex((s) => /^Appendix\b/.test(s));
        const trust = slides.findIndex((s) => /^Can you trust this\?/.test(s));
        note(F, `${name}.appendix`, slides.slice(appendix).map((s) => s.slice(0, 40)));
        expect(appendix).toBeGreaterThan(2);
        expect(trust).toBe(appendix + 1);
        expect(slides.findIndex((s) => /^Method notes\b/.test(s))).toBeGreaterThan(trust);
        expect(slides.findIndex((s) => /^Caveats\b/.test(s))).toBeGreaterThan(trust);
        // a slide for each chart, titled with its finding
        const findings = plan.chart_notes.map((n) => {
          const plot = plots.find((p) => p.id === n.chart_id);
          return { chart: n.chart_id, title: plot?.title ?? "", finding: n.finding, from_the_caption: n.finding !== plot?.title, caption_has_a_number: /\d/.test(plot?.caption_plain ?? "") };
        });
        note(F, `${name}.findings`, findings);
        expect(findings).toHaveLength(plots.length);
        for (const f of findings) {
          const at = slides.findIndex((s) => s.startsWith(flat(f.finding)));
          expect(at, `a slide titled "${f.finding}"`).toBeGreaterThan(2);
          expect(at, `the slide "${f.finding}" is in the main part`).toBeLessThan(appendix);
          expect(doc.chart_pictures[at], `the slide "${f.finding}" holds its chart`).toBeGreaterThanOrEqual(1);
        }
        // "What to do next" when a check did not pass
        const next = slides.findIndex((s) => /^What to do next\b/.test(s));
        note(F, `${name}.what_to_do_next`, next >= 0 ? slides[next] : null);
        note(F, `${name}.recommendations`, plan.recommendations.length);
        expect(next >= 0).toBe(plan.recommendations.length > 0);
        const nextText = slides.filter((s) => /^What to do next\b/.test(s)).join(" ");
        if (next >= 0) for (const r of plan.recommendations) expect(nextText).toContain(flat(r).slice(0, 60));
        // no AI line in a report that the template wrote
        expect(slides.filter((s) => s.includes(AI_LINE))).toEqual([]);
        note(F, `${name}.key_numbers`, slides.find((s) => /^Key numbers\b/.test(s)) ?? null);
        await page.keyboard.press("Escape");
      });
    }

    await test.step("what the two files show together", () => {
      const arima = evidence[F]?.["arima-base.findings"] as { from_the_caption: boolean; caption_has_a_number: boolean; finding: string }[];
      // a chart whose caption holds a result is titled with that result
      expect(arima.some((f) => f.from_the_caption && f.caption_has_a_number && /\d/.test(f.finding)), JSON.stringify(arima)).toBe(true);
      // the model that passed every check has no "What to do next"; the other one has it
      expect(evidence[F]?.["arima-base.what_to_do_next"]).toBeNull();
      expect(evidence[F]?.["heat-plate.what_to_do_next"]).not.toBeNull();
    });

    await timed(F, "heat-plate: the assistant writes the words, a person changes them, and the PDF holds them", async () => {
      const modelId = seeded.models["heat-plate"];
      const plots = (await apiGet<{ items: PlotRow[] }>(req, seeded.project, `/v1/models/${modelId}/versions/1/plots`)).items;
      await setKey(req, seeded.project, KEY);
      await page.goto(`/models/${modelId}/versions/1/explore`);
      await page.getByRole("button", { name: "Export report" }).click();
      await dialog.getByRole("radio", { name: "PDF", exact: true }).check();
      await dialog.getByRole("button", { name: "Read and change the words" }).click();
      const planned = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/report-narrative"), { timeout: COMPUTE_TIMEOUT });
      await dialog.getByRole("button", { name: "Write it for a business reader" }).click();
      const plan = (await (await planned).json()) as NarrativePlan;
      note(F, "assistant_plan", { source: plan.narrative.source, fallback: plan.fallback?.kind ?? null, usage: plan.usage, charts: plan.narrative.chart_notes.map((n) => n.chart_id) });
      expect(plan.fallback).toBeNull();
      expect(plan.narrative.source).toBe("assistant");
      await expect(dialog.getByTestId("narrative-ai-label")).toHaveText("Written with an AI model. Check the numbers.");
      const first = dialog.getByRole("textbox", { name: "Summary line 1" });
      await expect(first).toHaveValue(/^This is the local test assistant\./);

      // a person changes one line of the summary and leaves one chart out
      const mine = "A person changed this line of the summary for the live check.";
      await first.fill(mine);
      const rows = dialog.getByTestId("narrative-chart");
      await expect(rows).toHaveCount(plots.length);
      const leftId = (await rows.last().getAttribute("data-chart-id")) ?? "";
      const left = plots.find((p) => p.id === leftId);
      expect(left, `the chart ${leftId} of the model`).toBeTruthy();
      await rows.last().getByRole("checkbox", { name: "Leave this chart out" }).check();
      await expect(rows.last()).toContainText("The file does not show this chart.");
      await shot(page, "5-words-changed");

      const { doc, sent } = await exportAndReopen(page, "PDF", "heat-plate-assistant-words.pdf");
      const narrative = sent.narrative as Narrative;
      expect(narrative.source).toBe("assistant");
      expect(narrative.summary[0]).toBe(mine);
      expect(narrative.leave_out).toEqual([leftId]);
      const pages = doc.text.map(flat);
      note(F, "pdf.pages", pages.map((p) => p.slice(0, 110)));
      note(F, "pdf.left_out", { id: leftId, title: left?.title });

      // the changed line and the AI line are on the summary page
      const summary = pages.findIndex((p) => /^Summary\b/.test(p));
      expect(summary).toBe(2); // after the cover and the headline
      expect(pages[summary]).toContain(mine);
      // the AI line stands under the last card: on the last Summary page when there are two
      expect(pages.filter((p) => /^Summary\b/.test(p)).join(" ")).toContain(AI_LINE);
      note(F, "pdf.summary_page", pages[summary]);
      // the chart that was left out has no page, and the caveats name it
      const finding = "The local test assistant read this chart.";
      expect(pages.filter((p) => p.startsWith(finding))).toHaveLength(plots.length - 1);
      const caveats = pages.filter((p) => p.includes("Charts left out of this report by choice"));
      expect(caveats).toHaveLength(1);
      expect(caveats[0]).toMatch(/^Caveats\b/);
      // the caveats are in the appendix, after its divider page
      expect(pages.indexOf(caveats[0]!)).toBeGreaterThan(pages.findIndex((p) => /^Appendix\b/.test(p)));
      expect(caveats[0]).toContain(left?.title ?? "(no title)");
      note(F, "pdf.caveats_page", caveats[0]);
      await page.keyboard.press("Escape");
    });
    expect(errors).toEqual([]);
  });

  test("6. a viewer has the panel and the key card and is offered no action; a share link has no assistant @e2e", async ({ browser }) => {
    test.setTimeout(8 * 60_000);
    const F = "flow6";
    const { context, page } = await signInAs(browser, web, "viewer@dev.local");
    const req = page.request;
    const errors = watch(page);
    try {
      await setKey(req, seeded.project, null);
      await openProject(page, seeded.tenant_name, seeded.project_name);
      const before = await counts(req, seeded.project);

      await timed(F, "the viewer has the key card and reads the project's level", async () => {
        await page.goto("/settings");
        const card = page.getByRole("region", { name: "Your assistant key" });
        await expect(card.getByTestId("assistant-key-state")).toHaveText("No key");
        await expect(card.getByLabel("Gemini API key")).toBeVisible();
        const data = page.getByRole("region", { name: /^What the assistant can send about / });
        await expect(data.getByTestId("assistant-data-readonly")).toContainText("Only a project admin can change this.");
        await expect(data.getByRole("radio")).toHaveCount(0);
        const refused = await apiSend(req, seeded.project, "PATCH", `/v1/tenants/${TENANT}/projects/${seeded.project}`, { assistant_data: "details" });
        expect(refused.status()).toBe(403);
        // the viewer's own key, entered in the card
        await card.getByLabel("Gemini API key").fill(KEY_VIEWER);
        await card.getByRole("button", { name: "Save key" }).click();
        await expect(card.getByTestId("assistant-key-state")).toHaveText("Accepted");
        await expect(card).toContainText("Your key ends in ····Vw3R.");
      });

      await timed(F, "the viewer has the panel, and an explanation", async () => {
        await page.goto(`/models/${seeded.models["arima-base"]}/versions/1`);
        await expect(launcher(page)).toBeVisible();
        await openPanel(page);
        await panel(page).getByRole("button", { name: "Can I trust this model?" }).click();
        await expect(panel(page).getByTestId("assistant-explanation")).toBeVisible({ timeout: COMPUTE_TIMEOUT });
      });

      await timed(F, "a setup gives the viewer the plan and no action to start", async () => {
        const requests = record(page);
        await page.goto(`/datasets/${seeded.datasets.media_panel}`);
        // The panel was open on the last page, so it opens again here, over the right side of
        // the page: at this window size it covers the page's own "Set up an analysis" button.
        await openPanel(page);
        const entry = page.getByRole("button", { name: "Set up an analysis" });
        const covered = await entry
          .click({ trial: true, timeout: 3_000 })
          .then(() => false)
          .catch(() => true);
        note(F, "open_panel_covers_the_page_button", { covered, window: page.viewportSize() });
        await panel(page).getByRole("tab", { name: "Set up an analysis" }).click();
        await expect(panel(page).getByTestId("assistant-context")).toContainText("About: the dataset media_panel");
        const { body } = await ask(page, "Set up a media mix analysis of this data.");
        note(F, "viewer_setup", { fallback: body.fallback?.kind ?? null, result: body.result?.kind ?? null, proposals: body.proposals.length });
        expect(body.fallback).toBeNull();
        expect(body.result?.kind).toBe("setup");
        // not offered: the server gives a person who may not save a spec the plan only
        expect(body.proposals).toEqual([]);
        await expect(panel(page).getByTestId("assistant-setup")).toBeVisible();
        await expect(panel(page).getByTestId("proposal-card")).toHaveCount(0);
        await expect(panel(page).getByRole("button", { name: "Start", exact: true })).toHaveCount(0);
        expect(writes(requests).map(line)).toEqual([]);
        await shot(page, "6-viewer-setup");
        // and the routes that an action would call refuse the viewer
        const spec = await apiSend(req, seeded.project, "POST", "/v1/specs", { yaml: "apiVersion: mapi/v1\nkind: ModelSpec\n" });
        const run = await apiSend(req, seeded.project, "POST", "/v1/runs", { kind: "fit", spec_id: "spc_00000000000000000000000000", revision: 1 });
        note(F, "viewer_routes", { "POST /v1/specs": spec.status(), "POST /v1/runs": run.status() });
        expect([spec.status(), run.status()]).toEqual([403, 403]);
        expect(await counts(req, seeded.project)).toEqual(before);
      });

      await timed(F, "a share link shows the dashboard and nothing of the assistant", async () => {
        test.info().annotations.push({ type: "share link", description: seeded.share.fragment ? "made by the seed" : `not made: ${seeded.share.error ?? "unknown"}` });
        note(F, "share_link", seeded.share.fragment ? "made" : `NOT RUN: ${seeded.share.error ?? "the seed made no share link"}`);
        if (!seeded.share.fragment) return;
        const outside = await browser.newContext({ storageState: { cookies: [], origins: [] } });
        try {
          const visitor = await outside.newPage();
          const scripts: string[] = [];
          const api: string[] = [];
          visitor.on("request", (r) => {
            if (r.resourceType() === "script") scripts.push(new URL(r.url()).pathname);
            if (r.url().startsWith(API)) api.push(new URL(r.url()).pathname);
          });
          await visitor.goto(`${web}${seeded.share.fragment}`);
          await expect(visitor.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 60_000 });
          await visitor.waitForLoadState("networkidle");
          note(F, "share_page", { heading: flat(await visitor.getByRole("heading", { level: 1 }).innerText()), scripts: scripts.length, api: [...new Set(api)] });
          // a real page of the dashboard: its own session and its numbers
          expect(api).toContain("/v1/share-sessions");
          expect(flat(await visitor.locator("body").innerText()).length).toBeGreaterThan(150);
          await expect(launcher(visitor)).toHaveCount(0);
          await expect(panel(visitor)).toHaveCount(0);
          expect(scripts.filter((s) => /assistant/i.test(s))).toEqual([]);
          expect(api.filter((p) => /\/assistant(\/|$)/.test(p))).toEqual([]);
          expect(await visitor.evaluate(() => localStorage.getItem("mapi.assistant"))).toBeNull();
          await visitor.screenshot({ path: join(OUT, "v024-6-share-link.png"), animations: "disabled" });
        } finally {
          await outside.close();
        }
      });
    } finally {
      await setKey(req, seeded.project, null).catch(() => undefined);
      await context.close();
    }
    expect(errors).toEqual([]);
  });
});

// =========================================================================== a real key

/**
 * For the owner, on a stack started with the `gemini` provider. Nothing here may hold the key:
 * no trace, video or screenshot (the `test.use` above); the key goes into the body of one
 * `PUT` of the request fixture; an assertion names a status code or a count, never a body.
 */
test.describe("@e2e v0.24: the assistant with a real Gemini key (the owner runs this)", () => {
  test("one turn of each task and one report plan with a real key: each passes when it has no fallback (a fallback of kind invalid_output means the model's answer did not pass the server's checks, which is a finding, not a harness error) @e2e", async ({ request }) => {
    test.setTimeout(15 * 60_000);
    const keyEnv = process.env.MAPI_V024_REAL_KEY_ENV ?? "";
    test.skip(!keyEnv, "set MAPI_V024_REAL_KEY_ENV to the NAME of the environment variable that holds a Gemini API key");
    test.skip(!process.env[keyEnv], "the environment variable that MAPI_V024_REAL_KEY_ENV names is empty");
    const first = await request.get(`${API}/v1/assistant`, { headers: scopeOf("default") });
    expect(first.status(), "the stack answers GET /v1/assistant for the signed-in person").toBe(200);
    const provider = ((await first.json()) as Availability).model;
    test.skip(provider === FAKE_MODEL || provider === null, "this stack does not use the real provider: start it with the gemini provider");

    const seeded = seedMain();
    const project = seeded.project;
    const modelId = seeded.models["arima-base"];
    interface Row {
      status: number;
      fallback: string | null;
      result: string | null;
      proposals: number;
      usage: Partial<Usage> | null;
    }
    const rows: Record<string, Row> = {};
    const usageOf = (u: Usage | undefined): Row["usage"] => (u ? { input_tokens: u.input_tokens, output_tokens: u.output_tokens, thought_tokens: u.thought_tokens, total_tokens: u.total_tokens, model_calls: u.model_calls, tool_calls: u.tool_calls } : null);

    await setLevel(request, project, "summaries");
    try {
      await test.step("store the key through the API; the provider accepts it", async () => {
        const stored = await apiSend(request, project, "PUT", KEY_PATH, { key: process.env[keyEnv] });
        expect(stored.status(), "PUT key: the status code").toBe(200);
        const status = ((await stored.json()) as KeyView).status;
        expect(status, "the status of the stored key").toBe("ok");
      });

      const turns: [string, Record<string, unknown>][] = [
        ["explain", { task: "explain", context: { kind: "model", id: modelId, version: 1 }, messages: [{ role: "user", text: "Can I trust this model?" }] }],
        ["choose_model", { task: "choose_model", messages: [{ role: "user", text: "I have weekly sales of one product for two years. I want a forecast of the next quarter." }] }],
        ["setup_analysis", { task: "setup_analysis", context: { kind: "dataset", id: seeded.datasets.media_panel }, messages: [{ role: "user", text: "Set up a marketing mix analysis of this data." }] }],
      ];
      for (const [task, body] of turns) {
        await test.step(`one turn of ${task}`, async () => {
          const res = await apiSend(request, project, "POST", "/v1/assistant/turns", body);
          const answer = res.status() === 200 ? ((await res.json()) as TurnResponse) : null;
          rows[task] = { status: res.status(), fallback: answer?.fallback?.kind ?? null, result: answer?.result?.kind ?? null, proposals: answer?.proposals.length ?? 0, usage: usageOf(answer?.usage) };
        });
      }
      await test.step("one report plan", async () => {
        const res = await apiSend(request, project, "POST", `/v1/models/${modelId}/versions/1/report-narrative`, { audience: "business", use_assistant: true });
        const plan = res.status() === 200 ? ((await res.json()) as NarrativePlan) : null;
        rows.report_plan = { status: res.status(), fallback: plan?.fallback?.kind ?? null, result: plan ? `narrative:${plan.narrative.source}` : null, proposals: 0, usage: usageOf(plan?.usage) };
      });
    } finally {
      const removed = await apiSend(request, project, "DELETE", KEY_PATH);
      rows.delete_key = { status: removed.status(), fallback: null, result: null, proposals: 0, usage: null };
      mkdirSync(OUT, { recursive: true });
      // status codes, kinds and counts only
      const summary = JSON.stringify({ run: RUN, model: provider, project, rows }, null, 2);
      writeFileSync(join(OUT, `v024-real-key-${RUN}.json`), `${summary}\n`);
      console.log(`v0.24 with a real key:\n${summary}`);
    }

    for (const task of ["explain", "choose_model", "setup_analysis", "report_plan"]) {
      const row = rows[task];
      expect(row?.status, `${task}: the status code`).toBe(200);
      expect(row?.fallback ?? null, `${task}: the kind of the fallback (null means the model's answer was used)`).toBeNull();
    }
    expect(rows.explain?.result).toBe("explanation");
    expect(rows.choose_model?.result).toBe("chooser");
    expect(rows.setup_analysis?.result).toBe("setup");
    expect(rows.report_plan?.result).toBe("narrative:assistant");
    expect(rows.delete_key?.status, "the key was removed").toBeLessThan(300);
  });
});
