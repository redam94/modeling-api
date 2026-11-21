/**
 * The Report templates page against the mock API (MSW): the list with the states in plain
 * words, the result of a check (problems, warnings, layouts), the upload (PowerPoint and PDF
 * with its margins and text colour), the sample report, delete with a confirmation, and what
 * a viewer sees. The page is mounted on a small router of its own.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, Outlet, RouterProvider } from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/overlays";
import { WorkspaceGate } from "@/features/auth/gate";
import { guideHref, sampleFileName } from "@/features/reports/types";
import { createHandlers, createState } from "@/mocks/handlers";
import { MOCK_TEMPLATE_IDS } from "@/mocks/reports";
import { MOCK_SESSION_KEY } from "@/mocks/tenancy";
import { useAuth } from "@/stores/auth";
import { useScope } from "@/stores/scope";

import { ReportTemplatesView } from "./report-templates";

const saved = vi.hoisted(() => ({ saveBytes: vi.fn() }));
vi.mock("@/lib/download", () => saved);

interface Call {
  method: string;
  path: string;
  body: unknown;
  host: string;
}
const calls: Call[] = [];
let state = createState();
const server = setupServer(...createHandlers(state));
server.events.on("request:start", ({ request }) => {
  const url = new URL(request.url);
  const call: Call = { method: request.method, path: url.pathname, body: null, host: url.host };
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
  state.reports.checkPolls = 1;
  server.resetHandlers(...createHandlers(state));
  calls.length = 0;
  saved.saveBytes.mockReset();
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function renderPage(persona = "ana") {
  localStorage.setItem(MOCK_SESSION_KEY, persona);
  useAuth.setState({ mode: "unknown", expired: false, dismissed: false });
  useScope.setState({ active: null, preferred: { tenantId: "acme", projectId: "growth" }, recent: [] });
  const root = createRootRoute({ component: () => <Outlet /> });
  const page = createRoute({ getParentRoute: () => root, path: "/library/report-templates", component: () => <ReportTemplatesView pollMs={40} /> });
  const other = createRoute({ getParentRoute: () => root, path: "$", component: () => <p>Another page</p> });
  const router = createRouter({ routeTree: root.addChildren([page, other]), history: createMemoryHistory({ initialEntries: ["/library/report-templates"] }) });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <WorkspaceGate>
          <RouterProvider router={router} />
        </WorkspaceGate>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

/** The card of one template, found by its name. */
async function card(name: string): Promise<HTMLElement> {
  const heading = await screen.findByRole("heading", { name }, { timeout: 4000 });
  const li = heading.closest("li");
  if (!li) throw new Error(`no card for ${name}`);
  return li;
}

const api = (method: string, test: (path: string) => boolean) => calls.filter((c) => c.method === method && test(c.path));

function addTemplate(id: string, name: string, patch: Record<string, unknown>, checksLeft = 1000) {
  const brand = state.reports.templates.get(MOCK_TEMPLATE_IDS.brand)!;
  state.reports.templates.set(id, { ...brand, checksLeft, t: { ...brand.t, id, name, inspection: null, has_sample: false, ...patch } });
}

function pptx(name = "Quarterly deck.pptx", size = 2048): File {
  return new File([new Uint8Array(size)], name, { type: "application/vnd.openxmlformats-officedocument.presentationml.presentation" });
}

async function openUpload(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Upload a template" }, { timeout: 4000 }));
  return screen.findByRole("dialog", { name: "Upload a template" });
}

