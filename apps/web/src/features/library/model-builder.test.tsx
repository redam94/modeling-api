/**
 * The model builder's "What drives it?" step against the mock API (MSW): besides a column, a
 * driver can be time, the row order or last period's outcome, and a model can have no drivers
 * at all (v0.22). Each test follows what the builder saves (`POST /v1/library`) and what the
 * review block says in words. The page is mounted on a small router, as in the route tests.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, Outlet, RouterProvider } from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { TooltipProvider } from "@/components/ui/overlays";
import { WorkspaceGate } from "@/features/auth/gate";
import { createHandlers } from "@/mocks/handlers";
import { MOCK_SESSION_KEY } from "@/mocks/tenancy";
import { LibraryPage } from "@/routes/library";
import { useAuth } from "@/stores/auth";
import { useScope } from "@/stores/scope";

import { validateLibrarySearch } from "./search";

interface SavedTerm {
  var: string;
  source?: string;
  transform?: { use: string }[];
  sign?: string;
}

const calls: { method: string; path: string; body: unknown }[] = [];
const server = setupServer(...createHandlers());
server.events.on("request:start", ({ request }) => {
  const url = new URL(request.url);
  if (!url.pathname.includes("/v1/")) return;
  void request
    .clone()
    .text()
    .then((t) => calls.push({ method: request.method, path: url.pathname, body: t ? (JSON.parse(t) as unknown) : null }))
    .catch(() => calls.push({ method: request.method, path: url.pathname, body: null }));
});

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
  Element.prototype.scrollIntoView ??= () => undefined;
});
afterEach(() => {
  server.resetHandlers();
  calls.length = 0;
});
afterAll(() => server.close());

function renderBuilder() {
  localStorage.setItem(MOCK_SESSION_KEY, "ana");
  useAuth.setState({ mode: "unknown", expired: false, dismissed: false });
  useScope.setState({ active: null, preferred: { tenantId: "acme", projectId: "growth" }, recent: [] });
  const root = createRootRoute({ component: () => <Outlet /> });
  const library = createRoute({ getParentRoute: () => root, path: "/library", component: LibraryPage, validateSearch: validateLibrarySearch });
  const other = createRoute({ getParentRoute: () => root, path: "$", component: () => <p>Another page</p> });
  const router = createRouter({ routeTree: root.addChildren([library, other]), history: createMemoryHistory({ initialEntries: ["/library?tab=models&new=model"] }) });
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
  return router;
}

const posts = (suffix: string) => calls.filter((c) => c.method === "POST" && c.path.endsWith(suffix));

/** Open a new model on the fixture dataset (dims market, channel and the time dim date) and pick its outcome. */
async function startModel(user: ReturnType<typeof userEvent.setup>) {
  const router = renderBuilder();
  await screen.findByRole("heading", { name: "Describe a model", level: 1 }, { timeout: 4000 });
  await user.selectOptions(await screen.findByLabelText("Which data will you use it on?"), "dataset://default/eu_media_daily");
  const outcome = await screen.findByLabelText("The outcome");
  await waitFor(() => expect(within(outcome).getByRole("option", { name: /revenue_local/ })).toBeInTheDocument(), { timeout: 4000 });
  await user.selectOptions(outcome, "revenue_local");
  return router;
}

async function addDriver(user: ReturnType<typeof userEvent.setup>, option: string) {
  await user.selectOptions(screen.getByLabelText("Add a driver"), option);
  await user.click(screen.getByRole("button", { name: /Add a driver/ }));
}

async function saveAs(user: ReturnType<typeof userEvent.setup>, title: string): Promise<SavedTerm[]> {
  await user.type(screen.getByLabelText("Give it a name people will recognise"), title);
  await waitFor(() => expect(screen.getByRole("complementary", { name: "Your model in words" })).toHaveTextContent("Looks good"), { timeout: 4000 });
  await user.click(screen.getByRole("button", { name: "Save model" }));
  await waitFor(() => expect(posts("/v1/library")).toHaveLength(1), { timeout: 4000 });
  expect(await screen.findByRole("button", { name: "Saved" })).toBeDisabled();
  return (posts("/v1/library")[0]!.body as { document: { declarative: { terms: SavedTerm[] } } }).document.declarative.terms;
}

