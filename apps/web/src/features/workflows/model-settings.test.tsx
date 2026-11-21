/**
 * v0.23 (S4): the settings of a `model.fit` node are the chosen model's own form (the catalog's
 * settings schema), not a JSON box. The node editor is mounted on a small router against the
 * mock API, with the real node catalog and the real model schemas of the fixtures.
 *
 * What must hold: a document that the user does not change stays the same bytes; a value from
 * a parameter (`{$param}`) or an expression (`{$expr}`) and a key the model does not list
 * survive an edit of another field; without a schema, the JSON box of before comes back.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { useState } from "react";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { TooltipProvider } from "@/components/ui/overlays";
import { env } from "@/env";
import { WorkspaceGate } from "@/features/auth/gate";
import { createHandlers } from "@/mocks/handlers";
import { MOCK_SESSION_KEY } from "@/mocks/tenancy";
import { CATALOG } from "@/mocks/workflows";
import { useAuth } from "@/stores/auth";
import { useScope } from "@/stores/scope";

import { emptyWorkflow } from "./doc";
import { NodeInspector, type NodeIssue } from "./inspector";
import type { JsonObject, WorkflowDoc } from "./types";

const server = setupServer(...createHandlers());
const T = { timeout: 3000 };

beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

/** A workflow with one node: `use` and its `with` block. */
function docWith(use: string, w: JsonObject): WorkflowDoc {
  return {
    ...emptyWorkflow("fit-settings", "growth"),
    params: { iters: { type: "integer", default: 300 } },
    nodes: [{ id: "fit", use, with: w, inputs: { data: "inputs.data" } }],
  };
}

/** Saved before v0.23: a parameter, an expression, a plain value and a key ARIMAX does not have. */
const SAVED_SETTINGS: JsonObject = {
  maxiter: { $param: "iters" },
  order: { $expr: "nodes.search.best_order" },
  trend: "c",
  legacy_flag: true,
};
const SAVED = docWith("model.fit@^1", { model: "ts.sarimax@^1", settings: SAVED_SETTINGS, fit: { seed: 7 } });

interface Mounted {
  /** Each document the node editor asked the editor to store. */
  changes: WorkflowDoc[];
  /** The document as it is now. */
  current: () => WorkflowDoc;
}

function mount(initial: WorkflowDoc, issues: NodeIssue[] = []): Mounted {
  const changes: WorkflowDoc[] = [];
  let latest = initial;
  function Harness() {
    const [doc, setDoc] = useState(initial);
    latest = doc;
    return (
      <NodeInspector
        doc={doc}
        node={doc.nodes[0]!}
        catalog={CATALOG}
        subs={new Map()}
        issues={issues}
        validating={false}
        onChange={(next) => {
          changes.push(next);
          setDoc(next);
        }}
        onSelect={() => undefined}
        onRemove={() => undefined}
      />
    );
  }
  localStorage.setItem(MOCK_SESSION_KEY, "ana");
  useAuth.setState({ mode: "unknown", expired: false, dismissed: false });
  useScope.setState({ active: null, preferred: { tenantId: "acme", projectId: "growth" }, recent: [] });
  const root = createRootRoute();
  const page = createRoute({ getParentRoute: () => root, path: "/", component: Harness });
  const other = createRoute({ getParentRoute: () => root, path: "$", component: () => <p>Another page</p> });
  const router = createRouter({ routeTree: root.addChildren([page, other]), history: createMemoryHistory({ initialEntries: ["/"] }) });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TooltipProvider>
        <WorkspaceGate>
          <RouterProvider router={router} />
        </WorkspaceGate>
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return { changes, current: () => latest };
}

/** The model's own form, once the catalog has answered. */
async function modelForm(): Promise<HTMLElement> {
  return screen.findByRole("group", { name: "Settings of the model" }, T);
}