describe("Report templates: the list", () => {
  it("shows the built-in templates and the project's templates with their state in plain words", async () => {
    addTemplate("rtp_01jbz3q2x8m9v7k5h4g3f20007", "Waiting deck", { state: "checking" });
    addTemplate("rtp_01jbz3q2x8m9v7k5h4g3f20008", "Broken check", { state: "failed" });
    addTemplate("rtp_01jbz3q2x8m9v7k5h4g3f20009", "Half upload", { state: "uploading" });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Report templates", level: 1 }, { timeout: 4000 })).toBeInTheDocument();
    const light = await card("Light");
    expect(light).toHaveTextContent("Built-in");
    expect(light).toHaveTextContent("PowerPoint and PDF");
    expect(await card("Midnight")).toHaveTextContent("Built-in");

    expect(within(await card("Brand deck")).getByTestId("template-state")).toHaveTextContent("Ready");
    expect(within(await card("Old deck")).getByTestId("template-state")).toHaveTextContent("Refused");
    expect(within(await card("Letterhead")).getByTestId("template-state")).toHaveTextContent("Ready");
    const waiting = await card("Waiting deck");
    expect(within(waiting).getByTestId("template-state")).toHaveTextContent("Checking");
    expect(waiting).toHaveTextContent("The platform does a check of the file.");
    const broken = await card("Broken check");
    expect(within(broken).getByTestId("template-state")).toHaveTextContent("Check failed");
    expect(broken).toHaveTextContent("The check did not complete. Upload the file again.");
    expect(within(await card("Half upload")).getByTestId("template-state")).toHaveTextContent("Upload not complete");
  });

  it("says why a file was refused in plain words, with the code and the place behind Details", async () => {
    renderPage();
    const old = await card("Old deck");
    expect(old).toHaveTextContent("The platform cannot use this file.");
    const problems = within(old).getByRole("list", { name: "Problems" });
    const items = within(problems).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("The file holds macros. Save the file again as a PowerPoint presentation (.pptx) without macros.");
    expect(items[1]).toHaveTextContent("The file links to a picture or a file outside the file.");

    const details = items[0]!.querySelector("details")!;
    expect(details.open).toBe(false);
    expect(within(details).getByText("Details")).toBeInTheDocument();
    expect(details).toHaveTextContent("macro_project");
    expect(details).toHaveTextContent("ppt/vbaProject.bin");
    expect(items[1]!.querySelector("details")).toHaveTextContent("1 link");
    // a refused template has no sample report
    expect(within(old).queryByRole("button", { name: /Download sample report/ })).toBeNull();
  });

  it("shows which layout the report uses for each part, and the warnings, for a ready PowerPoint template", async () => {
    renderPage();
    const brand = await card("Brand deck");
    const layouts = within(brand).getByRole("list", { name: "Layouts" });
    const rows = within(layouts).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining('Cover: the layout "MAPI Cover".'),
      expect.stringContaining('Section title: the layout "Section Header". The platform found it by its placeholders.'),
      expect.stringContaining('Content: the layout "MAPI Content".'),
      expect.stringContaining("Closing: no layout. The report puts the text at default positions."),
    ]);
    expect(rows[0]).toHaveTextContent("The report fills: title, subtitle, date.");
    expect(rows[2]).toHaveTextContent("slide number");
    const warnings = within(brand).getByRole("list", { name: "Things to know" });
    expect(within(warnings).getAllByRole("listitem")).toHaveLength(2);
    expect(warnings).toHaveTextContent("The file has no layout for the closing slide.");
  });

  it("shows the pages, the margins and the text colour of a PDF template", async () => {
    renderPage();
    const pdf = await card("Letterhead");
    expect(pdf).toHaveTextContent("2 pages");
    expect(pdf).toHaveTextContent("Margins: top 12%, right 8%, bottom 12%, left 8%.");
    expect(pdf).toHaveTextContent("Dark text");
  });

  it("downloads the sample report of a ready template", async () => {
    renderPage();
    const user = userEvent.setup();
    await user.click(within(await card("Brand deck")).getByRole("button", { name: "Download sample report" }));
    await waitFor(() => expect(saved.saveBytes).toHaveBeenCalledTimes(1));
    const [bytes, filename] = saved.saveBytes.mock.calls[0] as [Uint8Array, string];
    expect(new TextDecoder().decode(bytes)).toContain("mock sample report");
    expect(filename).toBe("Brand-deck-sample.pptx");
    expect(api("GET", (p) => p === `/v1/report-templates/${MOCK_TEMPLATE_IDS.brand}/preview`)).toHaveLength(1);
  });

  it("turns a template in its check into a ready template without a reload", async () => {
    addTemplate("rtp_01jbz3q2x8m9v7k5h4g3f20007", "Waiting deck", { state: "checking" }, 2);
    renderPage();
    const waiting = await card("Waiting deck");
    expect(within(waiting).getByTestId("template-state")).toHaveTextContent("Checking");
    await waitFor(() => expect(within(waiting).getByTestId("template-state")).toHaveTextContent("Ready"), { timeout: 4000 });
    expect(within(waiting).getByRole("button", { name: "Download sample report" })).toBeInTheDocument();
  });
});