describe("What drives it?", () => {
  it("offers time, the row order and last period's outcome next to the columns", async () => {
    const user = userEvent.setup();
    await startModel(user);
    const add = screen.getByLabelText("Add a driver");
    expect(within(add).getByRole("group", { name: "A column of your data" })).toBeInTheDocument();
    const made = within(add).getByRole("group", { name: "Not a column" });
    expect(within(made).getAllByRole("option").map((o) => o.textContent)).toEqual(["Time", "Row order", "Last period's outcome"]);
    expect(within(add).getByRole("option", { name: "spend_local" })).toBeInTheDocument();
  }, 20_000);

  it("saves time as a driver the compiler makes", async () => {
    const user = userEvent.setup();
    await startModel(user);
    await addDriver(user, "Time");
    const drivers = await screen.findByRole("list", { name: "Drivers" });
    const card = within(drivers).getByRole("listitem", { name: "Driver 1: Time" });
    expect(within(card).getByText(/A steady drift up or down over the periods/)).toBeInTheDocument();
    // one series over time is enough: no group is needed
    expect(within(card).getByText(/one row for each period, or for each period and group/)).toBeInTheDocument();
    expect(within(card).queryByLabelText("Column")).not.toBeInTheDocument();
    // one of each: the option is gone once it is a driver
    expect(within(screen.getByLabelText("Add a driver")).queryByRole("option", { name: "Time" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "market" }));
    expect(screen.getByTestId("model-recipe-summary")).toHaveTextContent("One driver: time (a steady drift over the periods), can move it either way.");
    const terms = await saveAs(user, "Revenue over time");
    expect(terms).toEqual([{ var: "time_trend", source: "time", prior: { dist: "normal", mu: 0, sigma: 1 }, sign: "any" }]);
    const checked = posts("/v1/library:validate").at(-1)!.body as { document: { declarative: { terms: SavedTerm[] } } };
    expect(checked.document.declarative.terms[0]).toMatchObject({ var: "time_trend", source: "time" });
  }, 20_000);

  it("saves the row order as a driver", async () => {
    const user = userEvent.setup();
    await startModel(user);
    await addDriver(user, "Row order");
    const drivers = await screen.findByRole("list", { name: "Drivers" });
    expect(within(drivers).getByRole("listitem", { name: "Driver 1: Row order" })).toBeInTheDocument();
    expect(screen.getByTestId("model-recipe-summary")).toHaveTextContent("One driver: the row order (the row number), standardised, can move it either way.");
    const terms = await saveAs(user, "Revenue by row");
    expect(terms).toEqual([{ var: "row_index", source: "index", transform: [{ use: "standardize" }], prior: { dist: "normal", mu: 0, sigma: 1 }, sign: "any" }]);
  }, 20_000);

  it("saves last period's outcome as a driver, with what its first period gets", async () => {
    const user = userEvent.setup();
    await startModel(user);
    await addDriver(user, "Last period's outcome");
    const drivers = await screen.findByRole("list", { name: "Drivers" });
    const card = within(drivers).getByRole("listitem", { name: "Driver 1: Last period's outcome" });
    expect(within(card).getByText(/A first period has none and gets the average outcome of its group/)).toBeInTheDocument();
    expect(within(card).queryByText(/gets 0/)).not.toBeInTheDocument();
    await user.click(within(card).getByRole("button", { name: "Only lifts" }));
    await user.click(screen.getByRole("button", { name: "market" }));
    expect(screen.getByTestId("model-recipe-summary")).toHaveTextContent("One driver: the outcome of the period before, standardised, can only lift it.");
    const terms = await saveAs(user, "Revenue with momentum");
    expect(terms).toEqual([{ var: "lagged_outcome", source: "lagged_outcome", transform: [{ use: "standardize" }], prior: { dist: "normal", mu: 0, sigma: 1 }, sign: "positive" }]);
  }, 20_000);

  it("shows what the data cannot give at the driver, and blocks using the model", async () => {
    const problem = { code: "LIBRARY_DATA_SHAPE", severity: "error", pointer: "/declarative/terms/0/source", message: "Time needs a time dimension, and this dataset has none.", suggested_action: "Upload one row for each period, or one row for each period and group with that group in the model." };
    server.use(http.post("*/v1/library:validate", () => HttpResponse.json({ valid: false, compiled: null, issues: [problem] })));
    const user = userEvent.setup();
    await startModel(user);
    await addDriver(user, "Time");
    const card = within(await screen.findByRole("list", { name: "Drivers" })).getByRole("listitem", { name: "Driver 1: Time" });
    await waitFor(() => expect(within(card).getByRole("alert")).toHaveTextContent("Time needs a time dimension, and this dataset has none."), { timeout: 4000 });
    await waitFor(() => expect(screen.getByRole("complementary", { name: "Your model in words" })).toHaveTextContent("1 thing to fix"), { timeout: 4000 });
    expect(screen.getByRole("button", { name: /Fit now/ })).toBeDisabled();
    // the list of problems moves focus to the driver
    await user.click(within(screen.getByRole("region", { name: "What the check found" })).getByRole("button", { name: /Time needs a time dimension/ }));
    await waitFor(() => expect(card.contains(document.activeElement)).toBe(true));
  }, 20_000);

  it("lets you finish with no drivers at all", async () => {
    const user = userEvent.setup();
    await startModel(user);
    expect(screen.getByText(/No drivers\. The model then explains the outcome with a baseline only/)).toBeInTheDocument();
    expect(screen.getByTestId("model-recipe-summary")).toHaveTextContent("No drivers: a baseline alone explains it.");
    const terms = await saveAs(user, "Revenue baseline");
    expect(terms).toEqual([]);
    expect(screen.queryByRole("region", { name: "What the check found" })).not.toBeInTheDocument();
  }, 20_000);

  it("keeps a column driver as it was: no source in what it saves", async () => {
    const user = userEvent.setup();
    await startModel(user);
    await addDriver(user, "spend_local");
    await addDriver(user, "Time");
    const drivers = await screen.findByRole("list", { name: "Drivers" });
    expect(within(within(drivers).getByRole("listitem", { name: "Driver 1: spend_local" })).getByLabelText("Column")).toHaveValue("spend_local");
    // a made driver can be one side of an interaction, by its name
    await user.click(screen.getByText("More: interactions, baseline and noise"));
    await user.click(screen.getByRole("button", { name: /Add an interaction/ }));
    expect(screen.getByLabelText("with this one")).toHaveValue("time_trend");
    const terms = await saveAs(user, "Revenue spend and time");
    expect(terms[0]).toEqual({ var: "spend_local", transform: [{ use: "standardize" }], prior: { dist: "normal", mu: 0, sigma: 1 }, sign: "any" });
    expect(terms[1]).toMatchObject({ var: "time_trend", source: "time" });
  }, 20_000);
});
