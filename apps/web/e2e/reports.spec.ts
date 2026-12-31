/**
 * v0.23 report export on the MSW mock (`src/mocks/reports.ts`): the Export report dialog from
 * the Model Explorer (choice, the wait for the file, the download) and the Report templates
 * page (the list, the result of a check, an upload and a delete behind a confirmation).
 *
 * v0.24: the words of the report in the dialog (the template's by default; the plan step to
 * change them; the assistant's once the person added a key in Settings).
 *
 * The mock's report run is `running` for one read and then `ready`; an uploaded template is
 * `checking` for two reads. Every test ends without a CSP violation: the dialog and the page
 * are lazy chunks of the production build.
 */
import { expect, test } from "@playwright/test";

const MMM = "mdl_01jaf3c1d2e3f4g5h6j7k8m9n0";
const PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation";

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

test("Model Explorer: export the report as a PowerPoint file and download it", async ({ page }) => {
  await page.goto(`/models/${MMM}/versions/1/explore`);
  await page.getByRole("button", { name: "Export report" }).click();
  const dialog = page.getByRole("dialog", { name: "Export report" });
  await expect(dialog.getByRole("radio", { name: "PowerPoint" })).toBeChecked();
  await expect(dialog.getByRole("radio", { name: /^Light/ })).toBeChecked();
  // a ready template of the project can be picked; a refused one cannot
  await expect(dialog.getByRole("radio", { name: /Brand deck/ })).toBeEnabled();
  await expect(dialog.getByRole("radio", { name: /Old deck/ })).toBeDisabled();
  // a PDF template is not offered for a PowerPoint file
  await expect(dialog.getByRole("radio", { name: /Letterhead/ })).toHaveCount(0);

  await dialog.getByRole("radio", { name: /^Midnight/ }).check();
  await dialog.getByRole("button", { name: "Export report" }).click();
  const button = dialog.getByRole("button", { name: "Download the PowerPoint file" });
  await expect(button).toBeVisible({ timeout: 20_000 });
  await expect(dialog.getByText("The report is ready.")).toBeVisible();

  const download = page.waitForEvent("download");
  await button.click();
  expect((await download).suggestedFilename()).toBe("eu-geo-mmm-v1-report.pptx");
});

test("Export report: a PDF with a template of the project, then the templates page", async ({ page }) => {
  await page.goto(`/models/${MMM}/versions/1/explore`);
  await page.getByRole("button", { name: "Export report" }).click();
  const dialog = page.getByRole("dialog", { name: "Export report" });
  await dialog.getByRole("radio", { name: "PDF" }).check();
  await dialog.getByRole("radio", { name: /Letterhead/ }).check();
  await dialog.getByRole("button", { name: "Export report" }).click();
  await expect(dialog.getByRole("button", { name: "Download the PDF file" })).toBeVisible({ timeout: 20_000 });

  await dialog.getByRole("button", { name: "Export a different report" }).click();
  await dialog.getByRole("link", { name: "Manage report templates" }).click();
  await expect(page).toHaveURL(/\/library\/report-templates$/);
  await expect(page.getByRole("heading", { name: "Report templates", level: 1 })).toBeVisible();
});

test("Report templates: the list, a refused file in plain words, an upload and a delete", async ({ page }) => {
  await page.goto("/library/report-templates");
  await expect(page.getByRole("heading", { name: "Report templates", level: 1 })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Light" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Midnight" })).toBeVisible();

  const refused = page.locator("li", { has: page.getByRole("heading", { name: "Old deck" }) });
  await expect(refused.getByTestId("template-state")).toHaveText("Refused");
  await expect(refused.getByRole("list", { name: "Problems" }).getByRole("listitem")).toHaveCount(2);
  await expect(refused).toContainText("The file holds macros.");

  const brand = page.locator("li", { has: page.getByRole("heading", { name: "Brand deck" }) });
  await expect(brand.getByRole("list", { name: "Layouts" }).getByRole("listitem")).toHaveCount(4);
  const sample = page.waitForEvent("download");
  await brand.getByRole("button", { name: "Download sample report" }).click();
  expect((await sample).suggestedFilename()).toBe("Brand-deck-sample.pptx");

  // upload → the check → ready, without a reload
  await page.getByRole("button", { name: "Upload a template" }).click();
  const upload = page.getByRole("dialog", { name: "Upload a template" });
  await upload.getByLabel("Template file").setInputFiles({ name: "Board deck.pptx", mimeType: PPTX, buffer: Buffer.from("PK mock template") });
  await expect(upload.getByLabel("Name")).toHaveValue("Board deck");
  await upload.getByRole("button", { name: "Upload and start the check" }).click();
  const made = page.locator("li", { has: page.getByRole("heading", { name: "Board deck" }) });
  await expect(made.getByTestId("template-state")).toHaveText("Ready", { timeout: 20_000 });

  // delete asks first
  await made.getByRole("button", { name: "Delete Board deck" }).click();
  const confirm = page.getByRole("dialog", { name: "Delete this template?" });
  await confirm.getByRole("button", { name: "Cancel" }).click();
  await expect(made).toBeVisible();
  await made.getByRole("button", { name: "Delete Board deck" }).click();
  await page.getByRole("dialog", { name: "Delete this template?" }).getByRole("button", { name: "Delete template" }).click();
  await expect(page.getByRole("heading", { name: "Board deck" })).toHaveCount(0);
});

