/**
 * The page furniture every page shares: the page header with its breadcrumb trail, and the
 * empty state.
 */
import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from "@tanstack/react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/api/client";
import type { Issue, Problem } from "@/api/types";

import { EmptyArt } from "./brand/empty-art";
import { EmptyState, ErrorNotice, IssueList, PageHeader, ProblemNotice } from "./common";

/** Render inside a router: breadcrumb links are router links. */
async function renderAt(ui: ReactNode, url = "/") {
  const root = createRootRoute({ component: () => <>{ui}</> });
  const index = createRoute({ getParentRoute: () => root, path: "/" });
  const models = createRoute({ getParentRoute: () => root, path: "/models" });
  const model = createRoute({ getParentRoute: () => root, path: "/models/$modelId" });
  const version = createRoute({ getParentRoute: () => root, path: "/models/$modelId/versions/$version" });
  const router = createRouter({ routeTree: root.addChildren([index, models, model, version]), history: createMemoryHistory({ initialEntries: [url] }) });
  render(<RouterProvider router={router as never} />);
  await screen.findByRole("heading", { level: 1 });
}

describe("PageHeader", () => {
  it("shows the breadcrumb trail above the title, and marks the last item as the current page", async () => {
    await renderAt(
      <PageHeader
        title="Version 3"
        crumbs={[{ label: "Models", to: "/models" }, { label: "Weekly sales", to: "/models/$modelId", params: { modelId: "mdl_1" } }, { label: "Version 3" }]}
      />,
    );
    const nav = screen.getByRole("navigation", { name: "Breadcrumb" });
    const items = within(within(nav).getByRole("list")).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual(["Models", "Weekly sales", "Version 3"]);
    expect(within(nav).getByRole("link", { name: "Models" })).toHaveAttribute("href", "/models");
    expect(within(nav).getByRole("link", { name: "Weekly sales" })).toHaveAttribute("href", "/models/mdl_1");
    // the current page is text, not a link
    expect(within(nav).queryByRole("link", { name: "Version 3" })).toBeNull();
    expect(within(nav).getByText("Version 3")).toHaveAttribute("aria-current", "page");
    expect(within(nav).getAllByRole("link").every((a) => !a.hasAttribute("aria-current"))).toBe(true);
    // above the title: the trail comes first in the header
    const header = screen.getByRole("heading", { level: 1, name: "Version 3" }).closest("header")!;
    expect(header.querySelector("nav, h1")).toBe(nav);
    expect(nav.querySelector("ol")!.className).toContain("kicker");
  });

  it("marks only the last item as the current page on a page below the pages of the trail", async () => {
    // the router marks a link to a page above the open page as active: the trail must not
    await renderAt(
      <PageHeader
        title="Version 3"
        crumbs={[{ label: "Models", to: "/models" }, { label: "Weekly sales", to: "/models/$modelId", params: { modelId: "mdl_1" } }, { label: "Version 3" }]}
      />,
      "/models/mdl_1/versions/3?tab=fit",
    );
    const nav = screen.getByRole("navigation", { name: "Breadcrumb" });
    const current = Array.from(nav.querySelectorAll("[aria-current]"));
    expect(current.map((el) => `${el.tagName}:${el.textContent}:${el.getAttribute("aria-current")}`)).toEqual(["SPAN:Version 3:page"]);
    expect(within(nav).getAllByRole("link")).toHaveLength(2);
  });

  it("stays as it was without a trail: the title, the description, the meta row and the actions", async () => {
    await renderAt(<PageHeader title="Runs" eyebrow="Everything that ran" description="All the runs." meta={<span>12 runs</span>} actions={<button type="button">New run</button>} />);
    expect(screen.queryByRole("navigation", { name: "Breadcrumb" })).toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "Runs" })).toBeInTheDocument();
    expect(screen.getByText("Everything that ran").className).toContain("kicker");
    expect(screen.getByText("All the runs.")).toBeInTheDocument();
    expect(screen.getByText("12 runs")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New run" })).toBeInTheDocument();
  });
});

