/**
 * The two run kinds of report export (`mapi_spec.executor.RunKind`): the run list can filter
 * by them, and they have plain names.
 */
import { describe, expect, it } from "vitest";

import { isPluginRunKind, PLUGIN_RUN_KINDS, RUN_KIND_LABEL, RUN_KINDS, runKindLabel } from "@/lib/run-state";

describe("run kinds of report export", () => {
  it("lists the template check and the report export", () => {
    expect(RUN_KINDS).toContain("template_check");
    expect(RUN_KINDS).toContain("report");
  });

  it("names them in plain words", () => {
    expect(RUN_KIND_LABEL.template_check).toBe("Template check");
    expect(RUN_KIND_LABEL.report).toBe("Report export");
    expect(runKindLabel("template_check")).toBe("Template check");
    expect(runKindLabel("report")).toBe("Report export");
  });

  it("keeps the names of the upload checks, and shows any other kind as it is", () => {
    expect(runKindLabel("plugin_inspect")).toBe("Upload check (files)");
    expect(runKindLabel("plugin_describe")).toBe("Upload check (tests)");
    expect(runKindLabel("fit")).toBe("fit");
  });

  it("does not count them as uploaded-code runs", () => {
    expect(PLUGIN_RUN_KINDS).toEqual(["plugin_inspect", "plugin_describe"]);
    expect(isPluginRunKind("template_check")).toBe(false);
    expect(isPluginRunKind("report")).toBe(false);
  });

  it("keeps every kind that the list had before", () => {
    for (const kind of ["fit", "validate", "score", "ingest", "evaluate", "derive", "render", "plugin_inspect", "plugin_describe"]) {
      expect(RUN_KINDS).toContain(kind);
    }
  });
});