test("Export report: read the words of the report, change them, and export", async ({ page }) => {
  await page.goto(`/models/${MMM}/versions/1/explore`);
  await page.getByRole("button", { name: "Export report" }).click();
  const dialog = page.getByRole("dialog", { name: "Export report" });
  // with no key at all, the template's words are there
  const words = dialog.getByTestId("report-words");
  await expect(words).toContainText("The template wrote these words from the results of the model.");
  await expect(words.getByRole("listitem").first()).toHaveText("This report shows the results of eu-geo-mmm, version 1.");

  await words.getByRole("button", { name: "Read and change the words" }).click();
  await expect(dialog.getByTestId("narrative-fallback")).toContainText("You have not added a Gemini API key, so the template wrote these words.");
  await expect(dialog.getByRole("button", { name: "Write it for a business reader" })).toHaveCount(0);
  await dialog.getByRole("textbox", { name: "Summary line 1" }).fill("Sales follow the forecast of the model.");
  const chart = dialog.getByTestId("narrative-chart").first();
  await expect(chart).toContainText("Posterior predictive fan");
  await chart.getByRole("textbox", { name: /What this chart shows/ }).fill("The forecast holds for the next weeks");

  const sent = page.waitForRequest((r) => r.method() === "POST" && new URL(r.url()).pathname.endsWith("/versions/1/reports"));
  await dialog.getByRole("button", { name: "Export report" }).click();
  const body = (await sent).postDataJSON() as { narrative?: { source: string; summary: string[]; chart_notes: { chart_id: string; finding: string }[] } };
  expect(body.narrative?.source).toBe("template");
  expect(body.narrative?.summary[0]).toBe("Sales follow the forecast of the model.");
  expect(body.narrative?.chart_notes[0]).toMatchObject({ chart_id: "core.ppc_fan", finding: "The forecast holds for the next weeks" });
  await expect(dialog.getByRole("button", { name: "Download the PowerPoint file" })).toBeVisible({ timeout: 20_000 });
});

test("Export report: the untouched template words send the same request as before", async ({ page }) => {
  await page.goto(`/models/${MMM}/versions/1/explore`);
  await page.getByRole("button", { name: "Export report" }).click();
  const dialog = page.getByRole("dialog", { name: "Export report" });
  await expect(dialog.getByTestId("report-words").getByRole("button", { name: "Read and change the words" })).toBeVisible();
  const sent = page.waitForRequest((r) => r.method() === "POST" && new URL(r.url()).pathname.endsWith("/versions/1/reports"));
  await dialog.getByRole("button", { name: "Export report" }).click();
  expect((await sent).postDataJSON()).toEqual({ format: "pptx", template: { kind: "builtin", name: "light" } });
  await expect(dialog.getByRole("button", { name: "Download the PowerPoint file" })).toBeVisible({ timeout: 20_000 });
});

test("Export report: add a key in Settings, then the assistant writes the words", async ({ page }) => {
  await page.goto(`/models/${MMM}/versions/1/explore`);
  await page.getByRole("button", { name: "Export report" }).click();
  let dialog = page.getByRole("dialog", { name: "Export report" });
  await dialog.getByRole("button", { name: "Read and change the words" }).click();
  // the one sentence, with its link to the key card (the mock keeps the key while the page lives)
  await dialog.getByTestId("narrative-fallback").getByRole("link", { name: "Add your key in Settings" }).click();
  await expect(page).toHaveURL(/\/settings#assistant-key$/);
  const card = page.getByRole("region", { name: "Your assistant key" });
  await card.getByLabel("Gemini API key").fill("a-test-key-that-the-mock-accepts-Ab12");
  await card.getByRole("button", { name: "Save key" }).click();
  await expect(card.getByTestId("assistant-key-state")).toHaveText("Accepted");

  await page.goBack();
  await expect(page).toHaveURL(/\/versions\/1\/explore/);
  await page.getByRole("button", { name: "Export report" }).click();
  dialog = page.getByRole("dialog", { name: "Export report" });
  await dialog.getByRole("button", { name: "Read and change the words" }).click();
  await dialog.getByRole("button", { name: "Write it for a business reader" }).click();
  await expect(dialog.getByTestId("narrative-ai-label")).toHaveText("Written with an AI model. Check the numbers.");
  await expect(dialog.getByRole("textbox", { name: "Summary line 1" })).toHaveValue("eu-geo-mmm explains your results well enough to plan with.");

  const sent = page.waitForRequest((r) => r.method() === "POST" && new URL(r.url()).pathname.endsWith("/versions/1/reports"));
  await dialog.getByRole("button", { name: "Export report" }).click();
  expect(((await sent).postDataJSON() as { narrative?: { source: string } }).narrative?.source).toBe("assistant");
  await expect(dialog.getByRole("button", { name: "Download the PowerPoint file" })).toBeVisible({ timeout: 20_000 });

  // back to the template's words on request
  await dialog.getByRole("button", { name: "Export a different report" }).click();
  await dialog.getByRole("button", { name: "Read and change the words" }).click();
  await dialog.getByRole("button", { name: "Start again from the template" }).click();
  await expect(dialog.getByTestId("narrative-ai-label")).toHaveCount(0);
  await expect(dialog.getByRole("textbox", { name: "Summary line 1" })).toHaveValue("This report shows the results of eu-geo-mmm, version 1.");
});

test("Make your own links to the report templates", async ({ page }) => {
  await page.goto("/library");
  await page.getByRole("link", { name: "Manage report templates" }).click();
  await expect(page).toHaveURL(/\/library\/report-templates$/);
});
