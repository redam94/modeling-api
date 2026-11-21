/**
 * v0.24 on the MSW mock (`src/mocks/assistant.ts`): "Your assistant key" in Settings and what
 * the assistant may send about a project.
 *
 * The mock keeps the last four characters of a key, a status and a time, in the memory of the
 * page: a reload forgets it. It stores a key with the word "unchecked" in it as not checked
 * and refuses one with "refused" in it. The keys below are test text, not keys.
 *
 * The rule under test: a key leaves its field only in the body of the one `PUT`. Every test
 * ends without a CSP violation (the cards are a lazy chunk of the production build).
 */
import { expect, test, type Page, type Request } from "@playwright/test";

const CANARY = "CANARY-not-a-real-key-7f3a91c2e5-Zq9X";

async function as(page: Page, persona: "ana" | "rui" | "vic" | "cleo") {
  await page.addInitScript((p) => {
    if (window.top !== window || sessionStorage.getItem("mapi.test.persona")) return;
    localStorage.setItem("mapi.mock.session", p);
    sessionStorage.setItem("mapi.test.persona", "1");
  }, persona);
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (err) => {
    throw err;
  });
  await page.addInitScript(() => {
    const w = window as unknown as { __csp: string[] };
    w.__csp = [];
    document.addEventListener("securitypolicyviolation", (e) => w.__csp.push(`${e.violatedDirective} ${e.blockedURI}`));
  });
});

test.afterEach(async ({ page }) => {
  const violations = await page.evaluate(() => (window as unknown as { __csp?: string[] }).__csp ?? []);
  expect(violations).toEqual([]);
});

const keyCard = (page: Page) => page.getByRole("region", { name: "Your assistant key" });

test("Settings: add your key, see only its last four characters, then remove it", async ({ page }) => {
  const requests: Request[] = [];
  const consoleText: string[] = [];
  page.on("request", (r) => requests.push(r));
  page.on("console", (m) => consoleText.push(m.text()));

  await page.goto("/settings");
  const card = keyCard(page);
  await expect(card.getByTestId("assistant-key-state")).toHaveText("No key");
  await expect(card).toContainText("Requests go to Google under your own account, and Google bills you for them.");
  await expect(card).toContainText("works only with a paid-tier Gemini API key");
  await expect(card).toContainText("gemini-4-neon");

  const field = card.getByLabel("Gemini API key");
  await expect(field).toHaveAttribute("type", "password");
  await expect(field).toHaveAttribute("autocomplete", "off");
  await expect(card.getByRole("button", { name: "Save key" })).toBeDisabled();
  await field.fill(CANARY);
  await card.getByRole("button", { name: "Save key" }).click();

  await expect(card.getByTestId("assistant-key-state")).toHaveText("Accepted");
  await expect(card).toContainText("Your key ends in ····Zq9X.");
  await expect(card.getByLabel("Gemini API key")).toHaveValue("");

  // the key went out one time, in the body of the PUT, and is nowhere else
  const carrying = requests.filter((r) => `${r.url()} ${JSON.stringify(r.headers())} ${r.postData() ?? ""}`.includes(CANARY));
  expect(carrying.map((r) => `${r.method()} ${new URL(r.url()).pathname}`)).toEqual(["PUT /v1/tenants/acme/assistant/key"]);
  expect(carrying[0]?.url()).not.toContain(CANARY);
  expect(JSON.stringify(carrying[0]?.headers())).not.toContain(CANARY);
  expect(await page.content()).not.toContain(CANARY);
  expect(page.url()).not.toContain(CANARY);
  const stored = await page.evaluate(() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage), document.cookie]));
  expect(stored).not.toContain(CANARY);
  expect(consoleText.join("\n")).not.toContain(CANARY);

  // remove asks first, in the app's own dialog
  await card.getByRole("button", { name: "Remove key" }).click();
  const confirm = page.getByRole("dialog", { name: "Remove your key?" });
  await expect(confirm).toContainText("ends in ····Zq9X");
  await confirm.getByRole("button", { name: "Cancel" }).click();
  await expect(card.getByTestId("assistant-key-state")).toHaveText("Accepted");
  await card.getByRole("button", { name: "Remove key" }).click();
  await page.getByRole("dialog", { name: "Remove your key?" }).getByRole("button", { name: "Remove key" }).click();
  await expect(card.getByTestId("assistant-key-state")).toHaveText("No key");
});

