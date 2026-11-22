/**
 * v0.24 on the MSW mock (`src/mocks/assistant.ts`): the assistant's panel on signed-in pages.
 *
 * The mock keeps a person's key (its last four characters and a status) in the memory of the
 * page, so a test that needs a key adds it in Settings and then changes the page without a
 * reload: a reload forgets it. The mock's "model" answers with fixed text per page kind; a
 * question with the word "fit" in it gets a proposal to fit, and a question with
 * `mock:timeout` in it is not answered (see `TURN_WORDS` in the mock).
 *
 * The rules under test: the panel works on typed ids of the page, an answer never starts
 * anything, a confirmed proposal calls the existing route one time with its key, and a share
 * link loads nothing of the assistant. Every test ends without a CSP violation (the panel is
 * a lazy chunk of the production build).
 */
import { expect, test, type Locator, type Page, type Request } from "@playwright/test";

const MODEL_ID = "mdl_01jaf3c1d2e3f4g5h6j7k8m9n0";
const MODEL_VERSION = `/models/${MODEL_ID}/versions/1`;
const SHARE_TOKEN = `mpd_${"k7m2q9x4".repeat(5)}`;

async function as(page: Page, persona: "ana" | "signed-out") {
  await page.addInitScript((p) => {
    if (window.top !== window || sessionStorage.getItem("mapi.test.persona")) return;
    localStorage.setItem("mapi.mock.session", p);
    localStorage.setItem("mapi.noTour", "1");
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

const panel = (page: Page) => page.getByRole("dialog", { name: "Assistant" });
const launcher = (page: Page) => page.getByRole("button", { name: "Assistant", exact: true });
const turns = (requests: Request[]) => requests.filter((r) => r.method() === "POST" && new URL(r.url()).pathname.endsWith("/v1/assistant/turns"));
/** Requests that change something: not a read, not a turn, and not the mock's sign-in. */
const writes = (requests: Request[]) =>
  requests.filter((r) => {
    const path = new URL(r.url()).pathname;
    return r.method() !== "GET" && /\/v1\//.test(path) && !path.endsWith("/v1/assistant/turns") && !path.endsWith("/assistant/key") && !path.endsWith("/report-narrative");
  });

/**
 * Add a key in Settings (the mock accepts it), then open the model version in the same page:
 * a history entry and `popstate`, which the app's router follows without a reload.
 */
async function withKeyOnModelVersion(page: Page) {
  await page.goto("/settings");
  const card = page.getByRole("region", { name: "Your assistant key" });
  await card.getByLabel("Gemini API key").fill("a-test-key-that-the-mock-accepts-Ab12");
  await card.getByRole("button", { name: "Save key" }).click();
  await expect(card.getByTestId("assistant-key-state")).toHaveText("Accepted");
  await page.evaluate((path) => {
    window.history.pushState({}, "", path);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, MODEL_VERSION);
  await expect(page).toHaveURL(new RegExp(`${MODEL_VERSION}$`));
  await expect(page.getByRole("link", { name: "Explore" })).toBeVisible();
}

test("Explain on a model, with a key: typed ids go out, and the answer is the app's own glossary and links", async ({ page }) => {
  await as(page, "ana");
  const requests: Request[] = [];
  page.on("request", (r) => requests.push(r));
  await withKeyOnModelVersion(page);

  await launcher(page).click();
  await expect(panel(page)).toBeVisible();
  await expect(panel(page).getByTestId("assistant-context")).toContainText("About: the model eu-geo-mmm, version 1");
  // focus is in the panel, and the page behind it stays usable
  await expect(panel(page).getByRole("tab", { name: "Explain" })).toBeFocused();
  await expect(page.getByRole("link", { name: "Explore" })).toBeVisible();

  await panel(page).getByRole("button", { name: "Can I trust this model?" }).click();
  const answer = panel(page).getByTestId("assistant-explanation");
  await expect(answer).toContainText("This model passed its checks, so you can plan with its results.");
  expect(turns(requests)).toHaveLength(1);
  expect(turns(requests)[0]!.postDataJSON()).toEqual({ task: "explain", context: { kind: "model", id: MODEL_ID, version: 1 }, messages: [{ role: "user", text: "Can I trust this model?" }] });

  await answer.getByRole("button", { name: "What does R-hat mean?" }).click();
  await expect(answer.getByRole("note")).toContainText("A comparison of the chains of the fit with each other.");
  await expect(answer.getByRole("link", { name: "Open the Model Explorer" })).toHaveAttribute("href", `${MODEL_VERSION}/explore`);
  // nothing was started by the answer
  expect(writes(requests)).toEqual([]);

  // Escape closes the panel, and focus goes back to its button
  await page.keyboard.press("Escape");
  await expect(panel(page)).toBeHidden();
  await expect(launcher(page)).toBeFocused();
});

test("Explain on a model, with no key: the panel says so and shows the app's own explanation", async ({ page }) => {
  await as(page, "ana");
  const requests: Request[] = [];
  page.on("request", (r) => requests.push(r));
  await page.goto(MODEL_VERSION);
  await launcher(page).click();

  const notice = panel(page).getByTestId("assistant-unavailable-no_key");
  await expect(notice).toContainText("You have not added a Gemini API key yet. With a key, the assistant answers here. The app's own explanation is below.");
  await expect(notice.getByRole("link", { name: "Add your key in Settings" })).toHaveAttribute("href", "/settings#assistant-key");
  const own = panel(page).getByTestId("own-way-model");
  await expect(own).toContainText("1 check of this model did not pass");
  await expect(own.getByRole("link", { name: "Open the scorecard" })).toHaveAttribute("href", MODEL_VERSION);

  // the other tasks have their own way too, one click away
  await panel(page).getByRole("tab", { name: "Choose a model" }).click();
  await expect(panel(page).getByRole("link", { name: "Open Help me choose" })).toHaveAttribute("href", "/choose");
  await panel(page).getByRole("tab", { name: "Set up an analysis" }).click();
  await expect(panel(page).getByRole("link", { name: "Start in Guided" })).toHaveAttribute("href", "/guided");
  await panel(page).getByRole("tab", { name: "Write a report" }).click();
  await panel(page).getByRole("button", { name: "Open the words of the report" }).click();
  await expect(page.getByTestId("export-report-dialog").getByTestId("report-words")).toContainText("This report shows the results of eu-geo-mmm, version 1.");

  // no question was sent, and the panel has no field for a key
  expect(turns(requests)).toEqual([]);
  await expect(panel(page).locator("input")).toHaveCount(0);
});

test("a proposal is confirmed one time, and its run is linked and followed", async ({ page }) => {
  await as(page, "ana");
  const requests: Request[] = [];
  page.on("request", (r) => requests.push(r));
  await withKeyOnModelVersion(page);
  await launcher(page).click();

  await panel(page).getByLabel("Your question").fill("Should I fit again?");
  await panel(page).getByRole("button", { name: "Send" }).click();
  const card = panel(page).getByTestId("proposal-card");
  await expect(card.getByRole("heading")).toHaveText("Fit the model");
  await expect(card.getByTestId("proposal-target")).toHaveText("eu-geo-mmm, revision 2");
  await expect(card).toContainText("Nothing starts until you select Start.");
  // the proposal is on the page, and nothing ran
  expect(writes(requests)).toEqual([]);

  await card.getByRole("button", { name: "Start" }).click();
  const outcome = card.getByTestId("proposal-outcome");
  await expect(outcome).toContainText("The run started.");
  await expect(outcome.getByRole("link", { name: "Open the run" })).toHaveAttribute("href", /^\/runs\/run_/);
  await expect(card.getByRole("button", { name: "Start" })).toHaveCount(0);

  const started = writes(requests);
  expect(started.map((r) => `${r.method()} ${new URL(r.url()).pathname.replace(/^.*\/v1\//, "/v1/")}`)).toEqual(["POST /v1/runs"]);
  expect(started[0]!.headers()["idempotency-key"]).toMatch(/^asst-prp_[0-9a-z]{26}$/);
  expect(started[0]!.postDataJSON()).toMatchObject({ kind: "fit", revision: 2 });

  // the finish notice follows the run like any other run that the app starts
  const tracked = await page.evaluate(() => {
    let found = "";
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i) ?? "";
      if (key.startsWith("mapi.tracked-runs.v1:")) found += localStorage.getItem(key) ?? "";
    }
    return found;
  });
  expect(tracked).toContain("run_");
  await outcome.getByRole("link", { name: "Open the run" }).click();
  await expect(page).toHaveURL(/\/runs\/run_/);
  // the panel stays open beside the run's page, and now looks at the run
  await expect(panel(page).getByTestId("assistant-context")).toContainText("About: the run");
});

test("set up an analysis: the plan and the card can be read in the panel at its usual width, and every tab is in view", async ({ page }) => {
  // On a real server the labels are the template's questions, a sentence each. In a list of
  // two columns they took all of the width, and each value was one letter per line.
  await as(page, "ana");
  await withKeyOnModelVersion(page);
  await launcher(page).click();
  const box = await panel(page).boundingBox();
  expect(box?.width).toBeLessThanOrEqual(440);
  // the four tasks fit the panel: no tab is cut off
  for (const name of ["Explain", "Choose a model", "Set up an analysis", "Write a report"]) {
    const tab = await panel(page).getByRole("tab", { name }).boundingBox();
    expect(tab && box && tab.x >= box.x && tab.x + tab.width <= box.x + box.width, `the tab ${name} is inside the panel`).toBe(true);
  }
  await panel(page).getByRole("tab", { name: "Set up an analysis" }).click();
  await panel(page).getByLabel("Your question").fill("Set up a marketing mix analysis of my data.");
  await panel(page).getByRole("button", { name: "Send" }).click();
  const narrowest = (list: Locator) => list.locator("dd").evaluateAll((dds) => Math.round(Math.min(...dds.map((dd) => dd.getBoundingClientRect().width))));
  const plan = panel(page).getByTestId("assistant-setup-answers");
  await expect(plan).toBeVisible();
  expect(await narrowest(plan), "the narrowest value of the plan, in px").toBeGreaterThanOrEqual(200);
  const settings = panel(page).getByTestId("proposal-settings");
  await expect(settings).toBeVisible();
  expect(await narrowest(settings), "the narrowest value of the card, in px").toBeGreaterThanOrEqual(200);
});

test("the assistant could not answer: the reason, one more try, and the app's own way", async ({ page }) => {
  await as(page, "ana");
  await withKeyOnModelVersion(page);
  await launcher(page).click();
  await panel(page).getByLabel("Your question").fill("Can I trust this model? mock:timeout");
  await panel(page).getByRole("button", { name: "Send" }).click();
  await expect(panel(page).getByTestId("assistant-stop-timeout")).toContainText("The AI model did not answer in time. You can ask again. The app's own explanation is below.");
  await expect(panel(page).getByTestId("own-way-model")).toBeVisible();
  await expect(panel(page).getByRole("button", { name: "Ask again" })).toBeVisible();
});

test("a share link loads nothing of the assistant", async ({ page }) => {
  await as(page, "signed-out");
  const scripts: string[] = [];
  page.on("request", (r) => {
    if (r.resourceType() === "script") scripts.push(new URL(r.url()).pathname);
  });
  const api: string[] = [];
  page.on("request", (r) => {
    if (/\/v1\//.test(r.url())) api.push(new URL(r.url()).pathname);
  });
  await page.goto(`/s#${SHARE_TOKEN}`);
  await expect(page.getByRole("heading", { level: 1, name: "Weekly media readout" })).toBeVisible();
  await expect(launcher(page)).toHaveCount(0);
  await expect(panel(page)).toHaveCount(0);
  // no chunk of the assistant, and no request to its routes
  expect(scripts.filter((s) => /assistant/i.test(s))).toEqual([]);
  expect(api.filter((p) => /\/assistant(\/|$)/.test(p))).toEqual([]);
  expect(await page.evaluate(() => localStorage.getItem("mapi.assistant"))).toBeNull();
});
