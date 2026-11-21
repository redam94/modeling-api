import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { GlossaryTerm } from "./glossary-term";

describe("GlossaryTerm (v0.23: help beside a metric name)", () => {
  it("shows a name without a definition as it was, with nothing added", () => {
    const { container } = render(
      <GlossaryTerm term="my_custom_metric">
        <code>my_custom_metric</code>
      </GlossaryTerm>,
    );
    expect(container.childNodes).toHaveLength(1);
    expect(container.firstElementChild?.tagName).toBe("CODE");
    expect(container.firstElementChild?.attributes).toHaveLength(0);
    expect(container.textContent).toBe("my_custom_metric");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("adds a help button to a name with a definition and keeps the name as it is", () => {
    render(
      <GlossaryTerm term="mape">
        <code>mape</code>
      </GlossaryTerm>,
    );
    expect(screen.getByText("mape").tagName).toBe("CODE");
    const help = screen.getByRole("button", { name: "What does MAPE mean?" });
    expect(help).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("opens and closes the definition with a click", async () => {
    render(<GlossaryTerm term="rhat">rhat</GlossaryTerm>);
    const help = screen.getByRole("button", { name: "What does R-hat mean?" });
    await userEvent.click(help);
    expect(help).toHaveAttribute("aria-expanded", "true");
    const note = screen.getByRole("note");
    expect(note).toHaveTextContent("A value near 1 means that the chains agree");
    expect(help).toHaveAttribute("aria-controls", note.id);
    await userEvent.click(help);
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("is reachable and usable with the keyboard only", async () => {
    const user = userEvent.setup();
    render(
      <>
        <GlossaryTerm term="coverage_90">coverage_90</GlossaryTerm>
        <button type="button">next</button>
      </>,
    );
    await user.tab();
    const help = screen.getByRole("button", { name: "What does Coverage of the 90% range mean?" });
    expect(help).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("note")).toHaveTextContent("90% range");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("note")).toBeNull();
    expect(help).toHaveFocus();
  });
});
