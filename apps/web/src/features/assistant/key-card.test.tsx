/**
 * "Your assistant key" against the mock API (MSW): every state in plain words, and the rule
 * that a key leaves its input only in the body of the one `PUT`.
 *
 * The keys below are test text, not keys: the mock accepts any text of the right length, stores
 * a key with the word "unchecked" in it as not checked, and refuses one with "refused" in it.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { env } from "@/env";

import { KEY_CHARACTERS_MESSAGE, KEY_GATE, KEY_INVALID, KEY_LENGTH_MESSAGE, KEY_NONE, KEY_UNCHECKED, paidTierSentence } from "./copy";
import { AssistantKeyCard } from "./key-card";
import { leaksOf, mount, startMockApi, type RecordedCall } from "./test-harness";

const h = startMockApi();
const API = env.apiBase;
const KEY_PATH = "/v1/tenants/acme/assistant/key";
/** Recognisable test text in the shape of a key. */
const CANARY = "CANARY-not-a-real-key-7f3a91c2e5-Zq9X";
const ANA = "acme:usr_01jaf3a9b8c7d6e5f4g3h2j1k0";

const isPut = (c: RecordedCall) => c.method === "PUT" && c.path.endsWith(KEY_PATH);
const puts = () => h.calls.filter(isPut);

async function card(opts: Parameters<typeof mount>[1] = {}) {
  const mounted = mount(<AssistantKeyCard />, opts);
  const region = await screen.findByRole("region", { name: "Your assistant key" }, { timeout: 4000 });
  await within(region).findByTestId("assistant-key-state");
  return { region, user: userEvent.setup(), ...mounted };
}

const input = (region: HTMLElement) => within(region).getByLabelText<HTMLInputElement>(/Gemini API key/);

