/**
 * "Your data" on a dataset that is already in the project (v0.23): the questions are answered
 * from the dataset's dims and variables, saving stores a spec and nothing else, and a dataset
 * that does not fit the template is refused with the questions it cannot answer. The upload
 * path stays the default and looks as before.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setupServer } from "msw/node";
import { parse } from "yaml";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { collectionDataset } from "@/mocks/collections";
import { createHandlers } from "@/mocks/handlers";
import { TREE } from "@/mocks/tree";
import { renderApp } from "@/test/render-app";
import { useUi } from "@/stores/ui";

const server = setupServer(...createHandlers());
/** `METHOD path` of every API request, and the bodies of the writes. */
const seen: { call: string; body: unknown }[] = [];

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
  server.events.on("request:start", ({ request }) => {
    const path = new URL(request.url).pathname;
    if (!path.startsWith("/v1/")) return;
    const entry = { call: `${request.method} ${path}`, body: undefined as unknown };
    seen.push(entry);
    if (request.method !== "GET") {
      void request
        .clone()
        .json()
        .then((b: unknown) => {
          entry.body = b;
        })
        .catch(() => undefined);
    }
  });
});
beforeEach(() => {
  seen.length = 0;
  sessionStorage.clear();
  useUi.setState({ persona: null, personas: {} });
  window.history.replaceState(null, "", "/");
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

const TIMEOUT = { timeout: 5000 };
const SAMPLE = readFileSync(resolve(__dirname, "../../../../e2e/fixtures/guided-geo-mmm.csv"));

async function pickStored(dataset: string) {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("radio", { name: "Use a dataset in this project" }, TIMEOUT));
  const picker = await screen.findByLabelText("Which dataset?");
  await within(picker).findByRole("option", { name: new RegExp(dataset) }, TIMEOUT);
  await user.selectOptions(picker, within(picker).getByRole("option", { name: new RegExp(dataset) }));
  return user;
}

function select(prompt: string): HTMLSelectElement {
  return screen.getByLabelText(prompt);
}

describe("the data step", () => {
  it("starts with a file upload, as before", async () => {
    renderApp("/guided/new/geo_mmm");
    expect(await screen.findByText("Drop your spreadsheet here", {}, TIMEOUT)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Upload a file" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Use a dataset in this project" })).not.toBeChecked();
    expect(screen.getByRole("button", { name: /Upload and continue/ })).toBeDisabled();
    expect(screen.queryByLabelText("Which dataset?")).not.toBeInTheDocument();
  });

  it("still uploads a file with the mapping of its draft", async () => {
    const { router } = renderApp("/guided/new/geo_mmm");
    const user = userEvent.setup();
    await user.upload(await screen.findByLabelText("Choose a data file", {}, TIMEOUT), new File([SAMPLE], "media.csv", { type: "text/csv" }));
    expect(await screen.findByRole("heading", { name: "A few questions about your columns" }, TIMEOUT)).toBeInTheDocument();
    await waitFor(() => expect(select("Which column is the result you want to explain?").value).toBe("Revenue (EUR)"), TIMEOUT);
    // one checkbox for each spend column of the file, as before
    const spend = screen.getByRole("group", { name: /media spend/ });
    for (const ch of ["tv_spend", "search_spend", "social_spend"]) expect(within(spend).getByRole("checkbox", { name: new RegExp(ch) })).toBeChecked();
    const go = screen.getByRole("button", { name: /Upload and continue/ });
    await waitFor(() => expect(go).toBeEnabled(), TIMEOUT);
    await user.click(go);
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/guided\/[^/]+\/priors$/), TIMEOUT);

    const writes = seen.filter((s) => !s.call.startsWith("GET "));
    const draft = writes.filter((s) => s.call === "POST /v1/guided/drafts").at(-1)?.body as Record<string, unknown>;
    expect(draft).toMatchObject({ template_id: "geo_mmm", format: "csv", answers: { kpi: "Revenue (EUR)", date: "week", geo: "market" } });
    expect(draft.dataset).toMatch(/-data$/);
    expect(draft).not.toHaveProperty("stored_dataset");
    expect(Array.isArray(draft.columns)).toBe(true);
    const detect = writes.find((s) => s.call === "POST /v1/guided/detect-roles")?.body as Record<string, unknown>;
    expect(Object.keys(detect).sort()).toEqual(["columns", "template_id"]);
    const version = writes.find((s) => /^POST \/v1\/datasets\/[^/]+\/versions$/.test(s.call))?.body as { mapping: { wide: { spend: { columns: Record<string, string> } } } };
    expect(version.mapping.wide.spend.columns).toEqual({ search: "search_spend", social: "social_spend", tv: "tv_spend" });
    expect(writes.map((s) => s.call.replace(/ds_[0-9a-z]+/, "<id>")).filter((c) => /\/v1\/(datasets|specs)/.test(c))).toEqual([
      "POST /v1/datasets",
      "POST /v1/datasets/<id>/uploads",
      "POST /v1/datasets/<id>/versions",
      "POST /v1/specs",
    ]);
  });

  it("answers the questions from a dataset in the project and saves only a spec", async () => {
    const { router } = renderApp("/guided/new/geo_mmm");
    const user = await pickStored("eu_media_daily");
    // the dataset's own names answer the questions; nothing is called as an upload would call it
    expect(await screen.findByRole("heading", { name: "A few questions about this dataset" }, TIMEOUT)).toBeInTheDocument();
    await waitFor(() => expect(select("Which column is the result you want to explain?").value).toBe("revenue_local"), TIMEOUT);
    expect(select("Which column holds the date or week?").value).toBe("date");
    expect(select("Which column names the market or region?").value).toBe("market");
    // one variable holds the spend of every channel: one choice, not a list of columns
    const spend = select("Which columns are media spend (one per channel)?");
    expect(spend.value).toBe("spend_local");
    // only what can answer a question is offered: the date question takes the time dimension
    expect(within(select("Which column holds the date or week?")).getAllByRole("option").map((o) => o.textContent)).toEqual(["Select from this dataset…", "date (suggested)"]);
    expect(within(screen.getByTestId("stored-preview")).getByText("spend_local")).toBeInTheDocument();
    expect(screen.queryByText("Drop your spreadsheet here")).not.toBeInTheDocument();

    const go = screen.getByRole("button", { name: /Use this dataset and continue/ });
    await waitFor(() => expect(go).toBeEnabled(), TIMEOUT);
    await user.click(go);
    await waitFor(() => expect(router.state.location.pathname).toMatch(/^\/guided\/[^/]+\/priors$/), TIMEOUT);

    const writes = seen.filter((s) => !s.call.startsWith("GET "));
    expect(writes.map((s) => s.call).filter((c) => /\/v1\/(datasets|specs)/.test(c))).toEqual(["POST /v1/specs"]);
    expect(seen.some((s) => s.call.includes("/uploads") || s.call === "POST /v1/datasets")).toBe(false);
    const detect = writes.find((s) => s.call === "POST /v1/guided/detect-roles")?.body as Record<string, unknown>;
    expect(detect).toEqual({ template_id: "geo_mmm", dataset: "dataset://default/eu_media_daily@latest", stored: true });
    const draft = writes.filter((s) => s.call === "POST /v1/guided/drafts").at(-1)?.body as Record<string, unknown>;
    expect(draft).toMatchObject({ template_id: "geo_mmm", stored_dataset: "dataset://default/eu_media_daily@latest", answers: { kpi: "revenue_local", date: "date", geo: "market", spend: ["spend_local"] } });
    expect(draft).not.toHaveProperty("dataset");
    expect(draft).not.toHaveProperty("columns");
    const saved = parse((writes.find((s) => s.call === "POST /v1/specs")?.body as { yaml: string }).yaml) as { data: { dataset: string; bind: unknown } };
    expect(saved.data.dataset).toBe("dataset://default/eu_media_daily@latest");
    expect(saved.data.bind).toEqual({ dims: { geo: "market", channel: "channel", time: "date" }, vars: { y: "revenue_local", spend: "spend_local" } });
  });

  it("offers tables only: a tree or an image collection cannot answer the questions", async () => {
    renderApp("/guided/new/geo_mmm");
    await pickStored("eu_media_daily");
    const picker = screen.getByLabelText("Which dataset?");
    const names = () => within(picker).getAllByRole("option").map((o) => o.textContent ?? "");
    // the versions of each dataset say what it holds; until they arrive a dataset stays listed
    await waitFor(() => expect(names().some((n) => n.startsWith(TREE.dataset.name))).toBe(false), TIMEOUT);
    await waitFor(() => expect(names().some((n) => n.startsWith(collectionDataset.name))).toBe(false), TIMEOUT);
    expect(names().some((n) => n.startsWith("eu_media_daily"))).toBe(true);
    expect((picker as HTMLSelectElement).value).toBe("dataset://default/eu_media_daily");
  });

  it("refuses a dataset that does not fit the template and names what is missing", async () => {
    renderApp("/guided/new/customer_choice");
    const user = await pickStored("eu_media_daily");
    const refusal = await screen.findByTestId("dataset-misfit", {}, TIMEOUT);
    expect(refusal).toHaveAttribute("role", "alert");
    expect(within(refusal).getByText("This dataset does not fit the Customer choice analysis")).toBeInTheDocument();
    expect(within(refusal).getByText('The dataset has no variable with text. It is needed for the question "Which column shows the product that the customer chose?".')).toBeInTheDocument();
    expect(within(refusal).getByText(`The dataset has no dimension with numbers. It is needed for the question "Which column numbers each customer's shopping trips?".`)).toBeInTheDocument();
    expect(within(refusal).getByText("Select a different dataset, or upload a file.")).toBeInTheDocument();
    // no questions to answer and nothing to continue with
    expect(screen.queryByRole("heading", { name: "A few questions about this dataset" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Use this dataset and continue/ })).toBeDisabled();
    expect(seen.some((s) => s.call === "POST /v1/guided/drafts")).toBe(false);
    // the way back to a file is one click
    await user.click(screen.getByRole("radio", { name: "Upload a file" }));
    expect(await screen.findByText("Drop your spreadsheet here")).toBeInTheDocument();
    expect(screen.queryByTestId("dataset-misfit")).not.toBeInTheDocument();
  });
});