describe("Report templates: upload", () => {
  it("uploads a PowerPoint file: ticket, the file to storage, the check, then the result", async () => {
    renderPage();
    const user = userEvent.setup();
    const dialog = await openUpload(user);
    await user.upload(within(dialog).getByLabelText("Template file"), pptx());
    const name = within(dialog).getByLabelText("Name");
    expect(name).toHaveValue("Quarterly deck");
    // a PowerPoint template has no margins to set
    expect(within(dialog).queryByLabelText("Top margin (%)")).toBeNull();
    await user.clear(name);
    await user.type(name, "Board deck");
    await user.click(within(dialog).getByRole("button", { name: "Upload and start the check" }));

    const made = await card("Board deck");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const ticket = api("POST", (p) => p === "/v1/report-templates/uploads")[0]!;
    expect(ticket.body).toEqual({ name: "Board deck", format: "pptx", size_bytes: 2048 });
    const put = calls.find((c) => c.method === "PUT" && c.path.startsWith("/mock-report-template/"))!;
    expect(put.host).toBe("127.0.0.1:4443");
    const id = put.path.split("/").at(-1);
    expect(api("POST", (p) => p === "/v1/report-templates")[0]!.body).toEqual({ template_id: id });
    await waitFor(() => expect(within(made).getByTestId("template-state")).toHaveTextContent("Ready"), { timeout: 4000 });
  });

  it("sends the margins and the text colour of a PDF template", async () => {
    renderPage();
    const user = userEvent.setup();
    const dialog = await openUpload(user);
    await user.upload(within(dialog).getByLabelText("Template file"), new File([new Uint8Array(512)], "letter.pdf", { type: "application/pdf" }));
    const top = within(dialog).getByLabelText("Top margin (%)");
    expect(top).toHaveValue(10);
    await user.clear(top);
    await user.type(top, "15");
    await user.clear(within(dialog).getByLabelText("Left margin (%)"));
    await user.type(within(dialog).getByLabelText("Left margin (%)"), "7.5");
    await user.click(within(dialog).getByRole("radio", { name: /Light text/ }));
    await user.click(within(dialog).getByRole("button", { name: "Upload and start the check" }));
    await card("letter");
    expect(api("POST", (p) => p === "/v1/report-templates/uploads")[0]!.body).toEqual({
      name: "letter",
      format: "pdf",
      size_bytes: 512,
      pdf: { margins: { top: 15, right: 10, bottom: 10, left: 7.5 }, text_tone: "light" },
    });
  });

  it("refuses a margin that is out of range before it sends anything", async () => {
    renderPage();
    const user = userEvent.setup();
    const dialog = await openUpload(user);
    await user.upload(within(dialog).getByLabelText("Template file"), new File([new Uint8Array(512)], "letter.pdf", { type: "application/pdf" }));
    const bottom = within(dialog).getByLabelText("Bottom margin (%)");
    await user.clear(bottom);
    await user.type(bottom, "55");
    await user.click(within(dialog).getByRole("button", { name: "Upload and start the check" }));
    expect(await within(dialog).findByText("Type a number from 0 to 40 for each margin.")).toBeInTheDocument();
    expect(api("POST", (p) => p.startsWith("/v1/report-templates"))).toHaveLength(0);
  });

  it("refuses a file that is not a .pptx or a .pdf file, in plain words", async () => {
    renderPage();
    const user = userEvent.setup({ applyAccept: false });
    const dialog = await openUpload(user);
    await user.upload(within(dialog).getByLabelText("Template file"), new File([new Uint8Array(64)], "deck.pptm", { type: "application/vnd.ms-powerpoint.presentation.macroEnabled.12" }));
    expect(await within(dialog).findByText("Select a PowerPoint file (.pptx) or a PDF file (.pdf).")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Upload and start the check" })).toBeDisabled();
  });

  it("refuses a file larger than 20 MB before it sends anything", async () => {
    renderPage();
    const user = userEvent.setup();
    const dialog = await openUpload(user);
    const big = pptx("big.pptx", 16);
    Object.defineProperty(big, "size", { value: 20 * 1024 * 1024 + 1 });
    await user.upload(within(dialog).getByLabelText("Template file"), big);
    expect(await within(dialog).findByText("This file is larger than 20 MB. Make the pictures in the file smaller.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Upload and start the check" })).toBeDisabled();
    expect(api("POST", (p) => p.startsWith("/v1/report-templates"))).toHaveLength(0);
  });

  it("shows the result of a refused upload on the page", async () => {
    renderPage();
    const user = userEvent.setup();
    const dialog = await openUpload(user);
    await user.upload(within(dialog).getByLabelText("Template file"), pptx("Deck with macro.pptx"));
    await user.click(within(dialog).getByRole("button", { name: "Upload and start the check" }));
    const made = await card("Deck with macro");
    await waitFor(() => expect(within(made).getByTestId("template-state")).toHaveTextContent("Refused"), { timeout: 4000 });
    expect(within(made).getByRole("list", { name: "Problems" })).toHaveTextContent("The file holds macros.");
  });

  it("shows the advice of the server when the project has too many templates", async () => {
    for (let i = 0; i < 18; i++) addTemplate(`rtp_01jbz3q2x8m9v7k5h4g3f21${String(i).padStart(3, "0")}`, `Deck ${i}`, { state: "ready" });
    renderPage();
    const user = userEvent.setup();
    const dialog = await openUpload(user);
    await user.upload(within(dialog).getByLabelText("Template file"), pptx());
    await user.click(within(dialog).getByRole("button", { name: "Upload and start the check" }));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
  });
});

