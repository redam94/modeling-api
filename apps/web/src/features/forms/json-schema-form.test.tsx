/**
 * The shared settings form and array fields. A fixed-length array (JSON Schema `prefixItems`,
 * what pydantic writes for a tuple such as ARIMA's `order`) must submit values of the declared
 * types and the declared count. A list with `items`, and an array with neither keyword, keep
 * the behaviour they had before fixed-length arrays were read.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { SchemaForm, type JsonObject, type SchemaNode } from "./json-schema-form";

/** The schema pydantic writes for `order: tuple[int, int, int] = (1, 0, 0)`. */
const ARIMA: SchemaNode = {
  type: "object",
  properties: {
    order: { type: "array", prefixItems: [{ type: "integer" }, { type: "integer" }, { type: "integer" }], minItems: 3, maxItems: 3, default: [1, 0, 0], title: "Order" },
  },
};

/** `roi: tuple[float, float] | None = None`. */
const NULLABLE_PAIR: SchemaNode = {
  type: "object",
  properties: {
    roi: { anyOf: [{ type: "array", prefixItems: [{ type: "number" }, { type: "number" }], minItems: 2, maxItems: 2 }, { type: "null" }], default: null },
  },
};

/** A label first, then a whole number: `tuple[str, int]`. */
const MIXED: SchemaNode = {
  type: "object",
  properties: { pair: { type: "array", prefixItems: [{ type: "string" }, { type: "integer" }], minItems: 2, maxItems: 2 } },
};

function Harness({ schema, seen }: { schema: SchemaNode; seen: JsonObject[] }) {
  const [value, setValue] = useState<JsonObject>({});
  return (
    <SchemaForm
      schema={schema}
      value={value}
      onChange={(next) => {
        seen.push(next);
        setValue(next);
      }}
    />
  );
}

function type(label: string, text: string): JsonObject[] {
  const seen: JsonObject[] = [];
  render(<Harness schema={SCHEMAS[label]!} seen={seen} />);
  fireEvent.change(screen.getByRole("textbox"), { target: { value: text } });
  return seen;
}

const SCHEMAS: Record<string, SchemaNode> = {
  arima: ARIMA,
  roi: NULLABLE_PAIR,
  mixed: MIXED,
  integers: { type: "object", properties: { lags: { type: "array", items: { type: "integer" } } } },
  bare: { type: "object", properties: { names: { type: "array" } } },
};

describe("a fixed-length array field", () => {
  it("submits whole numbers, not text, for a tuple of integers", () => {
    const seen = type("arima", "2, 1, 2");
    expect(seen.at(-1)).toEqual({ order: [2, 1, 2] });
  });

  it("submits numbers for a nullable pair of decimals", () => {
    const seen = type("roi", "0.5, 2.5");
    expect(seen.at(-1)).toEqual({ roi: [0.5, 2.5] });
  });

  it("types each position as the schema declares it", () => {
    const seen = type("mixed", "weekly, 52");
    expect(seen.at(-1)).toEqual({ pair: ["weekly", 52] });
  });

  it("says how many values it needs and submits nothing when the count is wrong", () => {
    const seen = type("arima", "2, 1");
    expect(seen).toEqual([]);
    expect(screen.getByText("Type 3 whole numbers with a comma between each number.")).toBeInTheDocument();
  });

  it("refuses a value that is not a whole number", () => {
    const seen = type("arima", "2, 1.5, 0");
    expect(seen).toEqual([]);
    expect(screen.getByText("Type 3 whole numbers with a comma between each number.")).toBeInTheDocument();
  });

  it("tells the user the count before they type", () => {
    render(<Harness schema={ARIMA} seen={[]} />);
    expect(screen.getByText(/3 whole numbers/)).toBeInTheDocument();
  });
});

describe("array fields that are not fixed-length", () => {
  it("still submits numbers for a list whose items are integers", () => {
    const seen = type("integers", "1, 7, 14, 28");
    expect(seen.at(-1)).toEqual({ lags: [1, 7, 14, 28] });
  });

  it("still submits text for an array with no item rule", () => {
    const seen = type("bare", "1, 2");
    expect(seen.at(-1)).toEqual({ names: ["1", "2"] });
  });
});