describe("Your assistant key: the states", () => {
  it("says what the key is for, who pays, that it needs a paid tier, and that the app works without one", async () => {
    h.state.assistant.model = "gemini-test-model";
    const { region } = await card();
    expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("No key");
    expect(region).toHaveTextContent(KEY_NONE);
    expect(region).toHaveTextContent("The assistant uses your own Gemini API key");
    expect(region).toHaveTextContent("Requests go to Google under your own account, and Google bills you for them.");
    // the model id is the server's, not a second copy in the page
    await waitFor(() => expect(region).toHaveTextContent(paidTierSentence("gemini-test-model")));
    expect(region).toHaveTextContent("The app stores the key sealed and never shows it again.");
    expect(within(region).queryByRole("button", { name: "Remove key" })).toBeNull();
  });

  it("says what the selected project sends to Google, from the project's level", async () => {
    const { region } = await card();
    const line = within(region).getByTestId("assistant-key-data");
    await waitFor(() => expect(line).toHaveTextContent("In Growth now: Summaries."));
    expect(line).toHaveTextContent("Names, the data's schema, metrics, the scorecard, problems and chart captions also go to Google.");
    expect(line).toHaveTextContent("The app never sends rows of data, at any level.");
  });

  it("says what a project sends when its admin chose 'nothing about the data'", async () => {
    h.state.tenancy.projects.set("acme/growth", { ...h.state.tenancy.projects.get("acme/growth")!, assistant_data: "off" });
    const { region } = await card();
    const line = within(region).getByTestId("assistant-key-data");
    await waitFor(() => expect(line).toHaveTextContent("In Growth now: Nothing about the data."));
    expect(line).toHaveTextContent("Only catalog text and the person's own words go to Google.");
  });

  it("leaves the paid-tier sentence out when the server says the model does not need a paid key", async () => {
    h.state.assistant.model = "gemini-free-model";
    h.state.assistant.paidTier = false;
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "unchecked" });
    const { region } = await card();
    // first the fallback model's sentence (the app does not know the model yet), then none
    await waitFor(() => expect(region).not.toHaveTextContent("paid-tier"));
    expect(within(region).getByTestId("assistant-key-note")).toHaveTextContent(KEY_UNCHECKED);
    expect(region).not.toHaveTextContent("gemini-4-neon");
  });

  it("has a password field that is empty, is not filled in by the browser and has no way to show a key", async () => {
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "ok", checked_at: "2026-11-20T09:30:00Z" });
    const { region } = await card();
    const field = input(region);
    expect(field).toHaveAttribute("type", "password");
    expect(field).toHaveAttribute("autocomplete", "off");
    expect(field).toHaveAttribute("spellcheck", "false");
    expect(field).not.toHaveAttribute("name");
    expect(field).not.toHaveAttribute("value");
    expect(field.value).toBe("");
    expect(within(region).queryByRole("button", { name: /show|reveal|copy/i })).toBeNull();
    expect(within(region).queryByRole("checkbox")).toBeNull();
  });

  it("shows an accepted key by its last four characters, its status and when it was checked", async () => {
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "ok", checked_at: "2026-11-20T09:30:00Z" });
    const { region } = await card();
    expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Accepted");
    expect(region).toHaveTextContent("Your key ends in ····x7Qd.");
    expect(region).toHaveTextContent(/Google accepted it on .*2026/);
    expect(within(region).getByRole("button", { name: "Replace key" })).toBeDisabled();
    expect(within(region).getByRole("button", { name: "Remove key" })).toBeEnabled();
  });

  it("says that a stored key was not checked yet, with the paid-tier sentence", async () => {
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "unchecked" });
    const { region } = await card();
    expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Not checked yet");
    expect(region).toHaveTextContent("Your key ends in ····x7Qd.");
    expect(KEY_UNCHECKED).toBe("The key is stored, but the model provider could not check it now. The assistant will try it when you next use it.");
    const note = within(region).getByTestId("assistant-key-note");
    expect(note).toHaveTextContent(KEY_UNCHECKED);
    await waitFor(() => expect(note).toHaveTextContent(paidTierSentence("gemini-4-neon")));
  });

  it("says that a stored key does not work any more and asks for a key again", async () => {
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "invalid", checked_at: "2026-11-20T09:30:00Z" });
    const { region } = await card();
    expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Does not work");
    expect(within(region).getByTestId("assistant-key-note")).toHaveTextContent(KEY_INVALID);
    expect(input(region)).toBeInTheDocument();
  });

  it("takes no key while the assistant is turned off, and still lets the person remove a stored key", async () => {
    h.state.assistant.provider = "off";
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "ok", checked_at: "2026-11-20T09:30:00Z" });
    const { region } = await card();
    expect(await within(region).findByText(KEY_GATE.off)).toBeInTheDocument();
    expect(within(region).queryByLabelText(/Gemini API key/)).toBeNull();
    expect(region).toHaveTextContent("Your key ends in ····x7Qd.");
    expect(within(region).getByRole("button", { name: "Remove key" })).toBeEnabled();
  });

  it("says so when the workspace's data region is not served", async () => {
    h.state.assistant.residencyBlocked.add("acme");
    const { region } = await card();
    expect(await within(region).findByText(KEY_GATE.residency)).toBeInTheDocument();
    expect(within(region).queryByLabelText(/Gemini API key/)).toBeNull();
  });

  it("works when the app cannot read the assistant's state: it still takes a key", async () => {
    h.server.use(http.get(`${API}/v1/assistant`, () => HttpResponse.json({ type: "urn:mapi:error:NOT_FOUND", title: "Not found", status: 404, code: "NOT_FOUND", detail: null, errors: [] }, { status: 404 })));
    const { region, user } = await card();
    expect(region).toHaveTextContent(paidTierSentence("gemini-4-neon"));
    await user.type(input(region), "a-test-key-that-is-long-enough-0001");
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Accepted"));
    expect(region).toHaveTextContent("Your key ends in ····0001.");
  });

  it("turns to the 'turned off' state when the server takes no key (503), without the server's raw reason", async () => {
    h.server.use(http.get(`${API}/v1/assistant`, () => HttpResponse.json({ type: "urn:mapi:error:NOT_FOUND", title: "Not found", status: 404, code: "NOT_FOUND", detail: null, errors: [] }, { status: 404 })));
    h.state.assistant.provider = "off";
    const { region, user } = await card();
    await user.type(input(region), "a-test-key-that-is-long-enough-0002");
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    expect(await within(region).findByText(KEY_GATE.off)).toBeInTheDocument();
    expect(within(region).queryByLabelText(/Gemini API key/)).toBeNull();
    expect(within(region).queryByText("off")).toBeNull();
    expect(region).not.toHaveTextContent(/reason/i);
  });
});

