/**
 * The Export report dialog against the mock API (MSW): the choice of format and template, the
 * request, the wait for the file, the download, the charts that are notes, a failed export,
 * and the Plotly pictures the web attaches. The sandbox renderer is another origin's frame, so
 * the test replaces it; `lib/download` is replaced because jsdom has no object URLs.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { PROJECT_HEADER } from "@/api/client";
import type { PlotListItem } from "@/api/types";
import { env } from "@/env";
import { WorkspaceGate } from "@/features/auth/gate";
import * as fx from "@/mocks/fixtures";
import { createHandlers, createState } from "@/mocks/handlers";
import { MOCK_TEMPLATE_IDS } from "@/mocks/reports";
import { MOCK_SESSION_KEY } from "@/mocks/tenancy";
import { useAuth } from "@/stores/auth";
import { useScope } from "@/stores/scope";

import type { ChartSource } from "./chart-images";
import { startReport } from "./api";
import { ExportReportButton } from "./export-button";
import { ExportReportDialog } from "./export-dialog";
import type { ReportExport } from "./types";

const saved = vi.hoisted(() => ({ saveBytes: vi.fn() }));
vi.mock("@/lib/download", () => saved);

const PNG = "data:image/png;base64,iVBORw0KGgo=";
const renderer = vi.hoisted(() => ({ png: vi.fn(), close: vi.fn(), open: vi.fn() }));
vi.mock("./chart-renderer", () => ({
  modelPlotLoader: () => async () => {
    throw new Error("the test draws no real plot");
  },
  openChartRenderer: (...args: unknown[]) => {
    renderer.open(...args);
    return { png: (chart: ChartSource) => renderer.png(chart) as Promise<string>, close: renderer.close };
  },
}));

const API = env.apiBase;
const REPORTS = `${API}/v1/models/:modelId/versions/:version/reports`;

interface Call {
  method: string;
  path: string;
  body: unknown;
  headers: Headers;
}
const calls: Call[] = [];
let state = createState();
const server = setupServer(...createHandlers(state));
server.events.on("request:start", ({ request }) => {
  const url = new URL(request.url);
  if (!url.pathname.includes("/v1/")) return;
  const call: Call = { method: request.method, path: url.pathname, body: null, headers: request.headers };
  calls.push(call);
  if (request.method === "POST") {
    void request
      .clone()
      .json()
      .then((b) => (call.body = b as unknown))
      .catch(() => undefined);
  }
});

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
beforeEach(() => {
  state = createState();
  server.resetHandlers(...createHandlers(state));
  calls.length = 0;
  saved.saveBytes.mockReset();
  renderer.png.mockReset().mockResolvedValue(PNG);
  renderer.close.mockReset();
  renderer.open.mockReset();
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function mount(ui: React.ReactNode, persona = "ana") {
  localStorage.setItem(MOCK_SESSION_KEY, persona);
  useAuth.setState({ mode: "unknown", expired: false, dismissed: false });
  useScope.setState({ active: null, preferred: { tenantId: "acme", projectId: "growth" }, recent: [] });
  const root = createRootRoute({ component: () => <>{ui}</> });
  const other = createRoute({ getParentRoute: () => root, path: "$", component: () => null });
  const router = createRouter({ routeTree: root.addChildren([other]), history: createMemoryHistory({ initialEntries: ["/"] }) });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <WorkspaceGate>
        <RouterProvider router={router} />
      </WorkspaceGate>
    </QueryClientProvider>,
  );
}

async function openDialog(persona = "ana") {
  const onOpenChange = vi.fn();
  mount(<ExportReportDialog modelId={fx.MODEL_ID} version={1} open onOpenChange={onOpenChange} pollMs={30} />, persona);
  const dialog = await screen.findByRole("dialog", { name: "Export report" }, { timeout: 4000 });
  // the project's templates arrived
  await within(dialog).findByRole("radio", { name: /Brand deck/ });
  return { dialog, onOpenChange, user: userEvent.setup() };
}

const exportCalls = () => calls.filter((c) => c.method === "POST" && c.path.endsWith("/reports"));
const templateRadio = (dialog: HTMLElement, name: RegExp) => within(dialog).queryByRole("radio", { name });

function report(patch: Partial<ReportExport>): ReportExport {
  return {
    id: "rpt_01jbz3q2x8m9v7k5h4g3f29999",
    state: "ready",
    format: "pptx",
    template: { kind: "builtin", name: "light" },
    model_id: fx.MODEL_ID,
    model_name: "eu-geo-mmm",
    version: 1,
    run_id: "run_01jbz3q2x8m9v7k5h4g3f2e1d2",
    reused: false,
    filename: "eu-geo-mmm-v1-report.pptx",
    pages: 9,
    size_bytes: 245_760,
    charts: [],
    charts_left_out: 0,
    problem: null,
    created_at: "2026-11-02T09:30:00Z",
    expires_at: "2026-12-02T09:30:00Z",
    ...patch,
  };
}

describe("Export report: the choice", () => {
  it("offers PowerPoint and PDF, and starts with PowerPoint and the Light template", async () => {
    const { dialog } = await openDialog();
    expect(within(dialog).getByRole("radio", { name: "PowerPoint" })).toBeChecked();
    expect(within(dialog).getByRole("radio", { name: "PDF" })).not.toBeChecked();
    expect(templateRadio(dialog, /^Light/)).toBeChecked();
    expect(templateRadio(dialog, /^Midnight/)).toBeEnabled();
  });

  it("lists the ready templates of the chosen format only", async () => {
    const { dialog, user } = await openDialog();
    expect(templateRadio(dialog, /Brand deck/)).toBeEnabled();
    expect(templateRadio(dialog, /Letterhead/)).toBeNull();

    await user.click(within(dialog).getByRole("radio", { name: "PDF" }));
    expect(templateRadio(dialog, /Letterhead/)).toBeEnabled();
    expect(templateRadio(dialog, /Brand deck/)).toBeNull();
    expect(templateRadio(dialog, /^Light/)).toBeEnabled();
    expect(templateRadio(dialog, /^Midnight/)).toBeEnabled();
  });

  it("shows a refused template and a template in its check, and neither can be picked", async () => {
    const brand = state.reports.templates.get(MOCK_TEMPLATE_IDS.brand)!;
    state.reports.templates.set("rtp_01jbz3q2x8m9v7k5h4g3f20009", { ...brand, checksLeft: 1000, t: { ...brand.t, id: "rtp_01jbz3q2x8m9v7k5h4g3f20009", name: "New deck", state: "checking", inspection: null, has_sample: false } });
    const { dialog, user } = await openDialog();
    const refused = templateRadio(dialog, /Old deck/)!;
    expect(refused).toBeDisabled();
    expect(refused.closest("label")).toHaveTextContent("Refused");
    const checking = templateRadio(dialog, /New deck/)!;
    expect(checking).toBeDisabled();
    expect(checking.closest("label")).toHaveTextContent("Checking");
    await user.click(refused);
    expect(refused).not.toBeChecked();
    expect(templateRadio(dialog, /^Light/)).toBeChecked();
  });

  it("goes back to Light when the picked template is not for the new format", async () => {
    const { dialog, user } = await openDialog();
    await user.click(templateRadio(dialog, /Brand deck/)!);
    expect(templateRadio(dialog, /Brand deck/)).toBeChecked();
    await user.click(within(dialog).getByRole("radio", { name: "PDF" }));
    expect(templateRadio(dialog, /^Light/)).toBeChecked();
  });

  it("links to the report templates page", async () => {
    const { dialog } = await openDialog();
    expect(within(dialog).getByRole("link", { name: "Manage report templates" })).toHaveAttribute("href", "/library/report-templates");
  });

  it("still offers the built-in templates when the list cannot be read", async () => {
    server.use(http.get(`${API}/v1/report-templates`, () => HttpResponse.json({ type: "urn:mapi:error:INTERNAL_ERROR", title: "Internal error", status: 500, code: "INTERNAL_ERROR", detail: null, errors: [] }, { status: 500 })));
    mount(<ExportReportDialog modelId={fx.MODEL_ID} version={1} open onOpenChange={vi.fn()} pollMs={30} />);
    const dialog = await screen.findByRole("dialog", { name: "Export report" }, { timeout: 4000 });
    expect(await within(dialog).findByText(/could not load the templates of your project/)).toBeInTheDocument();
    expect(templateRadio(dialog, /^Light/)).toBeChecked();
    expect(templateRadio(dialog, /^Midnight/)).toBeEnabled();
  });
});

describe("Export report: the request", () => {
  it("sends the format and the built-in template, with an idempotency key and a wait", async () => {
    const { dialog, user } = await openDialog();
    await user.click(templateRadio(dialog, /^Midnight/)!);
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    await waitFor(() => expect(exportCalls()).toHaveLength(1));
    const call = exportCalls()[0]!;
    expect(call.path).toBe(`/v1/models/${fx.MODEL_ID}/versions/1/reports`);
    await waitFor(() => expect(call.body).toEqual({ format: "pptx", template: { kind: "builtin", name: "midnight" } }));
    expect(call.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(call.headers.get("Prefer")).toBe("wait=20");
    expect(call.headers.get("X-Mapi-Project")).toBe("acme/growth");
  });

  it("sends an uploaded template by its id", async () => {
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("radio", { name: "PDF" }));
    await user.click(templateRadio(dialog, /Letterhead/)!);
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    await waitFor(() => expect(exportCalls()[0]?.body).toEqual({ format: "pdf", template: { kind: "uploaded", template_id: MOCK_TEMPLATE_IDS.letterhead } }));
  });

  it("gives a viewer the same choices and sends the viewer's export", async () => {
    // The dialog has no role check: the server lets a viewer export (decision D4). The mock's
    // general rule for viewers (mocks/tenancy.ts) is not part of this test.
    const { dialog, user } = await openDialog("vic");
    expect(templateRadio(dialog, /Brand deck/)).toBeEnabled();
    const button = within(dialog).getByRole("button", { name: "Export report" });
    expect(button).toBeEnabled();
    await user.click(button);
    await waitFor(() => expect(exportCalls()).toHaveLength(1));
    await waitFor(() => expect(exportCalls()[0]?.body).toEqual({ format: "pptx", template: { kind: "builtin", name: "light" } }));
  });
});

describe("Export report: the file", () => {
  it("shows that the run works, then the Download button, and saves the file under its name", async () => {
    state.reports.exportPolls = 3;
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    expect(await within(dialog).findByText(/The platform makes the file/)).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: /Download/ })).toBeNull();

    const download = await within(dialog).findByRole("button", { name: /Download/ }, { timeout: 4000 });
    expect(within(dialog).getByText("The report is ready.")).toBeInTheDocument();
    expect(within(dialog).getByText(/eu-geo-mmm-v1-report\.pptx/)).toBeInTheDocument();
    // the mock's report run was `running` for three reads
    expect(calls.filter((c) => c.method === "GET" && /\/v1\/reports\/rpt_[0-9a-z]+$/.test(c.path)).length).toBeGreaterThanOrEqual(3);

    await user.click(download);
    await waitFor(() => expect(saved.saveBytes).toHaveBeenCalledTimes(1));
    const [bytes, filename, type] = saved.saveBytes.mock.calls[0] as [Uint8Array, string, string];
    expect(new TextDecoder().decode(bytes)).toContain("mock report");
    expect(filename).toBe("eu-geo-mmm-v1-report.pptx");
    expect(type).toBe("application/vnd.openxmlformats-officedocument.presentationml.presentation");
    expect(calls.some((c) => c.method === "GET" && c.path.endsWith("/download"))).toBe(true);
  });

  it("says that every chart is a picture when no chart is a note", async () => {
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    await within(dialog).findByRole("button", { name: /Download/ }, { timeout: 4000 });
    expect(within(dialog).getByText("The 1 chart of the report is a picture in the file.")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("report-notes")).toBeNull();
  });

  it("lists the charts that are notes, with the reason of each one", async () => {
    server.use(
      http.post(REPORTS, () =>
        HttpResponse.json(
          report({
            charts: [
              { id: "core.ppc_fan", title: "Posterior predictive fan", drawn: true },
              { id: "sci.vector_field", title: "Vector field", drawn: false, reason: "no_image", message: "This chart is interactive, and the export did not include a picture of it. Open the model in the app to see the chart." },
              { id: "net.graph", title: "Network", drawn: false, reason: "render_failed", message: "The platform could not draw this chart. Open the model in the app to see the chart." },
            ],
            charts_left_out: 2,
          }),
        ),
      ),
    );
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    const notes = await within(dialog).findByTestId("report-notes", undefined, { timeout: 4000 });
    expect(notes).toHaveTextContent("2 of the 3 charts are notes in the file, not pictures.");
    const items = within(notes).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Vector field");
    expect(items[0]).toHaveTextContent("This chart is interactive, and the export did not include a picture of it.");
    expect(items[1]).toHaveTextContent("Network");
    expect(items[1]).toHaveTextContent("The platform could not draw this chart.");
    expect(within(dialog).getByText(/A report holds a maximum of 24 charts\. 2 charts of this model are not in the file\./)).toBeInTheDocument();
    // the file is still there to download
    expect(within(dialog).getByRole("button", { name: /Download/ })).toBeEnabled();
  });

  it("says when the platform gave the file of an earlier export", async () => {
    server.use(http.post(REPORTS, () => HttpResponse.json(report({ reused: true }))));
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    expect(await within(dialog).findByText("This report was made before. Nothing ran again.", undefined, { timeout: 4000 })).toBeInTheDocument();
  });

  it("shows the reason in plain words when the export fails, and offers no download", async () => {
    server.use(
      http.post(REPORTS, () =>
        HttpResponse.json(report({ state: "failed", pages: null, size_bytes: null, problem: { type: "urn:mapi:error:RESOURCE_EXHAUSTED", title: "Resource exhausted", status: 500, code: "RESOURCE_EXHAUSTED", detail: "The platform could not write the report. Export the report again.", errors: [] } })),
      ),
    );
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    const alert = await within(dialog).findByRole("alert", undefined, { timeout: 4000 });
    expect(alert).toHaveTextContent("The report was not made");
    // the reason is the plain sentence of the platform (`problem.detail`)
    expect(within(alert).getByTestId("report-failed-reason")).toHaveTextContent("The platform could not write the report. Export the report again.");
    // the code stays behind "Details"
    const details = alert.querySelector("details")!;
    expect(details.open).toBe(false);
    expect(within(details).getByText("Details")).toBeInTheDocument();
    expect(details).toHaveTextContent("RESOURCE_EXHAUSTED");
    expect(within(alert).getByTestId("report-failed-reason")).not.toHaveTextContent("RESOURCE_EXHAUSTED");
    expect(within(dialog).queryByRole("button", { name: /Download/ })).toBeNull();

    await user.click(within(dialog).getByRole("button", { name: "Back to the choices" }));
    expect(within(dialog).getByRole("radio", { name: "PowerPoint" })).toBeChecked();
  });

  it("says what to do when a failed export gives no reason", async () => {
    server.use(http.post(REPORTS, () => HttpResponse.json(report({ state: "failed", pages: null, size_bytes: null, problem: null }))));
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    const alert = await within(dialog).findByRole("alert", undefined, { timeout: 4000 });
    expect(alert).toHaveTextContent("The platform could not make the report. Export the report again.");
  });

  it("tells the user to export again when the stored file expired", async () => {
    server.use(http.post(REPORTS, () => HttpResponse.json(report({ state: "expired" }))));
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    expect(await within(dialog).findByText(/The platform does not keep this file any more/, undefined, { timeout: 4000 })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: /Download/ })).toBeNull();
  });

  it("keeps the choices and shows the advice when the request is refused (daily limit)", async () => {
    server.use(
      http.post(REPORTS, () =>
        HttpResponse.json(
          { type: "urn:mapi:error:QUOTA_EXCEEDED", title: "Quota exceeded", status: 429, code: "QUOTA_EXCEEDED", detail: "You can export a maximum of 30 reports each day.", errors: [] },
          { status: 429, headers: { "content-type": "application/problem+json" } },
        ),
      ),
    );
    const { dialog, user } = await openDialog();
    await user.click(templateRadio(dialog, /^Midnight/)!);
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    expect(await within(dialog).findByRole("alert", undefined, { timeout: 4000 })).toBeInTheDocument();
    expect(templateRadio(dialog, /^Midnight/)).toBeChecked();
    expect(within(dialog).getByRole("button", { name: "Export report" })).toBeEnabled();
  });
});

describe("Export report: the Plotly charts", () => {
  const plots: PlotListItem[] = [
    { id: "core.ppc_fan", title: "Posterior predictive fan", kind: "vega-lite", persona: "both", href: "/x" },
    { id: "sci.vector_field", title: "Vector field", kind: "plotly", persona: "both", href: "/x" },
    { id: "net.graph", title: "Network", kind: "plotly", persona: "expert", href: "/x" },
  ];
  // The fixture list is what the mock's plot route and its report run both read.
  const withPlotly = () => fx.plotItems.splice(0, fx.plotItems.length, ...plots);
  const original = [...fx.plotItems];
  afterEach(() => void fx.plotItems.splice(0, fx.plotItems.length, ...original));

  it("opens no renderer when the model version has no Plotly chart", async () => {
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    await within(dialog).findByRole("button", { name: /Download/ }, { timeout: 4000 });
    expect(renderer.open).not.toHaveBeenCalled();
    expect(exportCalls()[0]?.body).not.toHaveProperty("images");
  });

  it("draws each Plotly chart and attaches its picture to the request", async () => {
    withPlotly();
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    await within(dialog).findByRole("button", { name: /Download/ }, { timeout: 4000 });
    expect(renderer.png.mock.calls.map((c) => (c[0] as ChartSource).id)).toEqual(["sci.vector_field", "net.graph"]);
    expect(renderer.close).toHaveBeenCalledTimes(1);
    expect(exportCalls()[0]?.body).toEqual({
      format: "pptx",
      template: { kind: "builtin", name: "light" },
      images: [
        { plot_id: "sci.vector_field", png_base64: "iVBORw0KGgo=" },
        { plot_id: "net.graph", png_base64: "iVBORw0KGgo=" },
      ],
    });
    // the mock draws the Vega-Lite chart and takes the two pictures: no chart is a note
    expect(within(dialog).getByText("The 3 charts of the report are pictures in the file.")).toBeInTheDocument();
  });

  it("exports the report when one picture cannot be made: that chart is a note", async () => {
    withPlotly();
    renderer.png.mockImplementation(async (chart: ChartSource) => {
      if (chart.id === "sci.vector_field") throw new Error("The chart took too long to draw.");
      return PNG;
    });
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    const notes = await within(dialog).findByTestId("report-notes", undefined, { timeout: 4000 });
    expect(exportCalls()[0]?.body).toMatchObject({ images: [{ plot_id: "net.graph", png_base64: "iVBORw0KGgo=" }] });
    expect(notes).toHaveTextContent("1 of the 3 charts is a note in the file, not a picture.");
    expect(within(notes).getByRole("listitem")).toHaveTextContent("Vector field");
    expect(within(dialog).getByRole("button", { name: /Download/ })).toBeEnabled();
  });

  it("attaches pictures only for the Plotly charts that are in a report of 24 charts", async () => {
    // 34 charts: 20 Vega-Lite and 10 Plotly charts for every reader, then 4 Plotly charts for experts.
    const item = (id: string, kind: "vega-lite" | "plotly", persona: "both" | "expert"): PlotListItem => ({ id, title: id, kind, persona, href: "/x" });
    const pad = (n: number) => String(n).padStart(2, "0");
    const many = [
      ...Array.from({ length: 4 }, (_, i) => item(`0.expert${i}`, "plotly", "expert")),
      ...Array.from({ length: 10 }, (_, i) => item(`b.plotly${pad(i)}`, "plotly", "both")),
      ...Array.from({ length: 20 }, (_, i) => item(`a.vega${pad(i)}`, "vega-lite", "both")),
    ];
    fx.plotItems.splice(0, fx.plotItems.length, ...many);
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    // the mock refuses a picture for a chart outside the report, as the server does: it took these
    await within(dialog).findByRole("button", { name: /Download/ }, { timeout: 4000 });
    const sent = (exportCalls()[0]?.body as { images: { plot_id: string }[] }).images.map((i) => i.plot_id);
    expect(sent).toEqual(["b.plotly00", "b.plotly01", "b.plotly02", "b.plotly03"]);
    expect(exportCalls()).toHaveLength(1);
    expect(within(dialog).getByText(/A report holds a maximum of 24 charts\. 10 charts of this model are not in the file\./)).toBeInTheDocument();
  });

  it("is refused, with the id, when a picture is for a chart that cannot take it", async () => {
    withPlotly();
    const { dialog } = await openDialog();
    expect(dialog).toBeInTheDocument();
    // the scope of the open dialog (the workspace gate resolved it)
    const scope = { key: "acme/growth", tenantId: "acme", projectId: "growth", headers: { [PROJECT_HEADER]: "acme/growth" } };
    const picture = "iVBORw0KGgo=";
    const send = (plot_id: string) =>
      startReport(scope, fx.MODEL_ID, 1, { format: "pptx", template: { kind: "builtin", name: "light" }, images: [{ plot_id, png_base64: picture }] }, { key: `key-${plot_id}`, waitSeconds: 0 });
    await expect(send("no.such.chart")).rejects.toMatchObject({ status: 422, message: expect.stringContaining('"no.such.chart" is not a chart of this model version') as unknown });
    await expect(send("core.ppc_fan")).rejects.toMatchObject({ status: 422, message: expect.stringContaining('The platform draws the chart "core.ppc_fan" itself') as unknown });
    fx.plotItems.unshift(...Array.from({ length: 24 }, (_, i) => ({ id: `a.vega${String(i).padStart(2, "0")}`, title: "v", kind: "vega-lite" as const, persona: "both" as const, href: "/x" })));
    await expect(send("sci.vector_field")).rejects.toMatchObject({ status: 422, message: expect.stringContaining("only the first 24 charts") as unknown });
  });

  it("exports the report without pictures when the list of plots cannot be read", async () => {
    server.use(http.get(`${API}/v1/models/:id/versions/:v/plots`, () => HttpResponse.json({ type: "urn:mapi:error:INTERNAL_ERROR", title: "Internal error", status: 500, code: "INTERNAL_ERROR", detail: null, errors: [] }, { status: 500 })));
    const { dialog, user } = await openDialog();
    await user.click(within(dialog).getByRole("button", { name: "Export report" }));
    await within(dialog).findByRole("button", { name: /Download/ }, { timeout: 4000 });
    expect(exportCalls()).toHaveLength(1);
    expect(renderer.open).not.toHaveBeenCalled();
  });
});

describe("ExportReportButton", () => {
  it("asks the server for nothing until the dialog opens, then opens it", async () => {
    mount(<ExportReportButton modelId={fx.MODEL_ID} version={1} />);
    const button = await screen.findByRole("button", { name: "Export report" }, { timeout: 4000 });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.some((c) => c.path.startsWith("/v1/report-templates") || c.path.includes("/reports"))).toBe(false);

    await userEvent.setup().click(button);
    const dialog = await screen.findByRole("dialog", { name: "Export report" }, { timeout: 4000 });
    expect(await within(dialog).findByRole("radio", { name: /Brand deck/ })).toBeInTheDocument();
    expect(calls.some((c) => c.method === "GET" && c.path === "/v1/report-templates")).toBe(true);
  });
});
