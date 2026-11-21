/**
 * Lint test of the assistant feature (v0.24), the twin of `dashboards/chat/chat-no-html.test.ts`:
 * no HTML sink anywhere in `features/assistant/**` or in the files that show a report's
 * narrative, and the rules of the key field that a test of behaviour cannot see (the field is
 * not a controlled input, and the key never goes through a mutation, a log or browser storage).
 */
import { describe, expect, it } from "vitest";

const OWN = import.meta.glob<string>(["./**/*.{ts,tsx}", "!./**/*.test.{ts,tsx}", "!./test-harness.tsx"], { query: "?raw", import: "default", eager: true });
const NARRATIVE = import.meta.glob<string>(["../reports/narrative.ts", "../reports/narrative-editor.tsx", "../reports/use-narrative.ts", "../reports/export-dialog.tsx"], { query: "?raw", import: "default", eager: true });

const SINKS = /dangerouslySetInnerHTML|\.innerHTML\b|\.outerHTML\b|insertAdjacentHTML|document\.write|createContextualFragment|DOMParser|srcDoc|createHTML\s*[(:]|createPolicy/;
const ELEMENTS = /<(?:img|iframe|script|object|embed|video|audio|source)\b|createElement\(\s*["'](?:img|iframe|script)/;

/** The source without comments (a doc comment may name what is forbidden). */
function code(src: string): string {
  return src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`])\/\/.*$/gm, "$1");
}

describe("assistant sources", () => {
  const files = [...Object.entries(OWN), ...Object.entries(NARRATIVE)];

  it("finds the modules", () => {
    const names = files.map(([f]) => f);
    for (const f of ["./key-card.tsx", "./project-data-card.tsx", "./assistant-settings.tsx", "./api.ts", "./copy.ts", "../reports/narrative-editor.tsx", "../reports/export-dialog.tsx"]) expect(names).toContain(f);
  });

  it("no module writes HTML strings", () => {
    for (const [file, src] of files) expect([file, SINKS.exec(code(src))?.[0] ?? null]).toEqual([file, null]);
  });

  it("no image, frame or script element is ever created", () => {
    for (const [file, src] of files) expect([file, ELEMENTS.exec(code(src))?.[0] ?? null]).toEqual([file, null]);
  });

  it("the only links are the app's own routes: no href is built from data", () => {
    const hrefs = files.flatMap(([file, src]) => [...code(src).matchAll(/\bhref\s*=/g)].map(() => file));
    expect(hrefs).toEqual([]);
  });
});

describe("the key field", () => {
  const card = code(OWN["./key-card.tsx"] ?? "");
  const api = code(OWN["./api.ts"] ?? "");
  const own = Object.entries(OWN).map(([file, src]) => [file, code(src)] as const);

  it("is not a controlled input: React never holds what is typed", () => {
    const field = card.slice(card.indexOf("<Input"), card.indexOf("/>", card.indexOf("<Input")));
    expect(field).toContain('type="password"');
    expect(field).toContain('autoComplete="off"');
    expect(field).toContain("spellCheck={false}");
    expect(field).not.toMatch(/\b(?:value|defaultValue|name)=/);
    // the one thing the card keeps about the field is whether something is typed
    expect(card).toContain("setTyped(e.currentTarget.value.length > 0)");
    expect([...card.matchAll(/\.value\b/g)]).toHaveLength(4);
  });

  it("sends the key with a plain call: no mutation keeps it as its variables", () => {
    expect(card).not.toContain("useMutation");
    const put = api.slice(api.indexOf("export function putAssistantKey"), api.indexOf("export function invalidateAvailability"));
    expect(put).toContain('api.PUT("/v1/tenants/{tenant_id}/assistant/key"');
    expect(put).not.toMatch(/useMutation|mutationFn|queryKey|setQueryData/);
    // the only mutation of the module is the delete, which takes nothing
    expect([...api.matchAll(/useMutation\(/g)]).toHaveLength(1);
  });

  it("no module of the feature logs or uses browser storage", () => {
    for (const [file, src] of own) expect([file, /console\.|localStorage|sessionStorage|indexedDB|document\.cookie/.exec(src)?.[0] ?? null]).toEqual([file, null]);
  });

  it("spells the model id in one place only", () => {
    const hits = [...own, ...Object.entries(NARRATIVE).map(([f, s]) => [f, code(s)] as const)].filter(([, src]) => /gemini-\d/.test(src)).map(([file]) => file);
    expect(hits).toEqual(["./copy.ts"]);
  });
});