describe("Report templates: delete", () => {
  it("asks for a confirmation, and deletes only after it", async () => {
    const confirm = vi.spyOn(window, "confirm");
    renderPage();
    const user = userEvent.setup();
    await user.click(within(await card("Old deck")).getByRole("button", { name: "Delete Old deck" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete this template?" });
    expect(dialog).toHaveTextContent("Old deck");
    expect(dialog).toHaveTextContent("The reports that you made with this template stay.");
    expect(api("DELETE", () => true)).toHaveLength(0);

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api("DELETE", () => true)).toHaveLength(0);
    expect(screen.getByRole("heading", { name: "Old deck" })).toBeInTheDocument();

    await user.click(within(await card("Old deck")).getByRole("button", { name: "Delete Old deck" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Delete this template?" })).getByRole("button", { name: "Delete template" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Old deck" })).toBeNull(), { timeout: 4000 });
    expect(api("DELETE", (p) => p === `/v1/report-templates/${MOCK_TEMPLATE_IDS.refused}`)).toHaveLength(1);
    expect(confirm).not.toHaveBeenCalled();
  });

  it("has no delete and no sample report for a built-in template", async () => {
    renderPage();
    const light = await card("Light");
    expect(within(light).queryByRole("button", { name: /Delete/ })).toBeNull();
    // a built-in template is ready, and it has no sample (`has_sample` is false: the route answers 409)
    expect(within(light).getByTestId("template-state")).toHaveTextContent("Ready");
    expect(within(light).queryByRole("button", { name: "Download sample report" })).toBeNull();
    expect(within(await card("Midnight")).queryByRole("button", { name: "Download sample report" })).toBeNull();
  });
});

describe("Report templates: a viewer", () => {
  it("sees the list, the check results and the samples, and no upload or delete", async () => {
    renderPage("vic");
    const brand = await card("Brand deck");
    expect(within(brand).getByRole("button", { name: "Download sample report" })).toBeInTheDocument();
    expect(within(await card("Old deck")).getByRole("list", { name: "Problems" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload a template" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Delete/ })).toBeNull();
    expect(screen.getByText(/An editor of this project can upload a template/)).toBeInTheDocument();
  });
});

describe("sampleFileName", () => {
  it("makes a file name with letters, digits, dots, underscores and hyphens only", () => {
    expect(sampleFileName("Brand deck", "pptx")).toBe("Brand-deck-sample.pptx");
    expect(sampleFileName("Q3 / board: <final>", "pdf")).toBe("Q3-board-final-sample.pdf");
    expect(sampleFileName("../../etc", "pdf")).toBe("..-..-etc-sample.pdf");
    expect(sampleFileName("日本語", "pptx")).toBe("template-sample.pptx");
  });
});

describe("guideHref", () => {
  it("points to the guide on the documentation site, or nowhere without one", () => {
    expect(guideHref("https://docs.example.com/")).toBe("https://docs.example.com/guides/report-templates/");
    expect(guideHref(null)).toBeNull();
  });
});
