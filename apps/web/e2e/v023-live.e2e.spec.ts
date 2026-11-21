/**
 * v0.23 (practitioner UX) clicked through against a real local stack: the real API, database,
 * local runner and web app, never the MSW mock. Five flows, one test each, independent of each
 * other (no serial mode: one failing flow does not hide the others):
 *
 *   1. S1  the ARIMA order typed in the visual settings form is saved and fitted as numbers
 *   2. S2  explorations stay saved: the Explorer shows them without `?run=`, and does not rerun
 *   3. S3  a Guided analysis on a dataset already in the project (names unlike the template's)
 *   4. S6, S8  report export (PowerPoint, PDF) and report templates (upload, refusal)
 *   5. S5  plain-language errors and the notice that a run finished
 *
 * The spec seeds its own project in the `default` tenant through the Python client
 * (`tests/e2e/m35_stack.py` helpers; data with names of its own) and reads back what the server
 * stored through the API with the browser's session. It is meant for an isolated stack, not the
 * `make dev` one on the default ports:
 *
 *   MAPI_DATA_DIR=<scratch> MAPI_API_URL=http://127.0.0.1:18000 MAPI_GCS_ENDPOINT=http://127.0.0.1:14443 \
 *   MAPI_WEB_ORIGIN=http://127.0.0.1:15173 MAPI_PLOTS_ORIGIN=http://127.0.0.1:15174 uv run --no-sync python scripts/dev.py up
 *   # same variables, plus VITE_API_BASE=$MAPI_API_URL:
 *   MAPI_E2E=1 pnpm --dir apps/web exec playwright test e2e/v023-live.e2e.spec.ts --output <scratch>/results
 *
 * `MAPI_V023_OUT` is where downloads, screenshots and the evidence file go (default: a new
 * directory under the system temp directory; nothing is written into the repository).
 * `MAPI_V023_SEED` names a JSON file of an earlier seed to reuse. Tagged @e2e: never part of
 * the mocked run.
 */
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type APIResponse, type Page, type Request } from "@playwright/test";

