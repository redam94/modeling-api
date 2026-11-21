/**
 * v0.23 (S5): every error code the API can return has a plain sentence that says what happened
 * and what to do next. The list of codes is read from the generated API types, so a code that
 * is added there without words fails here.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import type { Problem } from "@/api/types";

import { adviseProblem, explainProblem, hasProblemWords } from "./problems";

/** The `ErrorCode` union of `src/api/schema.d.ts` (what `make api-types` writes from the server's enum). */
function generatedErrorCodes(): string[] {
  const text = readFileSync(resolve(__dirname, "../api/schema.d.ts"), "utf-8");
  const line = text.split("\n").find((l) => l.trimStart().startsWith("ErrorCode: "));
  if (!line) throw new Error("schema.d.ts has no ErrorCode union");
  return [...line.matchAll(/"([A-Z][A-Z0-9_]*)"/g)].map((m) => m[1]!);
}

const CODES = generatedErrorCodes();
const problem = (code: string, detail: string | null = null): Pick<Problem, "code" | "detail" | "title"> => ({ code: code as Problem["code"], title: "Server title", detail });

describe("explainProblem", () => {
  it("reads the codes from the generated types", () => {
    expect(CODES.length).toBeGreaterThan(100);
    expect(CODES).toContain("SCHEMA_INVALID");
    expect(CODES).toContain("READ_TOKEN_LIMIT");
    expect(new Set(CODES).size).toBe(CODES.length);
  });

  it("has words for every error code of the API", () => {
    expect(CODES.filter((code) => !hasProblemWords(code))).toEqual([]);
  });

  it.each(CODES)("says what happened and what to do next for %s, in plain words", (code) => {
    const words = explainProblem(problem(code, "tenant acme: /model/settings/order is 'x'"));
    for (const text of [words.title, words.message, words.next]) {
      expect(text.trim()).not.toBe("");
      // plain words only: no code, no pointer, nothing of the server's detail
      expect(text).not.toContain(code);
      expect(text).not.toMatch(/[A-Z]{2,}_[A-Z]/);
      expect(text).not.toContain("/model/settings");
      expect(text).not.toContain("acme");
    }
    expect(words.title.endsWith(".")).toBe(false);
    expect(words.message.endsWith(".")).toBe(true);
    expect(words.next.endsWith(".")).toBe(true);
    expect(words.title.length).toBeLessThanOrEqual(70);
  });

  it("gives general words for a code that this version of the app does not know", () => {
    const words = explainProblem(problem("SOMETHING_NEW"));
    expect(hasProblemWords("SOMETHING_NEW")).toBe(false);
    expect(words.title).toBe("The request did not work");
    expect(words.next).toMatch(/Details/);
  });

  it("points to the list of items only when the server sent one", () => {
    const issue = { code: "SCHEMA_INVALID", message: "Field required", pointer: "/name" };
    expect(explainProblem({ code: "SCHEMA_INVALID", errors: [issue] }).next).toBe("Correct the items in the list below, then try again.");
    expect(explainProblem({ code: "SCHEMA_INVALID", errors: [] }).next).toBe("Open Details to read what is not valid. Correct it, then try again.");
    expect(explainProblem({ code: "WORKFLOW_INVALID" }).next).toBe("Open Details to read what is not valid. Correct it, then try again.");
    expect(explainProblem({ code: "WORKFLOW_INVALID", errors: [issue] }).next).toBe("Correct the items in the list below, then save again.");
    // a code without a list keeps its words
    expect(explainProblem({ code: "TIMEOUT", errors: [] }).next).toMatch(/^Try again with a longer time limit/);
  });

  it("says when a second try can help", () => {
    expect(explainProblem(problem("INFRA_ERROR")).retry).toBe(true);
    expect(explainProblem(problem("INTERNAL_ERROR")).retry).toBe(true);
    expect(explainProblem(problem("NOT_READY")).retry).toBe(true);
    expect(explainProblem(problem("SCHEMA_INVALID")).retry).toBe(false);
    expect(explainProblem(problem("NOT_FOUND")).retry).toBe(false);
  });

  it("says what to do when the assistant cannot answer (v0.24)", () => {
    for (const code of ["ASSISTANT_NO_KEY", "ASSISTANT_KEY_INVALID", "ASSISTANT_UNAVAILABLE", "ASSISTANT_BUDGET_EXHAUSTED"]) expect(CODES).toContain(code);
    // a missing or refused key: the next step is where the key is entered
    expect(explainProblem(problem("ASSISTANT_NO_KEY")).next).toMatch(/Settings/);
    expect(explainProblem(problem("ASSISTANT_KEY_INVALID")).next).toMatch(/Settings/);
    // the app works without the assistant, and the words say so
    expect(explainProblem(problem("ASSISTANT_UNAVAILABLE")).next).toMatch(/without the assistant/);
    expect(explainProblem(problem("ASSISTANT_BUDGET_EXHAUSTED")).next).toMatch(/tomorrow/);
    // only "not available now" is worth a second try
    expect(explainProblem(problem("ASSISTANT_UNAVAILABLE")).retry).toBe(true);
    for (const code of ["ASSISTANT_NO_KEY", "ASSISTANT_KEY_INVALID", "ASSISTANT_BUDGET_EXHAUSTED"]) expect(explainProblem(problem(code)).retry).toBe(false);
    // the words never show a key, even when the server's detail held one by mistake
    const words = explainProblem(problem("ASSISTANT_KEY_INVALID", "key AIzaTEST-not-a-real-key was refused"));
    expect([words.title, words.message, words.next].join(" ")).not.toContain("AIzaTEST");
  });
});

describe("adviseProblem keeps what it said before v0.23", () => {
  it("keeps the words of the four codes that had advice", () => {
    expect(adviseProblem(problem("RATE_LIMITED"))).toMatchObject({
      kind: "rate",
      title: "Too many requests",
      message: "You sent more requests in the last minute than the limit permits. The server did not change data.",
      steps: ["Wait 60 s, then try again."],
    });
    expect(adviseProblem(problem("QUOTA_EXCEEDED", "something else"))).toMatchObject({
      kind: "quota",
      title: "A quota stops this request",
      message: "something else",
      steps: ["Look at the usage and quotas, or ask a platform operator for help."],
    });
    expect(adviseProblem(problem("UNAUTHENTICATED"))).toMatchObject({
      kind: "unauthenticated",
      title: "Sign in again",
      message: "Your session has ended. Sign in to continue. The data on this page does not change.",
      steps: [],
    });
    expect(adviseProblem(problem("FORBIDDEN"))).toMatchObject({
      kind: "forbidden",
      title: "You do not have permission to do this",
      message: "Your role does not permit this action.",
      steps: ["Ask a project admin for a higher role. A runner can start runs. An editor can change data and specs."],
    });
  });

  it("still gives no advice for the other codes (their plain words come from explainProblem)", () => {
    for (const code of ["NOT_FOUND", "SCHEMA_INVALID", "USER_CODE_ERROR", "CONFLICT"]) expect(adviseProblem(problem(code))).toBeNull();
  });
});
