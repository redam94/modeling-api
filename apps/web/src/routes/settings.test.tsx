/**
 * The Settings page against the mock API (MSW), for what v0.24 added to it: "Your assistant
 * key" for every member, and what the assistant may send about the project, which a project
 * admin chooses and every other member reads. One test keeps the Guided lock as it was.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DATA_SENTENCE } from "@/features/assistant/copy";
import { mount, startMockApi } from "@/features/assistant/test-harness";

import { SettingsPage } from "./settings";

const h = startMockApi();

const PROJECT_PATH = "/v1/tenants/acme/projects/growth";
const patches = () => h.calls.filter((c) => c.method === "PATCH" && c.path.endsWith(PROJECT_PATH));

async function page(opts: Parameters<typeof mount>[1] = {}) {
  const mounted = mount(<SettingsPage />, opts);
  await screen.findByRole("heading", { name: "Settings", level: 1 }, { timeout: 4000 });
  return { user: userEvent.setup(), ...mounted };
}

const keyCard = () => screen.findByRole("region", { name: "Your assistant key" }, { timeout: 4000 });
const dataCard = () => screen.findByRole("region", { name: "What the assistant can send about Growth" }, { timeout: 4000 });

describe("Settings: your assistant key", () => {
  it("shows the key card to a project admin, beside the tips", async () => {
    await page();
    const card = await keyCard();
    expect(await within(card).findByTestId("assistant-key-state")).toHaveTextContent("No key");
    expect(screen.getByRole("heading", { name: "Tips and tours" })).toBeInTheDocument();
  });

  it("shows the key card to a viewer", async () => {
    await page({ persona: "vic" });
    expect(await within(await keyCard()).findByLabelText("Gemini API key")).toBeInTheDocument();
  });

  it("shows the key card to a member of a project that is locked to Guided mode", async () => {
    await page({ persona: "rui", locked: true });
    expect(await screen.findByText("A project admin locked this project to Guided mode.")).toBeInTheDocument();
    expect(await within(await keyCard()).findByLabelText("Gemini API key")).toBeInTheDocument();
  });

  it("never shows the page or asks for a key for a client user (the portal has its own router)", async () => {
    mount(<SettingsPage />, { persona: "cleo" });
    await waitFor(() => expect(h.calls.some((c) => c.path.endsWith("/v1/me"))).toBe(true));
    await new Promise((r) => setTimeout(r, 300));
    expect(screen.queryByRole("region", { name: "Your assistant key" })).toBeNull();
    expect(h.calls.filter((c) => c.path.includes("/assistant"))).toEqual([]);
  });
});

describe("Settings: what the assistant may send about the project", () => {
  it("offers a project admin the three levels, each with what goes to Google", async () => {
    await page();
    const card = await dataCard();
    for (const [name, sentence] of [
      ["Nothing about the data", DATA_SENTENCE.off],
      ["Summaries", DATA_SENTENCE.summaries],
      ["Details", DATA_SENTENCE.details],
    ] as const) {
      const radio = within(card).getByRole("radio", { name });
      expect(radio).toHaveAccessibleDescription(sentence);
    }
    expect(DATA_SENTENCE.off).toContain("Only catalog text and the person's own words go to Google.");
    expect(DATA_SENTENCE.summaries).toBe("Names, the data's schema, metrics, the scorecard, problems and chart captions also go to Google.");
    expect(DATA_SENTENCE.details).toContain("column profiles, the end of a run log and spec text");
    expect(card).toHaveTextContent("The app never sends rows of data, at any level.");
  });

  it("shows the server's default while no admin has chosen, and saves the admin's choice", async () => {
    const { user } = await page();
    const card = await dataCard();
    // the mock's default is "summaries": the web shows what GET /v1/assistant reports
    await waitFor(() => expect(within(card).getByTestId("assistant-data-default")).toHaveTextContent("the default of this server applies: Summaries."));
    // nothing is chosen yet: no option is checked, so one choice stores any level, the default's too
    for (const radio of within(card).getAllByRole("radio")) expect(radio).not.toBeChecked();

    await user.click(within(card).getByRole("radio", { name: "Summaries" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    await waitFor(() => expect(patches()[0]?.body).toEqual({ assistant_data: "summaries" }));
    await waitFor(() => expect(within(card).getByRole("radio", { name: "Summaries" })).toBeChecked());
    await waitFor(() => expect(within(card).queryByTestId("assistant-data-default")).toBeNull());
    expect(h.state.tenancy.projects.get("acme/growth")?.assistant_data).toBe("summaries");

    await user.click(within(card).getByRole("radio", { name: "Details" }));
    await waitFor(() => expect(patches()).toHaveLength(2));
    await waitFor(() => expect(patches()[1]?.body).toEqual({ assistant_data: "details" }));
    await waitFor(() => expect(within(card).getByRole("radio", { name: "Details" })).toBeChecked());
  });

  it("shows another default when the server has another one", async () => {
    h.state.assistant.dataDefault = "off";
    await page();
    const card = await dataCard();
    await waitFor(() => expect(within(card).getByTestId("assistant-data-default")).toHaveTextContent("the default of this server applies: Nothing about the data."));
    expect(within(card).getByRole("radio", { name: "Nothing about the data" })).not.toBeChecked();
  });

  it("shows a viewer the level that applies, with no way to change it", async () => {
    h.state.tenancy.projects.set("acme/growth", { ...h.state.tenancy.projects.get("acme/growth")!, assistant_data: "details" });
    await page({ persona: "vic" });
    const card = await dataCard();
    const readonly = await within(card).findByTestId("assistant-data-readonly");
    await waitFor(() => expect(readonly).toHaveTextContent("Details"));
    expect(readonly).toHaveTextContent(DATA_SENTENCE.details);
    expect(readonly).toHaveTextContent("Only a project admin can change this.");
    expect(within(card).queryByRole("radio")).toBeNull();
    expect(patches()).toHaveLength(0);
  });

  it("shows a member below admin of a Guided-locked project the level, read-only", async () => {
    await page({ persona: "rui", locked: true });
    const card = await dataCard();
    const readonly = await within(card).findByTestId("assistant-data-readonly");
    await waitFor(() => expect(readonly).toHaveTextContent("Summaries"));
    expect(within(card).queryByRole("radio")).toBeNull();
  });
});

describe("Settings: the Guided lock is as it was", () => {
  it("lets a project admin lock the project to Guided mode with the same request", async () => {
    const { user } = await page();
    await user.click(await screen.findByRole("switch", { name: "Lock Growth to Guided mode" }));
    await waitFor(() => expect(patches()).toHaveLength(1));
    await waitFor(() => expect(patches()[0]?.body).toEqual({ guided_locked: true }));
  });

  it("gives a member below admin no lock switch", async () => {
    await page({ persona: "rui" });
    await keyCard();
    expect(screen.queryByRole("switch", { name: /Lock .* to Guided mode/ })).toBeNull();
  });
});