const ROOT = fileURLToPath(new URL("../../../", import.meta.url));
const API = (process.env.VITE_API_BASE ?? process.env.MAPI_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const OUT = process.env.MAPI_V023_OUT || mkdtempSync(join(tmpdir(), "v023-live-"));
const RUN = Date.now().toString(36);
const FIT_TIMEOUT = 5 * 60_000;
const COMPUTE_TIMEOUT = 3 * 60_000;
/** The geo marketing mix of Guided mode samples 4 chains of 1,000 + 1,000 draws (not changeable there). */
const GUIDED_FIT_TIMEOUT = 15 * 60_000;

interface Seeded {
  tenant: string;
  tenant_name: string;
  project: string;
  project_name: string;
  datasets: Record<"store_weekly" | "media_panel" | "no_dates" | "heat_plate", string>;
  models: Record<"arima-base" | "heat-plate", string>;
  edit_spec: string;
  fail_spec: string;
}
let seeded: Seeded;
const evidence: Record<string, Record<string, unknown>> = {};

/**
 * The seed (Python client, as `tests/e2e/m35_browser_seed.py`): a project; four datasets
 * ingested through the ordinary upload (dims and variables named unlike any Guided template,
 * one without dates, one synthetic case of the science plugin); a fitted `ts.sarimax` model
 * with two Vega-Lite charts and a fitted `sci.heat_plate` model whose charts are Plotly
 * figures; two saved, unfitted specs (the settings form of flow 1, the failing fit of flow 5).
 */
const SEED_PY = String.raw`
import json, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / "tests" / "e2e"))
import m35_stack as m35
import numpy as np
import xarray as xr
from mapi_conformance.fixtures.guided_mmm.data import generate
from mapi_spec import DataSchema
from mapi_spec.jobs import DATASET_SCHEMA_ATTR
from mapi_workflows.testing import weekly_series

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

def no_dates():
    ds = xr.Dataset({"score": ("item", np.random.default_rng(3).normal(0, 1, 30))},
                    coords={"item": [f"sku{i:02d}" for i in range(30)]})
    return with_schema(ds, {"dims": {"item": {"kind": "categorical"}},
                            "vars": {"score": {"dims": ["item"], "dtype": "float64", "role": "target"}}})

def arima(project, name):
    return f"""
apiVersion: mapi/v1
kind: ModelSpec
metadata: {{name: {name}, project: {project}}}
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

def heat_plate():
    # the synthetic case of the science plugin (its charts are Plotly figures)
    out = Path(tempfile.mkdtemp(prefix="v023-seed-")) / "heat_plate.nc"
    subprocess.run([sys.executable, "-m", "mapi_plugin_science.export", "e51", "--synthetic", "--out", str(out)],
                   check=True, capture_output=True)
    ds = xr.open_dataset(out).load()
    # A stack stores a dataset once per tenant, by the hash of its content. On the fourth
    # ingest of these same bytes on one stack, summary.json listed the dims in another order
    # (y_cm before x_cm) and the ingest was refused ("already holds different content"). An
    # offset of the readings that differs per seed keeps the content new.
    ds["reading_c"] = ds["reading_c"] + (int(sys.argv[2], 36) % 9973) * 1e-9
    return ds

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

with m35.sign_in(m35.OPERATOR) as op:
    world = m35.create_world(op, "v023", sys.argv[2])
    p = world.project
    for name, ds in (("store_weekly", store_weekly()), ("media_panel", media_panel()), ("no_dates", no_dates()),
                     ("heat_plate", heat_plate())):
        m35.upload(op, world, name, ds)
    m35.fit_all(op, world, {"arima-base": arima(p, "arima-base"), "heat-plate": heat_spec(p)})
    edit = op.specs.upsert(arima(p, "arima-order"))
    fail = op.specs.upsert(arima(p, "arima-fail"))
    print(json.dumps({"tenant": m35.TENANT, "tenant_name": world.tenant_name, "project": p,
                      "project_name": world.project_name, "datasets": world.datasets,
                      "models": world.models, "edit_spec": edit.spec_id, "fail_spec": fail.spec_id,
                      "timings": world.timings}))
`;

function seed(): Seeded {
  const reuse = process.env.MAPI_V023_SEED;
  if (reuse && existsSync(reuse)) return JSON.parse(readFileSync(reuse, "utf8")) as Seeded;
  const out = execFileSync("uv", ["run", "--no-sync", "python", "-c", SEED_PY, ROOT, RUN], { cwd: ROOT, encoding: "utf8", env: { ...process.env, MAPI_API_URL: API } });
  const made = JSON.parse(out.trim().split("\n").at(-1) ?? "{}") as Seeded;
  writeFileSync(join(OUT, "seed.json"), `${JSON.stringify(made, null, 2)}\n`);
  return made;
}

/** Reopen an exported report with python-pptx or pypdf: pages, the text of each, its pictures. */
const REOPEN_PY = String.raw`
import json, sys
path = sys.argv[1]
if path.endswith(".pptx"):
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    prs = Presentation(path)
    text, pics, layouts = [], [], []
    for slide in prs.slides:
        layouts.append(slide.slide_layout.name)
        parts, n = [], 0
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
            picture = shape.shape_type == MSO_SHAPE_TYPE.PICTURE or (shape.is_placeholder and hasattr(shape, "image"))
            # a chart, not a background that fills the slide
            if picture and not (shape.width >= prs.slide_width * 0.98 and shape.height >= prs.slide_height * 0.98):
                n += 1
        text.append("\n".join(parts))
        pics.append(n)
    print(json.dumps({"kind": "pptx", "pages": len(prs.slides), "text": text, "chart_pictures": pics, "layouts": layouts}))
else:
    from pypdf import PdfReader
    reader = PdfReader(path)
    print(json.dumps({"kind": "pdf", "pages": len(reader.pages), "text": [p.extract_text() or "" for p in reader.pages],
                      "chart_pictures": [len(p.images) for p in reader.pages], "layouts": []}))
`;

/** The docs sample with the content type of a macro-enabled presentation (what a .pptm holds). */
const MACRO_PY = String.raw`
import sys, zipfile
src, out = sys.argv[1], sys.argv[2]
plain = b"application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
macro = b"application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml"
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename == "[Content_Types].xml":
            assert plain in data
            data = data.replace(plain, macro)
        zout.writestr(item.filename, data)
`;

interface OpenedReport {
  kind: "pptx" | "pdf";
  pages: number;
  /** the text of each slide or page */
  text: string[];
  /** per slide: pictures that are not a full-slide background (per PDF page: every image) */
  chart_pictures: number[];
  layouts: string[];
}

function reopen(path: string): OpenedReport {
  const out = execFileSync("uv", ["run", "--no-sync", "python", "-I", "-c", REOPEN_PY, path], { cwd: ROOT, encoding: "utf8" });
  return JSON.parse(out.trim().split("\n").at(-1) ?? "{}") as OpenedReport;
}

async function shot(page: Page, name: string): Promise<void> {
  await page.mouse.move(0, 0);
  await page.screenshot({ path: join(OUT, `v023-${name}.png`), animations: "disabled", fullPage: true });
}

async function openProject(page: Page): Promise<void> {
  const switcher = page.getByRole("button", { name: /^Project: / });
  await expect(switcher).toBeVisible();
  if ((await switcher.getAttribute("aria-label"))?.includes(seeded.project_name)) return;
  await switcher.click();
  await page.getByRole("group", { name: seeded.tenant_name }).getByRole("menuitem", { name: new RegExp(seeded.project_name) }).click();
  await expect(page.getByRole("button", { name: new RegExp(`^Project: .*${seeded.project_name}`) })).toBeVisible();
}

/** The API with the browser's session, in the seeded project (what the server stored). */
async function apiGet<T>(page: Page, path: string): Promise<T> {
  const res: APIResponse = await page.request.get(`${API}${path}`, { headers: { "X-Mapi-Project": `${seeded.tenant}/${seeded.project}` } });
  expect(res.ok(), `GET ${path} -> ${res.status()} ${await res.text().catch(() => "")}`).toBeTruthy();
  return (await res.json()) as T;
}

interface RunDoc {
  id: string;
  kind: string;
  state: string;
  output_model_version_id?: string | null;
  problem?: { code?: string; title?: string; detail?: string } | null;
}

async function runsOf(page: Page, kind?: string): Promise<RunDoc[]> {
  const page1 = await apiGet<{ items: RunDoc[] }>(page, `/v1/runs?limit=200`);
  return kind ? page1.items.filter((r) => r.kind === kind) : page1.items;
}

/** Requests to the API that change something (everything but GET / HEAD / OPTIONS). */
function writes(page: Page): Request[] {
  const seen: Request[] = [];
  page.on("request", (r) => {
    if (r.url().startsWith(API) && !["GET", "HEAD", "OPTIONS"].includes(r.method())) seen.push(r);
  });
  return seen;
}

function watch(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(String(err)));
  page.on("console", (msg) => {
    if (msg.type() === "error" && !/Failed to load resource|ws:\/\/|WebSocket|favicon/.test(msg.text())) errors.push(msg.text());
  });
  return errors;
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

test.describe("@e2e v0.23: practitioner UX against the real stack", () => {
  test.use({ actionTimeout: 30_000 });

  test.beforeAll(async ({ request }) => {
    test.setTimeout(10 * 60_000);
    // an isolated stack only: the default port is a developer's own `make dev`
    expect(API, "point VITE_API_BASE / MAPI_API_URL at the isolated stack (or set MAPI_V023_ALLOW_DEFAULT_STACK=1)").not.toMatch(process.env.MAPI_V023_ALLOW_DEFAULT_STACK === "1" ? /^$/ : /:8000$/);
    const ready = await request.get(`${API}/readyz`);
    expect(ready.ok(), `the API at ${API} must be ready`).toBeTruthy();
    mkdirSync(OUT, { recursive: true });
    seeded = seed();
    expect(seeded.project).toMatch(/^v023-/);
  });

  test.afterAll(() => {
    const file = join(OUT, `v023-evidence-${RUN}.json`);
    writeFileSync(file, `${JSON.stringify({ run: RUN, api: API, project: seeded?.project, evidence }, null, 2)}\n`);
    console.log(`v0.23 live evidence: ${file}`);
  });

  test("1. the ARIMA order typed in the settings form is saved and fitted as numbers @e2e", async ({ page }) => {
    test.setTimeout(FIT_TIMEOUT + 3 * 60_000);
    const F = "flow1";
    const errors = watch(page);
    const sent = writes(page);
    await page.goto("/");
    await openProject(page);

    const builder = page.getByTestId("visual-builder");
    const model = builder.locator('[data-block="model"]');
    const order = model.getByLabel(/^Order/);
    await timed(F, "open the saved spec in the visual form", async () => {
      await page.goto(`/build/${seeded.edit_spec}`);
      await expect(page.getByTestId("yaml-editor").locator(".view-lines")).toContainText("apiVersion: mapi/v1", { timeout: 30_000 });
      await expect(page.getByText("valid", { exact: true })).toBeVisible({ timeout: 30_000 });
      await page.getByRole("radio", { name: "Visual" }).click();
      await expect(builder).toBeVisible();
      const toggle = model.locator("header button[aria-expanded]");
      if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
      await expect(order).toHaveValue("1, 0, 0");
    });

    await timed(F, "two numbers: a plain message and nothing sent", async () => {
      const before = sent.length;
      await order.fill("2, 1");
      await order.blur();
      await expect(model.getByRole("alert").filter({ hasText: "Type 3 whole numbers with a comma between each number." })).toBeVisible();
      await page.waitForTimeout(2_500); // longer than the editor's live validation delay
      expect(sent.slice(before).map((r) => `${r.method()} ${new URL(r.url()).pathname}`)).toEqual([]);
      await shot(page, "1-order-two-numbers");
    });

    const revision = await timed(F, "2, 1, 1: valid, saved as numbers", async () => {
      await order.fill("2, 1, 1");
      await order.blur();
      await expect(model.getByRole("alert")).toHaveCount(0);
      await page.getByRole("button", { name: "Validate" }).click();
      await expect(page.getByText("valid", { exact: true })).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText(/is not of type/)).toHaveCount(0);
      const saved = page.waitForResponse((r) => r.request().method() === "POST" && new RegExp(`/v1/specs/${seeded.edit_spec}/revisions$`).test(r.url()));
      await page.getByRole("button", { name: "Save revision" }).click();
      const res = await saved;
      expect(res.status(), await res.text()).toBeLessThan(300);
      const body = (await res.json()) as { revision: number; valid: boolean };
      expect(body.valid).toBe(true);
      const stored = await apiGet<{ document: { model: { settings: { order: unknown } } }; valid: boolean; issues: unknown[] }>(page, `/v1/specs/${seeded.edit_spec}/revisions/${body.revision}`);
      expect(stored.document.model.settings.order).toStrictEqual([2, 1, 1]);
      expect(stored.issues).toEqual([]);
      note(F, "stored_order", stored.document.model.settings.order);
      note(F, "revision", body.revision);
      return body.revision;
    });

    await timed(F, "fit succeeds", async () => {
      await page.getByRole("button", { name: "Fit", exact: true }).click();
      await expect(page).toHaveURL(/\/runs\/run_/);
      const runId = /\/runs\/(run_[0-9a-z]+)/.exec(page.url())?.[1] ?? "";
      note(F, "fit_run", runId);
      await expect(page.locator("[data-state=succeeded]").first()).toBeVisible({ timeout: FIT_TIMEOUT });
      const run = await apiGet<RunDoc & { spec_id: string; spec_revision: number }>(page, `/v1/runs/${runId}`);
      expect(run.state).toBe("succeeded");
      expect(run.output_model_version_id).toBeTruthy();
      // the fit is of the revision that holds [2, 1, 1]
      expect([run.spec_id, run.spec_revision]).toEqual([seeded.edit_spec, revision]);
      await expect(page.getByText(/is not of type/)).toHaveCount(0);
      await shot(page, "1-fit-succeeded");
      note(F, "fitted_revision", revision);
    });
    expect(errors).toEqual([]);
  });

  test("2. explorations stay saved: shown without ?run=, and not computed again @e2e", async ({ page, context }) => {
    test.setTimeout(3 * COMPUTE_TIMEOUT + 2 * 60_000);
    const F = "flow2";
    const errors = watch(page);
    const model = seeded.models["arima-base"];
    const base = `/models/${model}/versions/1/explore`;
    interface Expl {
      run: RunDoc;
      done: boolean;
      index?: { sections: { section: string; status?: string }[] } | null;
    }
    const saved = () => apiGet<{ items: Expl[] }>(page, `/v1/models/${model}/versions/1/explorations`);
    const exploreRuns = async () => (await runsOf(page, "explore")).map((r) => r.id).sort();
    const finished = async (runId: string): Promise<Expl> => {
      let last: Expl | undefined;
      await expect
        .poll(async () => (last = await apiGet<Expl>(page, `/v1/explorations/${runId}`)).done, { timeout: COMPUTE_TIMEOUT, intervals: [1_000, 2_000, 5_000] })
        .toBe(true);
      expect(last?.run.state, JSON.stringify(last?.run.problem)).toBe("succeeded");
      return last!;
    };
    const isExplorePost = (r: { url(): string; request(): Request }) => r.request().method() === "POST" && /\/versions\/1\/explore$/.test(r.url());
    /** A new tab (nothing in memory) on the Explorer with no `?run=`: both views are there with no click. */
    const freshVisit = async (name: string): Promise<Page> => {
      const fresh = await context.newPage();
      const freshWrites = writes(fresh);
      for (const section of ["forecast", "backtest"] as const) {
        await fresh.goto(`${base}?section=${section}`);
        await expect(fresh).not.toHaveURL(/[?&]run=/);
        await expect(fresh.getByTestId("section-saved")).toContainText("This is a saved result.", { timeout: 60_000 });
        await expect(fresh.getByTestId("section-missing")).toHaveCount(0);
        if (section === "forecast") await expect(fresh.locator('iframe[title^="Forecast of"]')).toBeVisible();
        else await expect(fresh.getByRole("table", { name: "Backtest summary" })).toBeVisible();
      }
      await expect(fresh.getByText("Every view is ready.")).toBeVisible();
      expect(freshWrites.map((r) => `${r.method()} ${new URL(r.url()).pathname}`)).toEqual([]);
      await fresh.mouse.move(0, 0);
      await fresh.screenshot({ path: join(OUT, `v023-2-${name}.png`), animations: "disabled", fullPage: true });
      return fresh;
    };

    await page.goto("/");
    await openProject(page);
    await page.getByRole("radiogroup", { name: "Mode" }).getByRole("radio", { name: "Expert" }).click();

    const first = await timed(F, "compute a forecast and a backtest", async () => {
      expect((await saved()).items.map((e) => e.run.id), "a freshly fitted version has no saved exploration").toEqual([]);
      await page.goto(`${base}?section=forecast`);
      await expect(page.getByTestId("section-missing")).toBeVisible({ timeout: 60_000 });
      const posted = page.waitForResponse(isExplorePost);
      await page.getByRole("button", { name: "Compute forecast and backtest" }).click();
      const res = await posted;
      expect(res.status()).toBe(202);
      const runId = ((await res.json()) as Expl).run.id;
      await expect(page).toHaveURL(new RegExp(`[?&]run=${runId}`));
      const done = await finished(runId);
      note(F, "first_run", runId);
      note(F, "first_sections", done.index?.sections.map((s) => `${s.section}:${s.status ?? "ok"}`));
      await expect(page.locator('iframe[title^="Forecast of"]')).toBeVisible({ timeout: 60_000 });
      return runId;
    });

    await timed(F, "a fresh page with no ?run= shows both views with no click", async () => {
      const listed = (await saved()).items.map((e) => e.run.id);
      expect(listed).toEqual([first]);
      const fresh = await freshVisit("saved-after-first");
      await fresh.close();
    });

    const before = await exploreRuns();
    const second = await timed(F, "Explore with options, unchanged", async () => {
      // the dialog sends its own defaults (it names min_train and gap), so this can be a new run
      const fresh = await context.newPage();
      await fresh.goto(`${base}?section=forecast`);
      await fresh.getByRole("button", { name: "Explore with options" }).click();
      const dialog = fresh.getByRole("dialog", { name: "Explore with options" });
      await expect(dialog.getByRole("checkbox", { name: "Forecast" })).toBeChecked();
      await expect(dialog.getByRole("checkbox", { name: "Backtest" })).toBeChecked();
      const posted = fresh.waitForResponse(isExplorePost);
      await dialog.getByRole("button", { name: "Explore", exact: true }).click();
      const res = await posted;
      const runId = ((await res.json()) as Expl).run.id;
      note(F, "dialog_first_status", res.status());
      note(F, "dialog_first_run", runId);
      note(F, "dialog_first_request", res.request().postDataJSON());
      await finished(runId);
      await fresh.close();
      return runId;
    });

    await timed(F, "the same options again: answered from the earlier run", async () => {
      const runsBefore = await exploreRuns();
      const fresh = await freshVisit("saved-after-second");
      await fresh.getByRole("button", { name: "Explore with options" }).click();
      const dialog = fresh.getByRole("dialog", { name: "Explore with options" });
      const posted = fresh.waitForResponse(isExplorePost);
      await dialog.getByRole("button", { name: "Explore", exact: true }).click();
      const res = await posted;
      expect(res.status(), "200 = answered from an earlier run").toBe(200);
      expect(((await res.json()) as Expl).run.id).toBe(second);
      await expect(fresh.getByText("Already computed")).toBeVisible();
      expect(await exploreRuns()).toEqual(runsBefore);
      await fresh.close();
    });

    note(F, "explore_runs_before_dialog", before.length);
    note(F, "explore_runs_after", (await exploreRuns()).length);
    // The one-click request and the unchanged dialog are two different requests when the
    // second one started a run of its own (recorded, not asserted: see the report).
    note(F, "dialog_unchanged_started_a_new_run", second !== first);
    expect(errors).toEqual([]);
  });

  test("3. a Guided analysis on a dataset that is already in the project @e2e", async ({ page, context }) => {
    test.setTimeout(GUIDED_FIT_TIMEOUT + 12 * 60_000);
    const F = "flow3";
    const errors = watch(page);
    const sent = writes(page);
    const name = `stored-mix-${RUN}`;
    await page.goto("/");
    await openProject(page);
    await page.getByRole("navigation", { name: "Primary", exact: true }).getByRole("link", { name: "Guided" }).click();
    await expect(page.getByRole("heading", { name: "What do you want to learn?" })).toBeVisible();

    await timed(F, "a dataset that cannot answer a question is refused, naming what is missing", async () => {
      await page.goto("/guided/new/weekly_forecast");
      await page.getByRole("radio", { name: "Use a dataset in this project" }).click();
      await page.getByLabel("Which dataset?").selectOption(`dataset://${seeded.project}/no_dates`);
      const refusal = page.getByTestId("dataset-misfit");
      await expect(refusal).toContainText("This dataset does not fit the Weekly forecast analysis", { timeout: 30_000 });
      await expect(refusal).toContainText('It is needed for the question "Which column holds the date or week?"');
      note(F, "misfit", await refusal.innerText());
      await expect(page.getByRole("button", { name: "Use this dataset and continue" })).toBeDisabled();
      await shot(page, "3-misfit");
    });

    const specId = await timed(F, "the data step answers the questions from the dataset's own names", async () => {
      await page.goto("/guided/new/geo_mmm");
      await page.getByLabel("Name this analysis").fill(name);
      await page.getByRole("radio", { name: "Use a dataset in this project" }).click();
      await page.getByLabel("Which dataset?").selectOption(`dataset://${seeded.project}/media_panel`);
      await expect(page.getByRole("heading", { name: "A few questions about this dataset" })).toBeVisible({ timeout: 30_000 });
      // names unlike the template's (revenue, week, region, spend by channel)
      await expect(page.getByLabel("Which column is the result you want to explain?")).toHaveValue("net_revenue");
      await expect(page.getByLabel("Which column holds the date or week?")).toHaveValue("wk");
      await expect(page.getByLabel("Which column names the market or region?")).toHaveValue("territory");
      await expect(page.getByLabel("Which columns are media spend (one per channel)?")).toHaveValue("media");
      await expect(page.getByTestId("stored-preview")).toContainText("media_channel");
      await expect(page.getByRole("complementary", { name: "Preview" })).toContainText("You answered all the questions that the model needs.");
      await shot(page, "3-data-step");
      const before = sent.length;
      await page.getByRole("button", { name: "Use this dataset and continue" }).click();
      await expect(page).toHaveURL(/\/guided\/spc_[0-9a-z]+\/priors$/, { timeout: 60_000 });
      // nothing was uploaded or ingested: the analysis is a spec on the stored dataset
      const made = sent.slice(before).map((r) => `${r.method()} ${new URL(r.url()).pathname}`);
      note(F, "requests_on_save", made);
      expect(made.filter((r) => /\/v1\/datasets/.test(r))).toEqual([]);
      const id = /\/guided\/(spc_[0-9a-z]+)\//.exec(page.url())?.[1] ?? "";
      const stored = await apiGet<{ document: { data: { dataset: string; bind: unknown } } }>(page, `/v1/specs/${id}/revisions/1`);
      note(F, "bind", stored.document.data);
      expect(stored.document.data.dataset).toMatch(new RegExp(`^dataset://${seeded.project}/media_panel@`));
      expect(JSON.stringify(stored.document.data.bind)).toContain("media_channel");
      return id;
    });
    note(F, "spec", specId);

    await timed(F, "the beliefs step lists the channels of the stored dataset", async () => {
      await expect(page.getByRole("heading", { name: "What you believe" })).toBeVisible();
      const tv = page.locator('[data-channel="tv"]');
      await expect(page.locator('[data-channel="search"]')).toContainText("no view on this channel", { timeout: COMPUTE_TIMEOUT });
      await expect(tv).toBeVisible();
      await expect(page.getByText("This dataset has no channels")).toHaveCount(0);
      await tv.getByRole("checkbox").click();
      await tv.getByLabel("From").fill("1.5");
      await tv.getByLabel("To").fill("4");
      await expect(tv).toContainText("Every 1 spent brings back between 1.5 and 4.");
      await page.getByRole("button", { name: "Preview what this means" }).click();
      await expect(page.getByRole("heading", { name: "What your beliefs mean before the model sees the data" })).toBeVisible({ timeout: COMPUTE_TIMEOUT });
      await expect(page.locator('iframe[title="Prior return on spend per channel"]')).toBeVisible();
      await shot(page, "3-beliefs-preview");
      await page.getByRole("button", { name: "Save and continue" }).click();
      await expect(page).toHaveURL(/\/run$/);
    });

    await timed(F, "fit; the finish notice arrives on another page and leads to the results", async () => {
      await page.getByRole("button", { name: "Fit the model" }).click();
      await expect(page.getByRole("progressbar", { name: "Fit progress" })).toBeVisible({ timeout: 60_000 });
      await expect(page.getByText("You can leave this page. The fit continues.")).toBeVisible();
      // leave the page (inside the app: the same tab keeps following the run)
      await page.getByRole("navigation", { name: "Primary", exact: true }).getByRole("link", { name: "Guided" }).click();
      await expect(page).toHaveURL(/\/guided$/);
      const notice = page.getByRole("region", { name: "Finished runs" }).getByRole("status").filter({ hasText: "Your fit" });
      await expect(notice).toBeVisible({ timeout: GUIDED_FIT_TIMEOUT });
      note(F, "finish_notice", await notice.innerText());
      // a run has a name only when a person gave it one: the notice of a Guided fit names nothing
      await expect(notice).toContainText(/Your fit( ".+")? is finished\./);
      note(F, "finish_notice_names_the_analysis", (await notice.innerText()).includes(name));
      await shot(page, "3-finish-notice");
      await notice.getByRole("link", { name: "See the results" }).click();
      await expect(page).toHaveURL(new RegExp(`/guided/${specId}/report$`));
    });

    await timed(F, "the report", async () => {
      await expect(page.getByRole("heading", { name: "Sanity scorecard" })).toBeVisible({ timeout: 60_000 });
      const table = page.getByRole("table", { name: /Return on spend and share of results per channel/ });
      await expect(table.getByRole("rowheader", { name: "tv" })).toBeVisible();
      await expect(table.getByRole("rowheader", { name: "search" })).toBeVisible();
      await shot(page, "3-report");
    });

    const isScore = (r: Request) => r.method() === "POST" && /:score$/.test(new URL(r.url()).pathname);
    const scoreRuns = async () => (await runsOf(page, "score")).map((r) => r.id).sort();
    await timed(F, "scenarios and a forecast answer from the real server", async () => {
      await page.getByRole("button", { name: "What if…" }).click();
      await expect(page).toHaveURL(/\/explore$/);
      const slider = page.getByRole("slider", { name: "Spend on search" });
      await slider.focus();
      for (let i = 0; i < 4; i++) await page.keyboard.press("ArrowRight");
      await expect(slider).toHaveAttribute("aria-valuetext", /^\+20%/);
      await expect(page.getByTestId("whatif-delta")).toHaveText(/^[+−-]/);
      const exact = page.waitForRequest(isScore);
      await page.getByRole("button", { name: "Run exact" }).click();
      const exactBody = (await exact).postDataJSON() as unknown;
      note(F, "exact_request", exactBody);
      // the request names the dataset's own variable, not the template's
      expect(JSON.stringify(exactBody)).toContain('"media"');
      await expect(page.getByTestId("exact-result")).toContainText(/[+−-]/, { timeout: COMPUTE_TIMEOUT });
      note(F, "exact_result", await page.getByTestId("exact-result").innerText());
      await page.getByLabel("What if we turned off a channel?").selectOption("tv");
      await page.getByRole("button", { name: "Turn off tv" }).click();
      await expect(page.getByTestId("scenario-result")).toContainText(/−/, { timeout: COMPUTE_TIMEOUT });
      note(F, "scenario_result", await page.getByTestId("scenario-result").innerText());
      const forecast = page.waitForRequest(isScore);
      await page.getByRole("button", { name: "Make a forecast" }).click();
      note(F, "forecast_request", (await forecast).postDataJSON());
      await expect(page.getByTestId("forecast-result")).toContainText("Over the next", { timeout: COMPUTE_TIMEOUT });
      note(F, "forecast_result", (await page.getByTestId("forecast-result").innerText()).split("\n")[0]);
      await expect(page.locator('iframe[title="Forecast with its likely range"]')).toBeVisible();
      await shot(page, "3-explore");
    });

    await timed(F, "after a reload the forecast is still there, and asking again starts no run", async () => {
      const before = await scoreRuns();
      await page.reload();
      await expect(page.getByTestId("forecast-result")).toContainText("Over the next", { timeout: 60_000 });
      await page.getByRole("button", { name: "Make a forecast" }).click();
      await page.waitForTimeout(3_000);
      await expect(page.getByTestId("forecast-result")).toContainText("Over the next");
      expect(await scoreRuns()).toEqual(before);
      note(F, "score_runs", before.length);
    });

    await timed(F, "a new tab asks the server, which answers from the earlier run", async () => {
      const before = await scoreRuns();
      const fresh = await context.newPage(); // its own sessionStorage: nothing kept in the browser
      await fresh.goto(`/guided/${specId}/explore`);
      await expect(fresh.getByRole("button", { name: "Make a forecast" })).toBeEnabled({ timeout: 60_000 });
      await expect(fresh.getByTestId("forecast-result")).toHaveCount(0);
      const answered = fresh.waitForResponse((r) => isScore(r.request()));
      await fresh.getByRole("button", { name: "Make a forecast" }).click();
      const res = await answered;
      expect(res.status(), await res.text()).toBeLessThan(300);
      const run = (await res.json()) as { id?: string; run?: { id: string } };
      note(F, "new_tab_score", { status: res.status(), run: run.run?.id ?? run.id ?? null });
      await expect(fresh.getByTestId("forecast-result")).toContainText("Over the next", { timeout: COMPUTE_TIMEOUT });
      expect(await scoreRuns(), "no new score run").toEqual(before);
      expect(before).toContain(run.run?.id ?? run.id);
      await fresh.close();
    });
    expect(errors).toEqual([]);
  });

  test("4. report export as PowerPoint and PDF, an uploaded template, and refused files @e2e", async ({ page }) => {
    test.setTimeout(8 * COMPUTE_TIMEOUT);
    const F = "flow4";
    const errors = watch(page);
    const model = seeded.models["arima-base"];
    const brand = `Brand deck ${RUN}`;
    await page.goto("/");
    await openProject(page);

    /** The open Export report dialog: choose, export, wait for the file, download and reopen it. */
    const exportAs = async (format: "PowerPoint" | "PDF", template: RegExp, file: string): Promise<{ doc: OpenedReport; notes: string | null; charts: string | null }> => {
      const dialog = page.getByRole("dialog", { name: "Export report" });
      await dialog.getByRole("radio", { name: format, exact: true }).check();
      await dialog.getByRole("radio", { name: template }).check();
      const posted = page.waitForResponse((r) => r.request().method() === "POST" && /\/versions\/\d+\/reports$/.test(r.url()));
      await dialog.getByRole("button", { name: "Export report" }).click();
      const res = await posted;
      expect(res.status(), await res.text()).toBeLessThan(300);
      const button = dialog.getByRole("button", { name: `Download the ${format} file` });
      await expect(button).toBeVisible({ timeout: COMPUTE_TIMEOUT });
      await expect(dialog.getByText("The report is ready.")).toBeVisible();
      const notes = (await dialog.getByTestId("report-notes").count()) ? await dialog.getByTestId("report-notes").innerText() : null;
      const charts = await dialog
        .getByText(/of the report (is a picture|are pictures) in the file/)
        .innerText()
        .catch(() => null);
      const download = page.waitForEvent("download");
      await button.click();
      const got = await download;
      const path = join(OUT, file);
      await got.saveAs(path);
      note(F, `file.${file}`, { suggested: got.suggestedFilename(), report: ((await res.json()) as { id?: string }).id });
      return { doc: reopen(path), notes, charts };
    };

    await timed(F, "PowerPoint on the Light template", async () => {
      await page.goto(`/models/${model}/versions/1`);
      await page.getByRole("button", { name: "Export report" }).click();
      const dialog = page.getByRole("dialog", { name: "Export report" });
      await expect(dialog.getByRole("radio", { name: "PowerPoint" })).toBeChecked();
      await expect(dialog.getByRole("radio", { name: /^Light/ })).toBeChecked();
      const { doc, notes, charts } = await exportAs("PowerPoint", /^Light/, "arima-light.pptx");
      note(F, "pptx.light", doc);
      note(F, "pptx.light.dialog", { notes, charts });
      expect(doc.kind).toBe("pptx");
      expect(doc.pages).toBeGreaterThanOrEqual(5);
      expect(doc.text[0]).toContain("arima-base");
      // the two charts of the fit (Vega-Lite, drawn by the report run) are pictures, not notes
      expect(notes).toBeNull();
      for (const title of ["Predicted vs actual", "Residuals over time"]) {
        const at = doc.text.findIndex((t) => t.includes(title));
        expect(at, `a slide for the chart "${title}"`).toBeGreaterThanOrEqual(0);
        expect(doc.chart_pictures[at], `the slide of "${title}" holds a picture`).toBeGreaterThanOrEqual(1);
      }
      await shot(page, "4-pptx-ready");
    });

    await timed(F, "PDF on the Midnight template", async () => {
      const dialog = page.getByRole("dialog", { name: "Export report" });
      await dialog.getByRole("button", { name: "Export a different report" }).click();
      const { doc } = await exportAs("PDF", /^Midnight/, "arima-midnight.pdf");
      note(F, "pdf.midnight", doc);
      expect(doc.kind).toBe("pdf");
      expect(doc.pages).toBeGreaterThanOrEqual(5);
      expect(doc.text[0]).toContain("arima-base");
      expect(doc.text.join("\n")).toContain("Predicted vs actual");
      // the "Key numbers" page against the stored scorecard (holdout error as a share of 1)
      const mv = await apiGet<{ metrics: Record<string, number>; scorecard: { checks?: { check: string; value: number }[]; items?: { check: string; value: number }[] } }>(page, `/v1/models/${model}/versions/1`);
      const holdout = (mv.scorecard.checks ?? mv.scorecard.items ?? []).find((c) => c.check === "holdout.mape")?.value ?? Number.NaN;
      const shown = Number(/Holdout error\s+([\d.,]+)%/.exec(doc.text.join("\n"))?.[1]?.replace(",", "") ?? Number.NaN);
      note(F, "key_number.holdout_error", { shown_percent: shown, stored_share: holdout, stored_metric_mape: mv.metrics.mape });
      expect.soft(shown, `the report shows a holdout error of ${shown}%; the scorecard holds ${(holdout * 100).toFixed(1)}%`).toBeCloseTo(holdout * 100, 1);
      await page.keyboard.press("Escape");
    });

    const card = (name: string) => page.locator("li", { has: page.getByRole("heading", { name }) });
    const uploadTemplate = async (file: string | { name: string; mimeType: string; buffer: Buffer }, name: string): Promise<void> => {
      await page.getByRole("button", { name: "Upload a template" }).first().click(); // the header's (an empty list has a second one)
      const upload = page.getByRole("dialog", { name: "Upload a template" });
      await upload.getByLabel("Template file").setInputFiles(file);
      await upload.getByLabel("Name").fill(name);
      await upload.getByRole("button", { name: "Upload and start the check" }).click();
    };

    await timed(F, "upload the docs sample template; the check finds it ready, with a sample", async () => {
      await page.goto("/library/report-templates");
      await expect(page.getByRole("heading", { name: "Report templates", level: 1 })).toBeVisible();
      await expect(page.getByRole("heading", { name: "Light" })).toBeVisible();
      await expect(page.getByRole("heading", { name: "Midnight" })).toBeVisible();
      await uploadTemplate(join(ROOT, "docs/assets/report-templates/sample.pptx"), brand);
      const made = card(brand);
      await expect(made.getByTestId("template-state")).toHaveText("Ready", { timeout: COMPUTE_TIMEOUT });
      await expect(made.getByRole("list", { name: "Problems" })).toHaveCount(0);
      note(F, "template.layouts", await made.getByRole("list", { name: "Layouts" }).getByRole("listitem").allInnerTexts());
      const sample = page.waitForEvent("download");
      await made.getByRole("button", { name: "Download sample report" }).click();
      const got = await sample;
      const path = join(OUT, "brand-sample.pptx");
      await got.saveAs(path);
      const doc = reopen(path);
      note(F, "template.sample", { suggested: got.suggestedFilename(), pages: doc.pages });
      expect(doc.kind).toBe("pptx");
      expect(doc.pages).toBeGreaterThanOrEqual(3);
      await shot(page, "4-template-ready");
    });

    await timed(F, "refused files say why in plain words", async () => {
      const PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation";
      // a text file with a .pptx name
      await uploadTemplate({ name: "notes.pptx", mimeType: PPTX, buffer: Buffer.from("these are my notes, not a presentation\n") }, `Notes ${RUN}`);
      // a macro-enabled presentation (.pptm content type) with a .pptx name, built from the docs sample
      const macro = join(OUT, "macro-typed.pptx");
      execFileSync("uv", ["run", "--no-sync", "python", "-I", "-c", MACRO_PY, join(ROOT, "docs/assets/report-templates/sample.pptx"), macro], { cwd: ROOT, encoding: "utf8" });
      const refusals: Record<string, string[]> = {};
      for (const [name, sentence] of [
        [`Notes ${RUN}`, /^The file is not (a PowerPoint file, or it is damaged|the type of file that its name shows)\./],
        [`Macro deck ${RUN}`, /^The file is a presentation with macros \(\.pptm, \.potm or \.ppsm\)\./],
      ] as const) {
        if (name.startsWith("Macro")) {
          await expect(page.getByRole("dialog", { name: "Upload a template" })).toHaveCount(0, { timeout: 60_000 });
          await uploadTemplate(macro, name);
        }
        // refused when the file arrives (the dialog says why) or by the check (the card says why)
        const inDialog = page.getByRole("dialog", { name: "Upload a template" }).getByRole("alert");
        const refused = card(name);
        await expect(inDialog.or(refused.getByTestId("template-state").filter({ hasText: "Refused" })).first()).toBeVisible({ timeout: COMPUTE_TIMEOUT });
        if (await inDialog.count()) {
          refusals[name] = [`(dialog) ${await inDialog.first().innerText()}`];
          await page.keyboard.press("Escape");
          expect(refusals[name][0]).toMatch(/file/i);
        } else {
          const problems = refused.getByRole("list", { name: "Problems" }).getByRole("listitem");
          await expect(problems.first()).toBeVisible();
          refusals[name] = await problems.locator("> p").allInnerTexts();
          expect(refusals[name].some((s) => sentence.test(s)), JSON.stringify(refusals[name])).toBe(true);
          // the code stays behind "Details"
          await expect(problems.first().locator("details")).not.toHaveAttribute("open", "");
          await expect(refused.getByRole("button", { name: "Download sample report" })).toHaveCount(0);
        }
      }
      note(F, "refusals", refusals);
      await shot(page, "4-templates-refused");
    });

    await timed(F, "export on the uploaded template", async () => {
      await page.goto(`/models/${model}/versions/1/explore`);
      await page.getByRole("button", { name: "Export report" }).click();
      const dialog = page.getByRole("dialog", { name: "Export report" });
      // a refused template cannot be chosen
      await expect(dialog.getByRole("radio", { name: new RegExp(`Macro deck ${RUN}`) })).toBeDisabled();
      const { doc } = await exportAs("PowerPoint", new RegExp(brand), "arima-brand.pptx");
      note(F, "pptx.brand", doc);
      expect(doc.pages).toBeGreaterThanOrEqual(5);
      expect(doc.text[0]).toContain("arima-base");
      expect(doc.layouts.some((l) => l.startsWith("MAPI ")), `layouts of the uploaded template: ${doc.layouts.join(", ")}`).toBe(true);
      await page.keyboard.press("Escape");
    });

    const plots = await apiGet<{ items: { id: string; kind: string; title: string }[] }>(page, `/v1/models/${model}/versions/1/plots`);
    note(F, "arima.plots", plots.items.map((p) => `${p.id}:${p.kind}`));
    const sci: string | undefined = seeded.models["heat-plate"];
    if (sci) {
      await timed(F, "a Plotly chart is a picture in the PowerPoint file", async () => {
        const sciPlots = await apiGet<{ items: { id: string; kind: string; title: string }[] }>(page, `/v1/models/${sci}/versions/1/plots`);
        const plotly = sciPlots.items.filter((p) => p.kind === "plotly");
        note(F, "sci.plots", sciPlots.items.map((p) => `${p.id}:${p.kind}`));
        expect(plotly.length, "the science model has a Plotly chart").toBeGreaterThan(0);
        await page.goto(`/models/${sci}/versions/1/explore`);
        await page.getByRole("button", { name: "Export report" }).click();
        const posted = page.waitForRequest((r) => r.method() === "POST" && /\/versions\/\d+\/reports$/.test(r.url()));
        const [{ doc, notes, charts }, req] = await Promise.all([exportAs("PowerPoint", /^Light/, "heat-plate-light.pptx"), posted]);
        const sentImages = ((req.postDataJSON() as { images?: { plot_id: string }[] }).images ?? []).map((i) => i.plot_id);
        note(F, "sci.images_sent", sentImages);
        note(F, "pptx.sci", doc);
        note(F, "pptx.sci.dialog", { notes, charts });
        for (const p of plotly) {
          expect(sentImages, `the browser sent a picture of ${p.id}`).toContain(p.id);
          const at = doc.text.findIndex((t) => t.includes(p.title));
          expect(at, `a slide for the chart "${p.title}"`).toBeGreaterThanOrEqual(0);
          expect(doc.chart_pictures[at], `the slide of "${p.title}" holds a picture, not a note`).toBeGreaterThanOrEqual(1);
        }
        expect(notes).toBeNull();
        await page.keyboard.press("Escape");
      });
    } else {
      note(F, "plotly", "no model with a Plotly chart was seeded: not checked");
    }
    expect(errors).toEqual([]);
  });

  test("5. plain-language errors, and the notice that a run ended @e2e", async ({ page }) => {
    test.setTimeout(FIT_TIMEOUT + 8 * 60_000);
    const F = "flow5";
    const errors = watch(page);
    await page.goto("/");
    await openProject(page);
    await page.getByRole("radiogroup", { name: "Mode" }).getByRole("radio", { name: "Expert" }).click();

    const builder = page.getByTestId("visual-builder");
    const model = builder.locator('[data-block="model"]');
    await timed(F, "a validation error reads as a sentence about a named field", async () => {
      await page.goto(`/build/${seeded.fail_spec}`);
      await expect(page.getByTestId("yaml-editor").locator(".view-lines")).toContainText("apiVersion: mapi/v1", { timeout: 30_000 });
      await expect(page.getByText("valid", { exact: true })).toBeVisible({ timeout: 30_000 });
      await page.getByRole("radio", { name: "Visual" }).click();
      const toggle = model.locator("header button[aria-expanded]");
      if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
      // below the range of the setting (10 to 5000)
      await model.getByLabel(/^Maxiter/).fill("5");
      await model.getByLabel(/^Maxiter/).blur();
      await page.getByRole("button", { name: "Validate" }).click();
      await expect(page.getByText(/^\s*1 error\s*$/)).toBeVisible({ timeout: 30_000 });
      await page.getByRole("tab", { name: /Issues/ }).click();
      // the Issues panel (the model block of the form repeats the same item beside its field)
      const panel = page.getByRole("tabpanel").filter({ has: page.getByRole("list", { name: "What to correct" }) });
      const list = panel.getByRole("list", { name: "What to correct" });
      await expect(list.getByRole("listitem")).toHaveCount(1);
      const plain = (await list.getByRole("listitem").first().innerText()).replace(/\s+/g, " ").trim();
      note(F, "validation_plain", plain);
      const details = panel.locator("details", { has: page.locator("summary", { hasText: "Details" }) });
      await expect(details).not.toHaveAttribute("open", "");
      // plain words that name the field by its label; the pointer and the code are not in them
      expect(plain).toMatch(/^Maxiter in model, settings\b/);
      expect(plain).toMatch(/below the minimum/);
      expect(plain).not.toMatch(/\/model\/settings|SETTINGS_INVALID|SCHEMA_INVALID/);
      note(F, "validation_plain_is_a_full_sentence", /^[A-Z].*[.!]$/.test(plain.replace(/^Maxiter in model, settings\s*/, "")));
      await details.locator("summary").click();
      const raw = await details.innerText();
      note(F, "validation_details", raw);
      expect(raw).toMatch(/(SETTINGS|SCHEMA)_INVALID/);
      expect(raw).toContain("/model/settings/maxiter");
      await shot(page, "5-validation");
    });

    const runId = await timed(F, "a fit that the model refuses: the notice arrives on another page", async () => {
      await model.getByLabel(/^Maxiter/).fill("");
      await model.getByLabel(/^Maxiter/).blur();
      // accepted by the validator; the model refuses it at the fit (a season of 200 periods on 108)
      await model.getByLabel(/^Seasonal order/).fill("1, 1, 1, 200");
      await model.getByLabel(/^Seasonal order/).blur();
      await page.getByRole("button", { name: "Validate" }).click();
      await expect(page.getByText("valid", { exact: true })).toBeVisible({ timeout: 30_000 });
      // (nothing to save when an earlier run of this test on the same seed saved these settings)
      const save = page.getByRole("button", { name: "Save revision" });
      if (await save.isEnabled()) {
        await save.click();
        await expect(page.getByText(/^Saved revision \d+/)).toBeVisible({ timeout: 30_000 });
      }
      await page.getByRole("button", { name: "Fit", exact: true }).click();
      await expect(page).toHaveURL(/\/runs\/run_/);
      const id = /\/runs\/(run_[0-9a-z]+)/.exec(page.url())?.[1] ?? "";
      note(F, "failed_run", id);
      // another page of the app, before the run ends
      await page.getByRole("navigation", { name: "Primary", exact: true }).getByRole("link", { name: "Datasets" }).click();
      await expect(page).toHaveURL(/\/datasets$/);
      const notice = page.getByRole("region", { name: "Finished runs" }).getByRole("status").filter({ hasText: "Your fit" });
      await expect(notice).toBeVisible({ timeout: FIT_TIMEOUT });
      note(F, "failed_notice", await notice.innerText());
      await expect(notice).toContainText(/Your fit( ".+")? did not finish\./);
      note(F, "failed_notice_names_the_spec", (await notice.innerText()).includes("arima-fail"));
      await shot(page, "5-failed-notice");
      await notice.getByRole("link", { name: "See what happened" }).click();
      await expect(page).toHaveURL(new RegExp(`/runs/${id}`));
      return id;
    });

    await timed(F, "the run page: a plain reason, a next step, the raw detail under Details", async () => {
      const run = await apiGet<RunDoc & { problem: { code: string; detail: string; untrusted_text?: string } }>(page, `/v1/runs/${runId}`);
      expect(run.state).toBe("failed");
      note(F, "failed_problem", run.problem);
      const plain = page.getByTestId("problem-plain");
      await expect(plain).toContainText("The run stopped with an error");
      await expect(plain).toContainText("The model or a data step could not work with this data or these settings.");
      await expect(plain).toContainText("Read the output from the run. Then change the settings or the data and start the run again.");
      const alert = page.getByRole("alert").filter({ has: plain });
      const details = alert.locator("details", { has: page.locator("summary", { hasText: /^Details$/ }) });
      await expect(details).not.toHaveAttribute("open", "");
      await expect(plain).not.toContainText(run.problem.code);
      await details.locator("summary").click();
      await expect(details).toContainText(run.problem.code);
      await expect(details).toContainText(run.problem.detail);
      // what the model itself said is behind a second, closed disclosure
      const output = alert.locator("details", { has: page.locator("summary", { hasText: "Output from the run (untrusted)" }) });
      await expect(output).not.toHaveAttribute("open", "");
      await output.locator("summary").click();
      await expect(output).toContainText("periods are too few");
      note(F, "model_reason_is_only_in_the_untrusted_output", run.problem.untrusted_text ?? null);
      await shot(page, "5-run-failed");
    });

    await timed(F, "Guided: a cancelled fit says so on the run step, and in a notice elsewhere", async () => {
      const name = `stopped-${RUN}`;
      await page.goto("/guided/new/weekly_forecast");
      await page.getByLabel("Name this analysis").fill(name);
      await page.getByRole("radio", { name: "Use a dataset in this project" }).click();
      await page.getByLabel("Which dataset?").selectOption(`dataset://${seeded.project}/store_weekly`);
      await expect(page.getByLabel("Which column do you want to forecast?")).toHaveValue("units", { timeout: 30_000 });
      await expect(page.getByLabel("Which column holds the date or week?")).toHaveValue("wk");
      await page.getByRole("button", { name: "Use this dataset and continue" }).click();
      await expect(page).toHaveURL(/\/guided\/spc_[0-9a-z]+\/run$/, { timeout: 60_000 });
      const specId = /\/guided\/(spc_[0-9a-z]+)\//.exec(page.url())?.[1] ?? "";
      await page.getByRole("button", { name: "Fit the model" }).click();
      await expect(page.getByRole("progressbar", { name: "Fit progress" })).toBeVisible({ timeout: 60_000 });
      await page.getByRole("button", { name: "Cancel" }).click();
      await expect(page.getByRole("heading", { name: "The fit was stopped" })).toBeVisible({ timeout: 2 * 60_000 });
      const card = page.locator('[data-tour="guided.run.progress"]');
      // what a person reads (the code and the server's texts are inside the closed Details)
      const read = await card.innerText();
      note(F, "guided_cancelled", read);
      expect(read).toContain("Someone cancelled the run before it finished.");
      expect(read).toContain("Start it again when you are ready.");
      expect(read).not.toMatch(/CANCELLED|urn:mapi/);
      await expect(card.getByTestId("fit-problem").locator("details")).not.toHaveAttribute("open", "");
      await expect(card.getByTestId("fit-problem").locator("details")).toContainText("CANCELLED");
      // (recorded for the report: the card of a stopped fit still says that the fit continues)
      note(F, "stopped_card_still_says_the_fit_continues", read.includes("The fit continues."));
      await shot(page, "5-guided-cancelled");
      await page.getByRole("navigation", { name: "Primary", exact: true }).getByRole("link", { name: "Guided" }).click();
      // (recorded for the report: does the Guided home list the analysis that was just made?)
      await expect(page.getByRole("heading", { name: "Continue a saved analysis" })).toBeVisible();
      await page.waitForLoadState("networkidle");
      note(F, "guided_home_lists_the_analysis", (await page.getByRole("list", { name: "Your analyses" }).getByRole("link", { name: new RegExp(name) }).count()) > 0);
      note(F, "guided_home_says_nothing_in_progress", await page.getByText("Nothing in progress yet").isVisible());
      const notice = page.getByRole("region", { name: "Finished runs" }).getByRole("status").filter({ hasText: "was stopped." });
      await expect(notice).toBeVisible({ timeout: 90_000 });
      note(F, "cancelled_notice", await notice.innerText());
      await expect(notice).toContainText(/Your fit( ".+")? was stopped\./);
      await notice.getByRole("link", { name: "Open the analysis" }).click();
      await expect(page).toHaveURL(new RegExp(`/guided/${specId}/run$`));
      await expect(page.getByRole("heading", { name: "The fit was stopped" })).toBeVisible();
    });
    expect(errors).toEqual([]);
  });
});