/** The element tree as plain data: tag, class, own text and children. */
function tree(el: Element): unknown {
  const text = Array.from(el.childNodes)
    .filter((n) => n.nodeType === Node.TEXT_NODE)
    .map((n) => n.textContent)
    .join("");
  return { tag: el.tagName.toLowerCase(), class: el.getAttribute("class"), text, children: Array.from(el.children).map(tree) };
}

describe("EmptyState", () => {
  it("is a block without a border on the opposite surface, 28px corners", () => {
    const { container } = render(<EmptyState title="No runs yet">Fit a model to see it here.</EmptyState>);
    const block = container.firstElementChild!;
    expect(block.className).toContain("rounded-3xl");
    expect(block.className).toContain("bg-card");
    // inside a card the block takes the page colour: the opposite surface again
    expect(block.className).toContain("in-data-[slot=card]:bg-background");
    expect(block.className).not.toMatch(/(?:^|\s)border(?:\s|$)|border-dashed/);
    expect(screen.getByRole("heading", { level: 3, name: "No runs yet" })).toBeInTheDocument();
  });

  it("keeps the plain text-only block when no slot is used", () => {
    const { container } = render(
      <EmptyState title="No runs yet" action={<button type="button">Start</button>}>
        Fit a model to see it here.
      </EmptyState>,
    );
    expect(tree(container.firstElementChild!)).toEqual({
      tag: "div",
      class: "flex flex-col items-start gap-2 rounded-3xl bg-card p-8 in-data-[slot=card]:bg-background",
      text: "",
      children: [
        { tag: "h3", class: "font-semibold", text: "No runs yet", children: [] },
        { tag: "div", class: "max-w-[60ch] text-muted-foreground", text: "Fit a model to see it here.", children: [] },
        { tag: "div", class: "pt-2", text: "", children: [{ tag: "button", class: null, text: "Start", children: [] }] },
      ],
    });
  });

  it("puts the art first, then the words, and the primary action before the others", () => {
    render(
      <EmptyState
        title="Your first dashboard starts from a finished run."
        illustration={<EmptyArt kind="dashboards" />}
        primaryAction={<button type="button">Build one</button>}
        action={<button type="button">See an example</button>}
      >
        Pick any analysis.
      </EmptyState>,
    );
    const block = document.querySelector("[data-slot=empty-state]")!;
    const art = block.querySelector("[data-slot=brand-art]")!;
    expect(art).toHaveAttribute("aria-hidden", "true");
    expect(art).toHaveAttribute("alt", "");
    const title = screen.getByRole("heading", { name: "Your first dashboard starts from a finished run." });
    expect(art.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(title.className).toContain("display-title");
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Build one", "See an example"]);
  });

  it("shows a primary action on the plain block too", () => {
    render(<EmptyState title="Nothing here" primaryAction={<button type="button">Add</button>} />);
    expect(screen.getByRole("button", { name: "Add" })).toBeInTheDocument();
    expect(document.querySelector("[data-slot=empty-state]")).toBeNull();
  });
});

describe("ProblemNotice (v0.23: plain words first, the server's text behind Details)", () => {
  const invalid: Problem = {
    type: "urn:mapi:error:SETTINGS_INVALID",
    title: "Settings do not match their schema",
    status: 422,
    code: "SETTINGS_INVALID",
    detail: "model.settings failed 2 checks",
    errors: [
      { code: "SETTINGS_INVALID", severity: "error", pointer: "/model/settings/order/0", message: "'1' is not of type 'integer'" },
      { code: "BINDING_INVALID", severity: "error", pointer: "/model/bindings/y", message: "The column sales is not in the dataset", suggested_action: "Select a column of the dataset." },
    ],
  };
  const details = () => screen.getByText("Details").closest("details")!;

  it("says what happened and what to do next in plain words", () => {
    render(<ProblemNotice problem={invalid} />);
    const alert = screen.getByRole("alert");
    const plain = within(alert).getByTestId("problem-plain");
    expect(within(plain).getByText("Some settings are not valid")).toBeInTheDocument();
    expect(within(plain).getByText("One or more settings do not fit what the model or the step accepts.")).toBeInTheDocument();
    expect(within(plain).getByText("Correct the items in the list below, then try again.")).toBeInTheDocument();
    // the plain part has no code, no pointer and nothing of the server's own text
    expect(plain.textContent).not.toContain("SETTINGS_INVALID");
    expect(plain.textContent).not.toContain("/model/settings");
    expect(plain.textContent).not.toContain("failed 2 checks");
    expect(plain.textContent).not.toContain("do not match their schema");
  });

  it("gives one plain sentence for each issue, with the field's name and the server's suggestion", () => {
    render(<ProblemNotice problem={invalid} />);
    const items = within(screen.getByRole("list", { name: "What to correct" })).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Order, item 1");
    expect(items[0]).toHaveTextContent("in model, settings");
    expect(items[0]).toHaveTextContent("Type a whole number here.");
    expect(items[0]!.textContent).not.toContain("is not of type");
    expect(items[0]!.textContent).not.toContain("/model/settings/order/0");
    expect(items[1]).toHaveTextContent("Y");
    expect(items[1]).toHaveTextContent("The column sales is not in the dataset");
    expect(items[1]).toHaveTextContent("Select a column of the dataset.");
    expect(items[1]!.textContent).not.toContain("BINDING_INVALID");
  });

  it("keeps the code, the server's title and detail, and each issue's code, pointer and own text behind a closed Details", async () => {
    render(<ProblemNotice problem={invalid} />);
    const d = details();
    expect(d.open).toBe(false);
    expect(screen.getByRole("alert")).toContainElement(d);
    const summary = within(d).getByText("Details");
    expect(summary.tagName).toBe("SUMMARY"); // a native disclosure: focus with Tab, open with Enter or Space
    expect(within(d).getByText("Settings do not match their schema")).toBeInTheDocument();
    expect(within(d).getByText("model.settings failed 2 checks")).toBeInTheDocument();
    expect(within(d).getAllByText("SETTINGS_INVALID").length).toBe(2); // the problem and its first issue
    expect(within(d).getByText("BINDING_INVALID")).toBeInTheDocument();
    expect(within(d).getByText("/model/settings/order/0")).toBeInTheDocument();
    expect(within(d).getByText("/model/bindings/y")).toBeInTheDocument();
    // the validator's own words are kept where the plain sentence replaced them
    expect(within(d).getByText("'1' is not of type 'integer'")).toBeInTheDocument();
    // a message that was plain already is shown once, in the plain list
    expect(screen.getAllByText("The column sales is not in the dataset")).toHaveLength(1);
    await userEvent.click(summary);
    expect(d.open).toBe(true);
  });

  it("uses the page's own title as the headline and still says what to do", () => {
    const missing: Problem = { type: "urn:mapi:error:NOT_FOUND", title: "Not found", status: 404, code: "NOT_FOUND", detail: "no such run" };
    render(<ProblemNotice problem={missing} title="The app could not load this run" />);
    const plain = screen.getByTestId("problem-plain");
    expect(within(plain).getByText("The app could not load this run")).toBeInTheDocument();
    expect(within(plain).getByText("It does not exist, it was deleted, or it is in a different project.")).toBeInTheDocument();
    expect(within(plain).queryByText("The app cannot find this")).toBeNull();
    expect(within(details()).getByText("Not found")).toBeInTheDocument();
    expect(within(details()).getByText("no such run")).toBeInTheDocument();
    expect(within(details()).getByText("NOT_FOUND")).toBeInTheDocument();
  });

  it("offers a second try only when one can help and the page can do it", async () => {
    const onRetry = vi.fn();
    const infra: Problem = { type: "urn:mapi:error:INFRA_ERROR", title: "Infrastructure error", status: 503, code: "INFRA_ERROR" };
    const { unmount } = render(<ProblemNotice problem={infra} onRetry={onRetry} />);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledOnce();
    unmount();
    render(<ProblemNotice problem={infra} />);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    unmount();
    render(<ProblemNotice problem={invalid} onRetry={onRetry} />);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("does not fail on a pointer that is not a JSON pointer, and shows an issue without a field as a sentence", () => {
    const odd: Problem = { type: "urn:mapi:error:SCHEMA_INVALID", title: "The document does not match its schema", status: 422, code: "SCHEMA_INVALID", errors: [{ code: "SCHEMA_INVALID", pointer: "not a pointer", message: "Field required" }, { code: "SCHEMA_INVALID", message: "The document is empty" }] };
    render(<ProblemNotice problem={odd} />);
    const items = within(screen.getByRole("list", { name: "What to correct" })).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual(["Fill this in.", "The document is empty"]);
    expect(within(details()).getByText("not a pointer")).toBeInTheDocument();
  });

  it("keeps the advice notice for sign-in, permission, rate and quota problems", () => {
    const ended: Problem = { type: "urn:mapi:error:UNAUTHENTICATED", title: "Authentication required", status: 401, code: "UNAUTHENTICATED" };
    render(<ProblemNotice problem={ended} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute("data-advice", "unauthenticated");
    expect(alert).toHaveTextContent("Your session has ended. Sign in to continue. The data on this page does not change.");
    expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByTestId("problem-plain")).toBeNull();
  });
});

describe("ErrorNotice (v0.23)", () => {
  it("shows an API problem in plain words, as an alert", () => {
    const p: Problem = { type: "urn:mapi:error:TIMEOUT", title: "Run timed out", status: 504, code: "TIMEOUT", detail: "the fit ran for 3600 s" };
    render(<ErrorNotice error={new ApiError(504, p)} />);
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("The run took too long")).toBeInTheDocument();
    expect(within(screen.getByTestId("problem-plain")).queryByText("the fit ran for 3600 s")).toBeNull();
    expect(alert).toHaveTextContent("the fit ran for 3600 s"); // behind Details
  });

  it("stays as it was for an error that is not from the API", () => {
    render(<ErrorNotice error={new Error("boom")} title="The app could not save" />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("The app could not save");
    expect(alert).toHaveTextContent("boom");
    expect(screen.queryByText("Details")).toBeNull();
  });
});

describe("IssueList (v0.23)", () => {
  const issues: Issue[] = [
    { code: "LEAKAGE_RISK", severity: "warning", pointer: "/pipeline/2", message: "A stateful step runs before the split", suggested_action: "Move the step after the split." },
    { code: "SCHEMA_INVALID", severity: "error", pointer: "/model/name", message: "Field required" },
  ];

  it("shows each issue as a plain sentence with the name of its field, and the codes and pointers behind one Details", () => {
    render(<IssueList issues={issues} />);
    const items = within(screen.getByRole("list", { name: "What to correct" })).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual(["Warning: Pipeline, item 3A stateful step runs before the splitMove the step after the split.", "Name in modelFill this in."]);
    const d = screen.getByText("Details").closest("details")!;
    expect(d.open).toBe(false);
    expect(within(d).getByText("LEAKAGE_RISK")).toBeInTheDocument();
    expect(within(d).getByText("/pipeline/2")).toBeInTheDocument();
    expect(within(d).getByText("/model/name")).toBeInTheDocument();
    expect(within(d).getByText("Field required")).toBeInTheDocument();
    // outside Details there is no code and no pointer
    expect(items.some((li) => /LEAKAGE_RISK|SCHEMA_INVALID|\/pipeline|\/model/.test(li.textContent ?? ""))).toBe(false);
  });

  it("still goes to the place of an issue when the page gives a handler", async () => {
    const seen: string[] = [];
    render(<IssueList issues={issues} onSelect={(i) => seen.push(i.pointer ?? "")} />);
    await userEvent.click(screen.getByRole("button", { name: /A stateful step runs before the split/ }));
    await userEvent.click(screen.getByRole("button", { name: /Fill this in/ }));
    expect(seen).toEqual(["/pipeline/2", "/model/name"]);
  });

  it("shows nothing for an empty list", () => {
    render(<IssueList issues={[]} />);
    expect(screen.queryByText("Details")).toBeNull();
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
  });
});
