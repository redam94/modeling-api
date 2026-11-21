/**
 * "What if…" names the dataset's own spend variable and channel dim (v0.23). An analysis on a
 * stored dataset that calls them `media` by `media_channel` asks the server about those, and
 * lists the channels from that dim when the model saved no response grid. An analysis on an
 * upload (the template's names) asks what it always asked.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { env } from "@/env";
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
/** The bodies of the Guided requests the page compiled, in the order it sent them. */
const compiled: Record<string, unknown>[] = [];

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
  server.events.on("request:start", ({ request }) => {
    if (!new URL(request.url).pathname.endsWith("/v1/guided/requests:compile")) return;
    void request
      .clone()
      .json()
      .then((b: unknown) => compiled.push(b as Record<string, unknown>));
  });
});
beforeEach(() => {
  compiled.length = 0;
  sessionStorage.clear();
  useUi.setState({ persona: null, personas: {} });
  window.history.replaceState(null, "", "/");
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

const TIMEOUT = { timeout: 3000 };

/** Turn a channel off, then move a slider and run the exact scenario; the two compiled requests. */
async function askBoth() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: /Turn off tv/ }, TIMEOUT));
  expect(await screen.findByText(/tv turned off/, {}, TIMEOUT)).toBeInTheDocument();
  const slider = within(screen.getByRole("list", { name: "Spend per channel" })).getAllByRole("slider")[0]!;
  slider.focus();
  fireEvent.keyDown(slider, { key: "ArrowRight" });
  const exact = screen.getByRole("button", { name: /Run exact/ });
  await waitFor(() => expect(exact).toBeEnabled(), TIMEOUT);
  await user.click(exact);
  await waitFor(() => expect(compiled).toHaveLength(2), TIMEOUT);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  return compiled.map((b) => ({ kind: b.kind, spend_var: b.spend_var, channel_dim: b.channel_dim }));
}

describe("the what-if step", () => {
  it("asks about the spend variable and channel dim as a stored dataset names them", async () => {
    renderApp(`/guided/${stored.specId}/explore`);
    expect(await askBoth()).toEqual([
      { kind: "counterfactual", spend_var: "media", channel_dim: "media_channel" },
      { kind: "whatif", spend_var: "media", channel_dim: "media_channel" },
    ]);
    expect(compiled[0]?.preset).toEqual({ kind: "channel_off", channel: "tv" });
  });

  it("asks about spend by channel for an uploaded dataset, as before", async () => {
    renderApp(`/guided/${upload.specId}/explore`);
    expect(await askBoth()).toEqual([
      { kind: "counterfactual", spend_var: "spend", channel_dim: "channel" },
      { kind: "whatif", spend_var: "spend", channel_dim: "channel" },
    ]);
  });

  it.each([
    ["a stored dataset with its own names", stored],
    ["an uploaded dataset, as before", upload],
  ])("lists the channels of %s when the model saved no response grid", async (_, session) => {
    // the model wrote no grid: the channels come from the dataset's channel dim
    server.use(http.get(new RegExp(`^${env.apiBase.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}/v1/models/[^/]+/versions/\\d+/artifacts/.*response_curves\\.json$`), () => HttpResponse.json({ code: "NOT_FOUND", title: "Not found", status: 404 }, { status: 404 })));
    renderApp(`/guided/${session.specId}/explore`);
    expect(await screen.findByText(/The instant sliders are not available/, {}, TIMEOUT)).toBeInTheDocument();
    const off = await screen.findByLabelText("What if we turned off a channel?", {}, TIMEOUT);
    expect(within(off).getAllByRole("option").map((o) => o.textContent)).toEqual(["tv", "search", "social"]);
  });
});
