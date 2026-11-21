/**
 * Saved explorations (v0.23): the Model Explorer shows what was computed before when it opens
 * without a run in the URL, against the MSW mock API.
 */
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { createHandlers } from "@/mocks/handlers";
import { MODEL_ID } from "@/mocks/fixtures";
import { EXTRA_MODEL_IDS } from "@/mocks/explore";
import { renderApp } from "@/test/render-app";
import { useUi } from "@/stores/ui";

const server = setupServer(...createHandlers());
beforeAll(() => {
  server.listen({ onUnhandledRequest: "bypass" });
  window.scrollTo = () => undefined;
});
afterEach(() => {
  server.resetHandlers();
  useUi.setState({ persona: null, personas: {} });
});
afterAll(() => server.close());

const T = { timeout: 8000 };
const nav = () => screen.getByRole("navigation", { name: "Model Explorer sections" });
const status = (section: string) => nav().querySelector(`[data-section="${section}"]`)?.getAttribute("data-status");

describe("the Model Explorer with saved results", () => {
  it("shows a forecast that was computed before, with no run in the URL and no click", async () => {
    const first = renderApp(`/models/${MODEL_ID}/versions/1/explore?section=forecast`);
    const missing = await screen.findByTestId("section-missing", undefined, T);
    await userEvent.click(within(missing).getByRole("button", { name: "Compute it now" }));
    await waitFor(() => expect(status("forecast")).toBe("ok"), T);
    expect(first.router.state.location.search).toMatchObject({ run: expect.stringMatching(/^run_/) as unknown });
    const text = (await screen.findAllByTestId("plain-summary", undefined, T))[0]!.textContent;
    cleanup();

    // the page again, as a link without the run would open it
    const again = renderApp(`/models/${MODEL_ID}/versions/1/explore?section=forecast`);
    await waitFor(() => expect(status("forecast")).toBe("ok"), T);
    expect((await screen.findAllByTestId("plain-summary", undefined, T))[0]).toHaveTextContent(text ?? "");
    expect(screen.queryByTestId("section-missing")).not.toBeInTheDocument();
    // the page says that this is a kept result, and how old it is
    expect(screen.getByTestId("section-saved")).toHaveTextContent(/^This is a saved result\. The sandbox calculated it /);
    expect(again.router.state.location.search).not.toHaveProperty("run");
    // the backtest came with the forecast ("compute the rest"), so nothing is left to compute
    expect(status("backtest")).toBe("ok");
    expect(screen.queryByRole("button", { name: /Compute forecast and backtest|Check how it forecasts/ })).not.toBeInTheDocument();
    // another version of the model has its own results
    cleanup();
    renderApp(`/models/${EXTRA_MODEL_IDS.vecm}/versions/1/explore?section=forecast`);
    expect(await screen.findByTestId("section-missing", undefined, T)).toBeInTheDocument();
  }, 30_000); // a mock explore run and three page loads

  it("does not offer to compute a view while the saved results are loading", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.get("*/v1/models/:id/versions/:v/explorations", async () => {
        await held;
        return HttpResponse.json({ items: [], next_cursor: null });
      }),
    );
    renderApp(`/models/${EXTRA_MODEL_IDS.vecm}/versions/1/explore?section=forecast`);
    expect(await screen.findByLabelText("Loading the saved results", undefined, T)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Compute it now" })).not.toBeInTheDocument();
    release();
    expect(await screen.findByRole("button", { name: "Compute it now" }, T)).toBeInTheDocument();
  });

  it("works as before when the server has no saved results to give", async () => {
    server.use(http.get("*/v1/models/:id/versions/:v/explorations", () => HttpResponse.json({ type: "urn:mapi:error:NOT_FOUND", title: "Not found", status: 404, code: "NOT_FOUND", errors: [] }, { status: 404 })));
    renderApp(`/models/${EXTRA_MODEL_IDS.vecm}/versions/1/explore?section=forecast`);
    expect(await screen.findByRole("button", { name: "Compute it now" }, T)).toBeInTheDocument();
    await waitFor(() => expect(status("irf")).toBe("ok"), T);
  });
});
