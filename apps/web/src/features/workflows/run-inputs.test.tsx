/**
 * The project's dataset picker (run dialog, schedules, validations, Guided mode): every dataset
 * is offered unless the caller filters the list.
 */
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { Dataset } from "@/api/types";

import { DatasetRefPicker } from "./run-inputs";

const dataset = (name: string): Dataset => ({ id: `ds_${name}`, tenant_id: "acme", project_id: "growth", name, ref: `dataset://growth/${name}`, description: null, labels: {}, latest_version: 1, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" });
const DATASETS = [dataset("media"), dataset("scans"), dataset("photos")];

vi.mock("@/api/queries", async (orig) => ({
  ...(await orig<typeof import("@/api/queries")>()),
  useDatasets: () => ({ data: { items: DATASETS }, isPending: false }),
  useDatasetVersions: () => ({ data: { items: [] }, isPending: false }),
}));

function options(): (string | null)[] {
  return within(screen.getByLabelText("Dataset"))
    .getAllByRole("option")
    .map((o) => o.textContent);
}

describe("DatasetRefPicker", () => {
  it("offers every dataset of the project when the caller gives no filter", () => {
    render(<DatasetRefPicker value="" onChange={() => undefined} />);
    expect(options()).toEqual(["Choose a dataset", "media", "scans", "photos"]);
  });

  it("leaves out the datasets that the caller's filter refuses", () => {
    const { rerender } = render(<DatasetRefPicker value="" onChange={() => undefined} filter={(d) => d.name === "media"} />);
    expect(options()).toEqual(["Choose a dataset", "media"]);
    // nothing passes: the same words as a project without datasets
    rerender(<DatasetRefPicker value="" onChange={() => undefined} filter={() => false} />);
    expect(options()).toEqual(["No datasets. Upload a dataset first."]);
  });
});