describe("the settings of a model.fit node", () => {
  it("shows the chosen model's own settings form, not a JSON box", async () => {
    const view = mount(SAVED);
    const form = await modelForm();
    // ARIMAX's own fields, with their own controls
    expect(within(form).getByLabelText("Trend")).toHaveValue(JSON.stringify("c"));
    expect(within(form).getByLabelText("Method")).toHaveDisplayValue("Default (lbfgs)");
    expect(within(form).getByLabelText("Enforce stationarity")).toBeInTheDocument();
    // a value from a parameter and one from an expression show where they come from
    expect(within(form).getByLabelText("Maxiter")).toHaveValue("iters");
    expect(within(form).getByLabelText("Order")).toHaveValue("nodes.search.best_order");
    // a key the model does not list is named, not hidden
    expect(within(form).getByRole("alert")).toHaveTextContent("legacy_flag");
    expect(screen.queryByRole("textbox", { name: "Settings" })).toBeNull();
    // the other parts of the node keep their fields
    expect(screen.getByLabelText("Fit")).toHaveValue(JSON.stringify({ seed: 7 }));
    // opening the node changed nothing
    expect(view.changes).toEqual([]);
    expect(JSON.stringify(view.current())).toBe(JSON.stringify(SAVED));
  });

  it("keeps a parameter, an expression and an unknown key when another field changes", async () => {
    const user = userEvent.setup();
    const view = mount(SAVED);
    const form = await modelForm();
    await user.selectOptions(within(form).getByLabelText("Trend"), JSON.stringify("ct"));
    const expected = docWith("model.fit@^1", { model: "ts.sarimax@^1", settings: { ...SAVED_SETTINGS, trend: "ct" }, fit: { seed: 7 } });
    // the same bytes, but for the one value: no key moved, none dropped
    expect(JSON.stringify(view.current())).toBe(JSON.stringify(expected));
    await user.selectOptions(within(form).getByLabelText("Trend"), JSON.stringify("c"));
    expect(JSON.stringify(view.current())).toBe(JSON.stringify(SAVED));
  });

  it("types a number as a number and removes the settings when the last one is cleared", async () => {
    const user = userEvent.setup();
    const view = mount(docWith("model.fit@^1", { model: "ts.sarimax@^1" }));
    const form = await modelForm();
    await user.type(within(form).getByLabelText("Maxiter"), "50");
    expect(view.current().nodes[0]!.with).toEqual({ model: "ts.sarimax@^1", settings: { maxiter: 50 } });
    await user.clear(within(form).getByLabelText("Maxiter"));
    expect(view.current().nodes[0]!.with).toEqual({ model: "ts.sarimax@^1" });
  });

  it("shows a problem from the server next to the setting it concerns", async () => {
    const at = (pointer: string, message: string, rest: string[]): NodeIssue => ({ issue: { code: "SCHEMA_INVALID", message, pointer, severity: "error" }, rest });
    mount(docWith("model.fit@^1", { model: "ts.sarimax@^1", settings: { maxiter: 3 } }), [
      at("/nodes/0/with/settings/maxiter", "3 is less than the minimum of 10", ["with", "settings", "maxiter"]),
      at("/nodes/0/with/settings", "The settings do not fit the data", ["with", "settings"]),
    ]);
    const form = await modelForm();
    const field = form.querySelector<HTMLElement>('[data-field="maxiter"]')!;
    expect(within(field).getByRole("alert")).toHaveTextContent("3 is less than the minimum of 10");
    expect(form).toHaveTextContent("The settings do not fit the data");
  });

  it("shows a group as JSON when a value inside it comes from a parameter", async () => {
    const adstock = { kind: "geometric", l_max: { $param: "iters" } };
    const view = mount(docWith("model.fit@^1", { model: "mmm.bayesian@^1", settings: { adstock, saturation: { kind: "hill" } } }));
    const form = await modelForm();
    // the group with the parameter keeps each value in sight
    expect(within(form).getByLabelText("Adstock")).toHaveValue(JSON.stringify(adstock));
    // a group without one is the model's own fields
    const saturation = form.querySelector<HTMLElement>('[data-field="saturation"]')!;
    expect(within(saturation).getByLabelText("Kind")).toHaveValue(JSON.stringify("hill"));
    expect(view.changes).toEqual([]);
  });

  it("shows a list as JSON when one of its values comes from an expression", async () => {
    const user = userEvent.setup();
    const order = [{ $expr: "nodes.pick.p" }, 1, 1];
    const exog = ["price", { $param: "iters" }];
    const settings = { order, exog, series_dims: ["geo"] };
    const view = mount(docWith("model.fit@^1", { model: "ts.sarimax@^1", settings }));
    const form = await modelForm();
    // each value in sight, none flattened to text
    expect(within(form).getByLabelText("Order")).toHaveValue(JSON.stringify(order));
    expect(within(form).getByLabelText("Exog")).toHaveValue(JSON.stringify(exog));
    // a list of plain values stays a list field
    expect(within(form).getByLabelText("Series dims")).toHaveValue("geo");
    expect(view.changes).toEqual([]);
    // an edit of the plain list leaves the two bound lists as they were
    await user.type(within(form).getByLabelText("Series dims"), ", product");
    expect(JSON.stringify(view.current().nodes[0]!.with)).toBe(JSON.stringify({ model: "ts.sarimax@^1", settings: { order, exog, series_dims: ["geo", "product"] } }));
  });

  it("goes back to the JSON box, with a reason, when no model is chosen", async () => {
    const user = userEvent.setup();
    const view = mount(docWith("model.fit@^1", { settings: { trend: "c" } }));
    const box = await screen.findByRole("textbox", { name: "Settings" }, T);
    expect(box).toHaveValue(JSON.stringify({ trend: "c" }));
    expect(screen.getByText("Choose a model to see its settings as a form. Until then, type the settings as JSON.")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Settings of the model" })).toBeNull();
    await user.clear(box);
    await user.type(box, '{{"trend":"n"}');
    expect(view.current().nodes[0]!.with).toEqual({ settings: { trend: "n" } });
  });

  it("goes back to the JSON box when the app cannot load the settings of the model", async () => {
    server.use(http.get(`${env.apiBase}/v1/catalog`, () => HttpResponse.json({ type: "urn:mapi:error:INTERNAL", title: "Server error", status: 500, code: "INTERNAL", detail: null, errors: [] }, { status: 500 })));
    const view = mount(SAVED);
    expect(await screen.findByText("The app could not load the settings of this model. Type the settings as JSON.", undefined, T)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Settings" })).toHaveValue(JSON.stringify(SAVED_SETTINGS));
    expect(view.changes).toEqual([]);
  });

  it("goes back to the JSON box for a model that is not in the catalog", async () => {
    mount(docWith("model.fit@^1", { model: "team.not_installed@^1", settings: { depth: 3 } }));
    expect(await screen.findByText("team.not_installed is not in the catalog. Type its settings as JSON.", undefined, T)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Settings" })).toHaveValue(JSON.stringify({ depth: 3 }));
  });

  it("keeps settings that come whole from an expression", async () => {
    const whole = { $expr: "nodes.search.best_settings" };
    const view = mount(docWith("model.fit@^1", { model: "ts.sarimax@^1", settings: whole }));
    expect(await screen.findByText(/The settings come from an expression\./, undefined, T)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Settings" })).toHaveValue("nodes.search.best_settings");
    expect(screen.queryByRole("group", { name: "Settings of the model" })).toBeNull();
    expect(view.changes).toEqual([]);
    expect(JSON.stringify(view.current())).toBe(JSON.stringify(docWith("model.fit@^1", { model: "ts.sarimax@^1", settings: whole })));
  });
});

describe("the settings of the other nodes", () => {
  it("shows the model's form for a backtest too, and writes nothing on open", async () => {
    const view = mount(docWith("model.backtest@^1", { model: "ts.sarimax@^1", settings: { trend: "c" } }));
    expect(await modelForm()).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Settings" })).toBeNull();
    // the fields of the node itself are a form, as before
    expect(screen.getByLabelText("Refit")).toBeInTheDocument();
    expect(view.changes).toEqual([]);
  });

  it("stay as they were: a plot keeps the JSON box for the settings of its recipe", async () => {
    const view = mount(docWith("plot.render@^1", { recipe: "core.forecast", settings: { title: "Sales" } }));
    const box = await screen.findByRole("textbox", { name: "Settings" }, T);
    expect(box).toHaveValue(JSON.stringify({ title: "Sales" }));
    expect(screen.queryByRole("group", { name: "Settings of the model" })).toBeNull();
    expect(view.changes).toEqual([]);
  });
});