test("Settings: a key that could not be checked, a refused key, and a replaced key", async ({ page }) => {
  await page.goto("/settings");
  const card = keyCard(page);
  await expect(card.getByTestId("assistant-key-state")).toHaveText("No key");

  await card.getByLabel("Gemini API key").fill("a-test-key-the-mock-leaves-unchecked-K4t2");
  await card.getByRole("button", { name: "Save key" }).click();
  await expect(card.getByTestId("assistant-key-state")).toHaveText("Not checked yet");
  await expect(card.getByTestId("assistant-key-note")).toContainText("The key is stored, but the model provider could not check it now. The assistant will try it when you next use it.");
  await expect(card.getByTestId("assistant-key-note")).toContainText("works only with a paid-tier Gemini API key");

  // Google refuses the next one: the stored key stays, and the field is empty again
  await card.getByLabel("Gemini API key").fill("a-test-key-the-mock-says-is-refused-0000");
  await card.getByRole("button", { name: "Replace key" }).click();
  await expect(card.getByRole("alert")).toContainText("Google did not accept your API key");
  await expect(card.getByLabel("Gemini API key")).toHaveValue("");
  await expect(card).toContainText("Your key ends in ····K4t2.");

  await card.getByLabel("Gemini API key").fill("a-test-key-that-the-mock-accepts-Ab12");
  await card.getByRole("button", { name: "Replace key" }).click();
  await expect(card.getByTestId("assistant-key-state")).toHaveText("Accepted");
  await expect(card).toContainText("Your key ends in ····Ab12.");

  // text that cannot be a key is not sent
  await card.getByLabel("Gemini API key").fill("too short");
  await card.getByRole("button", { name: "Replace key" }).click();
  await expect(card).toContainText("An API key has between 20 and 256 characters.");
});

test("Settings: a project admin chooses what the assistant may send about the project", async ({ page }) => {
  await page.goto("/settings");
  const card = page.getByRole("region", { name: "What the assistant can send about Growth" });
  await expect(card.getByTestId("assistant-data-default")).toContainText("the default of this server applies: Summaries.");
  // no admin has chosen: no option is checked, and the note names the level that applies
  await expect(card.getByRole("radio", { name: "Summaries" })).not.toBeChecked();
  await expect(card).toContainText("The app never sends rows of data, at any level.");
  await expect(card).toContainText("Only catalog text and the person's own words go to Google.");

  await card.getByRole("radio", { name: "Details" }).check();
  await expect(card.getByRole("radio", { name: "Details" })).toBeChecked();
  await expect(card.getByTestId("assistant-data-default")).toHaveCount(0);
  await card.getByRole("radio", { name: "Nothing about the data" }).check();
  await expect(card.getByRole("radio", { name: "Nothing about the data" })).toBeChecked();
});

test("Settings: a viewer has the key card and reads the project's level", async ({ page }) => {
  await as(page, "vic");
  await page.goto("/settings");
  await expect(keyCard(page).getByLabel("Gemini API key")).toBeVisible();
  const card = page.getByRole("region", { name: "What the assistant can send about Growth" });
  await expect(card.getByTestId("assistant-data-readonly")).toContainText("Summaries");
  await expect(card.getByTestId("assistant-data-readonly")).toContainText("Only a project admin can change this.");
  await expect(card.getByRole("radio")).toHaveCount(0);
});

test("the client portal has no assistant key and asks for none", async ({ page }) => {
  const asked: string[] = [];
  page.on("request", (r) => {
    if (new URL(r.url()).pathname.includes("/assistant")) asked.push(r.url());
  });
  await as(page, "cleo");
  await page.goto("/settings");
  // the portal has its own router: whatever it shows for this address, it is not the Settings page
  await page.waitForLoadState("networkidle");
  await expect(page.locator("#root")).not.toBeEmpty();
  await expect(page.getByRole("region", { name: "Your assistant key" })).toHaveCount(0);
  await expect(page.getByText("Your assistant key")).toHaveCount(0);
  expect(asked).toEqual([]);
});
