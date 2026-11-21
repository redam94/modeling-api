/**
 * "What you believe" reads the dataset through the spec's binding (v0.23): an analysis on a
 * stored dataset that calls the channel dim `media_channel` lists its channels and markets, as
 * an analysis on an upload (where the dataset has the template's names) always did.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { createGuidedHandlers, createGuidedState, seedSampleSession, seedStoredSession } from "@/mocks/guided";
import { createHandlers, createState } from "@/mocks/handlers";
import { useUi } from "@/stores/ui";
import { renderApp } from "@/test/render-app";

const CSV = new Uint8Array(readFileSync(resolve(__dirname, "../../../../e2e/fixtures/guided-geo-mmm.csv")));
const SCOPE = { tenant: "acme", project: "growth" };
const shared = createState();
const guided = createGuidedState();
// the same file twice: uploaded in Guided mode (the template's names), and stored under its own
const upload = seedSampleSession(guided, SCOPE, CSV)!;
const stored = seedStoredSession(guided, SCOPE, CSV)!;
const server = setupServer(...createGuidedHandlers(shared, guided), ...createHandlers(shared));

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
beforeEach(() => {
  sessionStorage.clear();
  useUi.setState({ persona: null, personas: {} });
  window.history.replaceState(null, "", "/");
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

const TIMEOUT = { timeout: 3000 };

async function beliefs() {
  const list = await screen.findByRole("list", { name: "Beliefs per channel" }, TIMEOUT);
  return within(list)
    .getAllByRole("listitem")
    .map((li) => li.getAttribute("data-channel"));
}

/** The channels and the markets that a new experiment row offers. */
async function experimentChoices() {
  await userEvent.setup().click(screen.getByRole("button", { name: "Add an experiment" }));
  const row = await screen.findByRole("listitem", { name: "Experiment 1" });
  const options = (label: string) => within(within(row).getByLabelText(label)).getAllByRole("option").map((o) => o.textContent);
  return { channels: options("Channel tested"), markets: options("Market") };
}

describe("the beliefs step", () => {
  it("lists the channels and markets of a stored dataset that names its dims its own way", async () => {
    const spec = guided.specs.get(stored.specId)!.revisions[0]!.document as { data: { bind: unknown } };
    expect(spec.data.bind).toEqual({ dims: { geo: "region", channel: "media_channel", time: "wk" }, vars: { y: "net_sales", spend: "media" } });
    const { router } = renderApp(`/guided/${stored.specId}/priors`);
    expect(await beliefs()).toEqual(["tv", "search", "social"]);
    expect(screen.queryByText("This dataset has no channels that you can give beliefs about.")).not.toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/guided/${stored.specId}/priors`);
    expect(await experimentChoices()).toEqual({ channels: ["Select…", "tv", "search", "social"], markets: ["All markets", "de", "fr"] });
  });

  it("takes the markets from the dim that the analysis uses, not from another dim of the dataset", async () => {
    // a stored dataset can hold dims that no answer uses (here `brand`, first in the schema)
    const rec = [...guided.versions.values()].map((v) => v[0]!).find((r) => r.version.ref.includes("eu-media-own-names"))!;
    const before = rec.version;
    rec.version = {
      ...before,
      data_schema: { ...before.data_schema!, dims: { brand: { kind: "categorical" }, ...before.data_schema!.dims } },
      summary: { ...before.summary!, coords: { brand: { kind: "categorical", size: 2, values: ["alpha", "beta"] }, ...before.summary!.coords } },
    };
    try {
      renderApp(`/guided/${stored.specId}/priors`);
      expect(await beliefs()).toEqual(["tv", "search", "social"]);
      expect((await experimentChoices()).markets).toEqual(["All markets", "de", "fr"]);
    } finally {
      rec.version = before;
    }
  });

  it("lists the channels and markets of an uploaded dataset as before", async () => {
    const spec = guided.specs.get(upload.specId)!.revisions[0]!.document as { data: { bind: { dims: unknown } } };
    expect(spec.data.bind.dims).toEqual({ geo: "market", channel: "channel", time: "week" });
    renderApp(`/guided/${upload.specId}/priors`);
    expect(await beliefs()).toEqual(["tv", "search", "social"]);
    expect(await experimentChoices()).toEqual({ channels: ["Select…", "tv", "search", "social"], markets: ["All markets", "de", "fr"] });
  });
});
