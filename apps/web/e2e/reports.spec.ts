/**
 * v0.23 report export on the MSW mock (`src/mocks/reports.ts`): the Export report dialog from
 * the Model Explorer (choice, the wait for the file, the download) and the Report templates
 * page (the list, the result of a check, an upload and a delete behind a confirmation).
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

test("Make your own links to the report templates", async ({ page }) => {
  await page.goto("/library");
  await page.getByRole("link", { name: "Manage report templates" }).click();
  await expect(page).toHaveURL(/\/library\/report-templates$/);
});