describe("Your assistant key: a key leaves the input only in the body of the PUT", () => {
  it("sends the key once, clears the field, and keeps it in no store, cache, URL, log or other request", async () => {
    const view = await card();
    const { region, user } = view;
    const field = input(region);
    await user.type(field, CANARY);
    // while it is typed, the key is in the field and nowhere else (the field's value is not an attribute)
    expect(field.value).toBe(CANARY);
    expect(leaksOf(CANARY, h, view).filter((w) => !w.startsWith("the value of <input"))).toEqual([]);

    await user.click(within(region).getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Accepted"));
    expect(region).toHaveTextContent("Your key ends in ····Zq9X.");

    expect(puts()).toHaveLength(1);
    await waitFor(() => expect(puts()[0]?.body).toEqual({ key: CANARY }));
    expect(puts()[0]?.headers).not.toContain("idempotency-key");
    expect(field.value).toBe("");
    expect(leaksOf(CANARY, h, view, isPut)).toEqual([]);
    // the answer is the hint, the status and a time: the cached view holds nothing else
    expect(view.queryClient.getQueryData(["tenants", "acme", "assistant", "key"])).toEqual({ hint: "Zq9X", status: "ok", checked_at: expect.any(String) as string });
    // the app read the assistant's state again after the key changed
    await waitFor(() => expect(h.calls.filter((c) => c.method === "GET" && c.path.endsWith("/v1/assistant")).length).toBeGreaterThanOrEqual(2));
    expect(leaksOf(CANARY, h, view, isPut)).toEqual([]);
  });

  it("clears the field and keeps nothing when Google refuses the key, and says so with the shared notice", async () => {
    const refused = `${CANARY}-refused`;
    const view = await card();
    const { region, user } = view;
    await user.type(input(region), refused);
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    const alert = await within(region).findByRole("alert");
    expect(alert).toHaveTextContent("Google did not accept your API key");
    expect(alert).toHaveTextContent("Copy a key from Google AI Studio, then enter it in Settings.");
    expect(input(region).value).toBe("");
    expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("No key");
    expect(h.state.assistant.keys.size).toBe(0);
    expect(leaksOf(CANARY, h, view, isPut)).toEqual([]);
  });

  it("stores a key the provider could not check, with the words for that", async () => {
    const view = await card();
    const { region, user } = view;
    await user.type(input(region), `${CANARY}-unchecked-K4t2`);
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Not checked yet"));
    expect(within(region).getByTestId("assistant-key-note")).toHaveTextContent(KEY_UNCHECKED);
    expect(region).toHaveTextContent("Your key ends in ····K4t2.");
    expect(leaksOf(CANARY, h, view, isPut)).toEqual([]);
  });

  it("sends nothing for text that cannot be a key, clears the field and says what is wrong in fixed words", async () => {
    const view = await card();
    const { region, user } = view;
    await user.type(input(region), "CANARY-short");
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    expect(await within(region).findByText(KEY_LENGTH_MESSAGE)).toBeInTheDocument();
    expect(input(region).value).toBe("");
    await user.type(input(region), `${CANARY} with a space`);
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    expect(await within(region).findByText(KEY_CHARACTERS_MESSAGE)).toBeInTheDocument();
    expect(input(region).value).toBe("");
    expect(puts()).toHaveLength(0);
    expect(leaksOf("CANARY", h, view)).toEqual([]);
  });

  it("sends the key when the person presses Enter, and never puts it in the URL", async () => {
    const view = await card();
    const { region, user } = view;
    await user.type(input(region), `${CANARY}{Enter}`);
    await waitFor(() => expect(puts()).toHaveLength(1));
    await waitFor(() => expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Accepted"));
    expect(window.location.href).not.toContain("CANARY");
    expect(leaksOf(CANARY, h, view, isPut)).toEqual([]);
  });

  it("clears what was typed when the card goes away", async () => {
    const view = await card();
    const field = input(view.region);
    await view.user.type(field, CANARY);
    expect(field.value).toBe(CANARY);
    view.unmount();
    expect(field.value).toBe("");
    expect(puts()).toHaveLength(0);
    expect(leaksOf(CANARY, h, view)).toEqual([]);
  });

  it("clears what was typed when the request fails", async () => {
    h.server.use(http.put(`${API}${KEY_PATH}`, () => HttpResponse.json({ type: "urn:mapi:error:RATE_LIMITED", title: "Too many requests", status: 429, code: "RATE_LIMITED", detail: "You sent too many API keys in a short time. Wait a minute and try again.", errors: [] }, { status: 429, headers: { "Retry-After": "30" } })));
    const view = await card();
    const { region, user } = view;
    await user.type(input(region), CANARY);
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    expect(await within(region).findByRole("alert")).toHaveTextContent("Too many requests");
    expect(input(region).value).toBe("");
    expect(leaksOf(CANARY, h, view, isPut)).toEqual([]);
  });
});

describe("Your assistant key: replace and remove", () => {
  it("replaces the stored key with a new one", async () => {
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "ok", checked_at: "2026-11-20T09:30:00Z" });
    const view = await card();
    const { region, user } = view;
    await user.type(input(region), CANARY);
    await user.click(within(region).getByRole("button", { name: "Replace key" }));
    await waitFor(() => expect(region).toHaveTextContent("Your key ends in ····Zq9X."));
    expect(region).not.toHaveTextContent("x7Qd");
    expect(leaksOf(CANARY, h, view, isPut)).toEqual([]);
  });

  it("removes the key only after the app's own confirmation dialog", async () => {
    const confirm = vi.spyOn(window, "confirm");
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "ok", checked_at: "2026-11-20T09:30:00Z" });
    const { region, user } = await card();
    await user.click(within(region).getByRole("button", { name: "Remove key" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove your key?" });
    expect(dialog).toHaveTextContent("ends in ····x7Qd");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Remove your key?" })).toBeNull());
    expect(h.calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
    expect(h.state.assistant.keys.size).toBe(1);

    await user.click(within(region).getByRole("button", { name: "Remove key" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Remove your key?" })).getByRole("button", { name: "Remove key" }));
    await waitFor(() => expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("No key"));
    expect(h.calls.filter((c) => c.method === "DELETE" && c.path.endsWith(KEY_PATH))).toHaveLength(1);
    expect(h.state.assistant.keys.size).toBe(0);
    expect(confirm).not.toHaveBeenCalled();
    confirm.mockRestore();
  });
});

describe("Your assistant key: who has it", () => {
  it("gives a viewer the same card, and the viewer's key is the viewer's own", async () => {
    h.state.assistant.keys.set(ANA, { hint: "x7Qd", status: "ok", checked_at: "2026-11-20T09:30:00Z" });
    const view = await card({ persona: "vic" });
    const { region, user } = view;
    expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("No key");
    await user.type(input(region), CANARY);
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Accepted"));
    expect(h.state.assistant.keys.get(ANA)?.hint).toBe("x7Qd");
    expect(h.state.assistant.keys.size).toBe(2);
  });

  it("gives a member of a project that is locked to Guided mode the same card", async () => {
    const { region, user } = await card({ persona: "rui", locked: true });
    await user.type(input(region), CANARY);
    await user.click(within(region).getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(within(region).getByTestId("assistant-key-state")).toHaveTextContent("Accepted"));
  });
});
